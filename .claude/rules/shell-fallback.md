# Shell Fallback Strategy — Windows

**Version:** 1.1.0
**Issue :** #1885 (approved scope (b): doc-only, NO MCP win-cli changes) ; #2368 (pwsh absent)
**MAJ:** 2026-09-04

---

## Regle

**Si une commande echoue avec une erreur de quoting PowerShell, retenter avec gitbash.**

## pwsh absent → powershell.exe (#2368)

**`pwsh` (PowerShell 7) n'est pas present sur toutes les machines.** Invoquer systematiquement via Windows PowerShell 5.1, present partout :

```powershell
powershell -ExecutionPolicy Bypass -File <script>.ps1
```

Les scripts du depot sont compatibles 5.1 depuis #3338/#3339 (BOM UTF-8 sur les ps1).

## Claude Code

Claude Code utilise `Bash` tool qui route vers gitbash sur Windows. **Pas de fallback necessaire.**

Si `Bash` echoue sur une commande complexe (quoting, regex), utiliser le tool `PowerShell` comme alternative.

## Roo Scheduler (win-cli)

1. **PowerShell** (defaut) → si erreur quoting → **gitbash**
2. Si les 2 echouent → fichier `.ps1`/`.sh` dans `$TEMP` + exec

Patterns a risque : `jq` + regex, `|` multiples, backticks, `grep -E`/`sed` complexe. Référence détaillée : `.roo/rules/21-shell-fallback.md` · incidents fondateurs : [shell-fallback-detailed.md](../../docs/harness/reference/shell-fallback-detailed.md)
