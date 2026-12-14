# Agent Claim Discipline — No Unverified Success

**Version:** 3.3.0 (#5039 passe 3 : commandes déportées)
**Issues :** #1605, #1666, #1798, #3407, #3676, #4114, #4221, #5109

---

## Regle Absolue

**Un agent ne peut PAS declarer un travail termine en citant un artefact git sans que cet artefact soit verifiable a l'instant du rapport.**

## Pre-Claim Discipline (#1786)

**Avant de coder** sur un issue référencé dans un dispatch :

1. **Verifier PR concurrente — dans les DEUX depots** : `gh pr list --state open` sur chacun, titre filtré par **frontiere de mot** `#NNN([^0-9]|$)` (jamais `\b`) — une PR dans l'un des deux = **STOP** (commande : doc détaillée).
2. **Verifier et poser le verrou SUR L'ISSUE** (ADR 017) : `python scripts/github/check_issue_claim.py NNN` (exit 1 = une AUTRE lane tient un claim actif), puis `--claim "intention en une ligne"`. Le check precede l'**edition** ; le `createdAt` serveur fait foi (modes/codes : doc détaillée).
   **Volet (#5109)** : `--volet <slug>` scope le claim d'un volet — clé `<issue>#<volet>`.
3. **Narration dashboard (bienvenue, non autoritaire)** : le récit de cycle reste sur le dashboard ; le **registre de verrous** est le commentaire d'issue.
4. **Tie-break (HARD)** : un claim-issue **prime sur un claim-dashboard, même antérieur** — un seul locus fait foi.
5. **Si conflit** : STOP, demander coordinateur arbitrage. Le premier `[CLAIMED]` **sur l'issue** (createdAt serveur) prime.
6. **Levier du verrou** : `--release` ou commentaire `[DONE] <lane>` quand la PR atterrit — sous la MÊME identité que la pose (#4114).

## Pre-Delivery Discipline (#3224) — le claim garde le DEPART, pas la LIVRAISON

**Avant `gh pr create`**, relire le dashboard workspace FRAIS et re-checker l'issue : un `[STOP]`, un `[BLOCKED]` ou un arbitrage contraire posté **depuis ton claim**, une PR ou un claim concurrent apparu depuis (les deux dépôts, frontière de mot) = **STOP**, poster `[ASK]` et attendre. **La lecture au depart n'est pas une lecture a la livraison.** Worktree existant (#4221) : relire le claim de l'issue qu'il porte — claim d'une autre lane, ou absent de ton contexte (session jumelle), = ne pas écrire, `[ASK]`.

## Discipline requise — Pour l'agent qui rapporte

**Avant** de poster `[DONE]`/`[RESULT]` avec un artefact, vérifier à l'instant du rapport : commit (`git cat-file -e <SHA> && git branch --contains <SHA>`), push (`git ls-remote origin <BRANCH>` non vide), PR (`gh pr view <N> --json state,url`), tests (sortie vitest visible). Sinon NE PAS citer l'artefact.

## Pour l'agent qui recoit/relaie

Coordinateur, trieur, meta-analyste : ne JAMAIS traiter un artefact cite comme acquis sans verification — qui fait quoi : doc détaillée.
**Principe condense** : *"Pas de SHA sans `git cat-file -e`. Pas de PR sans URL 200. Pas de `[DONE]` sur une promesse."*
