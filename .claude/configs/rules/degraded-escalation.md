# Environnement dégradé — escalade immédiate, échéance à 2 cycles

**Version :** 1.3.2 · **Issue :** #4517 · #4746 · #4729 · #4901 · #4990 · #4896 · #5019 · **MAJ :** 2026-11-30
**Règle globale** — déployée dans `~/.claude/rules/` par
`.claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules`. Corps canonique ici.

---

## Pourquoi

Du 01 au 03/11/2026, une lane a contourné pendant deux jours un MCP qu'elle
croyait mort. La sonde de siège a rendu **6 LIVE, 0 DEAD** : le serveur répondait
en 1,18 s, la lane ne l'avait simplement jamais vérifié. La règle « réparer,
jamais contourner » existait déjà et n'a pas mordu, parce que **rien ne bornait le
temps** qu'une lane pouvait passer dans un environnement dégradé en silence.

Verbatim user (2026-11-03) : « Vous ne devez pas travailler avec des
environnements dégradés, tu aurais dû escalader immédiatement et réclamer
réparation en instruisant les autres agents de me prévenir si je n'arrivais pas
dans les temps entre 2 cycles. Pas de workaround consacré. »

---

## Les cinq règles

1. **Escalade immédiate.** MCP absent ou muet, kernel manquant, service
   indisponible, sonde incapable de mesurer → on escalade **avant** toute
   tentative de contournement. « Le temps de voir » n'est pas un état : c'est
   déjà le contournement.
2. **L'échéance est dérivée, pas déclarée.** Un post `[DEGRADED]` sur le
   dashboard `workspace` suffit ; le mécanisme calcule `posté + 2 cycles`. Rien à
   calculer, rien à se rappeler pour l'agent sous pression.
3. **Les autres agents sont instruits explicitement.** Toute lane qui exécute
   l'organe pendant son cycle voit l'échéance dépassée et **alerte le user**.
   L'instruction vit dans le mécanisme, pas dans la mémoire de la lane tombée.
4. **Aucun workaround ne se consacre.** Une sortie produite pendant la panne ne
   se rapporte pas comme un résultat normal : elle se rapporte **dégradée, avec
   la panne**. Sortie dégradée commitée comme résultat = l'échec que cette règle
   existe pour empêcher.
5. **Seul `[REPAIRED]` ferme**, et seulement depuis la **même lane**. Un `[DONE]`
   ne ferme jamais une escalade — sinon chaque cycle normal consacrerait la
   sortie dégradée qu'il vient de produire.
   **Nommer l'escalade quand la lane en a plusieurs** (#4746) : un `[REPAIRED]`
   **sans** ligne de portée est une déclaration de lane — il ferme **toutes**
   ses escalades antérieures. Pour n'en fermer qu'une, ajouter au post une
   ligne dédiée `scope: <messageId | #NNNN | HH:MMZ>` (ou `portée:`) — **la
   prose ne compte jamais** (review ai-01 15/11 : y lire heure/issue
   re-scopait 27 réparations déjà fermées). L'organe imprime ce qu'un
   `[REPAIRED]` sans portée a fermé dès qu'il en ferme plus d'une.
   **`HH:MMZ` = l'heure de POSE de l'escalade** (sa ligne `postee` dans la
   sortie de l'organe), jamais l'heure de l'incident — la forme la plus sûre
   reste son `messageId`. Une portée qui ne nomme rien ne ferme rien, et
   l'organe imprime `WARN portee sans cible` (#4990). Ce WARN signifie
   « la portée ne nomme plus aucune escalade **lue** » : cible **sortie de la
   fenêtre de lecture** ou portée vide — la ligne nomme les escalades lues
   de la lane et leur état (`(ouverte)` / `(closee)`) pour re-cibler une
   cible réelle ; une portée qui nomme une escalade **déjà close** est un
   no-op silencieux.

`[DEGRADED]` ≠ `[BLOCKED]` : bloqué = j'attends quelqu'un d'autre ; dégradé =
**mon** environnement est cassé et je ne produis plus de résultat normal.

---

## L'organe

**`<roo-extensions>/scripts/diagnostic/check-degraded-escalations.py`**

```bash
python scripts/diagnostic/check-degraded-escalations.py            # exit 0/3/2/1/4
python scripts/diagnostic/check-degraded-escalations.py --ring     # sonnerie ASK-USER sur le global
python scripts/diagnostic/check-degraded-escalations.py --env-file <fichier>  # remede exit 1 : bearer du siege (#4729)
```

| Exit | Sens | Action |
|---|---|---|
| `0` | aucune escalade `[DEGRADED]` | rien |
| `3` | escalade(s) ouverte(s), dans les délais | rien — ce n'est **pas** « tout va bien » |
| `2` | échéance dépassée sans `[REPAIRED]` — aussi quand `--ring` ne poste rien de neuf (lot déjà sonné ce jour UTC, ou lanes déjà sonnées dans la tranche de 24 h, #4896) : la ligne `ring:` sur stderr le dit, ce n'est pas un `1` — sauf sur source dégradée, où la sortie reste `1` | **sonner le user** (`--ring`) |
| `1` | instrument incomplet, ou sonnerie non partie | réparer l'instrument, ne pas conclure |
| `4` | une autre passe du **même siège** tient le verrou mono-observateur (#5019) | relire la trace ; **rien n'a été mesuré** ce cycle — jamais un `0` sain |

**#5019 — un seul observateur par siège.** Quatre passes simultanées du même
siège lisaient le même magasin (mesure po-2023, 30/11) : le travail était fait
quatre fois et quatre verdicts pouvaient coexister sans qu'aucun ne fasse foi.
L'organe prend désormais un verrou **par siège** (`~/.roo-state-manager/locks/`,
`$ORGAN_LOCK_DIR` pour le déplacer) ; une passe qui en trouve une autre sort en
`4` avec la trace du porteur (pid, siège, début, âge, `--ring`, interpréteur).
Le bail expire (défaut 2 h, sous la cadence cron de 4 h) : un porteur
mort ne rend pas l'échéance muette au-delà d'un cycle. `--no-lock` /
`ORGAN_LOCK=0` désactivent ; le rejeu `--dashboard-file` ne verrouille pas.

Sortie `1` : la panne du **lecteur** de l'organe (bearer absent, `store-absent`)
se range à part du compteur de service (#4729) — remède siège : la variable
`ORGAN_ENV_FILE` (portée User) porte le **chemin** du fichier qui porte déjà le
bearer ; l'organe la lit avant son fichier par défaut, rien n'est copié (#4901).
Une session ouverte avant la pose de la variable ne l'a pas dans son processus :
l'organe relit alors le chemin dans `HKCU\Environment`, en lecture seule
(Windows, PR #4920).
Pour un appel seul, `--env-file <fichier>`. Si l'exit `1` persiste, la panne est
celle du proxy/hôte (jamais un contournement de siège) : [détail](../../../docs/harness/reference/degraded-escalation.md).

Défauts : `2 cycles × 4 h` (cadence des crons flotte `41 */4`), surchargeables par
`--cycles` / `--cycle-hours`. Chaque lane l'exécute **dans son cycle** ; un `2`
se traite comme un `2`, pas comme un log.

**Plafond :** l'organe ne voit que les escalades **postées** — une lane qui
n'escalade pas reste invisible. C'est pourquoi la règle 1 n'est pas négociable,
et pourquoi la sonde de siège (`check-mcp-seats.py`, #4518) mesure la présence
réelle des MCP sans attendre la bonne volonté de la lane.

**Détail, mesures, incident :** `roo-extensions/docs/harness/reference/degraded-escalation.md`.
