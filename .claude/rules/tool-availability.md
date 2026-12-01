# Inventaire des Outils et Protocole STOP & REPAIR

**Version:** 3.5.0 (piège désactivation chemin-périmée #4195 ; 3.4.0 — #3137/remote/retires déportés vers le doc détaillé, #2368)

---

## REGLE NON NEGOCIABLE

**Si un outil critique est absent, TOUT s'arrete.** STOP & REPAIR immediat. Accommodation
INTERDITE — ne pas continuer en mode dégradé.

## Inventaire MCP — Critiques

| Agent | MCP | Outils | Verification |
|-------|-----|--------|-------------|
| **Claude Code** | roo-state-manager | 18 | `conversation_browser(action: "current")` |
| **Roo Scheduler** | win-cli (fork local 0.2.0) | 9 | `execute_command(shell="powershell")` |

Config séparée : Claude = `~/.claude.json`, Roo = `%APPDATA%\...\mcp_settings.json`.

## MCP désactivés ≠ absents (#3137)

Un MCP dédié désactivé n'est **pas** désinstallé. L'état se lit à **trois emplacements** — le 3e (`disabledMcpServers` par workspace) **prime** sur l'activation user-scope ; l'instrument qui ne ment pas : la **présence effective des outils `mcp__<serveur>__*` en session**. **Avant d'installer un nouveau client, vérifier les trois emplacements et réactiver.**

**Piège « désactivation chemin-périmée » (#4195)** : l'emplacement 3 est **indexé par le chemin du workspace** — un déménagement rend la désactivation fantôme et **réactive silencieusement** le MCP. Contrôle d'ouverture de session : lire `projects[<cwd>].disabledMcpServers` ; audit `scripts/diagnostic/audit-stale-mcp-disables.py`.

## MCP remote injectés (routeur Claudish / Claude.ai)

`4_5v_mcp`, `web_reader` : injectés par le routeur/hub distant, absents des configs locales — ne PAS chercher dans les configs locales.

## Retires (NE DOIVENT PAS exister dans les configs locales)

desktop-commander, github-projects-mcp, quickfiles (code supprimé 2026-09, #3423 — les noms
restent dans la garde `RETIRED_MCP_NAMES` du RSM).

## STOP & REPAIR

Déclencher si : MCP critique absent, "tool not found", compte d'outils diverge, MCP retiré détecté.

- **Claude :** STOP → LOG dashboard → DIAG config → FIX → TEST → ESCAL si nécessaire → RESUME
- **Roo :** STOP → WRITE [CRITICAL] → REPORT → WAIT

Table des trois emplacements, procédure détaillée : [tool-availability-detailed.md](../../docs/harness/reference/tool-availability-detailed.md)
