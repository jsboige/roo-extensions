# Procédure de retrait d'un secret publié sur un dashboard RooSync

**Version:** 1.3.0
**Origine:** #3584 — fuite du 11/09/2026 (clé embeddings, 64 hex nus, publiée sur le dashboard global à 09:48Z)
**Portée:** tout siège découvrant un secret publié sur un dashboard (`global`/`machine`/`workspace`) ou dans un DM RooSync.

---

## 0. Principe

Le garde #1144 (submod) masque **à l'écriture** (`writeDashboardFile`) ; le volet rétention
masque **à la condensation** (prompts LLM, archives, intercom réécrit) et couvre les copies
d'archives directes. Ces gardes ferment l'avenir — le **retrait d'un secret déjà publié**
reste une procédure opérateur, exécutée à la demande.

Règle d'or (consigne de lane du 11/09, toujours valable) : on publie
`{endpoint exact, sha8 attendu, sha8 observé}` — **jamais une valeur**, même « pour vérifier ».

## 1. Inventaire des copies d'un secret publié

| # | Copie | Localisation | Retrait |
|---|-------|--------------|---------|
| 1 | Dashboard vivant | `$ROOSYNC_SHARED_PATH/dashboards/<key>.md` | **`action:"scrub"`** — automatique |
| 2 | Miroir PostgreSQL | PG (upsert sync à chaque écriture) | **`scrub`** réécrit le miroir via le dual-write |
| 3 | Archive de condensation (succès) | `dashboards/archive/<key>-<ts>.md` | manuel (§3.3) |
| 4 | Archive fallback (`-fallback.md`) | idem | manuel |
| 5 | Archives pre-delete / wt-cleanup / pre-merge | idem | manuel |
| 6 | Tâche synthétique + index Qdrant | stockage Roo local `tasks/_cond-*` + collection Qdrant | purge d'index (§3.4, cf. #2783) |
| 7 | Résumé LLM (`CONDENSATION-SUMMARY`) | message système du dashboard vivant | `scrub` le masque comme tout message ; sinon régénéré à la condensation suivante |
| 8 | Transit provider LLM (prompts) | vLLM local / fallback cloud | **non retirable** — c'est précisément ce que le masquage pré-LLM (volet rétention) empêche pour l'avenir |
| 9 | Miroirs DriveFS des autres sièges | caches locaux de G: | rien à faire — la réécriture du fichier G: se propage |
| 10 | DM RooSync (`roosync_messages`) | store messages GDrive + PG | pas d'équivalent scrub — geste manuel + rotation |
| 11 | Transcriptions indexées (Qdrant) | durable, requêtable via `roosync_search` | masquage **de forme** à l'indexation (#2783, `EmbeddingValidator.sanitizePayload`) — **une valeur nue, sans nom de variable, n'est PAS couverte** par cette couche : purge explicite requise, cf. §3.4 |
| 12 | Traces locales (fichiers, journaux, transcripts de sessions fermées) | disque du siège | caviardage en place par `scripts/security/redact-local-traces.py` (#5156, décision user 06/12 : masquer, ni supprimer ni chiffrer) — extension #5917 : essai à blanc sur copie (`--rehearse`), sauvegarde vérifiée avant la première écriture (`--backup-dir`, retablissement d'un fichier mal caviardé), formes échappées d'un JSON — cf. [redact-local-traces.md](redact-local-traces.md) |

> **Note d'inventaire.** La ligne 6 et la ligne 11 désignent des **mêmes points Qdrant** vus
> sous deux angles (tâche synthétique issue de la condensation vs transcription conversationnelle
> générale). La ligne 6 est ce que la condensation dépose ; la ligne 11 est ce que les sessions
> qui lisent le dashboard ingèrent dans leur transcript puis envoient à l'indexation sémantique.
> Les deux copies subissent le masquage de forme — aucune des deux ne couvre une valeur nue
> publiée sur l'intercom sans son nom de variable (cas fondateur de cette procédure).

## 2. Détection d'une empreinte vs d'une valeur

- Une **empreinte** (8 hex, `sha256(valeur)[:8]`) n'est PAS un secret — sa publication est le protocole.
- Une **valeur** (64 hex nus, `sk-…`, `ghp_…`, `Bearer …`, `NAME=VALUE`) l'est. Contrôle :
  `sha256(<chaîne publiée>)[:8]` == empreinte quorum annoncée → c'est la clé elle-même (cas #3584).

## 3. Procédure de retrait

### 3.1 Fenêtre courte (avant condensation — minutes à heures)

> **Précondition — vérifier que `scrub` est exposé dans la session courante.** L'action
> `scrub` arrive par le submodule `mcps/internal`. Un outil MCP n'existe dans une session
> que si le serveur qui la sert a été **rebuildé puis redémarré**. La commande de cette
> section sera **rejetée au schéma** tant que le siège n'a pas reçu le bump submod
> correspondant (#3590 : `9314c9ae → 5511f0d1`, soit le commit `fix(dashboard): masquer
> les secrets au-dela de l'ecriture (#3584) (#1148)`). Vérifier l'exposition avant de
> compter sur l'étape 1.
>
> **Si `scrub` n'est pas dans l'enum des actions disponibles :** ne **pas** attendre le
> rebuild avant d'agir. Replier sur le **retrait manuel** du message fautif (édition de
> l'entrée intercom, cf. §3.3 pour la mécanique d'édition), qui ne dépend d'aucune
> version. Une fois le rebuild + restart effectués, revenir à §3.1 pour le miroir PG.
>
> Ce repli est **écrit** et non déduit : sous urgence, un opérateur qui rencontre un
> refus d'outil n'improvise pas un contournement, il s'arrête.

1. **Scrub depuis un siège détenteur** — le masquage par valeur exige que `process.env` du
   siège exécutant contienne la valeur (cf. `utils/secret-redaction.ts`) :

   ```
   roosync_dashboard(action: "scrub", type: "global")   // ou machine/workspace
   ```

   Relit le dashboard vivant, masque status + messages, réécrit fichier **et** miroir PG
   (mêmes verrous que `write`). Idempotent. Ne couvre PAS les archives.

2. Vérifier par relecture (`action:"read"`) que la valeur a disparu.

### 3.2 Fenêtre longue (après condensation)

La condensation a archivé le message et/ou produit un résumé :

1. Exécuter §3.1 d'abord (le dashboard vivant garde le message tant que le seuil 92 % n'est pas franchi).
2. Passer à §3.3.

