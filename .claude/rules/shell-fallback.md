# Shell Fallback Strategy — Windows

**Version :** 1.2.0 (amincissement #5039 ; périmètre #1885 : doc-only, pas de changement MCP win-cli) · **Détail (règle Roo, incidents) :** [shell-fallback-detailed.md](../../docs/harness/reference/shell-fallback-detailed.md)

---

## Règle

**Une commande qui échoue sur une erreur de quoting PowerShell se retente en gitbash.**

## `pwsh` absent → `powershell.exe` (#2368)

`pwsh` n'est pas présent sur toutes les machines : invoquer Windows PowerShell 5.1, présent partout —
`powershell -ExecutionPolicy Bypass -File <script>.ps1`. Les scripts du dépôt sont compatibles 5.1
depuis #3338/#3339 (BOM UTF-8).

## Claude Code

Le tool `Bash` route vers gitbash sur Windows — **pas de fallback nécessaire** ; s'il échoue sur une
commande complexe (quoting, regex), utiliser le tool `PowerShell`.

## Roo Scheduler (win-cli)

**PowerShell** (défaut) → erreur de quoting → **gitbash** → les deux échouent → fichier `.ps1`/`.sh`
dans `$TEMP` + exec. Patterns à risque : `jq` + regex, `|` multiples, backticks, `grep -E`/`sed`
complexe ; règle Roo : `.roo/rules/21-shell-fallback.md`.
