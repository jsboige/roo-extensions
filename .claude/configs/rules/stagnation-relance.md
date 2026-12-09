# Stagnation — une situation qui n'avance plus se relance, elle ne s'accepte pas

**Version :** 1.6.0 (#5039 passe 2) · **Demandes :** user 16/11 et 30/11 (« faire vivre toutes les issues »)
**Règle globale**, déployée dans `~/.claude/rules/` par `.claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules`. Corps canonique ici.

## Les six règles

1. **Deux états, jamais aucun** : **relance active** ou **pause explicite** (datée, motivée, condition de reprise). Ce qui n'est ni relancé ni mis en pause est **accepté par indécision** — interdit.
2. **Sweep de relance à chaque session** : claims/fiches sans progrès >48 h, arbitrages attendus, `[DEGRADED]`/`[ASK]` d'autres lanes à faire avancer, questions user jamais relancées. Trois sorties valides par point, aucune quatrième : **relancer**, **planifier une session deep**, **consigner la pause** ; le rapport de cycle dit quels points ont été balayés.
3. **Une relance porte du neuf** : fait nouveau, échéance passée, ou décision en forme fermée (oui/non, a/b/c). Recopier la question est du spam. Format : celui du registre (5 champs ; jamais un mot plus fort que ce qui a été mesuré).
4. **Session deep quand la veille ne suffit plus** : un point re-scanné en surface sans progrès demande une **session dédiée planifiée** (scope écrit, livrable attendu, créée comme tâche).
5. **Le coordinateur balaye en premier** : issues dormantes du Project, arbitrages ouverts, lanes en `[IDLE]` répété, escalades sans suite. Un coordinateur qui constate sans relancer porte la dérive.
6. **Un critère « attend le user » vit au registre, jamais dans le corps d'une issue** — entrée en forme fermée (demandé, conséquence sans réponse, comment savoir qu'elle est close) ou décision consignée par la lane ; un verrou muet est le troisième état interdit par la règle 1, et le sweep le **relance** au registre.

## Ce qui n'est PAS une relance

Attendre « pour voir » ; clore un dossier non résolu pour arrêter de le voir ; recopier à l'identique ; re-scanner en surface ; laisser un critère « attend le user » hors registre.

**Détail (verbatims, Epic claudish #641) :**
[`global-rules-detail.md`](../../../docs/harness/global-rules-detail.md#stagnation--relance--récit-et-articulation).
