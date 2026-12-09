# Fermeture d'Issues — Regles Strictes

**Version :** 1.6.0 (amincissement #5039) · **Détail (grille de marqueurs, gabarits, incidents) :** [issue-closure-detailed.md](../../docs/harness/reference/issue-closure-detailed.md)

---

## Règle absolue

**Une issue ne se ferme que si le travail est RÉELLEMENT TERMINÉ.**

## Checklist avant fermeture

- Travail terminé (ni « en cours » ni « partiel »), critères d'acceptation remplis.
- « superseded » : le remplacement couvre TOUT · « duplicate » : autre issue **ouverte**, même scope
  exact · « resolved by PR » : PR **mergée** (pas seulement créée), couvrant tout le scope.
- **Bloc Evidence** obligatoire (gabarit : doc détaillée).
- **Issue user-originated** : grille de marqueurs ; aucun marqueur agent → présumer user-originated →
  confirmation humaine exigée.

## Hard cap

**Max 3 fermetures par session** sans approbation utilisateur ; au-delà, `[ASK]` au dashboard.

## Bloc Evidence (OBLIGATOIRE)

Toute fermeture cite sa preuve : **PR mergée** (URL + date) · **commit** SHA atteignable depuis
`origin/main` · **user approval** (commentaire + date) · **obsolete** (SHA + grep → 0 hit) ·
**duplicate** (#MMM ouverte, scope identique). **Interdits** : « Resolved by recent improvements »,
« Superseded » sans référence, `[CLAIMED]` d'un agent.

## Fermer n'est pas fermé (#3033, #3225)

Le bot de checklist **rouvre** l'issue ~4 min plus tard si des cases restent décochées — pour les
**deux** chemins de fermeture :

1. **Cocher les cases AVANT** — avant le `gh issue close` **et** avant le merge de la PR qui porte
   `Closes #NNN`.
2. **Relire l'état ≥ 5 min APRÈS** : `gh issue view N --json state,closedAt`.
3. Ne citer la fermeture dans un `[DONE]`, un bilan ou un décompte **qu'après** cette relecture.

## Interdictions

Jamais « not planned » pour contourner le bot · jamais fermer sur un CLAIM sans RESULT · jamais
batch-close sans lire chaque issue · jamais de commentaire générique copié-collé.

## « won't fix » / « not planned »

**Uniquement** le coordinateur interactif avec approbation utilisateur, ou l'utilisateur directement.
