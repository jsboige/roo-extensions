# Claude md detail

Document de détail de la couche dépôt (roo-extensions). Document on-demand : il n'est pas auto-chargé.


---

> Passages retirés de `CLAUDE.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

**MAJ:** 2026-11-13
**« Roo » designe l'extension compagnon : Roo Code hier, Zoo Code aujourd'hui.** L'extension est aujourd'hui desactivee sur la flotte : l'etat desactive d'un siege s'est recopie sur les autres par la synchronisation des reglages VS Code (mesure sur deux sieges, #4025), et le user a confirme le 08/11/2026 que cet arret est voulu pour l'instant — la reactiver plus tard sur un seul siege reste possible. Tant qu'elle l'est, ce que ce guide dit de Roo (modes, scheduler, win-cli) decrit un dispositif en sommeil, pas un agent a qui deleguer.
**MCPs retires :** desktop-commander, quickfiles, github-projects-mcp
**Fenêtre de compaction** : `~/.claude/settings.json` de la machine **fait foi** — aucun script ne la surcharge. Seul invariant : `COMPACT_PCT >= 90` (jamais 50 %, boucle #502). Le mandat universel `200000` est **supersedé** (bug, décision user 2026-08-22) ; voir `.claude/rules/context-window.md` v6.0.0. **`.claude/settings.json` projet : INTERDIT.** `settings.local.json` : tolere pour permissions uniquement.
| Type | Groupes | Terminal | Exemples |
|------|---------|----------|----------|
| Orchestrateurs | `[]` | NON | orchestrator-simple/complex |
| -simple | read,edit,browser,mcp | **NON** (win-cli MCP) | code-simple, debug-simple |
| -complex | read,edit,browser,mcp | **NON** (win-cli MCP) | code-complex, debug-complex |
**Orchestrateurs = delegation pure. AUCUN mode n'a le groupe `command` natif** (#1482).
**Ops :** File Writing (replié dans le `~/.claude/CLAUDE.md` global §Tool Discipline, #445 17/10/2026) | [SDDD](.claude/rules/sddd-grounding.md)
---
---
**Derniere MAJ :** 2026-11-13

---

> Passages retirés de `CLAUDE.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

