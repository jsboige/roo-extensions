# PR Review Policy - Multi-Agent Commits (#461 Phase 3)

**Version:** 1.0.0
**Created:** 2026-03-05
**Issue:** #461 - Worktree Integration & Branch Protection

---

## Overview

All agent-generated code commits must pass through a PR review workflow before merging to `main`. This policy prevents regressions (CLEANUP-3) and ensures quality gates are met.

**Key Principle:** No direct pushes to `main` by agents. All changes → Worktree → PR → Review → Merge.

---

## 1. PR Creation Rules

### Who Creates PRs?

| Agent Type | Creates PR? | Exception |
|-----------|-------------|-----------|
| **Scheduler (Roo)** | ✅ YES (all tasks with code changes) | No exception — PR mandatory per `.claude/rules/pr-mandatory.md` |
| **Scheduler (Claude)** | ✅ YES (for all tasks) | Research tasks (no code changes) |
| **Coordinator (ai-01)** | ❌ NO | Coordinator merges PRs, doesn't create them |
| **Interactive (/executor)** | ✅ YES | User approval required before creating PR |
| **Interactive (/coordinate)** | ✅ YES | Coordinator approval required before creating PR |

### PR Creation Checklist

**Before `gh pr create`:**

- [ ] Code changes committed and pushed to worktree branch
- [ ] Branch naming convention: `wt/{feature}-{agent}-{timestamp}`
  - Example: `wt/fix-487-scheduler-claude-20260305-071539`
- [ ] All tests pass (`npm test`, `npx vitest run`)
- [ ] Worktree is clean: `git status` = nothing to commit
- [ ] Commit messages follow conventional commits (`fix:`, `feat:`, `docs:`, etc.)
- [ ] No secrets in commits (verify with `git log -p`)

### PR Body Template

```markdown
## Summary
Brief description of changes (1-3 sentences).

## Type
- [ ] Bug fix
- [ ] Feature
- [ ] Documentation
- [ ] Refactoring
- [ ] Build/Test

## Checklist
- [ ] Tests pass locally
- [ ] No breaking changes
- [ ] Documentation updated
- [ ] Related issues linked

## Related Issues
Fixes #XXX, Relates to #YYY

## Machine & Agent
**Machine:** myia-po-2025
**Agent:** Claude Code
**Branch:** wt/feature-name-timestamp
```

---

## 2. Auto-Review Criteria

**Timing:** Runs automatically when PR created (via CI/GitHub Actions)

### Critical Checks (BLOCKING)

| Check | Tool | Pass Criteria | If Fail |
|-------|------|---------------|---------|
| Build | `npm run build` | Exit code 0 | PR blocked, agent fixes and re-pushes |
| Tests | `npx vitest run` | 100% pass (or skip justified) | PR blocked, agent fixes |
| Secrets Scan | `detect-secrets` | No secrets detected | PR blocked, secrets removed |
| Type Checks | `tsc --noEmit` | No type errors | PR blocked, agent fixes |

### sk-agent Code Review (MANDATORY for PRs >50 LOC)

**REQUIRED** before merging any PR with >50 lines of code changes. The coordinator MUST run a structured code review via sk-agent's `review_pr` tool and post the results as a PR comment.

#### Tiered Review via `review_pr` Tool (Issue #1587)

The `review_pr` MCP tool provides automated multi-tier PR review. It automatically fetches diff, files, and metadata via GitHub tools.

**Usage:**
```javascript
// Tier 1: Fast diff-only (<30s, glm-5.3-flash) — for PRs ≤50 LOC
review_pr(repo: "jsboige/roo-extensions", pr_number: 123, tier: 1)

// Tier 2: Diff + context exploration (2-5min, glm-5.3) — DEFAULT, for PRs 50-500 LOC
review_pr(repo: "jsboige/roo-extensions", pr_number: 123, tier: 2)

// Tier 3: Diff + context + execution (5-15min) — FUTURE, for critical PRs >500 LOC
// Currently aliases Tier 2. Implementation pending.
```

