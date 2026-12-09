# Roo Extensions - Guide Agent Claude Code

**Repo:** [jsboige/roo-extensions](https://github.com/jsboige/roo-extensions) · **Systeme:** RooSync — 9 machines ([manifeste de flotte](.claude/configs/fleet-manifest.json)) · **MAJ:** 2026-12-01

---

## Vue d'ensemble

Multi-agent coordonnant **Claude Code** (implementation, coordination, docs) et une extension compagnon (technique, scheduler) sur 9 machines : `myia-ai-01` (coordinateur), `myia-po-2023` a `myia-po-2028` (`myia-po-2027` : portable, Claude seul), `myia-web1`, `myia-web2`. Le manifeste de flotte fait foi (role et derniere verification de chaque machine).

**Claude DIRIGE, Roo ASSISTE.** Claude = code critique + architecture + decisions. Roo = tests, build, taches repetitives (validees par Claude) ; ne JAMAIS lui deleguer du code critique. L'extension compagnon (« Roo » = Roo Code hier, Zoo Code aujourd'hui) est **désactivée sur la flotte par décision user (08/11/2026)** ([détail](docs/harness/reference/claude-md-detail.md)).

---

## Demarrage

1. `git pull`
2. **Verifier MCPs** (system-reminders). roo-state-manager absent → [STOP & REPAIR](.claude/rules/tool-availability.md)
3. **Lire inbox RooSync** (`roosync_messages(action: "inbox")`) — OBLIGATOIRE
4. Annoncer via dashboard/RooSync avant de travailler

---

## Configuration & structure

Canaux de communication, hiérarchie de config, arbre du dépôt, pipeline des modes Roo : [claude-md-detail.md](docs/harness/reference/claude-md-detail.md).
Fenêtre de compaction et suffixe `[1m]` : règle [context-window.md](.claude/rules/context-window.md) — la `settings.json` de la **machine** fait foi. **`.claude/settings.json` projet : INTERDIT.** `settings.local.json` : toléré pour permissions uniquement.

---

## Agents, Skills & Commands

**20 subagents** + **9 skills** + **5 commands** (`/coordinate`, `/executor`, `/switch-provider`, `/debrief`, `/team`). Parité commands↔skills : allowlist [`commands-skills-pairs.md`](docs/harness/reference/commands-skills-pairs.md) (#3381 D9 — orphelins intentionnels). Détail : `.claude/agents/` directory.

## Team Pipeline Stages (#1853)

Pour les tâches complexes (>50 LOC ou >3 fichiers) : **team-plan → team-prd → team-exec → team-verify → team-fix** ; **team-verify REQUIRED before [DONE]** ; [détail et schéma](docs/harness/reference/claude-md-detail.md).

## Rules Auto-chargees

**Critiques :** [Tool Availability](.claude/rules/tool-availability.md) | [Validation](.claude/rules/validation.md) | [No Deletion + Surgical](.claude/rules/no-deletion-without-proof.md) | [PR Mandatory](.claude/rules/pr-mandatory.md) | [CI Guardrails](.claude/rules/ci-guardrails.md) | [Issue Closure](.claude/rules/issue-closure.md) | [Agent Claim](.claude/rules/agent-claim-discipline.md) | [Submod Pointer Safety](.claude/rules/submod-pointer-safety.md)

**Com :** [INTERCOM](.claude/rules/intercom-protocol.md) | [Skepticism](.claude/rules/skepticism-protocol.md) | [Friction](.claude/rules/friction-protocol.md) | [MCP Diagnosis](.claude/rules/mcp-diagnosis.md) | [Shell Fallback](.claude/rules/shell-fallback.md)
**Contexte :** [Context Window](.claude/rules/context-window.md) | [Security](.claude/rules/security.md) | [Harnais Tightening](.claude/configs/rules/harnais-tightening.md) (zero question bloquante, notebooks via MCP papermill ; **regle globale**, pas de copie projet depuis #2368) | [Environnement dégradé](.claude/configs/rules/degraded-escalation.md) (escalade immédiate, `[REPAIRED]` seul ferme ; règle globale)

---

## Ressources

- **Documentation :** [INDEX.md](docs/harness/reference/INDEX.md) · **harnais :** [HARNESS-OVERVIEW.md](docs/harness/HARNESS-OVERVIEW.md) · **scripts :** [scripts/README.md](scripts/README.md) | [scripts/claude/](scripts/claude/)
- **GitHub :** [Project #67](https://github.com/users/jsboige/projects/67) — Issues `[CLAUDE-MACHINE] Titre` + labels (bug/enhancement/doc + attribution). [Detail](docs/harness/reference/github-cli.md)

---

## Regles Absolues

1. RooSync = GDrive UNIQUEMENT (jamais git). INTERCOM = local, RooSync = inter-machine
2. JAMAIS modifier `.roomodes`/`.roo/schedules.json` directement (sources + regenerer, VS Code restart apres modif)
3. Validation checklist OBLIGATOIRE pour consolidation/refactoring
4. Annoncer avant de travailler. STOP & REPAIR si MCP critique absent
5. Verification cross-machine apres config. Worktree cleanup apres PR merge/close
6. JAMAIS de cles API dans GitHub. `.claude/` = SANCTUAIRE (pas de fichiers temporaires, body-files → `$TEMP`)
7. Dashboard = COMMANDEMENT + RAPPORT : repondre [DONE], rapporter fin de session, annoncer actions AVANT entreprendre (anti-double-claim)
8. Reviews exigeantes : PR >50 LOC = integration tracing ([pr-review-policy](docs/harness/coordinator-specific/pr-review-policy.md) s2)
9. Presomption de regression : "ne marche plus" >7j prod → chercher commit rogue (#1463)
10. Coordinateur = gardien de la raison : exiger preuve avant agir. [Posture](docs/harness/coordinator-specific/skeptical-posture.md)

**Derniere MAJ :** 2026-12-01
