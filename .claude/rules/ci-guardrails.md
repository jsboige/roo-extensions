# Garde-Fous CI - Prevention des Regressions

**Version :** 3.2.0 (amincissement #5039) · **Détail (surfaces des gates, règles Roo, troncature) :** [ci-guardrails-detailed.md](../../docs/harness/reference/ci-guardrails-detailed.md)

---

## Règle absolue

**AVANT de pousser dans `mcps/internal`, valider build + tests CI.** **Tout push, racine incluse,
passe les gates CI `secret-scan` + `doc-tree-drift`.**

```powershell
powershell -ExecutionPolicy Bypass -File scripts\mcp\validate-before-push.ps1          # complet
powershell -ExecutionPolicy Bypass -File scripts\mcp\validate-before-push.ps1 -Quick   # doc-only
```

Depuis la racine (#3009) : `npm run test:mcp`. **Ne jamais lancer `npx vitest run` depuis la racine** — un
garde `vitest.config.ts` y limite la découverte aux tests root-level ; `test:mcp` délègue au
sous-répertoire du submodule. **Échec → NE PAS POUSSER** : corriger, revalider, pousser seulement
quand tout passe.

| Config Vitest | Usage |
|---|---|
| `vitest.config.ts` | local (dev) |
| `vitest.config.ci.ts` | CI (exclut des tests déclarés — `CI-EXCLUSIONS-CENSUS.md`) |

Nouveaux tests : vérifier avec `--config vitest.config.ci.ts`.

## Gates racine (#3685)

- **Le point d'application = la CI** : le pre-commit local est opt-in par machine ; son absence ne
  vaut pas absence de gate.
- **Secret-scan CI rouge = vrai finding** (generic-api-key, entropy), jamais un flake ni un
  `--no-verify` → incident `security.md`.
- **Jamais bumper `GITLEAKS_VERSION` seul** : 3 surfaces à re-pingler ensemble (version workflow +
  SHA256 depuis `gitleaks_<v>_checksums.txt` + `rev` du pre-commit) — la parité est assertée par le
  drift-scan.
- **Toucher `CLAUDE.md`** → le drift-scan le garde : lancer
  `scripts/testing/unit/doc-tree-drift-scan.Tests.ps1` localement avant le push.

**Claude :** toujours valider avant push. **Orchestrateurs :** ne pas toucher au submodule.
