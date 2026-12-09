# Shell composé — jamais `cd <chemin>` ni `rm` dans une commande composée

**Version :** 1.5.0 (#5039 passe 2) · **Issue :** #4214 — en bypass, `cd <autre rep.> && … rm …` suspend la session sur une approbation **silencieuse** (agents gelés en flotte). La garde PreToolUse `guard-bash-composite` (`scripts/hooks/guard-bash-composite.js`) refuse cette conjonction ; la règle couvre la famille entière.

1. **Jamais `cd <chemin>` dans une commande composée** : opérer depuis le répertoire courant (`git -C <chemin> …`, chemins explicites) ou `cd` en commande isolée.
2. **Jamais `rm` dans une commande composée** : suppression en commande isolée sur fichiers nommés ; worktree -> `git worktree remove` ; jamais `rm -rf` sur un chemin absolu.

Un refus du garde = réécriture attendue (son message la donne mot pour mot), jamais un contournement ; rollback opérateur seul : `BASH_COMPOSITE_GUARD=0`.

**Détail (câblage, mesure claudish#474) :** `docs/harness/reference/bash-composite-guard.md`.