### 3.3 Archives (manuel, geste opérateur G:)

1. Lister : `roosync_dashboard(action:"read_archive", type:…, maxChars:0)` (sans `maxChars:0`, seules
   les archives les plus récentes sont listées) ou filesystem
   `$ROOSYNC_SHARED_PATH/dashboards/archive/`.
2. Le grep de l'**empreinte** ne trouve pas une valeur nue : chercher par la valeur elle-même
   (localement connue) — jamais en la republiant.
3. Supprimer ou éditer le fichier d'archive fautif. La suppression se propage aux autres
   sièges via DriveFS. Le retrait d'archive est **irréversible** : ne le faire que pour un
   secret confirmé.

### 3.4 Index Qdrant / tâches synthétiques

Si le message est passé par un fallback de condensation antérieur au volet rétention, il a pu
être indexé verbatim (tâche `_cond-*`). Purger comme #2783 : `roosync_indexing` (garbage_scan /
cleanup ciblés), puis vérification par `roosync_search` que la valeur n'est plus retrouvée.

> **Trou de couverture au cas fondateur — la question qui tranche.** Le masquage Qdrant
> (`EmbeddingValidator.sanitizePayload`, cf. ligne 11 du §1) couvre la couche **forme
> seule** (`redactSecrets`). La couche *valeur connue* (`redactKnownSecretValues`, celle
> que le volet rétention câble dans la condensation) n'y est pas câblée. Conséquence
> vérifiée firsthand : une chaîne de **64 hexadécimaux nus**, sans nom de variable ni
> préfixe `sk-` / `ghp_` / `Bearer` / `NAME=`, traverse les cinq motifs `SECRET_PATTERNS`
> inchangée. Le même secret précédé de `API_KEY=` est attrapé. La différence n'est pas
> la valeur, c'est le contexte qui l'accompagne — et l'intercom est précisément l'endroit
> où ce contexte est absent.
>
> **La question qui tranche :** *le secret a-t-il été publié avec son nom, ou nu ?*
> - Publié **avec son nom** (`API_KEY=<hex-64>`, `Authorization: Bearer …`, `sk-…`,
>   `ghp_…`) : le masquage de forme suffit à l'indexation ; `roosync_search` ne le
>   retrouve pas.
> - Publié **nu** (cas fondateur de cette procédure, 11/09 09:48Z) : le masquage de
>   forme ne suffit pas. **Purge explicite requise** — `roosync_indexing` (garbage_scan
>   / cleanup ciblés) sur les points contenant la chaîne, puis vérification par
>   `roosync_search` qu'elle n'est plus retrouvable.
>
> Ne pas présumer que le masquage Qdrant a fait le travail sur ce second cas — c'est
> l'hypothèse que cette procédure existe pour empêcher.

