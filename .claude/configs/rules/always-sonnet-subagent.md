# Always-Sonnet Sub-Agent (Global)

**Scope :** toutes les sessions, tous les workspaces de cette machine (z.ai executor).
**Politique flotte :** Anthropic-native (Opus, Fable, Sonnet) est **hard-locked à `myia-ai-01`**. Cette machine est un executor z.ai — elle ne doit JAMAIS spawn de sub-agent vers du native Anthropic.

## Regle Absolue

**Avant tout appel à l'outil Agent (sub-agent), passer `model: "sonnet"`.**

```
Agent(prompt: "...", model: "sonnet", ...)
```

- `sonnet` → routes vers **glm-5.2 (gc@ Coding Plan)** = budget, non-native.
- `opus` / `fable` → routes vers **claude-opus native ai-01** = CHER, viole la politique.
- `haiku` → qwen (acceptable, mais `sonnet` est le défaut standard).

**NE JAMAIS omettre le paramètre `model`.** Un sub-agent sans `model` explicite hérite du parent — si le parent tourne en opus, le sub-agent leak en native Anthropic. L'héritage est le vecteur de fuite : seul `model: "sonnet"` explicite le ferme.

## Exception (documentée)

`model: "opus"` ou `model: "fable"` est autorisé UNIQUEMENT si :
1. La tâche exige explicitement du raisonnement native Anthropic (rare), ET
2. L'utilisateur ou le coordinateur a approuvé le coût, ET
3. La justification est écrite dans le message qui spawn le sub-agent.

Sans ces 3 conditions → `sonnet`.

## Pourquoi

Incident 2026-08-10 (capture hub po-2023) : 8 sub-agents `claude-opus-5` (`cc_is_subagent=true`) spawn sur `myia-po-2024` dans `C:\dev\Argumentum` en 12 s — tous routés vers native ai-01, en violation de la leak-policy. Cause = héritage du modèle parent non neutralisé. Le proxy ne peut pas bloquer la cascade sub-agent (la leak-policy couvre les requêtes `isNative` directes, pas l'héritage). Ce rule ferme le vecteur côté client.

## Application immédiate

Aujourd'hui (2026-08-10) et tant que cette machine est un executor z.ai : **chaque** `Agent(...)` doit contenir `model: "sonnet"`. Pas d'exception implicite.
