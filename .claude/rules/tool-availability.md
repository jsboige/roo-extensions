# Inventaire des Outils et Protocole STOP & REPAIR

**Version :** 3.6.0 (amincissement #5039) · **Détail (trois emplacements, remote, retirés) :** [tool-availability-detailed.md](../../docs/harness/reference/tool-availability-detailed.md)

---

## Règle non négociable

**Si un outil critique est absent, TOUT s'arrête.** STOP & REPAIR immédiat ; accommodation INTERDITE
— ne pas continuer en mode dégradé.

| Agent | MCP | Outils | Vérification |
|-------|-----|--------|-------------|
| **Claude Code** | roo-state-manager | 18 | `conversation_browser(action: "current")` |
| **Roo Scheduler** | win-cli (fork local 0.2.0) | 9 | `execute_command(shell="powershell")` |

Config séparée : Claude = `~/.claude.json`, Roo = `%APPDATA%\...\mcp_settings.json`.

## MCP désactivés ≠ absents (#3137)

Un MCP dédié désactivé n'est **pas** désinstallé. L'état se lit à **trois emplacements** ; le 3e
(`disabledMcpServers` par workspace) **prime** sur l'activation user-scope, et l'instrument qui ne ment
pas est la **présence effective des outils `mcp__<serveur>__*` en session**. Avant d'installer un
client, vérifier les trois et réactiver.

**Piège « chemin périmé » (#4195)** : l'emplacement 3 est indexé **par le chemin du workspace** — un
déménagement rend la désactivation fantôme et réactive le MCP en silence.
**Contrôle d'ouverture de session** : lire `projects[<cwd>].disabledMcpServers` ; audit
`scripts/diagnostic/audit-stale-mcp-disables.py`.

## MCP remote injectés (routeur Claudish / Claude.ai)

`4_5v_mcp`, `web_reader` : injectés par le routeur distant, absents des configs locales — ne pas les
y chercher.

## Retirés (ne doivent PAS exister dans les configs locales)

desktop-commander, github-projects-mcp, quickfiles (code supprimé 2026-09, #3423 ; les noms restent
dans `RETIRED_MCP_NAMES` du RSM).

## STOP & REPAIR

Déclencher si : MCP critique absent, « tool not found », compte d'outils divergent, MCP retiré détecté.
**Claude :** STOP → LOG dashboard → DIAG config → FIX → TEST → ESCAL si nécessaire → RESUME.
**Roo :** STOP → WRITE [CRITICAL] → REPORT → WAIT.

## Outils différés — schéma absent au premier appel (#5337)

Après une compaction (ou tant qu'un outil du jeu différé n'a pas été chargé dans le contexte courant),
le **premier** appel d'un outil différé échoue avec
`This tool's input schema was not in your prompt when you called it. The input schema is: {...}`.
Ce n'est **pas** un rejet des arguments : le schéma n'était pas chargé. Appeler
`ToolSearch("select:<outil>")`, puis rejouer le même appel — un appel perdu par premier usage d'un
outil différé et par session.
