# Shell fallback detailed

Document de détail de la couche dépôt (roo-extensions). Document on-demand : il n'est pas auto-chargé.


---

> Passages retirés de `.claude/rules/shell-fallback.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

**`pwsh` (PowerShell 7) n'est pas present sur toutes les machines** (absent p.ex. de po-2027). Les instructions de skills/docs qui posent `pwsh -File …` y echouent net (« le terme pwsh n'est pas reconnu »).
Invoquer systematiquement via Windows PowerShell 5.1, present partout :
Les scripts du depot sont compatibles 5.1 depuis #3338/#3339 (BOM UTF-8 sur les ps1). Incident fondateur : pre-flight executor 04/09 sur po-2027 — `ensure-build-fresh.ps1` et `harmonize-win-cli-timeouts.ps1` documentes en `pwsh` ont echoue, reussis en `powershell`.
## Patterns a risque
`jq` + regex, `|` multiples, backticks, `grep -E`/`sed` complexe.
## Reference
Regles detaillees : `.roo/rules/21-shell-fallback.md`
