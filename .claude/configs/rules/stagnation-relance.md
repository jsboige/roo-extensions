# Stagnation — une situation qui n'avance plus se relance, elle ne s'accepte pas

**Version :** 1.2.0 (amincissement #5039 — demandes user verbatim, mesure fondatrice et articulation déportées) · **Demandes :** user 2026-11-16 et 2026-11-30 (« faire vivre toutes les issues »)
**Règle globale** — déployée dans `~/.claude/rules/` par
`.claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules`. Corps canonique ici.

---

## Les six règles

1. **Deux états, jamais aucun.** Une stagnation porte soit une **relance
   active**, soit une **pause explicite** (datée, motivée, avec condition de
   reprise). Issue sans mouvement, arbitrage en attente, escalade d'une autre
   lane non suivie, question user ouverte depuis plusieurs cycles : ce qui
   n'est ni relancé ni mis en pause est **accepté par indécision** — interdit.
2. **Sweep de relance à chaque session de cycle.** La lane identifie ses
   points de relâchement : ses claims/fiches sans progrès depuis >48 h, les
   arbitrages qu'elle attend sans avoir relancé, les `[DEGRADED]`/`[ASK]`
   d'autres lanes qu'elle peut faire avancer, les questions user représentées
   au registre mais jamais relancées. Trois sorties valides par point, aucune
   quatrième : **relancer** (communication d'initiative — dashboard, `[ASK]`,
   mention), **planifier une session deep** (règle 4), **consigner la pause
   explicite**. Le rapport de fin de cycle dit quels points ont été balayés.
3. **Une relance porte du neuf.** Recopier la question précédente n'est pas
   une relance, c'est du spam. Une relance apporte un fait nouveau, une
   échéance passée, ou une demande de décision en forme fermée (oui/non, ou
   choix a/b/c). Format d'écriture : celui du registre des questions user
   (5 champs ; jamais un mot plus fort que ce qui a été mesuré).
4. **Session deep quand la veille ne suffit plus.** Un point re-scanné en
   surface à chaque cycle sans progrès habite une problématique plus large
   que la tournée de veille : il demande une **session dédiée planifiée**
   (scope écrit, livrable attendu, créée comme tâche), pas un re-scan de
   boucle.
5. **Le coordinateur balaye en premier.** La revue de stagnation entre dans
   chaque cycle de coordination : issues dormantes du Project, arbitrages
   ouverts, lanes en `[IDLE]` répété, escalades sans suite. Un coordinateur
   qui constate sans relancer porte la dérive.
6. **Un critère « attend le user » vit au registre, jamais dans le corps
   d'une issue.** Un verdict, un arbitrage ou un GO attendu du user n'existe
   pour la coordination que sous l'une des **deux** formes : une entrée au
   registre en forme fermée (ce qui est demandé, ce qui arrive sans réponse,
   comment savoir qu'elle est close), ou une décision que la lane prend
   elle-même et consigne. Un verrou muet dans le corps d'une issue n'est ni
   une relance ni une pause : c'est le troisième état que la règle 1 interdit.
   Le sweep de la règle 2 le cherche — une issue dont un critère attend le
   user sans entrée au registre se **relance** (inscription au registre), il
   ne se met pas en pause.

## Ce qui n'est PAS une relance

- Attendre le prochain cycle « pour voir » — c'est le relâchement même.
- Clore ou marquer `[DONE]` un dossier non résolu pour arrêter de le voir.
- Recopier à l'identique, re-scanner en surface, laisser un critère « attend le
  user » hors registre : ce sont les règles 3, 4 et 6.

**Le silence n'est jamais une décision : c'est la dérive elle-même.** Une lane
qui ne balaye pas reste invisible de l'extérieur.

**Détail (verbatims, mesure fondatrice Epic claudish #641, articulation avec les organes) :**
[`global-rules-detail.md`](../../../docs/harness/global-rules-detail.md#stagnation--relance--récit-et-articulation).
