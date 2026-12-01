# Validation detailed

Document de détail de la couche dépôt (roo-extensions). Document on-demand : il n'est pas auto-chargé.


---

> Passages retirés de `.claude/rules/validation.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

### Erreur type
Creer un nouvel outil MAIS laisser les anciens dans le barrel export → compte augmente au lieu de baisser.
**Solution :** Toujours retirer les anciens ET ajouter le nouveau.
**Pourquoi :** Agents ajoutent regulierement des features non demandees (43% context explosion sur coverage tasks, #2083). Chaque abstraction non necessaire est du code a maintenir qui n'a pas ete demande.