### 3.5 Rotation

Le retrait ne remplace pas la rotation. Si la valeur a transité vers un provider externe
(fallback cloud) ou un index avant les gardes, la considérer **exposée** — décision
rotation-vs-risque-accepté à l'ayant-cause (lane propriétaire + user), pas au découvreur.

## 4. Qui peut retirer, dans quelle fenêtre

| Fenêtre | Qui | Moyen |
|---------|-----|-------|
| Avant condensation | tout siège détenteur du secret | `scrub` |
| Après condensation | opérateur G: (siège détenteur de préférence, pour grep la valeur) | §3.3 |
| Après indexation | siège avec accès `roosync_indexing` | §3.4 |
| Décision rotation | ayant-cause + user | §3.5 |

Le garde d'écriture journalise tout masquage (`[DASHBOARD-REDACTION]`, nom de variable + compte —
jamais la valeur) : c'est le signal qu'un auteur reçoit que son message a été altéré.

## 5. Prévention (rappel)

- **Jamais de valeur** dans un contenu publié — empreintes uniquement.
- Garde #1144 : masquage à l'écriture (formes auto-descriptives + valeurs connues du process).
- Volet rétention : masquage à l'entrée de condensation (prompts LLM, archives succès/fallback,
  tâche synthétique, intercom réécrit — auto-nettoyage du vivant au cycle suivant).
