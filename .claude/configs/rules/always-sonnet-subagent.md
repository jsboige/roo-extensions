# Always-Sonnet Sub-Agent (Global)

**Version :** 2.1.0 (Q-37 a, décision user du 30/11/2026 : `haiku` autorisé ; 2.1 : texte resserré, #5039) · **Scope :** toutes les sessions, tous les sièges.
**Règle globale** — déployée dans `~/.claude/rules/` par `.claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules`. Corps canonique ici.

## Règle absolue

**Tout appel à l'outil Agent passe un `model` explicite** — `Agent(prompt: "...", model: "sonnet")`.

- `sonnet` : le défaut.
- `haiku` : autorisé pour les sous-agents de volume (cascade haiku du siège ; le profil du hub fait foi).
- `opus` / `fable` : seulement aux trois conditions de l'exception.

Sans `model`, le sub-agent hérite du parent : un parent opus le fait fuiter en native Anthropic. Seul un `model` explicite ferme ce vecteur.

## Exception (documentée)

`model: "opus"` ou `model: "fable"` est autorisé UNIQUEMENT si :
1. La tâche exige explicitement du raisonnement native Anthropic (rare), ET
2. L'utilisateur ou le coordinateur a approuvé le coût, ET
3. La justification est écrite dans le message qui spawn le sub-agent.

Sans ces 3 conditions → `sonnet`.

## Pourquoi

Incident 2026-08-10 (capture hub po-2023) : 8 sub-agents `claude-opus-5` en 12 s sur `myia-po-2024`, tous routés vers native par héritage du modèle parent ; le proxy ne bloque pas la cascade sub-agent, la règle ferme le vecteur côté client. Q-37 a : `sonnet` seul contredisait la consigne user du 29/10 (sous-agents de volume sur le rôle haiku) ; le motif, l'héritage, ne change pas.
