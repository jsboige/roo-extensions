# Environnement dégradé — escalade immédiate, échéance à 2 cycles

**Version :** 1.12.0 (#5232, #5235, #5134, #4517) · **MAJ :** 2026-12-29
**Règle globale**, déployée par `Deploy-GlobalConfig.ps1 -Target rules`. Corps canonique ici.

## Les cinq règles

1. **Escalade immédiate.** MCP absent ou muet, kernel ou service manquant, sonde incapable de mesurer -> escalade **avant** tout contournement ; « le temps de voir » est deja le contournement.
2. **L'échéance est dérivée** : un `[DEGRADED]` sur le dashboard `workspace` suffit, le mécanisme calcule `posté + 2 cycles`.
3. **Les autres agents sont instruits** : toute lane qui exécute l'organe voit l'échéance dépassée et **alerte le user**.
4. **Aucun workaround ne se consacre** : une sortie produite pendant la panne se rapporte **dégradée, avec la panne**.
5. **Seul `[REPAIRED]` ferme**, depuis la **même lane** ; un `[DONE]` ne ferme jamais. **Nommer l'escalade** si la lane en a plusieurs : `[REPAIRED]` **sans portée** ferme **toutes** les précédentes ; pour n'en fermer qu'une, ligne dédiée `scope: <messageId | #NNNN | HH:MMZ>` (ou `portée:`), **jamais la prose**. `HH:MMZ` = **heure de POSE**, jamais l'incident ; `messageId` est le plus sûr. Portée vide -> `WARN portee sans cible` (#4990).

`[DEGRADED]` ≠ `[BLOCKED]` : bloqué = j'attends quelqu'un ; dégradé = **mon** environnement est cassé et je ne produis plus de résultat normal.

## L'organe

`scripts/diagnostic/check-degraded-escalations.py`, **chaque lane, à chaque cycle**, **depuis la racine d'un checkout roo-extensions** (chemin relatif : **fichier introuvable = mauvais répertoire**) ; `--author machine:workspace` = lane qui fait la passe et signe la sonnerie (jamais déduite du répertoire courant) ; `--ring` = sonnerie `ASK-USER` sur le global ; `--env-file <fichier>` = remède exit 1 ; `--force` = passe neuve (par défaut le résultat d'une passe du siège vieille de moins de 24 h est rendu depuis la mémoire, en le disant : heure, lane, code de sortie, « pas une mesure du moment » ; #5232).

Lancement : **arrière-plan**, ≥ **3 600 000 ms**, sortie **fichier**, **sans tube**.

| Exit | Sens | Action |
|---|---|---|
| `0` | aucune escalade | rien |
| `3` | ouverte(s), dans les délais | rien — **pas** « tout va bien » |
| `2` | échéance dépassée, ou `--ring` sans post neuf | **sonner le user** |
| `1` | instrument incomplet / sonnerie non partie | réparer, ne pas conclure |
| `4` | verrou mono-observateur d'une autre passe (#5019) | relire la trace ; **rien n'a été mesuré** |

Exit `1` = panne du **lecteur** (bearer, `store-absent`), distincte du compteur de service ; remède `ORGAN_ENV_FILE`.

Défauts `2 cycles × 12 h`, surchargeables `--cycles` / `--cycle-hours` ; un `2` n'est pas un log. **Plafond** : l'organe ne voit que les escalades **postées** ; `check-mcp-seats.py` (#4518) mesure les MCP réels.

**Détail :** [`degraded-escalation.md`](../../../docs/harness/reference/degraded-escalation.md).
