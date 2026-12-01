# MCP Diagnosis — Invalid Diagnostic Patterns

**Version:** 3.0.0 (slim, procédure technique déportée 2026-05-19)
**MAJ:** 2026-04-27

---

## Regle Absolue #1 — Pas de timing fantasy

**"La session a demarre avant que le MCP soit pret" n'est JAMAIS un diagnostic valide.**

Le protocole MCP fonctionne ainsi : soit le serveur repond au handshake dans le timeout, soit il ne repond pas. Il n'existe pas d'etat intermediaire "pas encore pret".

## Regle Absolue #2 — Les MCP reviennent dans la session EN COURS

**NE JAMAIS dire "le MCP reviendra a la prochaine session" ou "restart VS Code". C'est une HALLUCINATION.**

Si le MCP est fonctionnel (handshake OK, tools/list repond avec des outils), il PEUT et DOIT revenir dans la session en cours. Les outils reapparaissent automatiquement quand le probleme sous-jacent est corrige.

**Les SEULES actions valides :**
1. Diagnostiquer et corriger le probleme (build, .env, config, processus)
2. Si le fix est applique et le MCP fonctionne en standalone → les outils reapparaissent dans la session
3. Dernier recours : demander a l'utilisateur de relancer la session (jamais suggerer automatiquement)

Fonctionnel en standalone mais pas dans Claude Code → configuration ou processus hote, PAS un timing. Muet en standalone aussi → serveur en panne (crash, `.env` manquant, build casse, port conflict).

Procédure complète et incidents fondateurs : [mcp-diagnosis-procedure.md](../../docs/harness/reference/mcp-diagnosis-procedure.md)
