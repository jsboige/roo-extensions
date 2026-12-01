# Intercom protocol detailed

Document de détail de la couche dépôt (roo-extensions). Document on-demand : il n'est pas auto-chargé.


---

> Passages retirés de `.claude/rules/intercom-protocol.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

Au-dela de 92 %, depuis #4527 (04/11), la passe de condensation tourne **detachee** : l'appel repond des que le message est persiste. En `CONDENSE_DETACHED=0`, le meme appel paie en plus une passe LLM entiere (facteur **~75x** mesure ; un seul agent paie a la fois, #2818/#2464) — c'est une **marge, pas un bug**. **Mesures completes, mecanisme WRITE-FIRST, A/B :** [`intercom-append-timeout.md`](../../docs/harness/reference/intercom-append-timeout.md)
---

---

> Passages retirés de `.claude/rules/intercom-protocol.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

Au-dela de 92 %, depuis #4527 (04/11), la passe de condensation tourne **detachee** : l'appel repond des que le message est persiste. En `CONDENSE_DETACHED=0`, le meme appel paie en plus une passe LLM entiere (facteur **~75x** mesure ; un seul agent paie a la fois, #2818/#2464) — c'est une **marge, pas un bug**. **Mesures completes, mecanisme WRITE-FIRST, A/B :** [`intercom-append-timeout.md`](../../docs/harness/reference/intercom-append-timeout.md)
---

---

> Passages retirés de `.claude/rules/intercom-protocol.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

Au-dela de 92 %, depuis #4527 (04/11), la passe de condensation tourne **detachee** : l'appel repond des que le message est persiste. En `CONDENSE_DETACHED=0`, le meme appel paie en plus une passe LLM entiere (facteur **~75x** mesure ; un seul agent paie a la fois, #2818/#2464) — c'est une **marge, pas un bug**. **Mesures completes, mecanisme WRITE-FIRST, A/B :** [`intercom-append-timeout.md`](../../docs/harness/reference/intercom-append-timeout.md)
---

---

> Passages retirés de `.claude/rules/intercom-protocol.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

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

