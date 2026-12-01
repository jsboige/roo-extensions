# No deletion without proof detailed

Document de détail de la couche dépôt (roo-extensions). Document on-demand : il n'est pas auto-chargé.


---

> Passages retirés de `.claude/rules/no-deletion-without-proof.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

Suppression d'une tâche planifiée `Claude*` (ou assimilée) : **le nom ne suffit jamais**.
Deux audits (06/10, po-204 + po-203) ont supprimé des lanceurs protégés en se fiant au nom alors
que le `.vbs` embarquait `scripts/scheduling/start-*.ps1`. Avant tout `Unregister-ScheduledTask` /
`schtasks /delete` :
- **`[INSTRUMENT]`** (exit 2) : tâche introuvable au jeton courant, lanceur illisible, **ou lanceur
  lu dont aucune cible script n'a pu être extraite** (contenu opaque : `-EncodedCommand`, chaîne
  `.cmd` sans chemin). « Lisible » n'est pas « compris » : un garde muet ne valide rien
  (« absent » en non-élevé n'est pas une mesure).
généré est couvert sans mise à jour de liste.

---

> Passages retirés de `.claude/rules/no-deletion-without-proof.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

Suppression d'une tâche planifiée `Claude*` (ou assimilé) : **le nom ne suffit jamais**. Avant tout `Unregister-ScheduledTask` / `schtasks /delete` :
- **`[REFUSED:PROTECTED]`** (exit 1) : une cible résolue vit sous `roo-extensions\scripts\scheduling\`
  — les **deux** séparateurs comptent, `\` comme `/` — lanceurs générés par `harden-hidden-tasks.ps1` :
  **ne pas supprimer**.
  (la ligne `Export-ScheduledTask` est imprimée au refus).
- **`[INSTRUMENT]`** (exit 2) : tâche introuvable au jeton courant, lanceur illisible, **ou lanceur lu dont aucune cible script n'a pu être extrait**. « Lisible » n'est pas « compris » : un garde muet ne valide rien (« absent » en non-élevé n'est pas une mesure).
La liste d'exception n'est pas une liste de noms : c'est le **prédicat de charge utile**
(`roo-extensions\scripts\scheduling\`), aligné sur `harden-hidden-tasks.ps1` — un nouveau lanceur
Incidents fondateurs (deux audits du 06/10) : [no-deletion-without-proof-detailed.md](../../docs/harness/reference/no-deletion-without-proof-detailed.md)

---

> Passages retirés de `.claude/rules/no-deletion-without-proof.md` le 2026-12-01 (rx#5039, passe 3), conservés ici verbatim : récits, mesures et explications. La règle en vigueur est le fichier de règle.

**Pourquoi :** Les regressions viennent rarement du code demande — elles viennent des modifications non demandees "en passant". Incident type : context explosion 43% sur coverage tasks (#2083).

### Suppression de fichier
1. Equivalent fonctionnel (fichier/lignes de remplacement)
2. Migration des imports
3. Tests preserves
4. `git grep "old-name"` = zero resultats

### Suppression de fonction
1. `git grep "functionName"` = zero appelants
2. `git log -S "functionName" --since="30 days ago"` — si recent, probablement en cours
3. Verifier registres, dispatch tables, invocations dynamiques

## Prevention chaines circulaires (#815)

A importe B → B supprime ("consolide dans C") → A n'a plus d'importateurs → A supprime.
**Prevention :** Verifier si les importateurs ont ete supprimes recemment (30 jours). Si oui, le code N'EST PAS mort — il a ete debranche.

