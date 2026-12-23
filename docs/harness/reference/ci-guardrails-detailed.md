# Ci guardrails detailed

Document de détail de la couche dépôt (roo-extensions). Document on-demand : il n'est pas auto-chargé.


---

> Passages retirés de `.claude/rules/ci-guardrails.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

| `vitest.config.ci.ts` | CI (exclut 8 fichiers de tests déclarés — recensement courant : `mcps/internal/servers/roo-state-manager/docs/CI-EXCLUSIONS-CENSUS.md`) |
Le depot racine porte ses propres gates, independantes du submodule :
| Gate | Surface | Declenchement |
|------|---------|---------------|
| **Secret scan gitleaks** | `.github/workflows/secret-scan.yml` | Chaque push `main` + PR — binaire epingle `GITLEAKS_VERSION` + SHA256, config `.gitleaks.toml` a la racine |
| **Pre-commit local (opt-in)** | `.pre-commit-config.yaml` | `pip install pre-commit && pre-commit install` — MEME hook gitleaks, meme `rev` |
| **Doc-tree drift** | `scripts/docs/scan-doc-tree-drift.ps1` + suite Pester | Garde CLAUDE.md (decomptes #3321, liens, chemins backtick) + **parite gitleaks** ; cron CI quotidien sur main (fixtures qui pourrent sans push) |
Ce que l'agent doit savoir :
- Inventaire complet des gates et lessons CoursIA : `docs/harness/reports/coursia-gates-inventory-2026-09-16.md`.
---
**Historique versions completes :** Git history avant 2026-04-05

---

> Passages retirés de `.claude/rules/ci-guardrails.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

Le depot racine porte ses propres gates, independantes du submodule : secret-scan gitleaks (chaque push `main` + PR), pre-commit local opt-in, doc-tree drift (`scripts/docs/scan-doc-tree-drift.ps1` + suite Pester, cron CI quotidien). Détail des surfaces et déclenchements : [ci-guardrails-detailed.md](../../docs/harness/reference/ci-guardrails-detailed.md).
- **Roo -simple :** NE PAS pusher. Valider via win-cli, rapporter au dashboard
- **Roo -complex :** Validation complete avec terminal natif
### `build-and-test` ne tourne que si la PR peut changer son résultat (#5695)

Le job `changes` de `ci.yml` lit la liste des fichiers de la PR. `build-and-test` (Node 20 et 22) tourne si elle
touche `mcps/`, `.gitmodules`, `.github/`, ou l'une des deux règles que la suite lit dans ce dépôt
(`.claude/rules/skepticism-protocol.md`, `.roo/rules/21-skepticism-protocol.md`). Sinon il est `skipped` : la CI du
sous-module a déjà joué la même suite sur le même commit. Un push sur `main`, le run quotidien et un lancement manuel
jouent toujours tout ; une liste illisible aussi.

- **Un test du sous-module qui se met à lire un autre fichier de ce dépôt** : ajouter ce fichier au `case` du job
  `changes`. Pour les retrouver, comparer les tests passés ici et dans la CI du sous-module sur le même commit.
- **Un job ajouté à `ci.yml`** se déclare aussi dans `Get-MergeGateVerdict`
  (`scripts/common/gh-pull-requests.ps1`), sinon `pr-review-and-merge.ps1` ne le lit pas ; un test compare les deux listes.

### Scheduler — Troncation Output (#827)
Sortie Vitest peut atteindre ~600K chars. **OBLIGATOIRE :**
```powershell
npx vitest run 2>&1 | Select-Object -Last 30
```
`--reporter=compact` N'EXISTE PAS. Seule methode : `Select-Object -Last 30`.

---

> Passages retirés de `.claude/rules/ci-guardrails.md` le 2026-12-01 (rx#5039, passe 3), conservés ici verbatim : récits, mesures et explications. La règle en vigueur est le fichier de règle.

Ou directement :
```bash
cd mcps/internal/servers/roo-state-manager && npm run build && npx vitest run --config vitest.config.ci.ts
```

