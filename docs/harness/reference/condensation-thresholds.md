# Règles de Condensation - Context Window

**Version:** 5.3.0 (#5510 : une lane n'écrit jamais la clé `model` d'un siège)
**Créé:** 2026-02-21
**Mis à jour:** 2026-12-23
**Issues:** #502 (boucle) + #555 (saturation) + #618 (harmonisation) + #736 (boucle po-2023) → historique 75% (#1152) → UNIVERSEL 200k/90 (mandate user 2026-05-25) → **`settings.json` par machine (décision user 2026-08-22 : le clamp universel était un bug)** → **portables 263k (décision user 2026-10-11, #4154)**

> **⚠️ Source canonique :** [`.claude/rules/context-window.md`](../../../.claude/rules/context-window.md) v6.0.0. Ce document en est le **détail**. En cas d'écart, la **règle** gagne.

---

## Problème (historique)

Les modèles GLM (Zhipu AI) annoncent **200k tokens** de contexte mais la réalité en entrée est **~131k tokens** (les 200k incluent les tokens de sortie). Avec un seuil de condensation par défaut de 50% (100k) et un harnais lourd (INTERCOM + rules Roo ~65k), le seuil était atteint trop tôt → **boucle infinie de condensation** (#502, #736).

---

## Solution active : `settings.json` par machine, avec un plancher sur le POURCENTAGE

**Décision user 2026-08-22** — le mandat « fenêtre 200 000 pour tous » (2026-05-25) est **supersedé** : il était appliqué par trois scripts qui écrasaient `settings.json` à chaque `claude -p`, rendant la valeur configurée inatteignable. Ces overrides ont été retirés.

**La fenêtre est une décision de machine.** Il n'y a plus de table de flotte à faire respecter — seulement un plancher, et un fait de contexte à connaître :

| Famille | Contexte réel en entrée | Fenêtre raisonnable | `% override` |
|---------|--------------------------|---------------------|--------------|
| **Claude avec `[1m]`** (opus/sonnet/haiku) | ~1M | ce que la machine configure (280k–1M constatés) | **≥ 90%** |
| **Claude sans `[1m]`** | clampé au catalogue | la fenêtre ne rattrape pas l'absence de `[1m]` | **≥ 90%** |
| **GLM-5 / 4.7 / 4.5 Air** (z.ai) | **~131k** (les 200k annoncés incluent la sortie) | 200 000 reste adapté | **≥ 90%** |
| **Qwen3.6-35B** (vLLM) | ~131k | 200 000 reste adapté | **≥ 90%** |

**Une grande fenêtre n'est jamais dangereuse** — seul un pourcentage bas l'est (#502). C'est pourquoi le garde-fou porte sur le pct (`< 90`) et **pas** sur la fenêtre.

**Note GLM/Qwen :** un seuil effectif qui dépasse le contexte réel d'entrée (~131k) est **délibéré** — compact tardif, maximise le contexte utile. La fenêtre est l'espace de **comptage** Claude Code, pas la limite hard du provider.

### Historique des seuils

| Seuil | Résultat |
|-------|----------|
| 50% (défaut) | Boucle infinie (#502) |
| 70% | Boucle avec harnais lourd (#736) |
| 75% | Standard historique unifié (#1152) |
| 25% (Claude) + 90% (GLM/Qwen) | Model-aware #2173 — **superseded 2026-05-25** |
| **90% (universel)** | **Actif pour TOUTES les familles** — compact tardif, contexte utile maximal |

**JAMAIS 50%.** Tous les modèles = 90%.

---

## Configuration Claude Code

**Chemin :** `~/.claude/settings.json` (defaults machine)

```json
{
  "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "200000",
  "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "90"
}
```

**Les scripts de spawn ne positionnent plus aucune variable de compaction** (`spawn-claude.ps1`, `start-claude-worker.ps1`, `start-claude-executor.ps1`) : une session spawnée et une session manuelle héritent désormais du même `settings.json`. Auparavant les env vars y étaient posées inconditionnellement et **primaient sur settings.json**, ce qui clampait toute session `claude -p` à 200k quelle que soit la configuration — c'est le bug corrigé le 2026-08-22.

`deploy-claude-mcp-settings.ps1` n'écrit la fenêtre que si elle est **absente** ; une fenêtre configurée est préservée. Le pct reste corrigé s'il est `< 90`.

Les sessions interactives lisent settings.json directement ; le changement ne prend effet qu'au **restart** de la session.

**Une lane n'écrit jamais la clé `model` d'un siège** (#5510, décision user du 23/12/2026) : seul le mainteneur la change, par une demande ou par `/model`. `model` reste publié par siège dans la vue de flotte (jamais jugé), les identifiants `ANTHROPIC_DEFAULT_*_MODEL` restant, eux, jugés.

**⚠️ NE JAMAIS utiliser 50%** → Boucle de condensation infinie (#502).

---

## Configuration Roo (via UI)

**Chemin :** Settings → Context Management → Auto-condensation

```
Seuil de déclenchement : 90%
```

**Pourquoi 90% (et pas moins) ?**

- 50% de 200k = 100k → Boucle infinie (#502)
- 70% de 200k = 140k → Boucle avec harnais lourd (#736, po-2023)
- 75% de 200k = 150k → Standard unifié #1152 (historique)
- **90% de 200k = 180k** → Compact tardif, **maximise le contexte utile** (mandate user 2026-05-25 — ralentir la flotte)

**Standard unifié Roo + Claude** : le harnais condensé (rules slim, surface contexte réduite via #2307 audit MCP tools + #2224 redistribution mémoire) rend 90% viable. Seuil validé sur toutes les machines.

---

## Pourquoi la régression de 2026-08-22 était discrète

`deploy-claude-mcp-settings.ps1` corrigeait le **pourcentage** seulement s'il était `< 90`, mais
**réécrivait la fenêtre** dès qu'elle différait de `200000`. Cette **asymétrie** rendait la
régression difficile à voir : un seul run rétrogradait une machine réglée à 280k/310k vers 200k
**en préservant son pourcentage** — la moitié visible du réglage avait donc l'air respectée.

## `[1m]` et la fenêtre sont DEUX réglages distincts

| Réglage | Où | Ce qu'il dit |
|---|---|---|
| `[1m]` sur l'ID de modèle | `settings.json` | ce que le modèle **peut** tenir |
| `CLAUDE_CODE_AUTO_COMPACT_WINDOW` | `settings.json` | ce qu'on **veut** laisser grandir avant de condenser |

L'écart entre les deux est **intentionnel** (décision user 2026-08-22). **Valeurs en vigueur, décision user du
23/12/2026 : ai-01 300 000, toutes les autres machines 240 000** (d'octobre au 23/12, #4154 : ai-01 330 000,
portables 263 000). But : garder les modèles frais et borner les coûts. La fenêtre portable est en outre **bornée par le contexte
du moteur Swift local** (262 144 tokens ; v0.31 rejette en HTTP 400 tout `prompt + max_tokens` au-delà,
mesure jsboige/vllm#110) : 240 000 × 95 % = **228 000** au déclenchement, sous la limite avec réserve.
**Ne pas « corriger » une fenêtre choisie vers 1M** sous prétexte que le modèle le supporte — le mandat
200k était un bug parce qu'il **écrasait** un choix machine, pas parce que 200k était trop petit. Une
valeur choisie se respecte dans les deux sens.

**Mesure 2026-08-22 — le suffixe vit hors dépôt.** Deux instruments (recherche plein-texte +
scan d'arborescence) : `[1m]` n'a **aucune occurrence dans le dépôt** — il ne vit que dans les
`~/.claude/settings.json` **par machine**. Aucune PR ne peut donc corriger le suffixe à votre
place ; le seul organe qui le pose est la config machine. C'est cette absence d'occurrence qui a
fait retirer la phrase de la règle auto-chargée (claudish#445) : la mesure est ici, l'impératif
(cohérence ID/fenêtre par machine) reste dans la règle.

**Noms de rôle (22/12/2026).** `claude-opus[1m]` et `claude-sonnet[1m]` laissent le hub choisir la
version servie ; en direct chez Anthropic, il faut un ID versionné. Un nom de rôle demande deux
réglages de plus dans `settings.json` : `CLAUDE_CODE_MAX_OUTPUT_TOKENS="128000"` (sinon Claude Code
retient 32 000) et sa propre entrée `modelSettings` (sinon l'effort réglé ne s'applique pas).

**`claude-haiku-4-5-20251001` est exclu** : Claude Code le traite en Haiku 4.5 et masque le réglage
d'effort (mesuré sur 8 687/8 687 requêtes du 23/10).

## Machine neuve : déployer AVANT le premier spawn

Le plancher #502 ne vit plus que dans `deploy-claude-mcp-settings.ps1` — les scripts de spawn ne le
rattrapent plus depuis le retrait des overrides. Sur une machine dont `settings.json` n'a jamais été
déployé, un `claude -p` tombe donc sur le défaut Claude Code (~50 %) et **retrouve la boucle #502**.
Lancer `deploy-claude-mcp-settings.ps1` avant le premier spawn. Machine déjà en service : rien à
faire, le pourcentage y est déjà ≥ 90.

## Distinction : condensation CONTEXTE vs condensation DASHBOARD

Ne pas confondre (deux mécanismes distincts) :
- **Context window** (ce doc, `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`) : seuil **≥ 90%** de la fenêtre configurée sur la machine (`settings.json` fait foi) → déclenche la compaction de la **conversation** Claude Code.
- **Dashboard RooSync** (`roosync_dashboard`) : auto-condensation **préemptive à 92%** (~46 KB) / réactive à 50 KB → gère l'espace du **fichier dashboard** shared (GDrive). Voir [`.claude/rules/intercom-protocol.md`](../../../.claude/rules/intercom-protocol.md).

---

## Références

- **Source canonique :** [`.claude/rules/context-window.md`](../../../.claude/rules/context-window.md) v6.0.0
- **INDEX :** [`INDEX.md`](./INDEX.md) — entrée Condensation (`settings.json` fait foi)
- **Issue #502 :** Boucle infinie condensation Roo
- **Issue #1152 :** Standard unifié historique 75%
- **Issue #2173 :** Réglage model-aware (superseded)
- **Mandate 2026-05-25 :** seuil universel 90% (ralentir la flotte)
- **Source communauté :** taille réelle GLM ~131k (200k inclut output)

---

**Dernière mise à jour :** 2026-06-23 (v4.0.0 — aligné sur `context-window.md` universel 90%, supersedes v3.0.0 model-aware 75%)
**Mainteneur :** Coordinateur RooSync (myia-ai-01)

---

> Passages retirés de `.claude/rules/context-window.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

**Exception multimodale (#3579) :** ne couvre pas les tool results **atomiques** — un `Read` PDF
rend ~200-340k caractères/page en un bloc, sans budget d'octets ni troncature. Règle : **texte
d'abord** (`pdftotext`), vision par tranches de **1-2 pages max**, **jamais relire le PDF après
une erreur de contexte** (session fraîche). Garde opt-in : `scripts/hooks/guard-pdf-read.js`
([pdf-read-guard](../../docs/harness/reference/pdf-read-guard.md)).
Le suffixe vit **hors dépôt** (mesuré 2026-08-22, deux instruments — doc détaillée) : aucune PR ne
peut corriger le suffixe à votre place.
  `claude -p` retombe au défaut ~50 % et retrouve la boucle #502 — les scripts de spawn ne
  rattrapent plus. Machine en service : rien à faire (pct déjà ≥ 90).
---
**Historique des seuils, mécanismes retirés (env overrides de spawn, garde symétrique, `[1m]`),
réalité de contexte par famille (GLM ~131k), config Roo :**
[`docs/harness/reference/condensation-thresholds.md`](../../docs/harness/reference/condensation-thresholds.md)

---

> Passages retirés de `.claude/rules/context-window.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

Aucun script ne la surcharge à l'exécution. Pas de valeur universelle : chaque machine configure
la fenêtre que ses modèles tiennent réellement.
Le suffixe vit **hors dépôt** (mesuré 2026-08-22) : aucune PR ne peut corriger le suffixe à votre place.
## Machine neuve + sessions vivantes
- **Déployer AVANT le premier spawn** (`deploy-claude-mcp-settings.ps1`) : sur machine neuve,
  `claude -p` retombe au défaut ~50 % et retrouve la boucle #502.

---

> Passages retirés de `.claude/rules/context-window.md` le 2026-12-01 (rx#5039, passe 3), conservés ici verbatim : récits, mesures et explications. La règle en vigueur est le fichier de règle.

Un ID sans suffixe `[1m]` est clampé au contexte catalogué **quelle que soit** la fenêtre. Les deux
doivent être cohérents dans `settings.json` **par machine** :

