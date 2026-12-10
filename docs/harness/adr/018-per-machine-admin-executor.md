# ADR 018 — Exécuteur administrateur par machine, file de gestes dry-runnés

**Statut :** PROPOSAL — commande user du 06/12 (arbitrage en bloc, entrée `ai01-coursia-user-arbitrage-bloc-20261206T0400Z-p1`, décision transversale n° 3), ouverte sur [#5157](https://github.com/jsboige/roo-extensions/issues/5157). Rien n'est implémenté.
**Auteur :** `myia-po-2027:roo-extensions` · **Date :** 2026-12-09

## 1. Contexte — la commande et le constat

Verbatim user (06/12, rapporté par ai-01:CoursIA) :

> « qu'ils me préparent leur UAC prêt à dégainer, et que les autres agents de la machine le signalent ». Le user est ouvert à un exécuteur administrateur permanent par machine, sur le modèle d'IISManagement, « avec 2-3 précautions sur son usage ».

Le goulot mesuré (corps de #5157) : les fenêtres d'élévation attendent le user sur la bonne machine (purge WER po-2026, pare-feu port 3000 po-2027:claudish, jetons po-2024, `RUN-UAC.cmd` po-2028). La règle [UAC & dry-run](https://github.com/jsboige/roo-extensions/blob/main/docs/harness/global-rules-detail.md) (`~/.claude/rules/uac-dryrun-discipline.md`) protège la fenêtre — un seul par lane, dry-run obligatoire, enveloppe testée en non-élevé — mais ne réduit pas l'attente.

## 2. Mesuré — ce que le dépôt documente du modèle IISManagement

**VERIFIÉ** (sources du dépôt, 09/12, `main` `c1a7c6b3`) :

- IISManagement est la **lane `myia-po-2023:IISManagement`** : edge ARR de la flotte (52 sites `*.myia.io`, certificats SAN), modules de référence sur ce siège — `D:\Production\IISManagement\scripts\core\IisManagement.psm1` et `WinAcmeAutomation.psm1` ([runbook VPS-4](../machine-specific/vps4-2027-provisioning-runbook.md)).
- Son self-heal cert (wacs, renew automatique, correction de dérive) tourne **sans user** au quotidien : c'est le seul dispositif de la flotte qui exécute en continu des gestes à portée système sans fenêtre interactive.
- Ses réglages proxy (timeouts IIS/ARR ≥ 15 min) sont posés **et relu par un instrument** (`appcmd list config`) — le pattern « geste posé + relecture indépendante » existe déjà ([mcp-proxy-architecture](../reference/mcp-proxy-architecture.md)).

**ENTRÉE REQUISE (non mesurable depuis un autre siège)** : le **mécanisme d'exécution** d'IISManagement — sous quel compte tournent wacs et le self-heal (SYSTEM, LocalService, compte dédié), déclenchés comment (tâche planifiée, service), journalisés où — appartient à **po-2023 seule**. L'ADR ne présume pas : `SUPPOSE` tant que po-2023 n'a pas produit la mesure. Toute implémentation attend cette entrée.

## 3. Proposition — un exécuteur par machine, une file de gestes, jamais de commande libre

Un seul artefact par machine : une **tâche planifiée élevée** (« exécuteur ») qui ne fait qu'une chose — dérouler une **file de paquets de gestes** déposés dans un répertoire local fermé (`%ProgramData%\myia-executor\queue\`), dans l'ordre, un par tir.

- **Paquet de geste** = un répertoire nommé, contenant : `gesture.json` (id, lane déposante, commande exacte, rollback, classe), `dry-run.txt` (sortie du dry-run, horodatée), `sha256` du contenu. **Déposé par une lane, jamais par un humain** ; aucune commande ne passe en ligne de commande de la tâche.
- **Le user « dégaine »** : le geste prêt est annoncé sur le dashboard (`[UAC-READY]` : id + ligne de commande + rollback), et le tir de l'exécuteur attend le signal user (clic, ou validation unique du lot). L'exécuteur n'**exécute jamais** un paquet sans `dry-run.txt` conforme (sortie recopiée et re-vérifiable) ni hors des classes fermées.
- **Journal** : chaque tir écrit une ligne locale (id, geste, code de sortie, durée) + un append dashboard de la lane déposante — la preuve de résultat suit la règle « vérifier avec un instrument qui voit le résultat » (sortie du processus élevé lui-même).
- **Le signal « d'autres agents le signalent »** (2ᵉ moitié de la commande user) : le dépôt d'un paquet publie `[UAC-READY]` sur le dashboard **machine** — visible des autres lanes du poste, qui ne déposent pas en double.

Précédents internes à réutiliser tels quels : l'enveloppe testée en non-élevé de la règle UAC (le lanceur, pas le script du dépôt, porte les erreurs) et le rejet `check_scheduled_task_safe_to_delete.ps1` (prédicat de charge utile, pas de liste de noms) pour la suppression d'un paquet.

## 4. Les trois précautions demandées

1. **Classes fermées de gestes** — liste fermée, tenue dans ce dépôt, par exemple : pare-feu (`netsh advfirewall`), tâches planifiées (`schtasks`), ACL locales (`icacls`), services/driver (`sc`, `pnputil`), écritures `Program Files`/HKLM. Un geste hors classe est refusé à l'empaquetage, pas au tir. Les classes vivent dans le validateur de paquet — c'est un prédicat de charge utile, pas une liste de noms de scripts.
2. **Dry-run prouvé AVANT le dépôt** — la sortie du dry-run fait partie du paquet et est postée sur le dashboard avant ; un paquet sans preuve de dry-run n'entre pas en file (même exigence que la règle UAC, déplacée en amont). Un run non-élevé de l'enveloppe complète doit précéder le dépôt.
3. **Révocation triviale et bornée** — la file se vide par suppression de paquets nommés (jamais de purge récursive) ; l'exécuteur se désactive par `schtasks /change /disable` ; un geste qui échoue n'est jamais rejoué automatiquement — retour en file « échoué », rapport à la lane, re-dépôt explicite si besoin. Secrets : jamais dans un paquet (les secrets passent par RooSync, règle [security](../../../.claude/rules/security.md)).

## 5. Décisions ouvertes (à arbitrer avant implémentation)

| # | Question | Options |
| --- | --- | --- |
| D1 | Compte d'exécution | SYSTEM (`RunLevel Highest`, tâche machine) vs compte admin dédié sans session interactive |
| D2 | Déclencheur | clic user unique sur un lot annoncé vs validation par dashboard (`[GO]` user) + watcher local |
| D3 | Portée | une tâche par machine (9 déploiements) vs d'abord 1 pilote (po-2027, siège sans Roo) |
| D4 | Entrée po-2023 | la mesure du mécanisme IISManagement (compte/déclencheur/journal) — prérequis de D1 |

## 6. Ce qui ne change pas

La règle UAC & dry-run reste entière : un UAC « prêt à dégainer » reste **un par lane**, le dry-run reste la sortie postée avant le geste, et « une panne n'est pas une modification » (une réparation se fait sans GO, l'exécuteur ne sert pas à contourner l'escalade). L'exécuteur ne réduit que l'**attente** du user, pas les garanties.