- Fichiers de rotation : jamais dans le dépôt — `gitignore` ad-hoc (submod #1145) ; corps de PR/
  commentaires via `--body-file`, jamais `--body` inline.

---

**Historique:** fuite fondatrice 11/09 09:48Z (dashboard global) · prévention #1144 (12:05Z) ·
volet rétention/retrait (cette procédure + `scrub`) · amendements 1.1.0 (13/09) : précondition
`scrub` exposée (sinon repli manuel §3.3) ; 11ᵉ ligne d'inventaire Qdrant — le masquage de
forme ne couvre pas une **valeur nue** (cas fondateur), purge explicite §3.4.


---

## 6. Retrait d'un secret publié en DM RooSync (`roosync_messages`)

**Version:** 1.2.1 (#3584)

### 6.1 Prévention à l'écriture (côté serveur MCP) — deux couches

**Couche primaire, LIVE depuis le 14/09 — #1156** (squash `8b2e467e`, MERGED
2026-09-14) : `maskSecretTextForPublication` est câblé à la **boundary
persistence** (`MessageManager.ts`) — unique point de mutation traversé par
les DEUX branches du store (fichiers GDrive et PG-primaire) :

- send : `subject` (L825) + `body` (L826)
- amend : `new_content` (L2125) + `reason` (L2126)

Tout ce qui est persisté (`messages/sent/`, `messages/inbox/`, miroir PG,
indexation) part de ces valeurs masquées. Signal de log :
`[MESSAGES-REDACTION]` (pluriel) — « secret masqué à l'envoi / à
l'amendement (#3584) ».

**Couche secondaire, PROPOSÉE — submod #1164** (router boundary, en review) :
`redactMessageForPublication` dans `tools/roosync/send.ts`, appliquée au
routeur `roosyncSend` AVANT `messageManager.sendMessage` / `amendMessage`.
Defense-in-depth : les valeurs traversent la partie amont (écho d'arguments
au niveau routeur/outil, journalisation intermédiaire) déjà masquées, et la
garde tient si un chemin futur contourne la boundary persistence. Champs
couverts au routeur : `body` (send, reply), `subject` (send), `new_content`
(amend). Signal de log : `[MESSAGE-REDACTION]` (singulier — routeur ; ne pas
confondre avec le pluriel persistence ci-dessus).

Les deux couches appliquent à la chaîne les mêmes détecteurs
(cf. `utils/secret-redaction.ts`) :

1. **Formes auto-descriptives** (`sk-`, `ghp_`, `Bearer`, `API_KEY=`, etc.) — attrape la
   valeur dès qu'elle voyage avec un contexte syntaxique.
2. **Valeurs connues du process** (`createKnownValueMasker`) — attrape la valeur nue SI
   elle est déjà dans `process.env` du siège serveur. Couvre le cas où le caller
   concatène `process.env.MY_KEY` dans le body : le serveur MCP, qui partage l'env,
   attrape la même valeur au passage.

Sans signal de log, l'auteur croirait avoir publié la valeur — c'est la même logique
que `[DASHBOARD-REDACTION]` côté dashboard.

### 6.2 Retrait d'un message déjà publié (fenêtre pré-#1156-par-hôte)

La fenêtre d'exposition est antérieure au déploiement de la couche primaire :
DM émis **avant** que le siège serveur ne serve un build ≥ `8b2e467e` (#1156
appliqué par siège au restart). Après les redémarrages du 16/09, seul po-2026
reste sur un build antérieur (hôte listener mort) — les DM émis depuis tout
autre siège redémarré passent déjà par le masquage à la persistance (la
détection, elle, reste celle des deux détecteurs ci-dessus).

1. **Depuis l'expéditeur (siège détenteur de préférence)** : `action: "amend"` remplace
   `body` (et `subject` pour send) — passer `new_content` masqué manuellement. Limite :
   `amend` n'est possible que si le destinataire n'a pas encore lu ; au-delà, repli.
2. **Depuis l'expéditeur, post-lecture** : pas de retour arrière via l'API ; geste
   opérateur sur le store GDrive (le fichier JSON source sous `messages/sent/<id>.json`).
3. **Depuis le destinataire** : geste symétrique sur `messages/inbox/<id>.json`.
4. **Si la valeur a transité** : considérer comme exposé, rotation (§3.5) — la décision
   est à l'ayant-cause.

### 6.3 Inventaire des copies d'un DM fautif (différent du dashboard)

| # | Copie | Localisation | Retrait |
|---|-------|--------------|---------|
| 1 | Message émis | `messages/sent/<id>.json` (expéditeur) | amend si non-lu, sinon édition manuelle |
| 2 | Message reçu | `messages/inbox/<id>.json` (destinataire) | édition manuelle |
| 3 | Miroir PG | upsert sync à chaque écriture | dépend du dual-write de MessageManager ; après amend/édition manuelle, resync |
| 4 | Transit LLM (transcripts indexés) | Qdrant (transcription conversationnelle) | masquage de forme à l'indexation, sinon purge explicite cf. §3.4 |
| 5 | Pièces jointes | store RooSync (`attachments/<uuid>`) | l'attachement est un fichier ; supprimer le blob + la référence dans le message JSON |
| 6 | Transcripts des agents qui ont lu | fichiers JSONL locaux des sessions (lecture terminal) | non retirable par construction — rotation (§3.5). Depuis #5156 : caviardage en place du fichier une fois la session fermée (`scripts/security/redact-local-traces.py`, ligne 12 de l'inventaire §1) |

### 6.4 Qui peut amender / éditer un DM

| Action | Siège | Pré-condition |
|--------|-------|----------------|
| `amend` | émetteur uniquement | destinataire n'a pas encore lu (#3029 + limite `amendMessage`) |
| Édition manuelle `messages/sent/<id>.json` | émetteur | accès filesystem au store partagé |
| Édition manuelle `messages/inbox/<id>.json` | destinataire | idem |
| Rotation | ayant-cause + user | décision partagée, pas au découvreur |

---

## 7. Livrer une clé d'un siège à un autre (#6040)

Une clé passe par une **pièce jointe** d'un message RooSync, jamais par le corps du message, un
dashboard ou GitHub.

**Expéditeur**

1. Écrire la valeur dans un fichier dont le **nom annonce une clé** : `qdrant-api-key.txt`, `hub.env`,
   `service-token.txt`. Le nom est le seul critère : une clé dans `note.txt` n'est pas protégée.
   Y mettre la valeur seule, **sans retour à la ligne** : l'empreinte rendue au destinataire est celle du
   fichier entier.
2. L'envoyer à la lane qui en a besoin, et à elle seule :

   ```
   roosync_messages(action: "send", to: "<machine>:<workspace>", subject: "…",
     body: "<service, usage, empreinte sha256 — jamais la valeur>",
     attachments: [{ path: "…/qdrant-api-key.txt" }])
   ```

   La pièce vit **7 jours**, puis le message et la pièce sont détruits, même archivés. Plus court :
   `destruct_after: "1d"`. Ne pas demander `auto_destruct` : il est ignoré pour une pièce de clé, car le
   message est marqué lu avant que la pièce soit récupérée.
3. Supprimer le fichier temporaire.

**Destinataire**

1. La récupérer vers un fichier ; sans `targetPath`, l'appel est refusé et rien ne s'affiche :

   ```
   roosync_messages(action: "attachments_get", uuid: "…", targetPath: "<dossier ignoré par git>/…")
   ```

2. Comparer l'empreinte rendue (12 caractères) au début de celle du message, ranger la valeur dans le fichier d'environnement du
   service, puis supprimer le fichier récupéré. Sous Windows il hérite des droits de son dossier.
3. Répondre « installée », avec l'empreinte, puis retirer la pièce sans attendre les sept jours :
   `attachments_delete` efface la copie du store et celle du partage.

**Serveur `roo-state-manager` d'avant le 01/01/2027** (sans jsboige-mcp-servers#2581) : ni durée de vie, ni
refus d'affichage. Passer quand même `targetPath`, et retirer la pièce par `attachments_delete` après
réception.

---

**Amendements:**
- **1.3.0** (01/01/2027, #6040) — section §7 ajoutée : livrer une clé d'un siège à un autre (pièce au nom
  parlant, vie de 7 jours, récupération par `targetPath`).
- **1.2.3** (29/12/2026, #5917) — inventaire §1 ligne 12 (traces locales) : l'organe de caviardage couvre désormais l'**essai à blanc sur copie** (`--rehearse`), la **sauvegarde vérifiée** avant la première écriture (`--backup-dir`, avec retablissement d'un fichier dont la relecture laisse une occurrence) et les **formes échappées d'un JSON** (guillemet, barre oblique inverse, accent). Le périmètre reste **le masquage sur place** : aucun enregistrement, message ni fichier n'est retiré — une ligne de transcript retirée briserait la chaîne de la conversation (purge de transcripts = autre décision).
- **1.2.2** (07/12/2026, #5156) — inventaire §1 ligne 12 (traces locales) et §6.3 ligne 6 :
  organe de caviardage local `scripts/security/redact-local-traces.py` (décision user du
  06/12 — masquer, ni supprimer ni chiffrer) ; aucun autre passage modifié.
- **1.2.1** (17/09/2026, #3584) — §6.1/§6.2 recadrées sur l'état réel de main (reviews #3693) :
  la couche primaire est #1156 (boundary persistence, MERGED 14/09, `8b2e467e`) ; le patch
  routeur `send.ts` (submod #1164, en review) est une couche secondaire defense-in-depth.
  La fenêtre de retrait §6.2 devient pré-#1156-par-hôte (seul po-2026 reste en build
  antérieur au 17/09).
- **1.2.0** (16/09/2026, #3584) — section §6 ajoutée : procédure de retrait des DM déjà
  publiés. La note de cadrage d'origine (« le canal DM RooSync n'était pas couvert par les
  volets précédents ») était inexacte — corrigée en 1.2.1 : #1156 masquait déjà à la
  persistance depuis le 14/09.
