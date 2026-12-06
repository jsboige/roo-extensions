# Création d'issues — rattachement au Project #67

**Version:** 2.1.0 (2026-12-06 — gating d'ouverture retiré : décision user du 06/12, issues de constat sans demander)
**Issue :** #1835

---

## Règle absolue

**Toute issue créée doit se retrouver dans le Project #67** (`PVT_kwHOADA1Xc4BLw3w`).

**C'est automatique** : `.github/workflows/sync-project.yml` rattache les issues et PRs à
l'ouverture, et réconcilie chaque jour les orphelines (cron 06:17 UTC). **Ne pas rattacher à la
main par défaut** — le faire seulement quand on a constaté que l'automatisation a échoué.

---

**Workflow, secret `PROJECT_TOKEN`, scopes, réconciliation manuelle, Field IDs, widget orphelines :**
[`docs/harness/reference/project-67-automation.md`](../../docs/harness/reference/project-67-automation.md)
