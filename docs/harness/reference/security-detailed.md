# Security detailed

Document de détail de la couche dépôt (roo-extensions). Document on-demand : il n'est pas auto-chargé.


---

> Passages retirés de `.claude/rules/security.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

Contrepoint automatise (#3685) : gitleaks scanne chaque push en CI (secret-scan.yml) — le geste manuel ci-dessus reste le premier filtre, la CI est le filet. Voir `ci-guardrails.md` § Gates racine.
---

---

> Passages retirés de `.claude/rules/security.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

- `.env`, `.env.*` (variables d'environnement avec cles)
- `~/.claude.json` (config MCP avec potentiels tokens)
- `credentials.json`, `*.key`, `*.pem`
- Tout fichier contenant `API_KEY`, `SECRET`, `TOKEN`, `PASSWORD`