## MCPs
| Critique pour | MCP | Outils |
|---------------|-----|--------|
| **Claude Code** | roo-state-manager | 18 |
| **Roo Scheduler** | win-cli (fork local 0.2.0) | 9 |
**Config Claude Code :** `C:\Users\{user}\.claude.json` | **Config Roo :** `%APPDATA%\...\mcp_settings.json`
**Inventaire complet :** [.claude/rules/tool-availability.md](.claude/rules/tool-availability.md)
roo-code/          # Submodule git (REFERENCE SEULEMENT)
**Submodule `roo-code/` :** Reference pour lire le code source Roo. PAS un env de build. Pipeline modes : `modes-config.json` → `generate-modes.js` → `.roomodes` ; `--deploy-global --format yaml` copie en plus vers le `custom_modes.yaml` global (Roo/Zoo 3.51.1+) — cible résolue automatiquement : **Zoo dès que Zoo est installé, Roo sinon** (`--target-extension auto|roo|zoo` pour forcer, `--global-path` garde la priorité) ; **aucune extension installée → refus exit 2** (pas de globalStorage fantôme) ; **`Deploy-Modes.ps1 -DryRun`** n'écrit rien (même pas un répertoire) — #595/#3766.
## Modes Roo
Désactivés sur la flotte (voir « Vue d'ensemble ») — [table des groupes et pipeline des modes](docs/harness/reference/claude-md-detail.md).
**Ops :** [SDDD](.claude/rules/sddd-grounding.md)
- **Docs on-demand :** [docs/harness/reference/INDEX.md](docs/harness/reference/INDEX.md) — index complet de toute la documentation
- **RooSync tools guide :** [roosync-tools-guide.md](docs/harness/reference/roosync-tools-guide.md) — health_view, inventory, compare_config, dashboard params & scenarios
- **Vue d'ensemble du harnais :** [HARNESS-OVERVIEW.md](docs/harness/HARNESS-OVERVIEW.md) | **Sessions cloud hors flotte :** [off-fleet-cloud-sessions.md](docs/harness/reference/off-fleet-cloud-sessions.md)
---

---

> Passages retirés de `CLAUDE.md` le 2026-12-01 (rx#5039, passe 3), conservés ici verbatim : récits, mesures et explications. La règle en vigueur est le fichier de règle.

**Claude DIRIGE, Roo ASSISTE.** Claude = code critique + architecture + decisions. Roo = tests, build, taches repetitives (validees par Claude). Ne JAMAIS deleguer du code critique a Roo.

L'extension compagnon (« Roo » = Roo Code hier, Zoo Code aujourd'hui) est **désactivée sur la flotte par décision user (08/11/2026)** : tant qu'elle l'est, les modes, le scheduler et win-cli décrivent un dispositif en sommeil — réactivation possible plus tard sur un seul siège ([détail](docs/harness/reference/claude-md-detail.md)).

## Structure

```
.claude/rules/     # Regles auto-chargees
.claude/agents/    # Subagents
.claude/skills/    # Skills auto-invoques
.claude/commands/  # Slash commands
docs/harness/      # Docs on-demand
mcps/internal/     # roo-state-manager (TS) + sk-agent (Python)
roo-code/          # Submodule git (REFERENCE SEULEMENT, PAS un env de build)
roo-config/        # Modes Roo (modes-config.json + scripts)
```

- **RooSync tools guide :** [roosync-tools-guide.md](docs/harness/reference/roosync-tools-guide.md)

---

> Passages retirés de `CLAUDE.md` le 2026-12-01 (rx#5039, passe 4), conservés ici verbatim : la règle en vigueur est le fichier d'origine.

## Canaux Communication

| Canal | Portee | Outil |
|-------|--------|-------|
| **Dashboard workspace** | **Cross-machine (PRINCIPAL)** | `roosync_dashboard(type: "workspace")` |
| **RooSync** | **Inter-machines** | `roosync_messages(action: "send"/"inbox"/"mark_read")` via MCP |
| **INTERCOM local** | Intra-workspace (fallback) | `.claude/local/INTERCOM-{MACHINE}.md` |

**RooSync = inter-machine. INTERCOM = local. Ne jamais confondre.**

---

## Config Hierarchy

| Niveau | Fichier | Portee |
|--------|---------|--------|
| Global | `~/.claude/CLAUDE.md` | Tous projets |
| Projet | `CLAUDE.md` (racine) | Ce projet |
| Local | `CLAUDE.local.md` | Machine (gitignored) |
| Harness | `~/.claude/settings.json` | Provider tuning + permissions (JAMAIS dans le repo) |
| Rules | `.claude/rules/*.md` | Auto-chargees chaque conversation |

> **Règle de recompte (#3321)** : à chaque modification de cette ligne, recompter firsthand
> (`find .claude/agents -name '*.md' | wc -l`, `find .claude/skills -name 'SKILL.md' | wc -l`,
> `ls .claude/commands/*.md | wc -l`) — ne JAMAIS propager un compte non vérifié.
Pipeline des modes et cible de déploiement : [claude-md-detail.md](docs/harness/reference/claude-md-detail.md).

---

## Team Pipeline Stages (#1853)

For complex tasks (>50 LOC or >3 files): **team-plan → team-prd → team-exec → team-verify → team-fix**.
**team-verify REQUIRED before [DONE]** (build + tests must pass). Report stages via `teamStage` in dashboard messages.
**Detail & schema:** Team pipeline ADR (numbering gap — no ADR 005)

---

**Ops :** [SDDD](.claude/rules/sddd-grounding.md) | [Plans/Progress](.claude/rules/plans-progress-usage.md) | [Worktrees](.claude/rules/worktree-lifecycle.md) | [Context Window](.claude/rules/context-window.md) | [Wake-Claude](.claude/rules/wake-claude-routing.md) | [Issue Creation](.claude/rules/issue-creation.md)
- **Coordinateur :** [scheduled-coordinator.md](docs/harness/coordinator-specific/scheduled-coordinator.md) | [pr-review-policy.md](docs/harness/coordinator-specific/pr-review-policy.md) | [skeptical-posture.md](docs/harness/coordinator-specific/skeptical-posture.md)

