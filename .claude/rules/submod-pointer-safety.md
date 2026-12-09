# Submodule Pointer Safety

**Version :** 2.5.0 (amincissement #5039) · **Issues :** #2089 (incident 2026-05-11), #3454, #3056, #4098
**Détail (procédure multi-submodules, incidents, cas légitimes) :** [submod-pointer-safety-procedure.md](../../docs/harness/reference/submod-pointer-safety-procedure.md)

---

## Règle absolue

**Avant tout commit modifiant un pointeur submodule** (`mcps/internal`, `mcps/external/win-cli/server`,
`roo-code`) : **asserter que l'instrument vise le bon dépôt**, `git fetch` le submodule, puis vérifier
que la SHA cible est atteignable depuis son upstream (`merge-base --is-ancestor`). Non atteignable →
**STOP** : pousser d'abord le commit submod, ou `reset --hard origin/main`. Un pointeur orphelin casse
`git pull` **sur toute la flotte** (`upload-pack: not our ref`) ; ni le worker schedulé ni la CI ne le couvrent.

## L'invariant s'étend au PUSH (#4098)

**Avant `git push origin <branche>` du parent** : chaque gitlink modifié depuis `origin/main` doit être
atteignable depuis une branche remote du submodule — `main` comme branche **worker**.
```bash
python scripts/git/check_gitlinks_pushed.py <branche>   # exit 1 = ORPHAN, STOP
```
Rémédiation : pousser le submodule d'abord (branche + PR), le parent ensuite.

## Garde 0 — le BON dépôt avant toute lecture `git -C` (#3454)

Un submodule non peuplé est un répertoire **vide** : `git -C <submod> …` remonte au **parent** et
répond en son nom. Vérifier le mécanisme d'abord :
```bash
[ "$(git -C <submod> rev-parse --show-toplevel)" != "$(git rev-parse --show-toplevel)" ] \
  || { echo "git -C a remonté au PARENT (submodule non peuplé) — STOP"; exit 1; }
```
Rattrapage de second ordre : **lire le sujet** de la SHA avec `git -C <submod> log -1 --format=%s "$SHA"` ;
un commit du parent signale le mauvais dépôt.

## SHA complète à 40 caractères, jamais une abréviation (#3056)

Ne jamais recopier ni reconstituer une SHA : la lire en entier dans une variable, comparer la valeur
**écrite** à la valeur **voulue** sur les 40 caractères.

## Les trois pièges

- `git submodule update --init --recursive` puis `git add` → pointeur arbitraire.
- « Résoudre le conflit submod » par `checkout --theirs` / `checkout HEAD --` sans regarder la cible.
- Bumper le pointeur parent **avant** merge de la PR submod ([`pr-mandatory.md`](pr-mandatory.md)).
