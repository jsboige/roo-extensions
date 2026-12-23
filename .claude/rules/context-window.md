# Condensation — Context Window

**Version :** 6.3.0 (amincissement #5039) · **Détail (historique des mécanismes retirés) :** [condensation-thresholds.md](../../docs/harness/reference/condensation-thresholds.md)

---

## `settings.json` de la machine fait foi

**La fenêtre de compaction se décide dans `~/.claude/settings.json`, et nulle part ailleurs.** Aucun
script ne la surcharge à l'exécution ; pas de valeur universelle.

**Une lane n'écrit jamais la clé `model` du `settings.json` d'un siège** (#5510, décision user 23/12/2026) :
seul le mainteneur la change, par une demande ou par `/model` — `model` reste publié par siège dans la
vue de flotte (jamais jugé), les identifiants `ANTHROPIC_DEFAULT_*_MODEL` restant, eux, jugés.

## Le seul invariant : jamais un POURCENTAGE bas

`CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` **≥ 90** — 50 % boucle à l'infini (#502), 70 % sous harnais lourd
(#736). Garde-fou : `deploy-claude-mcp-settings.ps1` (condition `< 90`). **Une grande fenêtre n'est
jamais dangereuse** pour la compaction tokenique : aucun plancher/plafond sur
`CLAUDE_CODE_AUTO_COMPACT_WINDOW`.

- **Exception multimodale (#3579)** : les tool results **atomiques** (un `Read` PDF rend ~200-340k
  caractères/page) ne sont pas couverts. Texte d'abord (`pdftotext`), vision par tranches de **1-2
  pages max**, **jamais relire le PDF après une erreur de contexte** (session fraîche) —
  [pdf-read-guard.md](../../docs/harness/reference/pdf-read-guard.md).

## `[1m]` : la fenêtre seule ne suffit pas

Un ID sans suffixe `[1m]` est clampé au contexte catalogué ; les deux doivent être cohérents **par machine** :
```json
"ANTHROPIC_DEFAULT_OPUS_MODEL":   "claude-opus[1m]",
"ANTHROPIC_DEFAULT_SONNET_MODEL": "claude-sonnet[1m]",
"ANTHROPIC_DEFAULT_HAIKU_MODEL":  "claude-haiku-5-5[1m]"
```
Opus et Sonnet : **nom de rôle**, le hub choisit la version (réglages associés : doc détaillée).
Jamais `claude-haiku-4-5-20251001` (Haiku 4.5, effort masqué). Le suffixe vit **hors dépôt**.

## La fenêtre est VOLONTAIREMENT sous le contexte

`[1m]` = ce que le modèle **peut** tenir ; `CLAUDE_CODE_AUTO_COMPACT_WINDOW` = ce qu'on **veut**
laisser grandir. L'écart est une **décision user (2026-08-22)** : garder les modèles frais, borner les
coûts. **Ne pas « corriger » une fenêtre choisie** (ai-01 300k, les autres 240k — 23/12/2026) vers 1M sous
prétexte que le modèle le supporte — une valeur choisie se respecte dans les deux sens.

- **Une session interactive ne recharge pas `settings.json`** : tout changement prend effet au restart.
