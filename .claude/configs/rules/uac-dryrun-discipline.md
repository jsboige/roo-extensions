# UAC & Dry-Run Discipline (Global)

**Version :** 1.6.0 (#5039 passe 2) · **Scope :** toutes les sessions, workspaces et machines.
**Statut :** arbitrage USER du 2026-08-27 — règle ferme. Interprétation floue -> `[ASK]` AVANT de livrer ; script UAC-touching sans dry-run = `[BLOCKED]` avec motif.

## Règle 1 — UAC : UN seul par lane, jamais une séquence

- **Prêt au clic** : exécution **immédiate** à l'accord (aucun `Read` ni recherche à ce moment), **rester présent** ; la fenêtre a déjà été dry-runnée.
- Batcher les élévations en **une seule passe** (`-ArgumentList` ou wrapper), annoncer **à l'avance** la liste exhaustive sur le dashboard, documenter ce que l'user fait pendant la fenêtre, tester en non-élevé d'abord quand c'est possible.

## Règle 2 — Dry-run EXIGÉ avant tout geste UAC-touching

Cibles : schtasks, ACL/sécurité, écritures `Program Files`/`Windows`/HKLM, service/driver, `-Verb RunAs`/`sudo`, fichier protégé, worktree sale.
PowerShell : `-WhatIf`, `$WhatIfPreference` ou équivalent de construction (`New-ScheduledTask` valide sans écrire) ; Bash : `--dry-run`/echo-only. **La sortie du dry-run est postée sur le dashboard avant le geste.** Exemptés : lectures pures, dry-runs triviaux sur fichier jetable.

### 2a — L'ENVELOPPE fait partie du geste

L'élevé exécute **le lanceur que l'agent vient d'écrire** — c'est lui qui porte les erreurs de syntaxe.

- **Écrire le lanceur pour l'interpréteur qui l'exécutera** : `powershell.exe` 5.1 (`pwsh` absent de certaines machines) ; un paramètre 7.x tue le script au parse.
- **Lancer la chaîne ENTIÈRE en non-élevé** : échec attendu sur **la seule privilège** (`Accès refusé`/`0x80070005`) ; autre échec = bug du geste, corriger avant d'ouvrir la fenêtre ; un `-WhatIf` sur la cible ne dispense pas de ce run.

## Règle 3 — Verifier avec un instrument qui VOIT le resultat

Tâche `SYSTEM`/`RunLevel Highest` : **invisible au jeton standard** — `Get-ScheduledTask`/`Test-Path` rendent « absent » comme pour une tâche inexistante, donc ce n'est **pas une mesure**.

- Confirmation valide : **sortie du processus élevé lui-même** (CIM `State=Ready`) ou lecture de même portée.
- Instrument non élevé qui distingue les deux causes : `schtasks /query /tn "<nom>"` -> `Accès refusé` (existe) vs `introuvable`.
- L'**effet réel** (boot, service up) se vérifie à son déclencheur — noter ce qui reste à confirmer plutôt que le déclarer acquis.

**Si friction** (script sans flag dry-run au source) : `[FRICTION]` avec le diff. **Cas fondateur 2026-10-07 :** [`global-rules-detail.md`](../../../docs/harness/global-rules-detail.md), § UAC.
