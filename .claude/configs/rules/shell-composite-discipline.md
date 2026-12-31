# Shell composé — jamais `cd <chemin>` ni `rm` dans une commande composée

**Version :** 1.7.0 (#6033) · **Issue :** #4214 — en bypass, `cd <autre rep.> && … rm …` suspend la session sur une approbation **silencieuse**. La garde `scripts/hooks/guard-bash-composite.js` refuse `cd`+`rm` et `rm <chemin>` composé hors `git rm` ; la règle couvre la famille entière.

1. **Jamais `cd <chemin>` dans une commande composée** : opérer depuis le répertoire courant (`git -C <chemin> …`, chemins explicites) ou `cd` en commande isolée.
2. **Jamais `rm` dans une commande composée** : suppression en commande isolée sur fichiers nommés ; worktree -> délier d'abord ses jonctions (`git worktree remove` les suit et vide leur cible), puis retirer ; jamais `rm -rf` sur un chemin absolu.

Un refus du garde = réécriture attendue (son message la donne), jamais un contournement ; rollback opérateur seul : `BASH_COMPOSITE_GUARD=0`.

**Détail (câblage, mesure claudish#474) :** `docs/harness/reference/bash-composite-guard.md`.
