# Claude Code Scheduling

**Version:** 2.0 (Phase 2 - Production)
**Date:** 2026-02-26
**Issues:** #414 (Phase 1), #525 (Phase 2)
**Status:** OPERATIONAL on myia-ai-01

---

## Overview

Automated Claude Code worker that picks up GitHub issues and executes them via Windows Task Scheduler. Features:

- **Auto-detect tasks** from GitHub (`roo-schedulable` label) or RooSync inbox
- **Escalade Haiku → Sonnet/Opus** via agent signal (STATUS: escalate)
- **Sub-agent delegation** (Haiku can spawn Sonnet sub-agents)
- **Wait state** persistence for tasks requiring user approval
- **Graceful idle** (clean exit when no work, -NoFallback)
- **DryRun** mode for safe testing
- **Detailed logs** in `outputs/scheduling/logs/worker-*.log`

---

## Scripts

| Script | Description | Usage |
|--------|-------------|-------|
| `start-claude-worker.ps1` | Main worker with escalation + sub-agents | Manual or via Task Scheduler |
| `setup-scheduler.ps1` | Install/remove/list/test Windows Task Scheduler | Setup and management |
| `test-escalation.ps1` | 33 unit tests (escalation, wait state, idle) | Validation |
| `test-integration.ps1` | 3 integration tests (live Claude calls) | Validation |
| `setup-copilot-dispatcher.ps1` | Install/remove/list/test Copilot dispatcher scheduled task | Copilot scheduler bridge |
| `start-copilot-dispatcher.ps1` | Phase B bridge worker (regular cadence + observability) | Copilot transition |
| `invoke-copilot-rollout-check.ps1` | Controlled rollout helper (preflight + install + validation + evidence report) | Machine-by-machine rollout |
| `rotate-scheduling-logs.ps1` | Log retention for `outputs/scheduling/logs/` (#3323, #3834) — report-only by default; `-ArchiveTo <dir> -Execute` = 4-step archive-then-remove (7z package + manifest + integrity checks + hash-guarded removal); bare `-Execute` REFUSED (decision user 13/09); Env/Lock/Unknown never archived nor deleted | Manual or weekly cron via installer below |
| `test-rotate-scheduling-logs.ps1` | Sandbox tests for the rotation script (no real logs touched): buckets, retention, refusal, preview, nominal archive run, mutation guard, corruption stop, 7z refusal, same-day idempotence | Validation |
| `install-rotate-scheduling-logs-schtask.ps1` | Install/uninstall the weekly `roo-rotate-scheduling-logs` task (#3834) — `-WhatIf` dry-run supported; install runs without elevation (RunLevel Limited, current user) | Fleet rollout |
| `install-session-view-publisher-schtask.ps1` | Install/uninstall the 5-min `roo-session-view-publisher` task (#3833 step 2, script #4694) — runs `session-view.py --write` under `pythonw.exe`, no console window (#4771) (registry read + process liveness → atomic overwrite of `<shared>/session-view/<machine>.json`); `-WhatIf` dry-run supported; install runs without elevation (RunLevel Limited, current user); freshness of the state file IS the liveness signal | Fleet rollout |
| `install-config-view-publisher-schtask.ps1` | Install/uninstall the hourly `roo-config-view-publisher` task (#3833 step 4, cases 17-19 of #603) — runs `config-view.py --write` under `pythonw.exe`, no console window (#4771) (whitelist-masked config snapshot → atomic overwrite of `<shared>/config-view/<machine>.json`); `-WhatIf` dry-run supported; install runs without elevation (RunLevel Limited, current user); **refuses to install when `COMPUTERNAME` is not a fleet-manifest key** (the fleet reader enumerates manifest keys — a snapshot under any other name would never be read); freshness of the state file IS the liveness signal (aggregated drift view: `config-view-fleet.py`) | Fleet rollout |
| `install-fleet-view-check-schtask.ps1` | Install/uninstall the hourly `roo-fleet-view-check` task (#3833 / #603 case 19) — runs `run-fleet-view-check.py` under `pythonw.exe`, no console window (#4771): BOTH aggregated readers in-process → ONE atomic verdict record (`<profile>\.roo-state-manager\fleet-view\last-check.json`) naming not-fresh seats, drifting machines and split keys; exit 0 = verdict recorded (green or attention), exit 2 = instrument could not measure; quiet channel (nothing posted); `-WhatIf` dry-run supported; install runs without elevation (RunLevel Limited, current user); **no roster guard** (it only reads the shared store, unlike the config-view publisher) | Fleet rollout |
| `install-pg-e2e-check-schtask.ps1` | Install/uninstall the daily `roo-pg-e2e-check` task (#5274 option (a), measured variant) — runs `run-pg-e2e-check.py` under `pythonw.exe` through a wscript+SW_HIDE launcher (no conhost flash, #4771/#4327): an **ephemeral** PostgreSQL container (random password, 127.0.0.1 only, destroyed in `finally`) → every `migrations/*.sql` → synthetic conversations fixture (`fixtures/pg-e2e-conversations.sql`, 5 500 rows) → every opt-in e2e suite, found by its `ROOSYNC_E2E_PG` marker (at least 10 tests, no skips) → ONE atomic record (`<profile>\.roo-state-manager\pg-e2e\last-run.json`) + ONE `[INFO]`/`[WARN]` line on the seat's workspace dashboard via the fleet's own transport (bearer read by the organ's resolver, never printed). Exit 0 green / 1 red / 2 instrument / 3 reporting. **Never touches pg.myia.io; no seat `.env` gains `ROOSYNC_E2E_PG_URL`; `--pg-url` is refused.** `-WhatIf` dry-run supported; install runs without elevation (RunLevel Limited, current user); no roster guard; the image must exist locally (no silent pull). Guarded by `scripts/testing/python/test_run_pg_e2e_check.py` (CI static job) | po-2028 (any seat with Docker + the image) |

### The start boundary is transmitted as a UTC instant (#5362)

`New-ScheduledTaskTrigger -At` hands the scheduler a **UTC instant**: the `StartBoundary` it builds ends with `Z`. An `"HH:mm"` string, or a `[datetime]` of Kind `Unspecified` or `Local`, is converted with the offset in effect on the boundary's date; a `[datetime]` of Kind `Utc` is passed through unchanged. Measured on myia-web1 (Windows Server 2019) with Windows PowerShell 5.1.17763.9479 and PowerShell 7.6.10: 14 argument forms (weekly, daily, once), same result under both engines.

What this means for the weekly `roo-rotate-scheduling-logs` task:

- `-TaskTime '04:53'` is read as 04:53 **local on the day the trigger is built**. Registered on myia-web1, the trigger reads `StartBoundary 2026-09-30T03:53:00+01:00` (02:53Z), not the `Z` form the cmdlet emits: the hour in the registered value is not the `-TaskTime` hour.
- The hour the scheduler **displays** (start time, next run) is not the fire hour. The task fired at 04:53 local (03:53Z) on 2026-12-06 (read on 2026-12-12) and on 2026-12-13 (dated archive folder created 03:53:04Z) while `schtasks /query /v` displayed 03:53:00 as start time and as next run.
- The seat's three daily tasks fired at the hour they display (03:17:01, 03:23:01 and 03:41:01 local on 2026-12-14). Why this weekly task fires at 03:53Z is **not established**.
- On this build `Get-ScheduledTaskInfo` reports `LastRunTime` and `NextRunTime` with seconds equal to the minutes (03:17:17 where `schtasks` shows 03:17:01): read the hour and minute only.
- **Not measured:** the local fire hour after a daylight-saving change (the seat's archive view holds one dated folder).

**To verify that a run happened, read the last real run** (`schtasks /query /v`, column "last run time", or the dated archive folder under `<ArchiveTo>\<machine>\`), never the displayed start or next-run hour.

---

## Quick Start

### Copilot bridge scheduler (Phase B)

```powershell
# List
.\setup-copilot-dispatcher.ps1 -Action list

# Test (worker dry-run; forwards the retarget pair when given)
.\setup-copilot-dispatcher.ps1 -Action test -TargetRepoSlug jsboige/CoursIA -TargetRepoPath D:\Dev\CoursIA

# Install — the retarget pair is MANDATORY (#4669): without it the worker
# would run in local mode (work root = the host lane's main checkout) and
# fail-closes with zero Copilot calls, so install refuses.
.\setup-copilot-dispatcher.ps1 -Action install -IntervalHours 3 -TargetRepoSlug jsboige/CoursIA -TargetRepoPath D:\Dev\CoursIA

# Install with explicit budget/escalation profile
.\setup-copilot-dispatcher.ps1 -Action install -IntervalHours 3 -TargetRepoSlug jsboige/CoursIA -TargetRepoPath D:\Dev\CoursIA -BudgetProfile balanced -MaxConsecutiveBlocked 2 -MaxConsecutiveIdle 4

# Install with premium usage guard (example with current usage)
.\setup-copilot-dispatcher.ps1 -Action install -IntervalHours 3 -TargetRepoSlug jsboige/CoursIA -TargetRepoPath D:\Dev\CoursIA -BudgetProfile balanced -PremiumUsagePercent 4.5 -SoftUsageCapPercent 70 -HardUsageCapPercent 90

# Install with issue hooks + escalation guardrails
.\setup-copilot-dispatcher.ps1 -Action install -IntervalHours 3 -TargetRepoSlug jsboige/CoursIA -TargetRepoPath D:\Dev\CoursIA -IssueNumber 622 -MinEscalationIntervalMinutes 180 -MaxEscalationsPerDay 3

# Run full rollout gate on the current machine (recommended)
.\invoke-copilot-rollout-check.ps1 -IssueNumber 622 -BudgetProfile balanced

# Validation-only pass (no install/refresh)
.\invoke-copilot-rollout-check.ps1 -IssueNumber 622 -ValidateOnly
```

Note: this is a transition dispatcher bridge, not a full headless Copilot executor yet.

Escalation profiles:

- `low` -> escalate to `claude-worker-haiku` on repeated blocked runs.
- `balanced` (default) -> escalate to `claude-worker-sonnet` on repeated blocked runs.
- `throughput` -> escalate to `claude-worker-opus` on repeated blocked runs.

Premium budget guard:

- Use `-PremiumUsagePercent` to inject the monthly premium usage value from Copilot dashboard.
- Above soft cap (`-SoftUsageCapPercent`, default 70), the effective profile is downgraded.
- Above hard cap (`-HardUsageCapPercent`, default 90), effective profile is forced to `low`.
- If not provided, script can read `COPILOT_PREMIUM_USAGE_PERCENT` env var.

Issue protocol hooks:

- Use `-IssueNumber` to post claim/status/handoff comments in the same format family as Claude worker.
- Dispatcher posts `STATUS: started`, then either `STATUS: done` (idle/healthy bridge) or `STATUS: blocked` with handoff target.
- Guardrails prevent escalation spam via cooldown (`-MinEscalationIntervalMinutes`) and rolling window cap (`-MaxEscalationsPerDay`).

Rollout helper behavior:

- Checks `gh` identity against expected login (`jsboige` by default).
- Applies MCP bootstrap (`scripts/copilot/configure-copilot-mcp.ps1`) unless `-SkipBootstrap`.
- Verifies `roo-state-manager` is present in `%APPDATA%\Code\User\mcp.json`.
- Installs/refreshes dispatcher, triggers one immediate run, validates `Ready` + `LastTaskResult=0`.
- Dispatcher runtime logs default to `outputs/scheduling/logs/copilot-dispatcher-*.log` (override via `COPILOT_DISPATCHER_LOG_DIR`).
- Produces evidence report under `outputs/scheduling/reports/copilot-rollout-check-*.md`.

### 1. List current Task Scheduler status

```powershell
.\setup-scheduler.ps1 -Action list
```

### 2. Test worker (DryRun - no side effects)

```powershell
.\setup-scheduler.ps1 -Action test
```

### 3. Install Task Scheduler (production)

```powershell
# Default: 3h interval, Haiku, 1 iteration, clean exit if no work
.\setup-scheduler.ps1 -Action install

# Conservative 6h interval
.\setup-scheduler.ps1 -Action install -IntervalHours 6

# More iterations per run
.\setup-scheduler.ps1 -Action install -MaxIterations 3

# Preview without installing
.\setup-scheduler.ps1 -Action install -DryRun
```

### 4. Remove Task Scheduler

```powershell
.\setup-scheduler.ps1 -Action remove
```

---

## Worker Parameters

```powershell
.\start-claude-worker.ps1
    [-Mode <string>]         # Claude mode (sync-simple, code-simple, etc.)
    [-Model <string>]        # Model override (haiku, sonnet, opus)
    [-TaskId <string>]       # Specific RooSync task ID
    [-Prompt <string>]       # Direct prompt injection (for testing)
    [-MaxIterations <int>]   # Max Ralph Wiggum iterations (default: from mode config)
    [-NoFallback]            # Clean exit if no work (no maintenance fallback)
    [-UseWorktree]           # Create git worktree for isolation
    [-DryRun]                # Show commands without executing
```

### Examples

```powershell
# Auto-detect next task (RooSync then GitHub)
.\start-claude-worker.ps1 -Mode code-simple -Model haiku -MaxIterations 1

# Specific task
.\start-claude-worker.ps1 -TaskId "msg-xyz" -Mode code-simple

# Test with direct prompt
.\start-claude-worker.ps1 -Prompt "Run tests and report" -Mode code-simple -Model haiku

# Scheduled mode (no fallback maintenance)
.\start-claude-worker.ps1 -Mode code-simple -Model haiku -MaxIterations 1 -NoFallback
```

---

## Task Detection Pipeline

```
1. Check RooSync inbox → prioritized messages
2. Check GitHub issues (open, unassigned) → oldest claimable
3. If -NoFallback → clean exit (WORKER IDLE)
4. Else → fallback maintenance (build + tests)
```

### GitHub Issue Selection

Décrit l'état du code après #3081 puis #3592 (`start-claude-worker.ps1` L.658-685, L.859).

- **Toutes les issues ouvertes sont candidates, pas seulement `roo-schedulable`.** Le worker
  ramasse l'ensemble des issues dispatchées.
- **Le filtre `no:assignee` est appliqué côté serveur, et il est obligatoire** (#490 / #3081) :
  `--search 'is:open no:assignee -label:harness-change -label:deferred -label:epic -label:frozen -label:copilot-target' --limit 30`. Le `continue`
  côté client sur `assignees.Count -gt 0` reste, mais il ne suffit pas — mesure du 2026-08-11 :
  **80 des 95 issues ouvertes étaient assignées, dont les 40 premières**. Une fenêtre de 30 filtrée
  seulement côté client rendait donc **zéro candidat**, et affamait les deux flottes en silence.
- Les labels `harness-change`, `deferred` et `epic` sont exclus côté serveur. `epic` depuis #3592 :
  une epic est un conteneur, pas un work item, et **aucun filtrage aval ne la rattrape** — contrairement
  à `needs-approval`, laissé au filtre client (L.696) pour ne pas dupliquer la règle à deux endroits.
- `copilot-target` est exclu côté serveur depuis #622 (décision ai-01 du 01/11) : ces grains
  appartiennent au pont Copilot seul (`start-copilot-dispatcher.ps1`, PT12H), qu'une lane devance.
- Les issues avec `Agent: Roo` (explicitement, sans Both/Any) sont ignorées.
- Les issues verrouillées par un commentaire récent — motifs `LOCK:`, `[CLAIMED]` ou `Claimed by` —
  sont ignorées pendant **30 minutes** (L.856), pas 5.
- Le worker claim l'issue (assignee = verrou atomique + commentaire de traçabilité, double-check
  après 5 s pour la course) avant exécution.

---

## Escalation

The worker uses "Ralph Wiggum" iteration loop. The agent signals its status:

```
=== AGENT STATUS ===
STATUS: success|failure|escalate|wait|continue
REASON: description
ESCALATE_TO: sonnet|opus  (optional, for escalate)
WAIT_FOR: description     (optional, for wait)
RESUME_WHEN: condition    (optional, for wait)
===================
```

### Escalation Flow

```
Haiku (code-simple) → Agent signals ESCALATE
  → Worker switches to code-complex (Sonnet)
  → Retries same prompt with more powerful model
  → If escalated model also fails → report failure
```

### Wait State

Agent signals STATUS: wait → Worker saves state to `.claude/scheduler/wait-states/{taskId}.json` → Next run can check and resume.

### Resume Authorization Semantics (#3442)

The resume decision in `start-claude-worker.ps1` is a **heuristic** (`Test-WaitStateReady` / `Test-GitHubDecision` / `Test-UserApproval`): it matches keywords in a GitHub comment, issue state, dashboard message, RooSync inbox or a timeout. It is **not** an authorization boundary — a comment that merely contains "continue" (e.g. French "continueront") matches `-match 'continue'` with no human-approval provenance (measured 2026-09-08, Windows PowerShell 5.1).

Accordingly, `Build-ResumePrompt` and the resume logs describe the observed signal as a **resume candidate** (`signal de reprise candidate`) and state that a comment / timeout / closure is **not** an authorization and that approval-gated actions remain pending. This is a **prompt/log hardening only**: the selection and resume predicates (`-match` keyword lists, the `switch` on `resumeWhen`, the `return $State` control flow) are intentionally unchanged — no technical lock is asserted on the *authorization* question. Guarded by `scripts/testing/unit/worker-resume-prompt.Tests.ps1` (AST extraction of the real functions, no worker dot-source, no gh/Claude CLI).

One technical lock does sit in front of a resume since #4953, on a different question — *may this lane touch the issue*: `Test-IssueClaimBlocksResume` asks `check_issue_claim.py` (ADR 017) for the issue carried by the wait-state id, and any exit but 0 (foreign active claim, closed issue, unreadable instrument, repository ambiguity) skips the resume and keeps the wait-state. A foreign claim older than the 24 h stale threshold (`check_issue_claim.py --stale-threshold`) no longer blocks. It says nothing about human approval. Guarded by `scripts/testing/unit/worker-resume-claim-guard.Tests.ps1`.

Which forms of `resumeWhen` the worker reads — one list, read at both ends (#5422): `Get-WaitResumeForms` is the only owner of the forms (`timeout_hours:N`, `user_approval`, `roosync_response`, `github_decision`, `github_status`, `github_comment`, `intercom_message`, `dashboard_message`) and `Resolve-WaitResumeForm` its only reader; both `Save-WaitState` and `Test-WaitStateReady` go through it, and the `switch` in `Test-WaitStateReady` dispatches on the resolved form. Before #5422 `Test-WaitStateReady` held the regexes alone while `Save-WaitState` wrote `resumeWhen` as given: any other value fell to the switch `default` — one WARN per run, never ready until the 7-day cleanup. Measured on `github-5266` (ai-01, saved 2026-12-09T23:30Z) with a prose `resumeWhen`; the parser default (no `RESUME_WHEN` line) and `timeout_hours: 5` (a space) fell there too. Since #5422 an unreadable value is saved as `timeout_hours:6`, its original text appended to `reason`, and the save logs the accepted forms. The read side is not loosened: a wait-state already on disk with an unreadable value keeps the pre-fix behaviour (not resumed on its own, cleaned up at 7 days). Guarded by `scripts/testing/unit/worker-resume-when-forms.Tests.ps1`.

Which object `Test-GitHubDecision` reads: a `#N` in the wait-state id, else a `#N` in `waitFor`, else — since the #4953 follow-up — the issue carried by the id (`github-N`, `issue-N`). Before that third branch, a `github-N` wait-state whose `waitFor` carried no `#N` logged `Pas d'issue number trouvée dans TaskId ou waitFor` and was never ready, so the lock above was never consulted for it (measured on po-204, 27–28/11: `github-4736`, `github-4731`). A wait-state that already resolved a number still reads the same one. Guarded by `scripts/testing/unit/worker-gh-rest.Tests.ps1`.

---

## Logs

```
outputs/scheduling/logs/
├── worker-20260226-032958.log    # Timestamped worker logs
└── ...
```

```powershell
# Recent logs
Get-ChildItem outputs/scheduling/logs/worker-*.log | Sort LastWriteTime -Desc | Select -First 5

# Last 50 lines of latest
Get-Content (Get-ChildItem outputs/scheduling/logs/worker-*.log | Sort LastWriteTime -Desc | Select -First 1).FullName -Tail 50
```

---

## Tests

### Unit Tests (33 tests)

```powershell
powershell -ExecutionPolicy Bypass -File .\test-escalation.ps1
```

Tests: mode config loading, escalation mapping, escalation model bug fix, wait state save/load, NoFallback parameter, escalation code path.

### Integration Tests (3 tests, requires Claude API)

```powershell
powershell -ExecutionPolicy Bypass -File .\test-integration.ps1
```

Tests: real escalation (Haiku→Sonnet), sub-agent delegation, wait state signal.

---

## Current Deployment

| Machine | Task Name | Interval | Model | Status |
|---------|-----------|----------|-------|--------|
| myia-ai-01 | Claude-Worker | 3h | Haiku | OPERATIONAL |
| Others | - | - | - | Planned (#534) |

**Configuration:** code-simple, MaxIterations=1, NoFallback, Timeout=15min

---

## Cost Estimation

| Config | Cost/run | Cost/day (8 runs) | Cost/month |
|--------|----------|-------------------|------------|
| Haiku MaxIter=1 | ~$0.005 | ~$0.04 | ~$1.20 |
| Haiku MaxIter=3 | ~$0.015 | ~$0.12 | ~$3.60 |
| With escalation to Sonnet | ~$0.05 | ~$0.10 | ~$3.00 |

---

## References

- **#414** : Phase 1 - Base implementation (po-2026)
- **#525** : Phase 2 - Capabilities validation + Task Scheduler (ai-01)
- **#534** : Phase 3 - Multi-machine deployment (planned)
- [docs/architecture/scheduler-claude-code-design.md](../../docs/architecture/scheduler-claude-code-design.md) : Architecture design

---

**Authors:** Claude Code (myia-po-2026 Phase 1, myia-ai-01 Phase 2)
**Version:** 2.0 (Production)
