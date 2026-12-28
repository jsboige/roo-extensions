# Modèle des sous-agents (Global)

**Version :** 2.8.0 (essai « Haiku seul », user 27/12/2026) · **Scope :** toutes les sessions, tous les sièges. Règle globale, déployée par `.claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules`.

## Règle absolue

**Tout appel à l'outil Agent passe `model: "haiku"`** — `Agent(prompt: "...", model: "haiku")` —, quel que soit le parent, et même si la définition de l'agent épingle un autre modèle. Seul autre choix : l'agent local `muse` (lire, extraire), appelé **sans** `model` (qui écraserait sa définition).

Sans `model`, le sub-agent prend le modèle de sa définition ou celui du parent : c'est la fuite que cette règle ferme.

## Pendant l'essai

`sonnet`, `opus`, `fable`, `sol`, `terra`, `luna` : **aucun appel**, même après un échec. Haiku n'y arrive pas -> la session fait la tâche elle-même. Un autre modèle demande l'accord du user.

**Pourquoi, et la règle d'avant l'essai :** [`global-rules-detail.md`](../../../docs/harness/global-rules-detail.md#always-sonnet-sub-agent--le-vecteur-dhéritage).
