# Always-Sonnet Sub-Agent (Global)

**Version :** 2.2.0 (#5089 : agents nommés `sol`/`terra`/`luna` épinglés sur OpenAI ; 2.1 : Q-37 a, décision user du 30/11/2026 : `haiku` autorisé, texte resserré, #5039) · **Scope :** toutes les sessions, tous les sièges.
**Règle globale** — déployée dans `~/.claude/rules/` par `.claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules`. Corps canonique ici.

## Règle absolue

**Tout appel à l'outil Agent fixe son modèle** : par le paramètre `model` — `Agent(prompt: "...", model: "sonnet")` —, ou en appelant l'un des agents nommés `sol`, `terra`, `luna`, dont la définition épingle un modèle OpenAI servi par claudish. Ces trois-là s'appellent **sans** `model` : le paramètre écrase la définition (mesuré le 03/12, #5089).

- `sonnet` : le défaut.
- `haiku` : autorisé pour les sous-agents de volume (cascade haiku du siège ; le profil du hub fait foi).
- `terra` / `luna` / `sol` : autorisés sans condition — crédits d'abonnement OpenAI, pas l'Anthropic natif.
- `opus` / `fable` : seulement aux trois conditions de l'exception.

Sans l'un ou l'autre, le sub-agent hérite du parent : un parent opus le fait fuiter en native Anthropic.

## Exception (documentée)

`model: "opus"` ou `model: "fable"` est autorisé UNIQUEMENT si :
1. La tâche exige explicitement du raisonnement native Anthropic (rare), ET
2. L'utilisateur ou le coordinateur a approuvé le coût, ET
3. La justification est écrite dans le message qui spawn le sub-agent.

Sans ces 3 conditions → `sonnet`.

## Pourquoi

Incident 2026-08-10 (capture hub po-2023) : 8 sub-agents `claude-opus-5` en 12 s sur `myia-po-2024`, tous routés vers native par héritage du modèle parent ; le proxy ne bloque pas la cascade sub-agent, la règle ferme le vecteur côté client. Q-37 a : `sonnet` seul contredisait la consigne user du 29/10 (sous-agents de volume sur le rôle haiku) ; le motif, l'héritage, ne change pas.
