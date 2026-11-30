# Always-Sonnet Sub-Agent (Global)

**Version :** 2.0.0 (décision user du 30/11/2026, Q-37 a : `haiku` autorisé) · **Scope :** toutes les sessions, tous les workspaces, tous les sièges.
**Règle globale** — déployée dans `~/.claude/rules/` par
`.claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules`. Corps canonique ici.

## Regle Absolue

**Avant tout appel à l'outil Agent (sub-agent), passer un `model` explicite.**

```
Agent(prompt: "...", model: "sonnet", ...)
```

- `sonnet` : le défaut.
- `haiku` : servi par la cascade haiku du siège (MiniMax ou swift sur les sièges exécuteurs ; le profil du hub fait foi). Autorisé pour les sous-agents de volume.
- `opus` / `fable` : seulement aux trois conditions de l'exception ci-dessous.

**NE JAMAIS omettre le paramètre `model`.** Un sub-agent sans `model` explicite hérite du parent — si le parent tourne en opus, le sub-agent leak en native Anthropic. L'héritage est le vecteur de fuite : seul un `model` explicite le ferme.

## Exception (documentée)

`model: "opus"` ou `model: "fable"` est autorisé UNIQUEMENT si :
1. La tâche exige explicitement du raisonnement native Anthropic (rare), ET
2. L'utilisateur ou le coordinateur a approuvé le coût, ET
3. La justification est écrite dans le message qui spawn le sub-agent.

Sans ces 3 conditions → `sonnet`.

## Pourquoi

Incident 2026-08-10 (capture hub po-2023) : 8 sub-agents `claude-opus-5` (`cc_is_subagent=true`) spawn sur `myia-po-2024` dans `C:\dev\Argumentum` en 12 s — tous routés vers native ai-01, en violation de la leak-policy. Cause = héritage du modèle parent non neutralisé. Le proxy ne peut pas bloquer la cascade sub-agent (la leak-policy couvre les requêtes `isNative` directes, pas l'héritage). Ce rule ferme le vecteur côté client.

30/11/2026 (Q-37 a) : la règle d'origine imposait `sonnet` seul. Cela contredisait la consigne user du 29/10, qui veut les sous-agents de volume sur le rôle haiku (MiniMax). `haiku` est donc autorisé ; le motif, l'héritage, ne change pas.
