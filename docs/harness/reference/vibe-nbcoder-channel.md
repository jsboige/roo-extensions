# Mistral Vibe comme producteur de carnets (nb_coder)

**Version :** 1.0.2 · **MAJ :** 2026-12-28 · **Issue :** #5541 · **Siège :** myia-po-2025

Le forfait Mistral Vibe ne s'utilise que par le client officiel. Cette page décrit comment ce client sert de
producteur au harnais nb_coder, qui rend un carnet **exécuté, contrôlé et vérifié par un autre modèle** avant
d'ouvrir la PR. L'autre canal Vibe, les lectures de la campagne CoursIA#13410, est décrit dans
[vibe-feeder-pipeline.md](vibe-feeder-pipeline.md).

## Les pièces

| Pièce | Rôle |
|---|---|
| `scripts/scheduling/vibe_chat_bridge.py` | sert le client Vibe comme un point d'accès de conversation local (port 8391) |
| agent sk-agent `notebook-coder-vibe` | le producteur : modèle `mistral-5-0-flash`, derrière le pont |
| agent sk-agent `critic` | le vérificateur : un modèle d'une autre famille |
| `mcps/internal/servers/sk-agent/harness/nb_coder/` | le harnais : plan, code, exécution, contrôles, vérification, PR |
| `scripts/scheduling/start-vibe-nbcoder.ps1` | un passage périodique : pont vivant, forfait et disque lus, une passe d'ordonnanceur |

## Un passage

1. Le pont répond-il sur `/health` ? Sinon il est démarré.
2. Le passage lit `/usage` (réponse du client, **aucun jeton consommé**) et l'espace disque. La lecture est redemandée
   jusqu'à `-UsageAttempts` fois (2 par défaut), `-UsageRetryPauseS` secondes d'écart. Le driver client a 300 s pour
   répondre à `initialize` et 300 s pour ouvrir la session (`vibe-acp-driver.py`) : sous la charge de plusieurs grains,
   le démarrage des serveurs MCP de la session passait la minute. `-AcpDriver` nomme le driver à interroger ; par
   défaut c'est celui qui est à côté du script, comme pour `vibe_chat_bridge.py`. Un driver absent est un passage
   `BLOCKED`, jamais un forfait muet.
3. Le clone CoursIA du producteur (`-CoursIA`) est avancé sur `origin/main`, détaché : l'ordonnanceur y exécute le
   script de claim et les gardes. Ses branches ne bougent pas.
4. L'ordonnanceur ramasse les grains finis et en lance de nouveaux, détachés. Un passage peut mourir ou sauter :
   le suivant adopte les grains en vol.

