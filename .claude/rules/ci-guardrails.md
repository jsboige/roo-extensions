# Garde-Fous CI - Prevention des Regressions

**Version:** 3.1.0 (gates racine #3685 — phase 3 livrable 1 Epic #3111)
**MAJ:** 2026-10-17

---

## Regle Absolue

**AVANT de pousser dans `mcps/internal`, VALIDER build + tests CI.**
**TOUT push (racine incluse) passe les gates CI secret-scan + doc-tree-drift (§ Gates racine).**

### Validation

```powershell

# Complete
powershell -ExecutionPolicy Bypass -File scripts\mcp\validate-before-push.ps1

# Rapide (doc-only)
powershell -ExecutionPolicy Bypass -File scripts\mcp\validate-before-push.ps1 -Quick
```

Raccourci depuis la racine du depot (#3009) :
```bash
npm run test:mcp
```
**NE JAMAIS lancer `npx vitest run` depuis la racine du depot** — un garde `vitest.config.ts` root limite la decouverte aux tests root-level uniquement, et `test:mcp` delegue au sous-repertoire du submodule.

**Si echec :** NE PAS POUSSER. Corriger, revalider, pousser SEULEMENT quand tout passe.

### Deux configs Vitest

| Config | Usage |
|--------|-------|
| `vitest.config.ts` | Local (dev) |
| `vitest.config.ci.ts` | CI (exclut des tests déclarés — recensement : `mcps/internal/servers/roo-state-manager/docs/CI-EXCLUSIONS-CENSUS.md`) |

Nouveaux tests : verifier avec `--config vitest.config.ci.ts`.

### Gates racine (#3685, 16/09 — adaptes de CoursIA)

- **Le point d'application = la CI.** Le pre-commit local est opt-in par machine (Python requis) — son ABSENCE locale ne signifie aucune absence de gate : secret-scan tourne sur le push.
- **Un secret-scan CI rouge est un vrai finding** (generic-api-key, entropy), pas un flake → incident `security.md`, jamais un `--no-verify`.
- **JAMAIS bumper `GITLEAKS_VERSION` seul** : 3 surfaces a re-pingler ensemble (version workflow + SHA256 depuis `gitleaks_<v>_checksums.txt` + `rev` du pre-commit) — la parite est assertee mecaniquement par le drift-scan.
- **Toucher `CLAUDE.md`** → le drift-scan le garde : lancer `scripts/testing/unit/doc-tree-drift-scan.Tests.ps1` localement avant le push.

### Agents

- **Claude :** TOUJOURS valider avant push
- **Orchestrateurs :** NE PAS toucher au submodule

Surfaces des gates, règles Roo, tronccation de sortie : [ci-guardrails-detailed.md](../../docs/harness/reference/ci-guardrails-detailed.md)