**Tier mapping:**

| Tier | Agent | Conversation | Model | Use Case |
|------|-------|--------------|-------|----------|
| 1 | `fast-reviewer` | `pr-review-tier1` (sequential) | glm-5.3-flash | PRs ≤50 LOC, pointer bumps, tests-only |
| 2 | `integration-reviewer` + `context-explorer` | `pr-review-tier2` (group_chat) | glm-5.3 | Default for PRs 50-500 LOC |
| 3 | (aliases Tier 2) | (aliases Tier 2) | — | Future: execution + sandbox |

**Output format (all tiers):** JSON with `verdict`, `confidence`, `summary`, `blocking_issues`, `suggestions`.

#### Integration Tracing (for manual sk-agent reviews)

When the `review_pr` tool is unavailable or for manual deep-dives, use the integration tracing template:

```text
Review this PR with a focus on INTEGRATION, not just diff correctness.

CONTEXT TRACING (required):
For each new field, API, or modified behavior in this PR:
1. Where does a value enter the system? (tool input, request body, env var)
2. Where is it validated? (schema, Zod, manual checks)
3. What code CONSUMES it downstream?
4. Where does it have side effects? (network call, DB write, message dispatch)
5. At each step: is required context (workspace, machineId, auth, traceId) preserved?

CRITICAL PATTERNS TO HUNT:
- Silent failures: `.catch(() => {})`, fire-and-forget without logging
- Context loss: passing `machineId` alone where `{machineId, workspace}` is needed
- Defaults papering over bugs: `|| undefined`, `?? ''`, `|| []` when missing input should error
- E2E test gap: does any test exercise the full flow from input to effect?
- Dual-definition: check if the same schema/type is duplicated elsewhere

VERDICT: APPROVE / REQUEST_CHANGES / COMMENT.
```

**When to use:** All PRs with >50 lines of code changes.
**Skip for:** Doc-only, config-only, or harness-only PRs (<50 LOC).
**Blocking:** If sk-agent identifies critical issues (security, data loss, integration bugs), the PR MUST NOT be merged until resolved.

