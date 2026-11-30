# Environnement dégradé — escalade immédiate, échéance à 2 cycles

**Version :** 1.4.0 (amincissement #5039) · **Issue :** #4517 · #4746 · #4729 · #4901 · #4990 · #4896 · #5019 · **MAJ :** 2026-11-30
**Règle globale** — déployée dans `~/.claude/rules/` par
`.claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules`. Corps canonique ici.

---

## Les cinq règles

1. **Escalade immédiate.** MCP absent ou muet, kernel manquant, service
   indisponible, sonde incapable de mesurer → on escalade **avant** toute
   tentative de contournement. « Le temps de voir » n'est pas un état : c'est
   déjà le contournement.
2. **L'échéance est dérivée, pas déclarée.** Un post `[DEGRADED]` sur le
   dashboard `workspace` suffit ; le mécanisme calcule `posté + 2 cycles`.
3. **Les autres agents sont instruits explicitement.** Toute lane qui exécute
   l'organe pendant son cycle voit l'échéance dépassée et **alerte le user**.
4. **Aucun workaround ne se consacre.** Une sortie produite pendant la panne ne
   se rapporte pas comme un résultat normal : elle se rapporte **dégradée, avec
   la panne**. Sortie dégradée commitée comme résultat = l'échec que cette règle
   existe pour empêcher.
5. **Seul `[REPAIRED]` ferme**, et seulement depuis la **même lane**. Un `[DONE]`
   ne ferme jamais une escalade — sinon chaque cycle normal consacrerait la
   sortie dégradée qu'il vient de produire.
   **Nommer l'escalade quand la lane en a plusieurs** (#4746) : un `[REPAIRED]`
   **sans** ligne de portée ferme **toutes** ses escalades antérieures. Pour
   n'en fermer qu'une, ajouter au post une ligne dédiée
   `scope: <messageId | #NNNN | HH:MMZ>` (ou `portée:`) — **la prose ne compte
   jamais**. **`HH:MMZ` = l'heure de POSE de l'escalade** (sa ligne `postee`
   dans la sortie de l'organe), jamais l'heure de l'incident — la forme la plus
   sûre reste son `messageId`. Une portée qui ne nomme rien ne ferme rien :
   l'organe imprime `WARN portee sans cible` (#4990) et liste les escalades
   lues (`(ouverte)` / `(closee)`) pour re-cibler. Une portée qui nomme une
   escalade **déjà close** est un no-op silencieux.

`[DEGRADED]` ≠ `[BLOCKED]` : bloqué = j'attends quelqu'un d'autre ; dégradé =
**mon** environnement est cassé et je ne produis plus de résultat normal.

---

## L'organe

**`<roo-extensions>/scripts/diagnostic/check-degraded-escalations.py`**

```bash
python scripts/diagnostic/check-degraded-escalations.py            # exit 0/3/2/1/4
python scripts/diagnostic/check-degraded-escalations.py --ring     # sonnerie ASK-USER sur le global
python scripts/diagnostic/check-degraded-escalations.py --env-file <fichier>  # remede exit 1 : bearer du siege
```

| Exit | Sens | Action |
|---|---|---|
| `0` | aucune escalade `[DEGRADED]` | rien |
| `3` | escalade(s) ouverte(s), dans les délais | rien — ce n'est **pas** « tout va bien » |
| `2` | échéance dépassée sans `[REPAIRED]` — aussi quand `--ring` ne poste rien de neuf (ligne `ring:` sur stderr) | **sonner le user** (`--ring`) |
| `1` | instrument incomplet, ou sonnerie non partie | réparer l'instrument, ne pas conclure |
| `4` | une autre passe du **même siège** tient le verrou mono-observateur (#5019) | relire la trace ; **rien n'a été mesuré** — jamais un `0` sain |

Sortie `1` : panne du **lecteur** de l'organe (bearer absent, `store-absent`),
à part du compteur de service (#4729) — remède siège : `ORGAN_ENV_FILE` (portée
User) porte le **chemin** du fichier qui porte déjà le bearer ; `--env-file
<fichier>` pour un appel seul. Si l'exit `1` persiste, la panne est celle du
proxy/hôte (jamais un contournement de siège).

Défauts : `2 cycles × 4 h` (cadence des crons flotte `41 */4`), surchargeables par
`--cycles` / `--cycle-hours`. Chaque lane l'exécute **dans son cycle** ; un `2`
se traite comme un `2`, pas comme un log. **Plafond :** l'organe ne voit que les
escalades **postées** — la règle 1 n'est pas négociable ; la sonde de siège
`check-mcp-seats.py` (#4518) mesure la présence réelle des MCP.

**Détail (incident fondateur, verbatim, verrou #5019, `#4896`, `#4901`, `#4920`) :**
[`degraded-escalation.md`](../../../docs/harness/reference/degraded-escalation.md).
