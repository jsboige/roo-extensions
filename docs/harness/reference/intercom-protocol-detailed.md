# Intercom protocol detailed

Document de détail de la couche dépôt (roo-extensions). Document on-demand : il n'est pas auto-chargé.

---

> Passages retirés de `.claude/rules/intercom-protocol.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

## Lecture complète OBLIGATOIRE (#2306) — retiré de la règle le 2026-12-15 (#5039 passe 4)

**NE JAMAIS lire uniquement `section: "status"`** : `section: "all"`, ou au minimum
`section: "intercom", intercomLimit: 20`. Le status est une boussole ; les décisions se prennent sur
les messages intercom récents.

> **Depuis #5342 (23/12/2026)**, une lecture markdown sert au plus 8 000 caractères d'intercom, par
> messages entiers, les plus récents d'abord. Les messages non servis sont **listés en tête**, une ligne
> chacun : lire cette liste fait partie de la lecture complète, et ouvrir ceux qui nomment sa lane
> (`messageEnd: n, intercomLimit: 1`, ou `maxChars: 0` pour tout).

## Statuts : les blocages se datent, la réfutation déclasse (#4082) — retiré de la règle le 2026-12-15 (#5039 passe 4)

Toute ligne de blocage du status porte sa date de dernière vérification
(`Verrou X [verifie 05/10 22:53Z]`). Une réfutation postée en intercom **déclasse** la ligne : la
condensation suivante la retire ou la marque `REFUTE <date>`, jamais recopiée telle quelle. Un blocage non daté, ou antérieur à la
dernière réfutation, n'est pas fiable — vérification firsthand avant d'agir.

---

Au-dela de 92 %, depuis #4527 (04/11), la passe de condensation tourne **detachee** : l'appel repond des que le message est persiste. En `CONDENSE_DETACHED=0`, le meme appel paie en plus une passe LLM entiere (facteur **~75x** mesure ; un seul agent paie a la fois, #2818/#2464) — c'est une **marge, pas un bug**. **Mesures completes, mecanisme WRITE-FIRST, A/B :** [`intercom-append-timeout.md`](../../docs/harness/reference/intercom-append-timeout.md)
---
**Mentions v3, crossPost, worktrees auto-detection :** [`docs/harness/reference/intercom-v3-mentions.md`](../../docs/harness/reference/intercom-v3-mentions.md)

---

> Passages retirés de `.claude/rules/intercom-protocol.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

Une ligne de blocage heritee survit aux condensations — le resume LLM regenere depuis le statut existant (3 occurrences <24h, 05-06/10) — et le statut continue de prescrire des actions perimees.
`handleAppend` **ecrit d'abord**, condense ensuite — au timeout le message est *generalement* deja sur disque, mais pas toujours (mesure 02/07/2026 : 3 appends expires, 1 seul ecrit). Ce n'est *ni* « toujours ecrit » *ni* « jamais ecrit ».
Au-delà de 92 %, la passe de condensation tourne **détachée** depuis #4527 : l'appel répond dès que le message est persisté ; une condensation synchrone paierait une passe LLM entière (**marge, pas un bug**) — mesures : [intercom-append-timeout.md](../../docs/harness/reference/intercom-append-timeout.md)
## Dialogue Bidirectionnel
- Debut session : identifier dernier Roo message, ecrire `[ACK]` si necessaire, `[PROPOSAL]` si idle
- Fin session : `[PROPOSAL]` avec suggestions si Roo idle
- **Anti-Silence :** NE JAMAIS laisser 2 cycles Roo `[IDLE]` consecutifs sans `[PROPOSAL]`.
Mentions v3, crossPost, worktrees auto-detection : [intercom-v3-mentions.md](../../docs/harness/reference/intercom-v3-mentions.md) · passages retirés : [intercom-protocol-detailed.md](../../docs/harness/reference/intercom-protocol-detailed.md)

---

> Passages retirés de `.claude/rules/intercom-protocol.md` le 2026-12-01 (rx#5039, passe 3), conservés ici verbatim : récits, mesures et explications. La règle en vigueur est le fichier de règle.

Une ligne de blocage heritee survit aux condensations et le statut continue de prescrire des actions perimees.

`handleAppend` **ecrit d'abord**, condense ensuite — au timeout le message est *generalement* deja sur disque, mais pas toujours (mesure 02/07/2026 : 3 appends expires, 1 seul ecrit).

### Fichier INTERCOM local (DEPRECATED)

`.claude/local/INTERCOM-{MACHINE}.md` — UNIQUEMENT si MCP dashboard echoue.

---

> Passages retirés de `.claude/rules/intercom-protocol.md` le 2026-12-03 (#5039, second passage), conservés ici verbatim. La règle en vigueur est le fichier de règle.

**En-tête d'origine (historique de version)** : `**Version:** 3.6.0 (blocages de statut datés + déclassement à la réfutation, #4082)` · `**MAJ:** 2026-10-20`.

Phrases retirées telles quelles :

- « La section status est un snapshot statique qui peut etre perime. »
- « Auto-condensation preemptive a 92% (~46 KB) — l'action `condense` est retiree du schema, aucune intervention manuelle necessaire. »
- « … sur un canal que sept machines lisent. »
- « depuis #4527 » et son pointeur « mesures : [intercom-append-timeout.md](…) » — le mécanisme complet (WRITE-FIRST, `CONDENSE_DETACHED=0`, facteur ~75x, #2818/#2464) est déjà consigné intégralement plus haut dans ce document.

**Défaut de forme corrigé dans le même passage** : le bloc `rx#5039` du premier passage était présent **quatre fois à l'identique** dans ce fichier (script d'append non idempotent, le test « déjà appliqué » ne voyait pas sa propre ancre). Trois copies retirées ; une seule conservée, contenu inchangé — aucun passage n'est perdu.
