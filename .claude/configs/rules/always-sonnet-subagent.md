# Always-Sonnet Sub-Agent (Global)

**Version :** 2.2.0 (#5089 agents OpenAI ; 2.1 Q-37 a, #5039) · **Scope :** toutes les sessions, tous les sièges.
**Règle globale** — déployée dans `~/.claude/rules/` par `.claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules`. Corps canonique ici.

## Règle absolue

**Tout appel à l'outil Agent fixe son modèle** : `model` explicite — `Agent(prompt: "...", model: "sonnet")` —, ou l'un des agents globaux `sol`, `terra`, `luna` (OpenAI), appelé **sans** `model`, qui écraserait sa définition.

- `sonnet` : le défaut.
- `haiku` : sous-agents de volume (cascade haiku du siège ; le profil du hub fait foi).
- `sol` / `terra` / `luna` : sans condition (crédits OpenAI).
- `opus` / `fable` : seulement aux trois conditions de l'exception.

Sinon le sub-agent hérite du parent : un parent opus le fait fuiter en native Anthropic.

## Exception (documentée)

`model: "opus"` ou `model: "fable"` est autorisé UNIQUEMENT si :
1. La tâche exige explicitement du raisonnement native Anthropic (rare), ET
2. L'utilisateur ou le coordinateur a approuvé le coût, ET
3. La justification est écrite dans le message qui spawn le sub-agent.

Sans ces 3 conditions → `sonnet`.

## Pourquoi

Incident 2026-08-10 : 8 sub-agents `claude-opus-5` en 12 s sur `myia-po-2024`, tous routés vers native par héritage du modèle parent ; le proxy ne les bloque pas, la règle ferme le vecteur côté client. Q-37 a (consigne user du 29/10) : le volume va au rôle haiku ; le motif, l'héritage, ne change pas.
