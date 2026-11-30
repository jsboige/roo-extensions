# Garde PreToolUse — isolation worktree des sous-agents sous un lecteur en minuscule (#4934)

**Hook :** `scripts/hooks/guard-agent-isolation.js` · **Tests :** `scripts/hooks/tests/guard-agent-isolation.test.js` (CI, job statique)
**Rollback :** `AGENT_ISOLATION_GUARD=0`

## Ce que la garde refuse

Un appel `Agent` (ou `Task`, l'ancien nom) avec `isolation: "worktree"`, lancé depuis une session dont
le dossier de travail commence par une lettre de lecteur **minuscule** (`d:\…`, `c:/…`). Exit 2, avec
la réécriture : relancer le même appel **sans** `isolation` ; si le sous-agent doit écrire, créer
d'abord un worktree (`git worktree add`) et lui passer ce chemin dans le prompt.

Tout le reste passe : session en majuscule (`D:\`, contrôle positif), appel sans isolation,
`isolation: "remote"` (échec distinct), chemins POSIX, payload illisible (fail-open).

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

## Câblage

Le canon `.claude/configs/settings.template.json` porte l'entrée (`hooks.PreToolUse`, matcher
`Agent|Task`) ; `Deploy-GlobalConfig.ps1` l'ajoute au `~/.claude/settings.json` de chaque siège
(ENSURE-add, #4258). Les hooks sont lus au démarrage d'une session : une session ouverte avant le
déploiement ne voit la garde qu'au redémarrage suivant ; chaque nouvelle session cron la voit.

## Quand la retirer

Quand le client compare les chemins sans tenir compte de la casse sous Windows : le témoin est un
`Agent` avec `isolation: "worktree"` qui aboutit depuis une session en `d:\`, garde coupée
(`AGENT_ISOLATION_GUARD=0`).