**Note (corrected 2026-11-13):** the premise of Option E — all agents sharing the `jsboige` account, so GitHub could not enforce approval — no longer holds. The fleet has separate identities (`.github/CODEOWNERS`) and `main` requires one approving review from an account other than the author (measured values in §8). The sk-agent review stays REQUIRED above 50 LOC of code as an **input** to that approval; it does not replace it (Option E was approved 2026-03-30, Issue #958). The coordinator MUST run `pr-review-and-merge.ps1` before merging any PR. This script enforces the review workflow. Future: Option A (separate bot accounts) will enable native GitHub PR reviews.

### Warning Checks (NON-BLOCKING)

| Check | Tool | Threshold | Action |
|-------|------|-----------|--------|
| Code Coverage | Jest/Vitest | < 80% coverage | Auto-comment with report, manual review |
| File Size | Custom | > 500 lines per file | Auto-comment suggesting split |
| Dependencies | npm audit | Medium+ vulnerabilities | Auto-comment with remediation |
| Linting | ESLint | > 10 warnings | Auto-comment, agent can dismiss |

---

## 3. Manual Review (Coordinator)

**Who:** Coordinator (myia-ai-01) exclusively
**When:** After auto-review passes
**Deadline:** Within 24h of PR creation

### Review Checklist

- [ ] **Architecture**: Changes align with system design
- [ ] **Code Quality**: Follows existing patterns, readable, no duplication
- [ ] **Documentation**: README/CLAUDE.md updated if needed
- [ ] **Scope**: Changes are minimal and focused (single concern)
- [ ] **Testing**: New code has tests, edge cases covered
- [ ] **Git Hygiene**: Commits are atomic, messages clear
- [ ] **Agent Capability**: Task appropriate for agent's skill level

### Coordinator Actions

| Scenario | Action |
|----------|--------|
| All checks pass + review OK | ✅ Approve & Merge |
| Minor issues (doc, comments) | 💬 Request changes, agent re-pushes |
| Architecture concerns | ❌ Request major changes or close PR |
| Blocked by auto-review | ⏸️ Wait for fixes, then review |

### Review Debt After Re-Push

**Une review plus ancienne que le dernier commit est la dette du reviewer.**
A re-push (fixes answering a CHANGES_REQUESTED, new commits on an existing PR
branch) reopens the review: the previous verdict no longer describes the head.
Nothing in GitHub flags this — an old CHANGES_REQUESTED just sits there while
the author waits.

- **Worker side (automated):** on re-push to a branch whose PR already exists,
  `start-claude-worker.ps1` (`Request-StaleReview`) re-requests review from
  each reviewer whose latest APPROVED/CHANGES_REQUESTED verdict predates the
  head commit (`submitted_at` < head committer date). Self-review requests are
  excluded; pending requests are never stacked; failures log WARN, never fatal.
- **Reviewer side:** a re-request means the debt transferred back — the verdict
  must be re-issued on the new head. An APPROVED more recent than the head
  commit carries no debt and merges normally.

### Merge Rules

- [ ] **Single approval:** Coordinator approval sufficient (no second reviewer)
- [ ] **Branch protection:** After Phase 3, main requires 1 PR
- [ ] **Merge strategy:** Squash + rebase (one commit per PR) unless multi-commit intentional
- [ ] **Post-merge:** Delete worktree branch, leave PR open for audit trail

---

## 4. Exception Workflows

### Exception 1: Emergency Fixes (Security/Production Down)

**When:** Security patch, production outage
**Authority:** Coordinator (ai-01) decides if emergency
**Process:**
1. Create PR normally
2. Coordinator BYPASSES review (documents reason in PR comment)
3. Merge directly, document in commit: `Emergency fix: [reason]`
4. Post-merge review (within 1h)

### Exception 2: Agent-to-Agent Handoff

**When:** Agent A creates PR for Agent B to continue work
**Process:**
1. PR draft mode (leave description explaining the halt point)
2. Coordinator assigns to next agent
3. Agent B pushes to same worktree branch
4. PR review follows normal checklist
5. Updated PR description before merge

### Exception 3: Large Features (Multi-Commit)

**When:** Feature requires >500 lines, >5 files, >3 commits
**Process:**
1. Create PR as draft
2. Agent pushes multiple commits with clear commit messages
3. Coordinator reviews each commit individually (can add review comments per-commit)
4. Convert from draft → ready when complete
5. Merge WITH full commit history (no squash)

---

## 5. Machine-Specific Rules

> Historique, périmé au 09/11/2026 : la contrainte RAM de web1 et les règles par machine d'avant le modèle des lanes.

### Coordinator (myia-ai-01)

- Merges PRs (no PRs created by this agent)
- Can bypass reviews for emergency fixes
- Should review PRs within 4h during business hours
- Delegates review to other machines if needed (hand-off documented)

### Executors (po-2023, po-2024, po-2025, po-2026, web1)

- Create PRs for all code changes
- Cannot merge PRs (review by coordinator required)
- Can self-review research/analysis tasks (no code)
- Scheduler agents: aucun push direct sur `main` — `-simple` commite sur une branche et Claude Worker crée la PR, `-complex` crée sa PR (voir `.claude/rules/pr-mandatory.md` § « Workflow PR — Roo »)

### web1 (RAM constraints)

- Keep PRs focused (<50 files to avoid timeout)
- Build tests with `--maxWorkers=1` flag
- Auto-review may take longer due to resource constraints

---

## 6. Checklist Integration with #516

All PRs with checklists in body MUST follow [`docs/harness/reference/github-checklists.md`](../reference/github-checklists.md):

- [ ] Checklist in PR body reflects actual work items
- [ ] Coordinator updates checklist as PR progresses (not just at end)
- [ ] PR cannot be merged if checklist has unchecked items (unless explicitly approved)
- [ ] Checklist provides audit trail for multi-agent PRs

---

## 7. PR Monitoring & Metrics

> Historique, périmé au 09/11/2026 : des métriques d'époque, non instrumentées aujourd'hui.

### Dashboard (Updated in sync-tour, Phase 7)

```markdown
## PR Status (Last 7 Days)

| Machine | Created | Approved | Merged | Blocked | Avg Review Time |
|---------|---------|----------|--------|---------|-----------------|
| po-2025 | 2 | 2 | 2 | 0 | 3.5h |
| po-2023 | 1 | 1 | 1 | 0 | 2h |
| web1 | 0 | 0 | 0 | 0 | - |

**Total:** 3 PRs merged, 0 blocked, avg review 2.8h
```

### Success Metrics

- **Target:** 100% of agent commits go through PR
- **Review time:** < 8h median
- **Merge rate:** ≥ 90% PRs merged (rest closed)
- **Regression rate:** 0 (zero regressions post-merge like CLEANUP-3)

---

## 8. Enforcement & Tooling (Option E - Issue #958)

### Branch Protection (Current Configuration)

**On `main` branch — measured 2026-11-13** (`gh api repos/jsboige/roo-extensions/branches/main/protection`, read as the repository owner; no repository ruleset applies to `main`):

```
- Require pull requests before merging: YES
- Require approving reviews: YES (required_approving_review_count: 1)
- Require review from Code Owners: NO (require_code_owner_reviews: false)
- Dismiss stale reviews on new commits: NO
- Require status checks pass: NO (required_status_checks: null)
- Enforce admins: NO
- Allow force pushes: NO
- Allow deletions: NO
```

**What this means in practice:**

- GitHub blocks a merge until **one account other than the author** has approved. Which accounts carry review authority, and on which tier, is the policy written in `.github/CODEOWNERS` — the protection itself does not check it.
- **GitHub does not block a merge on a red or pending CI.** "No merge on red CI" is a discipline held by the reviewer and by `pr-review-and-merge.ps1`, not a lock. Read the checks before approving, and merge with `--match-head-commit` on the head that was read.
- An approval is **not** dismissed by a later push: after any new commit, re-read the diff before merging on an earlier approval.

The block this replaces (dated 2026-03-30) listed 0 required reviews, a required `build-and-test` check and enforced admins, on the premise that all agents shared the `jsboige` account. None of the three matched the 2026-11-13 measurement. The self-authored case (author = the coordinator's own identity) is handled by `.claude/commands/coordinate.md` § « Self-Authored PR Merge Protocol ».

### Enforcement Mechanism (Option E)

**Three-layer protection:**

1. **CI Gate (read by the reviewer — not a GitHub lock)**
   - Every check of the PR must be green on the head being merged
   - Branch protection does not require any check (see the measurement above): a red or pending CI does not block the merge button, the reviewer does

2. **sk-agent Code Review (Coordinator-triggered)**
   - Run automatically by `pr-review-and-merge.ps1` for PRs >50 LOC
   - Posted as PR comment (not GitHub approval)
   - Analyzes: security, performance, maintainability, correctness
   - Coordinator MUST review findings before merge

3. **Coordinator Manual Review (Required)**
   - `pr-review-and-merge.ps1` enforces checklist review
   - Coordinator must approve each item before merge
   - Script only merges if all checks pass
   - Audit trail in dashboard and PR comments

### Coordinator Workflow

**To review and merge a PR:**

```powershell
# Basic review (PR ≤50 LOC, no sk-agent review)
.\scripts\github\pr-review-and-merge.ps1 -PrNumber 123

# Full review with sk-agent analysis (PR >50 LOC)
.\scripts\github\pr-review-and-merge.ps1 -PrNumber 456

# Dry run (see what would happen)
.\scripts\github\pr-review-and-merge.ps1 -PrNumber 789 -DryRun

# Force merge despite skipped checklist items (not recommended)
.\scripts\github\pr-review-and-merge.ps1 -PrNumber 789 -Force

# No keyboard (cron, scheduled session): the written review is posted as the approval (#6071)
.\scripts\github\pr-review-and-merge.ps1 -PrNumber 789 -HeadSha <40 characters> -ReviewFile review-789.md
```

**With `-ReviewFile`** nothing is asked and nothing is skipped: the sk-agent review and the reading of the
diff are done before, by the reviewer. The script refuses, with its own exit code and before any write, a
head that moved, any check that is red, pending or unreadable, a restricted label, a PR that closes an
issue, and a path under a size cap. The codes and the switches are in the header of the script.

**Without `-ReviewFile`, the script:**
1. Fetches PR details and CI status
2. Blocks if CI failed (unless -Force)
3. Runs sk-agent code-review for PRs >50 LOC
4. Posts review as PR comment
5. Runs through manual review checklist
6. Only merges if ALL checks pass
7. Reports to dashboard

### CLI Validation

Before pushing to PR, agent runs:

```powershell
# Test PR will be mergeable
gh pr create --title "..." --body "..." --draft

# Check build
npm run build

# Check tests
npx vitest run

# Verify no secrets
detect-secrets scan --all-files --only-whitelist
```

### Automated Enforcement

- **CI Gate:** checks read green on the merged head by the reviewer (GitHub does not block on them — §8, measured 2026-11-13)
- **Review Script:** Coordinator MUST use `pr-review-and-merge.ps1`
- **Dashboard Reporting:** All merges logged to workspace dashboard
- **Audit Trail:** PR comments + dashboard + git log provide traceability

### Future: Option A (Bot Accounts)

If we implement separate bot accounts (`roo-bot`, `myia-ci`), we can enable native GitHub approvals:
- Set `required_approving_review_count: 1`
- Bot accounts create PRs
- jsboige approves as reviewer
- sk-agent review as additional check

This requires GitHub Actions app or PAT management. Option E is sufficient for current needs.

---

## 9. Training & Documentation

### For New Agents

1. Read [`docs/harness/reference/github-checklists.md`](../reference/github-checklists.md) (checklist discipline)
2. Read this file (PR review policy)
3. Review 1 example PR (coordinator shows PR structure)
4. Create first PR as draft, get feedback before converting to ready

### For Coordinators

- Maintain review SLA: < 8h response time
- Document review decisions in PR comments (for learning)
- Monthly review of PR metrics to identify process bottlenecks

---

## 10. Transition Timeline

> Historique, périmé au 09/11/2026 : un calendrier de transition de mars 2026, achevé.

| Date | Phase | Action |
|------|-------|--------|
| 2026-03-05 | Phase 1 | Schedulers start using worktrees for `-complex` |
| 2026-03-10 | Phase 2 | All agent PRs enabled (not yet required) |
| 2026-03-15 | Phase 2.5 | Agents warned: direct main pushes will be blocked |
| 2026-03-20 | Phase 3 | Branch protection ACTIVE on main |
| 2026-03-25 | Full Enforcement | No exceptions (emergency only) |

---

## 11. Pipeline Multi-Canal Cycle 21 — sk-agent + Workers + Interactif (#1754)

**Version:** 1.0.0
**Created:** 2026-04-27
**Issue:** #1754 — META-HARNESS sk-agent PR review pipeline
**Context:** sk-agent audit completed (#1748). This section documents the production pipeline using sk-agent agents and multi-agent conversations for automated PR review.

### Overview

The pipeline processes PRs through 5 stages, escalating from automated lightweight review to human verification. Each stage has clear inputs, outputs, and pass/fail criteria.

```
PR Created → Step 1 (Quick Scan) → Step 2 (Impact) → Step 3 (Tests) → Step 4 (Opus Verify) → Step 5 (Merge)
              sk-agent              sk-agent           Worker          Claude interactif     Coordinator
              commit-reviewer       commit-review      CI              ai-01 Opus            jsboige/NanoClaw
              ~30s                  ~2min              ~2min           ~5min                 ~1min
```

### Stage 1: Quick Diff Scan (sk-agent `commit-reviewer`)

**Goal:** Fast structured findings table from the raw diff.

**Trigger:** Any PR created or updated with code changes (>10 LOC).

```javascript
// Claude Code / Coordinator triggers:
const diff = await getPrDiff(prNumber);  // gh pr diff {N}
const files = await getPrFiles(prNumber); // gh pr diff {N} --name-only

const result = await call_agent({
  agent: "commit-reviewer",
  prompt: `Review this PR diff. Output a structured findings table.

FILES CHANGED:
${files}

DIFF:
${diff}

For each finding, provide:
- SEVERITY: CRITICAL / HIGH / MEDIUM / LOW / INFO
- CATEGORY: security | performance | correctness | maintainability | style
- FILE: affected file
- LINE: approximate line number
- DESCRIPTION: what the issue is
- SUGGESTION: how to fix it

End with VERDICT: APPROVE / REQUEST_CHANGES / COMMENT
and a brief summary.`
});
```

**Output:** Structured findings table posted as PR comment.
**Timeout:** 30 seconds.
**Pass criteria:** No CRITICAL or HIGH severity findings → proceed to Stage 2.
**If fail:** Post findings, flag PR as needs-changes. Author addresses issues.

### Stage 2: Impact Analysis (sk-agent `commit-review` conversation)

**Goal:** Multi-perspective analysis — security, edge cases, integration risks.

**Trigger:** Stage 1 passed OR PR >100 LOC (always run for large PRs).

```javascript
const diff = await getPrDiff(prNumber);
const context = await getPrContext(prNumber); // Issue description, related issues

const result = await run_conversation({
  conversation: "commit-review",
  prompt: `Multi-perspective code review of PR #${prNumber}.

CONTEXT: ${context}

DIFF:
${diff}

Agents should analyze:
1. **commit-reviewer**: Structured findings — correctness, edge cases, type safety
2. **devils-advocate**: What could go wrong? Attack surface, failure modes, worst-case scenarios
3. **synthesizer**: Overall assessment, risk summary, recommendation

Focus on INTEGRATION TRACING:
- Where does each new value enter the system?
- Where is it validated?
- What consumes it downstream?
- Are required context fields (machineId, workspace, auth) preserved?

VERDICT: APPROVE / REQUEST_CHANGES / COMMENT with confidence level.`
});
```

**Output:** Multi-agent review synthesis posted as PR comment.
**Timeout:** 2 minutes.
**Pass criteria:** No unresolved CRITICAL findings → proceed to Stage 3.
**If fail:** Post synthesis, add `needs-changes` label.

**Alternative for security-sensitive PRs:**

```javascript
// Use code-review conversation for security-critical changes
const result = await run_conversation({
  conversation: "code-review",
  prompt: `Security-focused review of PR #${prNumber}...\n\nDIFF:\n${diff}`
});
```

### Stage 3: Build + Tests (Worker)

**Goal:** Verify code compiles and all tests pass.

**Trigger:** Stage 2 passed.

```bash
# Worker (any executor machine) runs:
cd mcps/internal/servers/roo-state-manager  # if submodule changed
npm run build
npx vitest run --config vitest.config.ci.ts

# OR for parent repo changes:
cd /c/dev/roo-extensions
# (parent has no build, just submodule validation)
cd mcps/internal/servers/roo-state-manager
npm run build && npx vitest run --config vitest.config.ci.ts
```

**Output:** Build status + test results posted to CI (GitHub Actions) and dashboard.
**Timeout:** 3 minutes.
**Pass criteria:** Build succeeds, 0 test failures (skips OK).
**If fail:** PR blocked until author fixes.

### Stage 4: Verification Finale (Claude Interactif — Opus)

**Goal:** Human-quality review with full context window and tool access.

**Trigger:** Stages 1-3 all passed. Coordinator (ai-01 Opus) reviews.

**Process:**
1. Coordinator reads accumulated findings from Stages 1-2 (PR comments)
2. Reads CI results from Stage 3
3. Uses Claude Code tools (Read, Grep, Glob) to verify specific concerns
4. Cross-references with MEMORY.md, CLAUDE.md rules
5. Posts final review with APPROVE / REQUEST_CHANGES

**Focus areas for Opus review:**
- Integration correctness (Stages 1-2 may miss cross-file impacts)
- Protected directories (`src/services/synthesis/`, `src/services/narrative/`)
- Agent claim discipline (SHAs verified, PRs reachable)
- No deletion without proof (Rule #4)

**Timeout:** 5 minutes.
**Pass criteria:** Coordinator explicit APPROVE.

### Stage 5: Merge (Coordinator or jsboige via NanoClaw)

**Goal:** Complete the merge with proper audit trail.

**Who merges:**
- **Coordinator (myia-ai-01)** for PRs authored by `jsboige` or other agents
- **jsboige (via NanoClaw)** for PRs authored by `myia-ai-01` (CODEOWNERS self-approval constraint)

```bash
# Merge workflow:
gh pr review {N} --approve --body "Pipeline Stages 1-4 passed. Verified by [agent]."
gh pr merge {N} --squash --delete-branch
```

**Post-merge:**
1. Clean up worktree: `git worktree remove .claude/worktrees/wt-{desc}`
2. Delete branch: `git branch -D wt/{desc}`
3. Report to dashboard: `[DONE] PR #{N} merged — {summary}`

### Pipeline Decision Matrix

| PR Size | Stage 1 | Stage 2 | Stage 3 | Stage 4 | Stage 5 |
|---------|---------|---------|---------|---------|---------|
| <10 LOC (doc/config) | SKIP | SKIP | SKIP | SKIP | Direct merge |
| 10-50 LOC | REQUIRED | SKIP | REQUIRED | SKIP | Coordinator |
| 50-100 LOC | REQUIRED | REQUIRED | REQUIRED | OPTIONAL | Coordinator |
| >100 LOC | REQUIRED | REQUIRED | REQUIRED | REQUIRED | Coordinator |
| Security-critical | REQUIRED | `code-review` | REQUIRED | REQUIRED | jsboige |

### Error Handling

| Stage Fails | Action |
|-------------|--------|
| Stage 1 (CRITICAL/HIGH) | Block PR, author fixes, re-run from Stage 1 |
| Stage 2 (unresolved) | Block PR, add `needs-changes` label |
| Stage 3 (build/test) | Block PR, author fixes, re-run from Stage 3 |
| Stage 4 (Opus rejects) | Block PR, detailed feedback, author addresses |
| sk-agent unavailable | Fall back to Opus-only review (Stage 4 directly) |
| CI timeout | Retry once, then fall back to local validation |

### sk-agent Agent Reference

| Agent/Conversation | Use Case | Model |
|-------------------|----------|-------|
| `commit-reviewer` | Quick structured diff review | GLM-5.3 |
| `critic` | Stress-test findings for gaps | GLM-5.3 |
| `commit-review` conversation | Multi-perspective (3 rounds) | commit-reviewer → devils-advocate → synthesizer |
| `code-review` conversation | Security+perf+maintainability (6 rounds) | security/perf/maintainability reviewers |
| `deep-think` conversation | Complex architectural decisions | optimist → devils-advocate → pragmatist → mediator |

---

## References

- Issue #461: Worktree integration
- Issue #535: Auto-review pipeline
- Issue #549: CLEANUP-3 regression (motivating incident)
- Issue #958: PR review enforcement (Option E implementation)
- Issue #1748: sk-agent calibration uplift (audit)
- Issue #1754: META-HARNESS pipeline design (this section)
- Rules: [`docs/harness/reference/github-checklists.md`](../reference/github-checklists.md)
- Scripts: `scripts/github/pr-review-and-merge.ps1`, `scripts/github/setup-branch-protection.ps1`

---

**Last updated:** 2026-11-13 (§8 branch protection re-measured; shared-account premise corrected) — previous: 2026-05-20 (Tiered review_pr tool — Issue #1587)
**Maintainer:** Coordinateur RooSync (myia-ai-01)
