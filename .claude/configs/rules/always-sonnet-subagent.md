# Always-Sonnet Sub-Agent (Global)

**Version :** 2.5.0 (#5039 passe 2) · **Scope :** toutes les sessions, tous les sièges. Règle globale, déployée par `.claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules`.

## Règle absolue

**Tout appel à l'outil Agent fixe son modèle** : `model` explicite — `Agent(prompt: "...", model: "sonnet")` —, ou l'un des agents globaux `sol`, `terra`, `luna` appelé **sans** `model` (qui écraserait sa définition).

`sonnet` est le défaut ; `haiku` pour le volume (le profil du hub fait foi) ; `sol`/`terra`/`luna` sans condition ; `opus`/`fable` seulement sous l'exception. Sans `model`, le sub-agent hérite du parent.

## Exception (documentée)

`model: "opus"` / `"fable"` UNIQUEMENT si : (1) raisonnement native Anthropic explicitement requis (rare), ET (2) coût approuvé par l'utilisateur ou le coordinateur, ET (3) justification écrite dans le message qui spawn. Sans les 3 -> `sonnet`.

**Pourquoi (incident 2026-08-10, 8 sub-agents opus hérités du parent) :** [`global-rules-detail.md`](../../../docs/harness/global-rules-detail.md#always-sonnet-sub-agent--le-vecteur-dhéritage).
