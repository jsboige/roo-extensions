# Garde PreToolUse — isolation worktree des sous-agents sous un lecteur en minuscule (#4934)

**Hook :** `scripts/hooks/guard-agent-isolation.js` · **Tests :** `scripts/hooks/tests/guard-agent-isolation.test.js` (CI, job statique)
**Rollback :** `AGENT_ISOLATION_GUARD=0` (refus d'isolation) · `AGENT_PIN_STRIP=0` (réécriture des agents épinglés, #5089)

## Ce que la garde refuse

Un appel `Agent` (ou `Task`, l'ancien nom) avec `isolation: "worktree"` **ou `isolation: "remote"`**,
lancé depuis une session dont le dossier de travail commence par une lettre de lecteur **minuscule**
(`d:\…`, `c:/…`). Exit 2, avec la réécriture : relancer le même appel **sans** `isolation` ; si le
sous-agent doit écrire, créer d'abord un worktree (`git worktree add`) et lui passer ce chemin dans le
prompt. Le message nomme le mode demandé ; pour `remote`, il dit aussi que le client le fait retomber
sur `worktree`.

Tout le reste passe : session en majuscule (`D:\`, contrôle positif, `worktree` comme `remote`), appel
sans isolation, chemins POSIX, autre outil que `Agent`/`Task`, payload illisible (fail-open).

## Agents épinglés : réécriture au lieu de refus (#5089 G1c)

`sol`, `terra` et `luna` fixent leur modèle dans leur définition, et un `model` passé à l'appel l'écrase
(règle `always-sonnet-subagent` v2.2). Pour ces trois agents (nom exact, en minuscules), la garde ne refuse
pas, sauf rollback `AGENT_PIN_STRIP=0` : elle réécrit l'appel (`updatedInput` sur stdout,
`permissionDecision: "allow"`, exit 0). Ce `allow` vaut aussi quand seul `model` est retiré : sur un siège
où `Agent` demanderait une approbation, la garde décide à sa place.

- `model` est **toujours** retiré.
- `isolation` est retirée **là où la garde l'aurait refusée** (lecteur en minuscule) : c'est la réécriture
  que le message de refus prescrit. Le brief reçoit alors une ligne qui interdit d'écrire hors d'un
  worktree qu'il nomme, car l'agent tourne dans le checkout de l'appelant. Sous `D:\`, l'isolation est
  gardée.
- Sans `model` ni isolation refusée, l'appel passe tel quel (aucune sortie).

Pourquoi : un parent servi par OpenAI remplit les champs optionnels de l'outil `Agent` à chaque appel,
même quand on le lui interdit. Mesures du 04/12 sur ai-01, Claude Code 2.1.283, parent `gpt-6-luna` :
- `model: "sonnet"` et une valeur d'`isolation` sur 2 appels sur 2 ;
- l'appel est retombé sur la chaîne Sonnet ;
- sous `d:\`, la garde l'a refusé à chaque essai (~28 refus, aucun abouti).

Les hooks `PreToolUse` reçoivent tous l'entrée **d'origine** (ils tournent en parallèle). Un second hook
qui retirerait `isolation` arriverait donc trop tard : le refus passe avant. La réécriture vit pour cette
raison dans ce hook-ci.

Témoin de bout en bout (04/12, même parent, session sous `d:\`) : l'appel émis portait `model: "sonnet"`
et `isolation: "remote"`. Il a été réécrit en un seul essai, et `terra` a été servie par `gpt-6.1-terra`
(champ `model` des réponses), boucle d'outils menée à terme.

Les autres agents gardent le traitement commun : un parent OpenAI qui remplit `isolation` sous `d:\`
reste refusé.

## Pourquoi

Le client compare le chemin demandé (`d:\…`, que l'extension VS Code dérive en minuscules) au toplevel
que Git résout (`D:/…`) sans ignorer la casse, et refuse le worktree d'isolation **après** l'avoir créé
sur disque. Depuis VS Code, la majuscule est inatteignable (mesure ai-01 du 29/11). Coût mesuré :

- 139 worktrees d'agent laissés sur un seul dépôt le 26/11, environ 1,58 Gio chacun ;
- 184 refus en 7 jours sur ai-01 (23 → 30/11), soit 94 % des erreurs de l'outil `Agent`, comptés par
  `roosync_indexing(action:"tool_usage_stats", tool_name:"Agent")` (règle `host_isolation_refused`).

Le hook PreToolUse s'exécute **avant** la provision du worktree (établi par la source du client, mesure
myia-web2 du 29/11, non encore observé en tir réel) : un refus de la garde ne devrait rien laisser sur
disque — à confirmer au premier refus réel (aucun nouveau dossier `agent-*` sous `.claude/worktrees`).

### Cause lue dans le client, et pourquoi `remote` est refusé aussi (02/12, web1)

Sondes web1 sur claude.exe 2.1.332 : `Agent(isolation: "worktree")` refusé avant tout travail (worktree
verrouillé laissé sur disque), le même appel **sans** `isolation` passe. Cause lue dans le code : le
garde compare `git rev-parse --show-toplevel` du nouveau worktree au chemin attendu via `Fe` → `Wv` →
`Yge`, qui appelle `LI(e, n, false)` — comparaison **sensible à la casse**. La normalisation `Mmn` ne
touche que les séparateurs, et le résolveur (`h`/`o5`) ne rend une forme réellement canonique que
lorsqu'un lien doit être résolu ; sinon la forme « canonique » reste l'orthographe d'entrée, lettre du
lecteur comprise. D'où `C:\…` (git) contre `c:\…` (session) ⇒ `distinct` ⇒ refus. Réplication sur les
vraies valeurs : aucun lien sur le chemin, les deux orthographes ne diffèrent que par la lettre du
lecteur, la ré-orthographe en `C:\` rend `same`. Non établi : un contrôle positif de bout en bout sur
une session ouverte en `C:\` (RAPPORTÉ seulement par le suivi amont, anthropics/claude-code#91618, ouvert
sans correctif au 02/12).

`isolation: "remote"` est dans le périmètre (proposition po-2025:CoursIA-2 du 02/12) : quand le mode
remote est indisponible (pas de login claude.ai, ou feature gate off), le sélecteur du client journalise
« falling back to isolation:'worktree' » et **retourne `"worktree"`** — même garde Git, même refus, même
worktree laissé sur disque. **Limite :** sur un siège où le mode remote est réellement disponible, la
garde refuse un appel qui aurait pu passer ; `AGENT_ISOLATION_GUARD=0` rend la main. Un refus d'avance ne
ferme pas non plus la panne `#3345` de la lane : seul un `[REPAIRED]` de cette lane la ferme.

## Câblage

Le canon `.claude/configs/settings.template.json` porte l'entrée (`hooks.PreToolUse`, matcher
`Agent|Task`) ; `Deploy-GlobalConfig.ps1` l'ajoute au `~/.claude/settings.json` de chaque siège
(ENSURE-add, #4258). Les hooks sont lus au démarrage d'une session : une session ouverte avant le
déploiement ne voit la garde qu'au redémarrage suivant ; chaque nouvelle session cron la voit.

**Témoin de câblage par siège (mesure web1 du 02/12) :** le script peut être présent sans être branché. Sur
un siège non déployé, `~/.claude/settings.json` n'a aucun groupe `hooks.PreToolUse` de matcher `Agent|Task` :
la sonde `Agent(isolation: "worktree")` atteint alors le client et laisse son worktree verrouillé. Instrument
de lecture : `Deploy-GlobalConfig.ps1 -Target settings -DryRun`, qui liste `HOOK-ADDED hooks.PreToolUse`
quand l'entrée manque. Le déploiement réel est un geste du propriétaire du siège.

## Quand la retirer

Quand le client compare les chemins sans tenir compte de la casse sous Windows : le témoin est un
`Agent` avec `isolation: "worktree"` qui aboutit depuis une session en `d:\`, garde coupée
(`AGENT_ISOLATION_GUARD=0`).