Rien de nouveau n'est lancé si le fichier `STOP` existe, si le disque est sous `-MinFreeGB`, si le pont est muet, si
le forfait est utilisé à `-MaxPlanPct` % ou plus, ou si le clone ne peut pas être avancé (pas un clone git,
modifications locales, `fetch` ou `checkout` en échec ; le motif reprend ce que git a dit). Un forfait **illisible**
retient aussi les lancements, sauf si le passage peut s'appuyer sur sa **dernière lecture** : le forfait lu est écrit
dans `<StateDir>/plan.json` et sert de repli tant qu'il est frais (`-UsageFallbackMin`, 60 min) et à moins de
`-MaxPlanPct - 5` points du plafond — le forfait réel n'est jamais plus bas que celui qui a été lu. Un forfait lu
trop tôt, ou trop près du plafond, retient les lancements comme avant (28/12 : trois passages de suite ont retenu
toute la production sur un client muet ; la production ne s'arrête plus pour une sonde muette).
`-LaunchGapS` (60 s par défaut) espace les lancements : un passage lance **au plus un grain**, l'écart est transmis à
l'ordonnanceur (`--launch-gap-s 60`). `-DryRun` lit l'état du clone sans le déplacer.

Le passage garde `Continue` le temps de chacune de ses commandes natives (driver `/usage`, ordonnanceur) : sous
`Stop`, PowerShell 5.1 fait de la première ligne qu'une commande native redirigée écrit sur stderr une erreur
terminale (28/12 : passage de 04:51Z mort sur `/usage`, code 1, rien dans le journal). Les deux flux sont rendus
séparés : le stderr de l'ordonnanceur suit sa sortie sous `[scheduler stderr]`, celui du driver sert de motif quand
le forfait est illisible. Toute autre erreur laisse une ligne `TICK FAILED at line N: ...` dans le journal. Codes
de sortie : 0 passage fait ; 1 passage arrêté tôt, sur une précondition du siège ou une erreur non rattrapée (les
deux laissent une ligne) ; sinon le code de l'ordonnanceur.

Le passage demande 600 s au serveur papermill pour qu'un noyau démarre (`PAPERMILL_MCP_KERNEL_START_TIMEOUT`) : la
métadonnée `kernel_start_timeout` du `kernel.json` du noyau, quand elle est posée, l'emporte sur cette variable.

```powershell
powershell -ExecutionPolicy Bypass -File scripts/scheduling/start-vibe-nbcoder.ps1 -DryRun
```

## L'état, sous `outputs/vibe/` (hors git)

| Fichier | Contenu |
|---|---|
| `nbcoder/queue.jsonl` | la file : une ligne par grain, `issue`, `notebook` (cible), `source_nb` ; `retry` (génération) et `timeout` (budget du driver, en s) sont optionnels |
| `nbcoder/plan.json` | le forfait lu au dernier passage (`pct`, `epoch`) : le repli quand le client se tait |
| `nbcoder/state.json`, `scheduler.jsonl` | état des grains et journal des décisions |
| `nbcoder/runs/issue-<N>-<clé>/` | trace complète d'un grain, avis du vérificateur compris |
| `nbcoder/tick-<date>.log` | un passage par ligne |
| `nbcoder/STOP` | à créer pour arrêter les lancements ; les grains en vol finissent |
| `bridge/calls.jsonl` | une ligne par appel : jetons, durée, issue ; ni question ni réponse |

## Ajouter des grains

1. Un lot autorisé par la coordination CoursIA, une fiche par carnet (`nb_coder_blank_spec.py`), une issue par fiche.
2. La paire de jumeaux doit être **saine sur `main`** (`check_twin_parity.py --pair <nom>` rend `OK`) : l'intégration
   rescelle la paire, elle ne doit pas sceller une dérive déjà présente. Le scellement a son propre budget
   (`RESEAL_TIMEOUT_S`, une heure) et **non celui des gardes** : un garde qui expire n'est pas mesuré, un scellement
   qui expire retire la déclaration Rust et refuse une livraison que le vérificateur avait approuvée
   (`pr-integration-red:rust-side`, 28/12 : cinq builds approuvés perdus).
3. Les sorties non reproductibles (durées, versions, résidus d'arrondi) sont déclarées dans la table `## Tolerances`
   de la fiche. Toute autre cellule est comparée à égalité stricte.
4. Une ligne dans `queue.jsonl`.

## Le pont

- Boucle locale seulement ; une requête portant un en-tête `Origin` ou un autre nom d'hôte est refusée.
- Texte seul : une demande avec outils ou en flux est refusée, jamais dégradée.
- Le modèle servi est relu dans le compte rendu du client. Un autre modèle que celui demandé est une erreur (502).
- Le client reçoit un dossier de configuration à lui (`--home`), sans serveur MCP ni consigne de flotte, et aucun
  secret du poste hors sa propre clé. **Cette clé ne sert jamais à appeler `api.mistral.ai` directement.**
- 429 : forfait épuisé ou débit limité ; 504 : délai ; 502 : le reste, avec la cause.

## Mesures du 22/12/2026

- Pilote InformationTheory-03 (24 cellules) : 12 min de bout en bout, 43 000 jetons de sortie, une cellule reprise,
  approuvé par le vérificateur. PR CoursIA#33632.
- Complexity-04d : 24 000 simulations, tirages de Python reproduits à l'identique, mêmes sorties.
- Le harnais de `main` s'arrête sur `twin-parity-changed` quand il ajoute le lien vers le jumeau Rust. La branche de
  production de vllm (`ai01-vllm/nbcoder-prod-20261217`) porte le filtre de rescellement (ms#2236, non fusionnée) :
  `-McpRoot` désigne l'arbre à utiliser.

## Mesures du 28/12/2026

- Six grains lancés au même passage démarrent six noyaux Rust ensemble : cinq n'ont pas répondu en 180 s et sont
  morts là (« Kernel didn't respond in 180 seconds »), carnet écrit. Sur le même siège, un noyau Rust a mis 7 s et
  20 s à répondre, et 41 s mesuré seul pendant que six grains étaient en vol. D'où les 600 s ci-dessus, et deux
  lancements au plus par passage.
