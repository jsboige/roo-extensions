# Archive #5763: scripts that did not parse and had no caller (2026-12-25)

#5763 put a BOM on 52 scripts. 15 of them still failed to parse under Windows
PowerShell 5.1. A script still called was repaired; one with no caller moved here.

**Caller** means code that runs it, or a current procedure document telling an
operator to run it. Inventory dumps, test fixtures and baselines list file paths
without running them, so they do not count. Every tracked file of this repository
and of `mcps/internal` was searched by file name.

## Moved

| File or folder | Failure | What still named it |
|---|---|---|
| `diagnostic-git-urgent.ps1` | 12 parse errors; no committed version ever parsed | scripts that read the text files it once wrote under `outputs/`, not the script |
| `test-emoji-encoding-reproduction.ps1` | parse errors; never parsed | nothing |
| `Update-ModeConfiguration.ps1` | `$file:` read as a drive; never parsed | one catalogue line in `docs/architecture/repository-map.md`, removed |
| `generate-jupyter-papermill-final-report.ps1` | parse errors; never parsed | nothing |
| `workflow-executor.ps1` | unterminated string; never parsed | `docs/scheduler-workflow.md`, now annotated |
| `production-tests/` | 4 scripts use PowerShell 7 syntax and fail under 5.1 | a mention of the folder in `docs/architecture/archive/` |
| `multi-language-encoding-tests/` | `run-all-tests.ps1` and `test-powershell51.ps1` never parsed | only files of the folder itself; a tree line in `docs/knowledge/WORKSPACE_KNOWLEDGE.md`, updated |

`production-tests/` and `multi-language-encoding-tests/` moved as whole folders:
their other files are the reports and test data of those scripts.

## Restore

`git mv` the file back to its old place (`git log --follow` shows it), then fix
the parse errors: the fleet guard skips `scripts/_archive/`.
