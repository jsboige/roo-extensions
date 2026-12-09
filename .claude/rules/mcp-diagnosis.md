# MCP Diagnosis — Invalid Diagnostic Patterns

**Version :** 3.1.0 (amincissement #5039) · **Procédure et incidents :** [mcp-diagnosis-procedure.md](../../docs/harness/reference/mcp-diagnosis-procedure.md)

---

## Règle 1 — pas de « timing fantasy »

**« La session a démarré avant que le MCP soit prêt » n'est JAMAIS un diagnostic valide.** Le
protocole MCP n'a pas d'état intermédiaire : le serveur répond au handshake dans le timeout, ou pas.

## Règle 2 — les MCP reviennent dans la session EN COURS

**Ne JAMAIS dire « le MCP reviendra à la prochaine session » ou « restart VS Code » : c'est une
HALLUCINATION.** Un MCP fonctionnel (handshake OK, `tools/list` répond) **peut et doit** revenir dans
la session en cours ; les outils réapparaissent dès que le problème sous-jacent est corrigé.

**Seules actions valides :** (1) diagnostiquer et corriger (build, `.env`, config, processus) ;
(2) après fix, les outils reviennent ; (3) en dernier recours, demander à l'utilisateur de relancer —
jamais le suggérer d'office.

Fonctionnel en standalone mais absent dans Claude Code → configuration ou processus hôte, **pas un
timing**. Muet en standalone aussi → serveur en panne (crash, `.env` manquant, build cassé, conflit
de port).
