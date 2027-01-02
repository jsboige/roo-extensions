# Environnement dégradé — escalade immédiate, sonnerie à 2 cycles

**Version :** 1.3.0 · **Issue :** #4517 · #4746 · #5444 · #5235 · #5134 · **MAJ :** 2026-12-25
**Source canonique :** ce fichier. Déployé flotte (tous workspaces) par
`.claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules`.

---

## Incident fondateur (po-2025 `CoursIA`, 01 → 03/11/2026)

Pendant deux jours, une lane a contourné un MCP qu'elle croyait mort
(`jupyter-papermill`) et a présenté son travail comme normal. Le 03/11, la sonde
de siège rend **6 LIVE, 0 DEAD** ; `jupyter-papermill` répondait en **1,18 s**
avec ses 25 outils. **Le serveur n'était pas cassé : la lane ne l'avait jamais
vérifié.**

Verbatim user (2026-11-03) :

> « Attention c'est un manquement grave au stop&repair obligatoire. Vous ne devez
> pas travailler avec des environnements dégradés, tu aurais dû escalader
> immédiatement et réclamer réparation en instruisant les autres agents de me
> prévenir si je n'arrivais pas dans les temps entre 2 cycles. Pas de workaround
> consacré. »

La règle « réparer, jamais contourner » existait déjà. Elle n'a pas mordu parce
que **rien ne bornait le temps** qu'une lane peut passer dans un environnement
dégradé **en silence** : « escalader » restait une intention portée par la
mémoire de l'agent qui l'avait posée.

---

## La règle

1. **Escalade immédiate.** Un environnement dégradé — MCP absent ou muet, kernel
   manquant, service indisponible, sonde incapable de mesurer — s'escalade
   **avant** toute tentative de contournement. « Le temps de voir » n'est pas un
   état : c'est déjà le contournement.

2. **L'échéance est dérivée, jamais déclarée.** Le post `[DEGRADED]` sur le
   dashboard `workspace` suffit ; le mécanisme calcule l'échéance
   (`posté + 2 cycles`). Un agent sous pression n'a rien à calculer, et rien à
   se rappeler.

3. **Les autres agents sont instruits explicitement.** Toute lane qui exécute
   l'organe (voir ci-dessous) pendant son cycle voit l'échéance et **alerte le
   user** quand elle est dépassée. L'instruction vit dans le mécanisme, pas dans
   le post de la lane défaillante.

4. **Aucun workaround ne se consacre.** Une sortie produite pendant la panne ne
   se rapporte pas comme un résultat normal : elle se rapporte **dégradée, avec
   la panne**. C'est la règle SOTA/Stop&Repair appliquée au cas « mon outil est
   absent », et pas seulement « l'outil a produit moins bien ».

5. **Seul `[REPAIRED]` ferme une escalade.** Un `[DONE]` ne la ferme pas — sinon
   le cycle normal consacre précisément la sortie dégradée que le mandat
   interdit. Le `[REPAIRED]` doit venir de la **même lane** ; le `[REPAIRED]`
   d'une autre lane ne ferme rien.
   **Nommer l'escalade quand la lane en a plusieurs** (#4746) : sans portée, un
   `[REPAIRED]` ferme **toutes** les escalades antérieures de la lane ; pour
   n'en fermer qu'une, ajouter une ligne dédiée `scope: <messageId | #NNNN |
   HH:MMZ>` (ou `portée:`) — la prose ne compte jamais. La même portée écrite
   juste derrière le jeton est lue aussi (#5874, détail plus bas).

`[DEGRADED]` ≠ `[BLOCKED]` : bloqué = j'attends quelqu'un d'autre ; dégradé =
**mon** environnement est cassé et je ne produis plus de résultat normal.

---

## L'organe : `scripts/diagnostic/check-degraded-escalations.py`

```bash
python scripts/diagnostic/check-degraded-escalations.py                # commande canonique : store PG, bearer lu automatiquement ; --author <machine:workspace> signe la passe et sa sonnerie
python scripts/diagnostic/check-degraded-escalations.py --author myia-po-2028:roo-extensions   # lane qui fait la passe ET signe la sonnerie ; jamais déduite du répertoire courant (#5232)
python scripts/diagnostic/check-degraded-escalations.py --json
python scripts/diagnostic/check-degraded-escalations.py --ring         # sonnerie ASK-USER sur le global — tout siège équipé du bearer, une seule entrée par lot et par jour
python scripts/diagnostic/check-degraded-escalations.py --force        # passe neuve malgré une passe du siège vieille de moins de 24 h (#5232 seat-pass)
python scripts/diagnostic/check-degraded-escalations.py --dashboard-file <copie.md>   # rejeu forensic
python scripts/diagnostic/check-degraded-escalations.py --env-file <chemin>   # autre fichier CLE=valeur (vide = aucun)
python scripts/diagnostic/check-degraded-escalations.py --selftest
```

### Comment lancer l'organe (#5235, #5134)

**Depuis la racine d'un checkout roo-extensions.** Les commandes ci-dessus sont
**relatives** : lancées depuis un autre répertoire, l'organe n'est pas trouvé.
Ce n'est ni un `0` ni un `2` de silence — c'est **fichier introuvable =
mauvais répertoire**, et la lane doit le dire au lieu de conclure.

**En arrière-plan, sortie dans un fichier, sans tube.** Une passe saine dure
plusieurs minutes — jusqu'à son **plafond mural de 3600 s** — et une borne
extérieure plus courte la tue : le résultat est **indistinguable d'une panne**
(#5134, mesures du 05/12 : une passe de **305 s** mesurée, trois sièges ont
rapporté « lent / instable / 180 s sans verdict » ; en premier plan, `| tail -40`
a atteint la borne de l'outil **sans rien rendre** — le tube bufferise jusqu'à
la fin). La forme :

- **en arrière-plan** — jamais au premier plan d'un tour ;
- **délai ≥ 3 600 000 ms** — jamais une borne plus courte que le plafond de
  l'organe ;
- **sortie dans un fichier nommé** (`> <fichier>`), relue **depuis ce fichier**
  ensuite ;
- **sans tube** (`| head`, `| tail`) : le tube bufferise, l'écran reste muet
  pendant toute la passe et la troncature masque la ligne de verdict.

| Exit | Sens | Ce que fait l'automate |
|---|---|---|
| `0` | aucune escalade `[DEGRADED]` dans la fenêtre lue | rien |
| `3` | escalade(s) ouverte(s), échéance non dépassée | rien — mais ce n'est **pas** « tout va bien » |
| `2` | au moins une échéance dépassée sans `[REPAIRED]` — y compris sonnerie dédoublonnée (même lot, même jour UTC) ou mutée (lanes déjà sonnées dans la tranche, #4896 ; ou résumé du rangé à part déjà sonné, #5041) : la ligne `ring:` sur stderr nomme le cas ; sur source dégradée, la sortie reste `1` (suivi #5021) | **sonner le user** |
| `1` | erreur d'instrument (illisible, miroir gelé, **mesure dégradée**), ou `--ring` demandé et non parti | réparer l'instrument, ne pas conclure |
| `4` | une autre passe du **même siège** tient le verrou mono-observateur (#5019) | relire la trace du porteur ; **rien n'a été mesuré** ce cycle — jamais un `0` sain |

**#5019 — verrou mono-observateur par siège.** Mesure fondatrice (po-2023,
30/11 00:04Z) : quatre passes du même siège vivaient en même temps sur le même
magasin partagé — travail fait quatre fois, charge ×4, et jusqu'à quatre
verdicts différents à la même minute dont aucun ne faisait foi. La règle « une
condition asynchrone a **un seul** observateur » existait ; le mécanisme, lui,
vivait dans le scratch privé d'une lane (hors dépôt, sans connaissance du
porteur). Le verrou vit maintenant **dans l'organe**, versionné et testé
(`scripts/testing/python/test_degraded_escalations_lock.py`) : un fichier par
siège sous `~/.roo-state-manager/locks/` (`$ORGAN_LOCK_DIR` pour le déplacer),
libération par jeton (on ne supprime que SON verrou), vol atomique d'un bail
expiré (`os.replace`), bail par défaut de 2 h — au-dessus du plafond mural de
la passe d'archives (3600 s) et sous un cycle de 12 h, donc un porteur
mort ne rend pas l'échéance muette au-delà d'un cycle et une passe lente mais
vivante n'est pas volée en vol.
La passe écartée sort en **`4`** (busy), jamais `0`, et imprime la trace du
porteur (pid, siège, début, âge, `--ring`, interpréteur) — le fichier ne porte
**aucun argv**, donc aucun `--ring-bearer`. `--lock-wait` borne une attente
optionnelle ; `--no-lock` / `ORGAN_LOCK=0` désactivent ; le rejeu
`--dashboard-file`, `--selftest` et `-h/--help` ne verrouillent pas (#5258 :
`parse_args` vivant dans `main`, l'aide était derrière le verrou et un `--help`
sous verrou tenu rendait `4` au lieu de `0`).

**#5232 seat-pass — une passe complète par siège et par 24 h.** Le texte de la
règle « chaque lane, à chaque cycle » ne change pas : l'appel reste, il devient
bon marché. L'organe retient le résultat de la **dernière passe complète du
siège** dans un fichier **à côté de son verrou**
(`check-degraded-escalations.<siège>.last-pass.json`, même dossier, donc
déplacé par `$ORGAN_LOCK_DIR` avec lui). Une passe demandée **moins de 24 h**
après une passe complète rend ce résultat **sans lire le magasin et sans
prendre le verrou** (deux lanes du même siège à moins d'une heure d'intervalle :
la deuxième répond en moins de 5 s). Le rendu **dit toujours** l'heure de la
mesure, la lane qui l'a faite et le code de sortie — en-tête et pied de sortie
`[organ] RESULTAT EN MEMOIRE — mesure du <UTC> par <lane> (il y a …), sortie
<N> — PAS une mesure du moment ; passe neuve : --force`, ligne stderr
`resultat en memoire …`, et en `--json` un bloc `memo` (`served: "stored"`,
`measured_at`, `measured_lane`, `seat`, `exit`, `age_s`, `ring`, `note`). Un
résultat servi depuis la mémoire **n'est jamais une mesure du moment** : son
code de sortie est celui de la mesure stockée.

- **Seules les passes complètes sont retenues** : source store, sans `--lane`,
  `--now`, `--dashboard-file` ni `--no-lock`, sans erreur, non dégradée, et
  sortie `0`, `2` ou `3` (jamais `1`). Les options de mesure `--cycles`,
  `--cycle-hours`, `--archive-window-hours`, `--archive-time-budget`,
  `--archive-hard-ceiling`, `--second-retry-budget` et `--dashboard-dir`
  doivent garder leur valeur par défaut pour lire ou écrire la mémoire.
  Une passe en erreur d'instrument, un rejeu ou une mesure dégradée ne sont pas retenus.
- **`--force`** refait une passe neuve (coordinateur, ou après une réparation) ;
  `--lane` et `--now` passent par le verrou et `main` comme avant.
- **`--ring` n'est servi par la mémoire que si la passe stockée a déjà traité la
  sonnerie** (`posted`, `deduplicated`, `muted`, ou sortie différente de `2`) ;
  sinon la passe est **refaite** avec `--ring` — une sonnerie par jour, signée.
  La mémoire consigne l'issue (`ring.outcome`).
- **L'auteur de la sonnerie est explicite** : `--author machine:workspace` (ou
  `--lane`) ; l'organe ne le déduit **plus** du répertoire courant. Un `--author`
  mal formé sort **`1`** avant toute passe et toute sonnerie ; sans argument
  explicite, l'auteur reste vide, stderr l'avertit, et le dashboard estampille
  du défaut de son hôte (le dashboard global nomme la lane fautive).
- Suites : `scripts/testing/python/test_degraded_escalations_seat_pass.py`
  (dont deux processus du même siège — critère de fermeture).

Défauts : **2 cycles × 12 h** = 24 h, la cadence des **exécuteurs** de la flotte
(deux passes par jour, mandat user du 24/12 ; heures par poste : skill `executor`). Les deux écarts, 10 h et
14 h, font toujours 24 h à eux deux : la deuxième passe tombe donc au plus tard à
l'échéance.

**#5444 — quel cycle l'organe suit, et pourquoi.** « 2 cycles » promet à la
lane qui poste que sa **deuxième passe** commencera au plus tard à l'échéance
(un post déposé au début d'un cycle est dû au moment même où sa deuxième passe
démarre).
La lane qui poste peut être sur une autre cadence, et l'organe n'a
**aucune source où lire la cadence de chaque lane** : une lane qui la
déclarerait dans son `[DEGRADED]` borne sa propre échéance ; une table
lane → heures dérive exactement comme le `4` en dur dérivait — et
`myia-ai-01:roo-extensions` désigne à la fois le coordinateur (10 h) et le
worker (6 h), qu'une table par lane ne peut même pas distinguer. Le défaut est
donc **unique**, et c'est celui des exécuteurs : ce sont les lanes qui
travaillent sans humain entre deux passes, celles dont « deux passes » est la
mesure. **Prix dit** : depuis le 24/12 la sonnerie part 24 h après le post, contre
10 h avant ; une lane plus rapide (le coordinateur, trois passes par jour) a donc
deux ou trois passes avant elle. Une panne qui ne peut pas attendre 24 h se poste
au `global` tout de suite (règle 1), sans compter sur la sonnerie. La valeur est épinglée par `DefaultCadence`
(`scripts/testing/python/test_check_degraded_escalations.py`), qui la lit dans
la ligne `CronCreate` de `/executor` : changer la cadence sans changer l'organe
rougit, et inversement.

`--cycle-hours` ne remplace **rien** à l'échelle de la flotte : la passe de
n'importe quel siège évalue **toutes** les escalades, donc c'est la **plus
petite** valeur portée par un siège qui sonne pour tous — une valeur plus
large sur un siège ne protège aucune lane. Les deux drapeaux servent au rejeu
(`--dashboard-file`, `--dashboard-dir`) d'une cadence différente.

**Après fusion** : la règle vit hors dépôt (`~/.claude/rules/degraded-escalation.md`) —
chaque siège fait `git pull` puis `Deploy-GlobalConfig.ps1 -Target rules` ;
tant que ce n'est pas fait, la règle déployée dit encore « 2 cycles × 5 h »
quand le code dit 12 h.

**#4672 — le bearer se lit tout seul, et la sortie survit au cp1252.** La
commande canonique ne demande **aucun sourcing manuel** : l'organe lit
`--env-file` (défaut `%USERPROFILE%\.roo-state-manager\stall-detector.env`, le
fichier que dépose le lanceur compagnon ; entre les deux, la variable de siège
`ORGAN_ENV_FILE`, qui porte le **chemin** d'un autre fichier du siège — #4901)
avec la précédence **CLI >
environnement du processus > fichier > défaut d'URL**. Le fichier n'est jamais
*sourcé* : seules les lignes nommées `MCP_PROXY_BEARER` / `MCP_PROXY_BASE_URL` /
`MCP_PROXY_URL` sont analysées, aucune autre valeur n'est matérialisée. Fichier
absent = pas une erreur (ai-01 porte son bearer dans l'environnement de son
lanceur) ; fichier illisible ou mal formé = warning **qui n'imprime aucune
valeur** (les clés lisibles du fichier restent utilisées), et
le fail-closed existant reste la garantie (sans bearer lisible, pas de lecture
store, sortie `1`). Les flux stdout/stderr sont forcés en UTF-8
(`errors="replace"`) : sous la console Windows cp1252, un extrait portant une
flèche `U+2192` faisait lever `UnicodeEncodeError` dans `report()` et le crash
rendait **exit 1 à la place du verdict 2** (mesuré po-2028, 13/11).

**Un `--ring-bearer ""` explicite veut dire « aucun bearer »** (suite de la
review de #4677) : il masque l'environnement **et** le fichier. Seul l'argument
absent laisse parler les étages suivants. Mesure qui a motivé la règle : la
suite de tests, lancée avec un bearer factice dans l'environnement, passait
`--ring-bearer ""` et l'organe reprenait le bearer ambiant — sur un siège qui
exporte un vrai bearer, lancer les tests aurait pu sonner pour de bon.

**Sonnerie : chaque siège sonne, une seule entrée arrive.** La règle demande à
chaque lane de sonner sur un exit `2` ; la clé d'idempotence ne porte donc
**pas** l'hôte. Elle vaut `empreinte du lot trié + jour` : deux sièges qui
mesurent le même lot le même jour calculent le même identifiant, et l'append
du dashboard ignore un identifiant déjà présent (#3276, archives de
condensation comprises #3782). Le second siège lit alors « sonnerie déjà
présente … aucune nouvelle entrée » et sort `2` comme le premier — une
sonnerie dédoublonnée **existe**, ce n'est pas une sonnerie non partie.
Un seul publieur désigné aurait rendu la sonnerie muette le jour où ce siège
est celui qui tombe. Limites : deux sièges qui lisent à des instants différents
peuvent voir deux lots différents (une escalade de plus est échue entre-temps)
— deux identifiants, deux entrées, et c'est voulu : le lot a changé. De même,
le jour de la clé est compté en UTC : le même lot sonné par un siège avant
minuit UTC et par un autre après fait deux entrées, comme la re-sonnerie
quotidienne.

**Déclaration ≠ mention** (review #4519) : une escalade est **déclarée** par la
ligne `[tags: … DEGRADED …]` ou par le token en **premier token du corps**.
Un post qui **cite** le tag en pleine prose — la review qui le commente, le
`[DONE]` qui l'explique — n'ouvre rien : les deux posts réels du 03/11 qui
citaient le tag produisaient des escalades fantômes qui sonnaient le user pour
rien. Même discipline pour `[REPAIRED]` : seule une déclaration de la même lane
ferme.

**#4746 — portée optionnelle du `[REPAIRED]`.** Le contrat d'origine (un
`[REPAIRED]` = déclaration de LANE, il ferme tout ce qui le précède) rendait le
mécanisme dangereux pour une lane qui porte plusieurs escalades : mesuré deux
fois en une heure le 15/11. ai-01 `claudish` a **retenu** un `[REPAIRED]` vrai
(playwright), parce qu'il aurait aussi fermé son escalade du 13/11 toujours
vraie ; ai-01 `roo-extensions` a posté le sien pour `review_pr`, et il a **aussi**
fermé l'escalade du conteneur sk-agent `:8100` (#4741), non réparée. L'organe
poussait donc la lane soit à se taire sur une réparation vraie, soit à consacrer
une sortie dégradée — ce que la règle 4 interdit. La portée se marque sur
une **ligne dédiée** du post : `scope: <messageId | #NNNN | HH:MMZ>` (ou
`portée:`). Trois formes de valeur nomment l'escalade : son `messageId`,
une référence d'issue présente dans son corps (`#4741`), ou son heure de
**pose** `HH:MMZ` (pas l'heure de la réparation). **La prose ne scope
jamais** (review ai-01 15/11) : les `[REPAIRED]` réels citent presque
toujours une heure ou une issue en prose, et la première tête de la PR y
lisait la portée — 27 réparations historiques re-basculaient
`repaired → overdue` sur le store live. Un `[REPAIRED]` **sans** ligne de
portée garde le comportement d'origine ; quand il ferme **plus d'une**
escalade, l'organe l'imprime (`REPAIRED <lane> <ts> a fermé N escalade(s) :
…`, `repair_notices` en JSON) pour que la lane voie ce qu'elle vient de
fermer. Une portée qui ne correspond à **aucune** escalade ne ferme **rien** :
l'escalade reste due au cycle suivant (fail-visible), jamais « tout fermer »
par défaut — c'est exactement le défaut que #4746 ferme. La seconde passe
d'archives applique la même règle : une fermeture scopée ne tient pas un
poste pour clos.

**#5874 — la portée écrite juste derrière le jeton est lue.** `[REPAIRED]
scope: #32245` (ou `portée:`) ne ferme que ce qu'elle nomme, à trois
conditions : (1) le marqueur suit **immédiatement** le jeton, avec au plus de
la ponctuation ou du gras entre les deux ; (2) sa valeur a une forme reconnue
— une référence d'issue, une heure de pose `HH:MMZ`, ou un `messageId` **seul**
sur le reste de la ligne ; (3) aucune ligne dédiée n'existe dans le même
corps, car elle reste prioritaire. Sinon rien ne change : le `[REPAIRED]`
ferme la lane et l'organe avertit. **Toute la fin de la ligne est lue** :
`[REPAIRED] scope: #32245 (cf. aussi #31574)` nomme les deux. La ligne dédiée
reste la forme conseillée.

**#4990 — une portée sans cible le dit.** Fail-visible voulait dire « due au
cycle suivant » : la lane ne l'apprenait qu'à la sonnerie. Mesuré po-2028
26-28/11 : un `[REPAIRED]` portait `scope: 15:24Z`, l'heure de l'**incident**,
alors que l'escalade avait été **posée** à 15:26Z ; rien n'a été fermé, et
rien ne l'a dit pendant deux jours. L'organe imprime désormais, sans changer
aucun verdict ni code de sortie, une ligne par `[REPAIRED]` scopé qui ne nomme
aucune escalade antérieure de **sa** lane : `WARN portee sans cible :
[REPAIRED] <lane> <ts> scope=<valeur> — …` (`scope_notices` en JSON).
L'heure à recopier est la ligne `postee` de l'escalade dans la sortie de
l'organe ; le `messageId` évite la question.

**Ce que le WARN prouve — et ce qu'il ne prouve pas** (mesure po-2028
28/11, deux passes de 1 123 et 1 130 lectures en ont imprimé 130 chacune,
comptées sur le log entier). Un WARN
signifie « cette portée ne nomme plus **aucune escalade lue** de la lane »,
et rien de plus : la cible visée a pu être **close** antérieurement — une
escalade close reste dans l'ensemble lu, donc une portée qui la nomme ne
produit **pas** de WARN — ou avoir **sorti de la fenêtre de lecture** (le
vif, les archives de 48 h, et les archives plus anciennes du workspace de la
lane). La ligne dit donc explicitement *« Portee vide OU cible sortie de la
fenetre de lecture »* et **nomme les escalades lues de la lane** avec leur
état (`(ouverte)` / `(closee)`) : la lane peut enfin re-cibler une cible
réelle au lieu de deviner. Une portée qui nomme une escalade **déjà close**
est un no-op silencieux — c'est la raison d'être du `messageId` : le nommer
plutôt qu'une heure, et le nommer **pendant que la cible est encore lisible**.

**Sources, dans l'ordre** (review #4519) : `--dashboard-file` = rejeu forensic
(sans plafond) → sinon le **store PG**, via le même transport que la sonnerie
(fenêtre des 200 dernières entrées par dashboard) → sinon repli **miroir G:**,
qui **dégrade** la mesure : si PG était configuré, l'organe agit sur ce que le
miroir a dit (rapport + sonnerie) puis sort **1** — jamais un `0` confiant sur
une source de repli. Plafond de fraîcheur du miroir : la plus récente entrée
doit dater de moins d'un cycle, sinon `1` sans sonnerie (un G: gelé depuis le
cut #4131 répond un faux « rien à signaler » sur des données mortes).

**#4643 — les archives de condensation sont lues aussi.** La condensation
retire les messages du vif sur les deux surfaces ; un `[REPAIRED]` ou une
escalade consommés par une condensation entre deux passages de l'organe
restaient invisibles (sonnerie récurrente après réparation documentée — cas du
10/11 — et faux négatif pour l'escalade archivée — cas du 03/11). En mode
store, l'organe lit en plus chaque archive posée dans la fenêtre
`--archive-window-hours` (défaut **48 h** : 2 cycles d'échéance + la
re-sonnerie quotidienne ; `0` désactive). Listing d'archives illisible =
erreur d'instrument (« fenêtre d'archives AVEUGLE »), jamais « aucune
archive » ; une archive sans horodatage parsable reste lue. Les déclarations
crossPostées (même auteur, même horodatage) se dédoublonnent sur
`(lane, poste)`.

**#4661 — la passe d'archives est bornée.** Mesure motivante (ai-01, 12/11,
G: gelé en profondeur) : **929 s** dont **68 timeouts `read_archive` de 10 s
séquentiels** — la passe n'était pas bornée et l'organe devenait muet pendant
15 minutes. Les lectures **vivantes** ne consomment jamais le budget et
continuent après épuisement ; au-delà, les archives restantes sont **sautées**,
l'erreur d'instrument « fenêtre d'archives PARTIELLEMENT AVEUGLE » est rendue,
sortie **1** par le fail-closed existant (la sonnerie reste annulée sur mesure
partielle, W3 #4655) — une mesure partielle rendue en temps borné plutôt qu'un
organe muet.

**#4951 — ce budget compte le temps IMMOBILE, pas la durée (27/11).** #4661
bornait la passe par son temps **mural** ; sur un siège à proxy distant une
passe **saine** le dépasse — **765 lectures, p50 1141 ms, p95 1844 ms**
relevées sur `po-2026:CoursIA-3` (**873 s** au p50, 1411 s au p95 partout) — et
l'organe rendait exit 1 à chaque cycle sur une passe qui **progressait**, donc
la sonnerie ne partait jamais. Le budget ne compte plus que les lectures qui ne
rendent **rien** (transport muet, relance comprise) : une lecture qui rend du
contenu ne consomme rien, quelle que soit sa durée. `--archive-time-budget`
(défaut **900 s**, `0` = illimité) couvre toujours la mesure #4661
(68 × 10 s = 680 s de temps immobile). Un plafond **mural** de secours,
`--archive-hard-ceiling` (défaut **3600 s**, 2,6× le pire cas mesuré au p95
partout, `0` = pas de plafond), garantit qu'une passe qui progresse mais lit
lentement finit : il ne juge jamais une passe lente, il l'empêche seulement de
ne pas finir.

**#4951 × #4958 — une lecture LOGIQUE compte pour une (27/11).** Depuis la
seconde relance espacée (#4958), une lecture muette peut coûter **trois appels
physiques** (essai, relance, pause de 30 s puis 2ᵉ relance). Le budget charge
donc **la lecture entière** : un `read_archive` qui ne rend rien consomme sa
durée réelle, pause et 2ᵉ relance comprises — sans quoi ~95 s d'immobilisation
n'en comptaient que ~55 (mesure po-2024 sur l'arbre fusionné des deux PR).
Corollaire pour les témoins : le compteur d'archives lit des **lectures
logiques** (une par clé), et un compteur physique séparé atteste les trois
essais — comparer des appels physiques à des archives faisait rougir le
selftest à la fusion (40 s mesurées au lieu de 60 s sur le témoin d'horloge
pilotée).

**#4643 — coques vides et timeouts clients (dispatch ai-01 12/11 ; reprise
c.6823202164).** Une lecture d'archive **muette** (le transport rend `None`)
est relancée **une fois** à timeout étendu (45 s) — un timeout client
sporadique frappe aussi des archives **saines** (5 relevés sur des fichiers
de 32-39 Ko). Un **rejet serveur `isError` ne se relance pas** : il est
déterministe (7 ms mesurés post-gel — les ~35 s venaient du gel de G:, pas
du rejet), et le transport rend son **texte** à l'organe via l'opt-in
`return_rejected_text` (les autres appelants gardent le `None` fail-closed).
Le texte est alors **classifié** : la signature « frontmatter manquant » sur
une archive **hors fenêtre** (seconde passe) désigne une **coque vide** (0
octet, writer interrompu d'avant le correctif temp+rename) → **WARN non
bloquant** ; sur une archive **de la fenêtre lue**, le même rejet vaut
**lecture partielle** depuis #4796 (erreur d'instrument, sortie 1) — le vide
ne prouve pas la coque depuis un siège : un placeholder DriveFS encore vide
se rejette pareil (mesure po-2024 16/11 : archive de 18 messages,
`[REPAIRED]` invisible, exit 2 fantôme sur deux runs propres, la même archive
lisible depuis ai-01) ; tout **autre rejet** → erreur d'instrument. Les
entrées vivantes restent intactes dans tous les cas ; seul le WARN hors
fenêtre garde un verdict 0/2/3. En source store, le dénominateur du rapport d'erreurs (« N
illisible(s) sur M ») est le nombre de **dashboards lus** (clés du listing) —
il disait « sur 0 ».

**c.458 — nom listé, fichier absent du miroir (po-2024, 26/11).** Troisième
issue, distincte de la coque : le nom vient du listing, le fichier n'existe pas
sur le miroir de ce siège, et `read_archive` répond `success:false` +
`message: "Archive '<nom>' introuvable"` (branche ENOENT — ce **n'est pas** un
`isError`). Mesure po-2024, deux instruments : PG porte 9 lots de condensation
de `workspace-roo-extensions` sur 30 h, le miroir G: local en a **2** ; les 7
autres (dont `14-56-40`, `16-13-51`, `19-06-16`, `20-25-29`, `00-07-21`, tous
cités par d'autres sièges) n'existent qu'en PG. La condensation écrit son `.md`
sur le siège qui la fait, et le nom peut être listé sans fichier lisible
ailleurs. Deux défauts corrigés : `entries_from_archive_json` ne lisait que
`error` et rendait « sans motif » — le motif du serveur survit désormais
(`error` **ou** `message`) ; et la classe est **nommée** (« ABSENTE du miroir »,
« transport non en cause ») au lieu d'être imputée à l'enveloppe. Le verdict ne
change pas — lecture partielle, sortie 1, sonnerie annulée, l'escalade archivée
dans ce lot restant invisible d'ici ; ce qui change est le **diagnostic** : les
sièges ne réparent plus un transport sain. Tant que `read_archive` ne lit que
le miroir fichier, **la fenêtre d'archives d'un siège n'est pas celle de la
flotte** ; le correctif de fond est un repli PG côté serveur (listing fusionné +
lecture ENOENT servie depuis `roosync_dashboard_messages`), proposé au
coordinateur sous #4131 — non implémenté ici.

**#4981 — « introuvable » portant une fenêtre PG partielle (web1, 29/11).** La
lecture ENOENT servie depuis PG existe désormais côté serveur
(`handleReadArchive` → `readArchiveFromPg` dans `dashboard.ts`) : un lot que PG
porte est servi (`pgArchiveWindow: complete`). Quand PG ne répond pas sur une
lecture, la réponse reste `success:false` « `Archive '<nom>' introuvable` »,
**accompagnée** d'une note (`archiveGapNote`) : `[FENÊTRE PARTIELLE : le store
PG n'a pas répondu à temps …]` ou `[FENÊTRE PARTIELLE : lecture PG en échec …]`.
Une seule note de fenêtre par message : un siège sans capacité PG porte
`[FENÊTRE LOCALE : …]` à la place, qui n'est pas transitoire. L'organe, lui, ne
relançait que sur un **transport muet** : cette réponse est une réponse
**valide**, classée « ABSENTE du miroir … transport non en cause » **sans
relance** — un silence de PG sur une seule lecture annulait la sonnerie, et le
libellé envoyait chercher une absence que le serveur n'avait pas établie. Mesure
web1 29/11 : `--ring` sorti **1** (mesure partielle) sur une lecture —
`global-2026-11-27T12-59-14.md`, absent des 291 archives `global-` du miroir —
à 01:39Z la même archive est **lue en entier depuis PG** (15 messages), au
cycle suivant la passe est **complète** (sortie 2, aucune erreur de lecture).
Depuis, « introuvable » **et** « fenêtre partielle » = PG muet **sur cette
lecture** → l'organe relance **une** fois (fenêtre et seconde passe), budget
d'archives interrogé **avant** (épuisé → « non tentée » dans le libellé).
Servie à la relance → lue, et une ligne `WARNING` sur stderr classe la cause
transitoire (aucun geste requis). Encore en échec → verdict **inchangé**
(mesure partielle, sortie 1, sonnerie annulée), libellé exact : « archive NON
LUE — 'introuvable' sur le miroir du serveur qui a répondu ET fenetre PG
partielle sur cette lecture ». Une relance qui répond « introuvable » **sans**
note établit l'absence (PG a répondu, il ne porte pas le lot) : classement
c.458. Ni l'absence simple ni `FENÊTRE LOCALE` ne se relancent. La classe
ILLISIBLE porte la même tête « introuvable » et **empile** les notes : elle
n'est pas relancée sans silence de PG (verdict ai-01 du 28/11 conservé) et le
reste avec — puis reste classée ILLISIBLE. Depuis le constat 3 de web1
(29/11), ce libellé nomme le silence de PG (« PG s'est tu aussi sur cette
lecture »), et les extraits de motif gardent les notes du serveur au lieu de
les couper à 120 caractères. Le **listing** à fenêtre partielle se relance
aussi depuis #5028. Dans la **seconde passe**, une coque (`isError` ou
enveloppe `success:false`) qui porte la note « fenêtre partielle » n'est pas
une coque établie (constat 2 de web1) : PG s'est tu, le lot peut exister.
Elle se relance **une** fois. Servie, elle est lue. Si la relance rend une
coque **sans** note, PG a répondu et ne tient pas le lot : coque établie,
WARN non bloquant comme avant. Encore portée par la note : « coque NON
ETABLIE », mesure partielle (sortie 1). Une coque sans note ne se relance
pas.

**Sans bearer, l'organe dit qu'il ne sait pas (#4650).** Une lecture **par
défaut** (ni `--dashboard-dir` ni `--dashboard-file`) sans **aucun** bearer
(ni `--ring-bearer`, ni `MCP_PROXY_BEARER`, ni fichier `--env-file`) sort **1**
avec le message « instrument incomplet : store PG non lu », quelles
que soient les données du miroir : depuis #4131 le miroir n'est plus écrit, un
verdict `0/2/3` y porterait sur une source morte. Le rapport du miroir reste
affiché (act-then-degrade). Un `--dashboard-dir` ou `--dashboard-file`
**explicite** garde son verdict — c'est le rejeu forensic, et c'est ce que les
tests exercent. Conséquence de mandat : une lane non équipée du bearer ne voit
plus de `2`, donc n'a plus à réveiller le user sur une mesure qu'elle n'a pas
les moyens de faire.

**Le store est lu en JSON, pas en markdown** (review ai-01 04/11, MUST) : le
`read` markdown passe par `buildMarkdownOutput`, qui émet l'en-tête et le corps
mais **aucune ligne `[tags: …]`**. Une lane qui déclarait par l'API canonique —
`append(tags=["DEGRADED"])`, corps en prose — restait donc invisible : `tags=[]`,
exit `0`, silence. Or c'est la forme que le harnais documente. L'organe demande
maintenant `format: json` et lit `data.intercom.messages[].tags` (déjà tronqué à
`intercomLimit` côté serveur), c'est-à-dire **la source, pas son rendu**. Les tags
du **corps** sont unis à ceux du champ : `append` ne dérive pas les tags du
contenu, donc la déclaration « par la ligne `[tags: … DEGRADED …]` » documentée
dans `scripts/diagnostic/README.md` n'a aucun tag dans son champ et se taisait sur
ce chemin (review ai-01 04/11, SHOULD-2). Le repli markdown est réservé au
**non-JSON** (hôte ancien, `format` ignoré) : une enveloppe JSON qui n'est pas une
réponse exploitable — `success: false` (store inaccessible, dashboard absent,
section invalide) ou structure inattendue — est une **erreur d'instrument**
(exit `1`), jamais un dashboard propre lu comme du markdown (SHOULD-1). Cas
symétrique côté miroir : la sérialisation place `[msg: id]` **avant** le corps,
donc une déclaration en premier token n'était jamais vue non plus — les lignes de
métadonnées de tête sont désormais neutralisées avant le test du premier token.

`--ring` poste un `[ASK-USER][DEGRADED-ESCALATION]` sur le dashboard `global`,
avec une clé d'idempotence **quotidienne et commune à tous les sièges** : le
même lot sonne **une fois par jour**, jamais une fois par tick ni une fois par
siège, et re-sonne chaque jour tant que rien n'est réparé. Le texte de la sonnerie ne porte **aucun token de declaration**
(`[DEGRADED]`/`[REPAIRED]` remplacés par leur mot) et son entrée porte le tag
`DEGRADED-ESCALATION` : la sonnerie ne peut ni fermer sa propre alarme ni en
ouvrir une nouvelle. Le transport est celui de `detect-approval-stalls.py`
(`call_dashboard_tool`, importé, pas recopié — le même pour LIRE le store et
POSTER la sonnerie). Un `--ring` qui échoue sort **1** : une sonnerie qui n'est
pas partie ne se présente jamais comme un succès. Elle est de plus **annulée
sur mesure partielle** (W3, review #4655) : dashboard(s) illisible(s) ⇒ pas de
sonnerie — la fenêtre aveugle peut cacher le `[REPAIRED]` qui ferait taire
l'escalade mesurée, et un faux réveil coûte une intervention humaine ; le
cycle suivant re-sonne sur une lecture complète.

### Défaut connu de l'hôte — rangé à part (décision user 14/11/2026, RX160 (a), #4730)

Verbatim user : « RX160 OK pour a ».

Un défaut **connu de l'hôte** — le harnais Claude Code lui-même, pas un MCP d'une
lane, aujourd'hui le worktree d'isolation des sous-agents refusé (**#3345**) — ne
se répare par aucune lane. L'organe le **range à part** : depuis #5041 un
compte par classe dans l'en-tête de la sonnerie (`KNOWN_HOST_DEFECTS` ; une
section séparée de lignes avant), marque `A-PART` dans le rapport texte,
`overdue_known_defect` en JSON. Il reste **ouvert** et **dû** : rien n'est déclaré
réparé, le code de sortie est inchangé (`2`), seul un `[REPAIRED]` de la lane le
ferme. L'empreinte de la sonnerie ne porte que le lot réparable, donc une
escalade de défaut connu qui s'ajoute ne re-sonne pas ; un lot réduit au rangé
à part sonne un résumé par classe, un seul par tranche UTC (#5041).
**Ajouter une entrée à
`KNOWN_HOST_DEFECTS` exige une PR citant l'issue du défaut de l'hôte.**

### Panne du lecteur de l'organe — rangée à part (GO coordinateur 20/11/2026, #4729)

Une escalade peut être la panne de **l'instrument lui-même** : l'organe du siège a
rendu `exit 1` (lecteur PG non configuré, `MCP_PROXY_BEARER` absent du processus,
miroir non autoritatif) et la lane a escaladé **ce fait**. Un `[REPAIRED]` de lane
ne ferme pas cette escalade tant que le lecteur manque — et le compteur
« délai dépassé » gonflait d'entrées qu'aucune lane ne pouvait fermer, surestimant
la dette de service (constat 20/11 00:21Z : 8 escalades sur 30, ≥ 6 sièges).

L'organe range ces escalades **à part**, comme les défauts d'hôte #4730 :
comptées dans l'en-tête de la sonnerie depuis #5041, avec le remède (une
section nommée de lignes avant), marque `A-PART`, `overdue_reader_defect`
en JSON, exclusion de l'empreinte quotidienne. Elles restent **ouvertes**,
**visibles** et **dues** (exit `2` inchangé) — mais le compteur principal ne
compte plus que la dette de service. Contrairement au défaut d'hôte, cette famille
**se répare** :

**Remède du siège (`--env-file`).** L'organe lit lui-même son fichier
d'environnement (`MCP_PROXY_BEARER` / `MCP_PROXY_URL` / `MCP_PROXY_BASE_URL`,
défaut `%USERPROFILE%\.roo-state-manager\stall-detector.env` — celui que dépose
le lanceur compagnon ; sur un siège sans lanceur, tout fichier `CLE=valeur` portant
déjà le bearer convient, rien n'est copié ni imprimé) :

```bash
python scripts/diagnostic/check-degraded-escalations.py --env-file <fichier-du-siège>
```

**Forme durable (#4901) : le pointeur de siège.** Sur un siège sans lanceur
compagnon, chaque lane interactive devait passer `--env-file` à chaque appel —
et celle qui l'oubliait sortait en `1`. La variable d'environnement
`ORGAN_ENV_FILE` (portée User) porte le **chemin** du fichier du siège, et l'organe
la lit avant son fichier par défaut : `--env-file` > `ORGAN_ENV_FILE` >
`stall-detector.env`. **Une session ouverte avant le `setx` ne voit pas la
variable dans son processus : l'organe relit alors le pointeur, en lecture
seule, dans `HKCU\Environment`** (Windows, `KEY_READ` sur cette seule valeur,
rien d'écrit — PR #4920) ; l'ordre complet est donc `--env-file` > variable du
processus > registre > défaut. Rejoué sur ai-01 le 24/11 dans une session
antérieure au `setx` : store lu, 94 dashboards sur 95 (review de la PR #4920).
Aucune valeur n'est copiée ni imprimée — le warning de
sortie `1` nomme la variable à poser. Un pointeur vers un fichier absent avertit
(en nommant le chemin) et laisse la mesure fail-closed ; `--env-file ""` coupe
aussi le pointeur.

Mesuré sur ai-01 le 20/11 : exit 2 réel, 446 lectures. Si l'organe rend ensuite
`0`, `2` ou `3`, la lane poste son `[REPAIRED]` avec sa ligne de portée
(`scope:`). Si le fichier n'existe pas sur le siège — ou s'il existe et que
l'organe rend **encore** `1` pour une cause aval (ex. mesuré po-2027 20/11 : le
RSM derrière le proxy répond `store-absent` sur SON propre montage `G:`) — la lane
le **dit sur #4729** : c'est une panne différente de « bearer absent », elle se
répare côté proxy/hôte, jamais par un contournement de siège.

**Le motif se lit sur le code, pas sur la prose** (GO c.7032224803 ; durci par
la review ai-01 du 20/11) : la classification (`classify_reader_defect`)
exige la conjonction littérale de l'un de DEUX chemins, jamais une
interprétation sémantique du récit —

- **chemin A** : vocabulaire de l'instrument (`lecteur de l'organe`, `bearer`,
  `mcp_proxy`, nom de l'organe, `roosync_dashboard`) **ET** code de sortie
  (`rc=1`, `exit 1`, `retourne 1`…) ;
- **chemin B** : nom de l'organe **ET** marqueur store (`pg`, `store`,
  `miroir`) **ET** échec de lecture (code de sortie, ou `ne lit pas`,
  `pas lu`, `non lu`, `lecture`, `store-absent`).

Le nom de l'organe seul ne suffit **jamais** : « check-degraded-escalations a
sonné 30 échéances » est un instrument sain, et « l'organe a détecté : PG
down, export en échec » est une panne de **service** rapportée par un lecteur
sain — ni l'un ni l'autre ne sort du compteur principal (les deux repros de
la review du 20/11, tésés en négatif). Le marqueur `lecteur` nu est retiré :
« le lecteur de vidéos rend exit 1 » n'est pas notre panne. Frontières de mot
partout (`pg` dans « pgadmin » ne compte pas, `rc=1` dans « rc=15 » non
plus). Un post qui relève des deux familles reste compté une seule fois, en
défaut d'hôte. Un mutant sans classification fait rougir le témoin du
selftest, le test unitaire (`ReaderDefectSetAside`) et un `--selftest`
lancé en subprocess — sans ce dernier, la régression #4834 pouvait revenir
sans que rien ne la voie. Vérifié sur le corpus réel du 20/11 (miroir G:) :
les cinq posts de panne de lecteur restent rangés à part, la dette de
service repasse à 5.

### La sonnerie tient en un seul message (décision user 01/12/2026, option (a), #5041)

Verbatim user : « Ok pour ta reco » — la recommandation était (a) : la sonnerie
montre le résumé et les escalades réparables.

Le dashboard découpe tout `append` de plus de 4 096 octets UTF-8 en
`**[PART n/N]**` (`dashboard.ts`, `MAX_INDIVIDUAL_MESSAGE_BYTES`). La sonnerie
portait une ligne par escalade, rangées à part comprises : 11 parties taggées
`ASK-USER` sur `global` pour la seule sonnerie du 30/11 14:10Z (relevé de
l'issue), qui noyaient les vraies questions du user. Rejoué le 01/12 (po-2028)
sur le lot réel du jour — 160 échues : 123 réparables sur 26 lanes, 31 défauts
d'hôte, 6 pannes du lecteur : **40 450 octets** sous l'ancienne forme,
**4 036 octets** sous la nouvelle, les 26 lanes nommées.

La forme nouvelle :

- **Une ligne par lane réparable**, plus par escalade : `N escalade(s), la plus
  ancienne dégradée depuis …` ; l'extrait (120 caractères) ne s'ajoute que si
  la taille le laisse, jamais au prix d'une lane.
- **Le rangé à part n'a plus de ligne** : un compte par classe dans l'en-tête
  (`#3345 x31`, pannes du lecteur), le remède du lecteur conservé.
- **Rien n'est oublié au débord** : ce qui ne tient pas est **compté** sur une
  ligne explicite ; une lane jamais sonnée dans la tranche est nommée à la
  sonnerie suivante. Ordre de priorité quand la taille serre : les avis de
  sortie de fenêtre #5002 (verbatim, au plus la moitié du message), puis les
  lanes compactes, puis les extraits. Seuls les avis des escalades
  **réparables** voyagent : l'avis d'une escalade rangée à part reste sur la
  sortie de l'organe, la sonnerie ne nomme aucune d'elles. Une lane dont le nom
  est trop long pour le message est comptée, jamais nommée — elle reste lisible
  sur la sortie de l'organe.
- **Les instants sont à la minute** : à la microseconde, le lot du 01/12
  laissait trois lanes au débord (3 997 octets, 23 nommées).
- **La liste détaillée reste hors de `global`** : la sortie de l'organe (une
  ligne par escalade, `A-PART` compris ; `--json` : une entrée par escalade).
- **La sonnerie est signée par un argument explicite (#5232)** : `publish_ring`
  passe `author = {machineId, workspace}` pris de `--author machine:workspace`
  (ou de `--lane machine:workspace`). L'organe ne le déduit **plus** du
  répertoire courant ni d'un checkout : un auteur choisi par le cwd signait de
  la mauvaise lane dès qu'on lançait l'organe depuis un worktree ou un autre
  dossier. Sans argument explicite : pas de champ, avertissement sur stderr
  (nommant le remède `--author machine:workspace`), et le dashboard estampille
  du défaut de son hôte. `--author` mal formé sort `1` avant toute passe.
- **Un auteur refusé ne tait pas la sonnerie** (mesure web2 04/12) : le process
  RSM qui sert l'appel refuse un `author` d'une machine qu'il ne possède pas et
  qui n'est pas dans sa liste `ROOSYNC_TRUSTED_CALLER_IDS`
  (`assertStampsMachine`, #4135) — entrée **machine** entière requise, une
  entrée de lane reste inerte. L'en-tête `x-roosync-as` n'a pas de lecteur sur
  ce chemin (dernier maillon stdio) : l'envoyer ne débloque rien. Le refus
  n'écrit rien ; l'organe tente **un** repli sans `author` (même `messageId`),
  le corps nomme la lane qui sonne en pied de message avec le remède, et stderr
  le dit. Tout autre rejet serveur reste un échec. Le pied est **réservé** dans
  le budget `RING_MAX_BYTES`, et il a un prix sur une sonnerie saturée : les
  200 o mesurés coûtent **2 lanes listées** (39 → 37, corps 4 049 / 4 096 o) —
  elles passent sur la ligne de débord et re-sonnent au passage suivant, la
  dette reste comptée.

La taille ne casse pas la déduplication #4896, qui relit les lanes dans le
**corps** des sonneries (le corps, lu après les lignes de métadonnées du
miroir) : les lanes déjà sonnées dans la tranche passent en dernier, donc au
débord ce sont elles qui tombent, jamais une lane dont c'est la première
sonnerie. Une sonnerie postée avant #5041 listait le rangé à part sous un
en-tête `Rangees a part -- ` : ces lanes n'y comptent pas comme sonnées, une
panne réparable qui survient ensuite sur l'une d'elles sonne.

Limites assumées, à lire avant de compter sur la forme :

- **Un lot sans panne réparable ne nomme aucune lane rangée à part.** Sa
  sonnerie est un résumé (compte par classe, remède du lecteur) : reconnu à
  son en-tête parmi les sonneries de la tranche, d'identifiant commun aux
  sièges pour une même tranche UTC. Une escalade rangée à part qui s'ajoute ne
  provoque donc pas de nouvelle sonnerie avant la tranche suivante ; une panne
  réparable qui survient sonne normalement. Pendant la transition, un siège à
  l'ancienne version peut encore poster une sonnerie supplémentaire avec
  l'ancien format.
- Au-delà d'environ 26 lanes réparables distinctes (avec cet en-tête), la
  sonnerie se fait en plusieurs messages par tranche, chacun sous le seuil.
- Quand les avis de sortie sont trop nombreux pour la moitié du message, seuls
  les premiers de la liste voyagent, le reste est compté.

---

### Ce que l'organe DIT sans changer ce qu'il ferme (#5756, #5178, #5016 (c) — 25/12/2026, revu le 26/12)

Deux avertissements de plus ; **aucun code de sortie ne bouge**, rien n'est rouvert.

| Ligne | Ce qu'elle nomme | Ce que fait la lane |
|---|---|---|
| `WARN portee ecrite hors de sa ligne : NON LUE, fermeture de lane — [REPAIRED] <lane> <poste> : « <occurrence> »` (#5756) | un `scope:` / `portée:` écrit **derrière le jeton** (`[REPAIRED] scope: …`), avec une valeur que l'organe ne reconnaît pas (#5874 : reconnue, elle est lue). Il n'est **pas lu** : le `[REPAIRED]` redevient une déclaration de lane et ferme **toute** la lane — cas mesuré `myia-po-2025:CoursIA`, 24/12 18:02:05Z : deux escalades fermées pour une voulue | au prochain `[REPAIRED]`, écrire la portée sur **sa ligne** ; une escalade fermée par erreur se repose |
| `WARN fermeture sans mesure : [REPAIRED] <lane> <poste> a ferme N escalade(s) …` (#5178) | un `[REPAIRED]` qui a fermé sans citer de valeur relevée **après** le geste | écrire une ligne `mesure a <heure UTC> : <valeur>` — exemple : `mesure a 18:05Z : 42/42 sondes OK` |

**Ce qui porte une ligne, ce qui ne porte qu'un compte** (review ai-01 du
25/12 — la passe complète gagnait 865 + 162 lignes par cycle, sur des messages
que personne ne peut plus corriger) :

- **Une portée lue fait tomber l'avertissement.** Si le même `[REPAIRED]`
  porte **en outre** une ligne de portée **lue** (`scope: …` seule, indentation
  ≤ 3 espaces), ou si la portée derrière le jeton est reconnue (#5874), il **ne ferme pas toute la lane** : l'avertir « ferme toute la
  lane » serait **faux**, et la lane qui le croit repose une escalade qui n'a
  pas été fermée. Ces cas sont **comptés à part** (`portee-lue`), sans ligne.
- **Une seule forme garde sa ligne** : l'écriture **sur la ligne du jeton**
  (`[REPAIRED] scope: …`), parce qu'une escalade fermée par erreur se repose.
  Les deux autres formes sont **comptées** : la portée **seule sur sa ligne
  mais décorée** (indentation de 4 espaces et plus, puce de liste, chevron de
  citation, code en ligne, emphase autour du mot — la lecture les refuse
  aussi) et l'occurrence **dans une phrase** (souvent une citation).
  Prix du motif, dit : `hors scope: …` dans une phrase est compté comme une
  occurrence.
- **La forme de la mesure est datée.** Les fermetures sans mesure ne sont
  signalées par une ligne que si le `[REPAIRED]` a été posté **depuis
  l'annonce de la forme** (23/12 01:32Z) : elle n'existait pas quand une
  fermeture antérieure a été écrite, et l'avertir ne mesure aucune adoption.
  Le **compteur garde le total**.
- **La mesure se lit dans ses deux écritures d'heure** : `mesure a 18:05Z : …`
  (l'heure seule — la forme que la *portée* apprend à la lane) comme
  `mesure a 2026-12-25T18:05:00Z : …` (l'instant ISO complet) ; `mesure`,
  `mesuré`, `mesurée`, `a`, `à`. Une lane qui obéit mot pour mot à
  l'avertissement n'est plus avertie au passage suivant.

Une ligne `constats — portee-hors-ligne=N (occurrences : K sur la ligne du
jeton, D seule(s) sur sa ligne decoree(s), B dans le corps) portee-lue=I
fermetures-sans-mesure=M (dont G depuis 2026-12-23)` précède la ligne de
verdict (qui reste le dernier mot du rapport) ; en `--json`, les mêmes chiffres
sont `inline_scope_repairs`, `inline_scope_on_token_line`,
`inline_scope_decorated_line`, `inline_scope_in_body`,
`inline_scope_with_marker_line`, `closures_without_measurement` et
`closures_without_measurement_since` (avec `measure_form_announced`).
Ce sont des **mesures**, pas des verdicts : elles décideront des suites
#5756 (b) et #5178 (b). `portee-hors-ligne` et `portee-lue` comptent des
`[REPAIRED]` ; les trois formes du « occurrences » comptent des écritures ; le
« dont G » ne compte que les fermetures postées depuis l'annonce de la forme.
Une prose qui parle de « portée » **sans valeur** n'est pas comptée.

Le WARN `portee sans cible` (#4990) nomme **le** cas qui s'applique
(#5016 (c)) — **un seul** par valeur : `Cas : portee vide` (la valeur est vide),
`Cas : texte libre sans cible` (du texte libre : 46 des 66 formes du tableau de
#5016 du 05/12, chiffres de l'issue non remesurés), `Cas : cible mal formee` (une heure hors bornes, un
`HH:MM` sans son `Z`, l'instant ISO complet, un `#N` d'un seul chiffre) ou
`Cas : cible hors fenetre` (une cible bien formée, que rien de lu ne porte :
elle a pu sortir de la fenêtre de lecture).

### `--lane machine:workspace` (#5232)

La sortie ne montre que cette lane et le code de sortie n'en dérive qu'elle :
une lane propre rend `0` pendant que la flotte rend `2`. La lane filtrée voit
quand même les échéances des autres — **une ligne**, pas la flotte entière : en
mode texte, `flotte — N échéance(s) dépassée(s) sur M lane(s) lue(s) ; en
retard : <lane> (n), …` ; en `--json`, la clé
`lanes` porte alors le compte par statut de **toutes** les lanes lues, la lane
propre y compris — la lane filtrée lit encore les échéances des autres. Un nom
que rien de lu ne porte rend **`1`** (`lane inconnue` sur stderr), jamais un `0` :
un `0` sur une lane jamais lue serait un faux « lane propre ». Sans l'option,
rien ne change **pour `--lane`** — pas de clé `lanes`, pas de ligne `flotte —` ;
la ligne `constats — …`, elle, sort sur **toute** passe (elle porte les
constats de la passe, pas le filtre). Un dashboard illisible rend toujours `1`,
avec ou sans `--lane`.

Avec `--ring`, un passage **filtré** ne poste **jamais** le résumé « rangé à
part » (le lot n'a aucune panne réparable) : ce résumé ne nomme aucune lane et
son empreinte est une constante par tranche — un passage filtré le posterait
avec le compte de la seule lane filtrée, puis éteindrait le résumé de la
**flotte** pour la tranche. Le résumé appartient à la passe de flotte (sans
`--lane`) ; stderr le dit et l'échéance reste due.

### Lane au nom d'espace = chemin (#5232)

Un poste de travail qui n'a pas résolu son espace de travail signe du répertoire
courant de son worktree : `myia-po-2026|D:/Dev/CoursIA-2/.tmp/33348-review-20261222`.
Ce n'est pas une lane qu'on compte parmi les lanes en retard (décision ai-01 du
27/12). **La règle se lit par identité** (`machine|feuille`, comme le compte des
lanes) : une lane est **non conforme** quand son nom d'espace porte un `/`, un `\`
ou une lettre de lecteur **et** qu'aucune de ses entrées ne porte un nom d'espace
simple. La lane qui poste sous les deux formes (`d:/dev/roo-extensions` et
`roo-extensions`) reste une lane conforme ; la forme slugifiée (`d--dev-…`) n'est
pas un chemin.

- **En mode texte**, ses escalades se listent **après** les autres, sous l'en-tête
  `[lane non conforme] N lane(s) au nom d'espace = chemin, P escalade(s)`, avec
  l'identité de la lane (`machine|dernier dossier`), l'id du message (`[msg: …]`,
  ou l'heure de pose à utiliser comme portée quand la lecture ne le porte pas),
  l'espace tel qu'il a été lu et l'alias de sélection.
- **Le total ne bouge pas** : code de sortie et ligne finale comptent ses
  escalades — rien ne se ferme en silence. Avec `--lane`, la ligne `flotte —`
  garde le même total ; ces lanes sont nommées dans la clause
  `dont N sur M lane(s) non conforme(s) (nom d'espace = chemin) : …` et sont
  **absentes** de `en retard :`. La clause n'apparaît que lorsqu'une de ces lanes
  a une échéance dépassée.
- **`--lane machine:<dernier dossier>`** les sélectionne
  (`myia-po-2026:33348-review-20261222`), comme le chemin entier ; un dossier
  intermédiaire n'est pas un alias.
- **En `--json` avec `--lane`**, elles sont hors de `lanes`, dans
  `nonconforming_lanes`. Sans `--lane`, la sortie machine ne change pas.
- **La fermeture ne change pas** (règle 5) : seul un `[REPAIRED]` de la **même
  identité** ferme.

---

## Lecture du store sous charge (#4729)

L'organe perdait sa mesure précisément pendant les pics de charge flotte
(ai-01 14/11 : exit 1 « store PG injoignable — The read operation timed out »,
puis exit 124 au feu suivant, alors que les appends MCP de la même fenêtre
passaient) — c'est-à-dire quand les escalades s'accumulent et que la sonnerie
compte. Trois protections :

1. **Relance généralisée.** Toute lecture muette du transport (None = timeout
   client sporadique) — listing initial, lectures vivantes, listings
   d'archives, fichiers d'archives, seconde passe — se relance UNE fois à
   timeout étendu (`STORE_READ_RETRY_TIMEOUT_S`, 45 s). Un rejet serveur
   `isError` ne se relance pas (déterministe, contrat #4643), sauf une coque
   hors fenêtre portant la note de fenêtre PG partielle (#4981, ci-dessus) :
   une coque vide **hors fenêtre** reste un WARN non bloquant, une coque **dans la
   fenêtre** vaut lecture partielle (#4796), tout autre rejet une erreur
   d'instrument.
2. **Télémétrie de lecture.** Chaque lecture est mesurée ; le verdict porte
   les chiffres (`read_telemetry` en sortie `--json`, une ligne stderr
   sinon) : appels, ok/lents/muets (seuil `SLOW_READ_S`), relances posées et
   récupérées, p50/p95/max en ms. « Store lent » et « store mort » se
   distinguent en lisant la sortie, sans rejouer la passe.
3. **Attribution par phase (récidive 18/11).** Une lecture muette dit
   désormais **quelle phase MCP** est morte : le transport
   (`call_dashboard_tool`) mesure `initialize` / `initialized` /
   `tools-call` / `lecture` (durées, octets lus sur `lecture`) et, sur
   échec, rend `failure = {phase, exception, elapsed_ms}` — type d'exception
   et chiffres uniquement, jamais de secret ni de contenu. L'organe agrège
   (`muted_by_phase`, `muted_exceptions`, `muted_phase_max_ms` dans
   `read_telemetry`, plus « muets par phase » en stderr). Le témoin
   fondateur : deux archives muettes **à travers premier essai et relance**,
   la même archive servie en 154 ms juste après — sans attribution de phase,
   un timeout d'establishment et un timeout de lecture de corps se
   ressemblent exactement (« sans contenu »). Fail-closed, retry unique et
   un-seul-transport inchangés.
4. **Procédure exit 1 × 3 feux consécutifs.** Un organe qui rend exit 1 sur
   trois feux consécutifs du même siège est lui-même en panne d'instrument :
   la lane poste le constat sur le dashboard `global` (tag `ASK`, les trois
   `read_telemetry` — le différenciel p50/p95/max tranche lent vs mort, les
   phases muettes tranchent establishment vs lecture) et
   demande au coordinateur l'ouverture d'une issue `[CLAUDE-MACHINE]`
   (l'ouverture d'issue reste gated). Le silence n'est pas une option :
   l'alarme muette pendant l'incendie est précisément le défaut que #4729
   répare.
5. **Seconde relance espacée (escalade `web2-degraded-organ-20261125`,
   25/11).** Quand la relance unique reste **muette**, un troisième essai
   est posé **après une pause** (`STORE_SECOND_RETRY_PAUSE_S`, 30 s ; essai
   à `STORE_SECOND_RETRY_TIMEOUT_S`, 10 s). Chaque appel ouvre une session
   MCP neuve (`initialize` par appel) : une lecture muette à travers essai
   **et** relance désigne donc la **source**, pas une session client figée —
   et une panne de source d'une minute se rattrape en espaçant, pas en
   insistant. Témoins : web2 25/11, deux archives muettes à travers 10 s
   puis 45 s, le même fichier relu 3/3 en 213-240 ms deux minutes plus tard
   (run rendu exit 1, sonnerie annulée, pour une lecture qui n'était pas en
   panne) ; ai-01 18/11, idem, servies en 154 ms juste après ; po-2027, 2
   relances sur 7 récupérées. Le coût est **borné** : pause et essai sont
   comptés dans un budget **global au tir** (`STORE_SECOND_RETRY_BUDGET_S`,
   150 s, réglable par `--second-retry-budget` ; `0` = désactivée). La borne
   est une durée, pas un nombre : le prédicat strict `dépensé + pause < budget`
   donne 4 relances quand l'essai échoue aussitôt et 3 quand il dure ses 10 s,
   sous le
   budget d'archives de #4661 qui reste le plafond dur. Au-delà, la lecture
   reste muette et le refus est **compté**. Compteurs `second_retried`,
   `second_recovered`, `second_skipped` (= `second_disabled` +
   `second_exhausted`), `second_spent_s` dans
   `read_telemetry` ; la ligne stderr porte « 2e relance N (M récupérée(s),
   K sans budget, S s) » **seulement quand il y a eu une seconde relance ou
   un refus** — la ligne d'un tir sain reste byte-à-byte celle d'avant. La
   seconde relance soigne le **verdict** (`failed` compte toujours les
   essais muets) : une mesure complète n'efface pas les chiffres.

---

## Plafond dit explicitement

- **L'organe ne voit que les escalades postées.** Une lane qui n'escalade pas
  reste invisible — c'est pourquoi le point 1 n'est pas négociable, et pourquoi
  la sonde de siège (`check-mcp-seats.py`, PR #4518) existe : elle rend la
  dégradation visible sans attendre la bonne volonté de la lane.
- **La sonnerie ne dépend d'aucune horloge partagée** ; elle dépend de la lane
  qui exécute l'organe pendant son cycle. Câbler l'organe dans le pré-vol
  (`/continue`, `/coordinate`) est une décision du coordinateur, hors du
  périmètre de #4517.
- **« 2 cycles » est une convention**, pas une mesure de la difficulté de
  réparation : elle borne le silence, elle ne juge pas le travail.
- **Une escalade ouverte sort de la lecture avec son archive (#5002).** L'organe
  est sans état : il lit l'intercom vivant et les archives de condensation
  créées dans les 48 dernières heures. Un `[DEGRADED]` dont la dernière copie
  vit dans une archive plus vieille n'est plus lu — plus compté, plus sonné,
  et jusqu'ici sans un mot. L'organe **date désormais cette sortie** : pendant
  le dernier délai de sonnerie, il imprime sur stderr
  `WARNING: escalade qui sort de la fenetre de lecture — <lane> … archive <nom> …
  sortie à <instant>` et, dans le rapport, une ligne `[fenetre de lecture]` ;
  le verdict ne change pas (l'escalade reste due). **L'asymétrie est
  volontaire** : le rapport décrit l'état (une ligne par escalade ouverte
  datable), l'avertissement est une alarme (limité à l'horizon de sonnerie) ;
  le JSON porte la liste complète. **L'avis voyage avec la sonnerie** : il est
  écrit dans le post du dashboard **global**, que toutes les lanes lisent à
  chaque cycle — le stderr seul ne toucherait que la lane qui lance l'organe.
  Depuis #5041, seuls les avis des escalades **réparables** y voyagent :
  l'avis d'une escalade rangée à part reste sur la sortie de l'organe (stderr,
  rapport, JSON), la sonnerie ne nomme aucune d'elles.
  Réserve honnête : la sonnerie est **mutée** une fois par tranche de 24 h
  par lot (#4896) ; l'avis atteint donc la lane **au plus tard à la sonnerie
  suivante**, pas à l'instant de l'annonce. Relevé du 29/11 : le *listing du
  store* lu au hub donne 12 363 archives sur 95 dashboards, 12 079 hors
  fenêtre (`workspace-CoursIA` : 2 815) ; un miroir de siège, non purgé,
  énumère 2 750 entrées (37 groupes) — l'écart est l'écart listing/miroir de
  #4981 lui-même. La conclusion (tout relire à chaque cycle est hors de
  portée) tient à l'une ou l'autre échelle.
- **Le census du journal referme le trou (#5002).** L'action `census` du store
  (RSM) rend les lignes archivées **portant un tag**, de n'importe quel âge :
  le journal est l'enregistrement permanent derrière la fenêtre glissante.
  Mesuré le 29/11 sur le journal réel (136 307 lignes, 308 Mo) : **193–373 ms**
  pour les 700 lignes marquées — une requête là où la passe d'archives payait
  ~1 100 lectures pour 48 h. L'organe l'appelle **clé par clé**, avec
  l'identité de chaque dashboard listé : l'appel global rendait 300 075
  caractères, le serveur tronque toute sortie d'outil à 300 000 — JSON cassé,
  exit 1 sur tous les sièges, sonnerie annulée (mesuré 29/11 ; clé par clé :
  95 clés, 2,8 s, aucune troncature). Une clé muette, non servie ou tronquée
  est **nommée** et les autres restent lues. L'appel porte `maxChars: 0` : le
  census est borné par défaut (#5342), l'organe a besoin de toutes les lignes,
  et il pagine lui-même au-delà du plafond de sortie. Passé le budget de la passe,
  les clés restantes sont nommées non lues. Ce budget vaut **2,5 s par clé,
  plancher 60 s** : 60 s fixes laissaient 14 à 19 clés sur 95 non lues à
  chaque passe sur les sièges hors LAN (web1, web2, mesuré le 29/11).
  Kill-switch : `ORGAN_CENSUS_SCALED_BUDGET=0` rétablit les 60 s fixes.
  Le store ne décide de rien (les fermetures restent
  résolues par la logique unique de l'organe). **Non servi n'est jamais
  « aucune escalade »** : un siège dont le build ne connaît pas l'action, un
  PG muet, un kill-switch → un `WARNING` qui nomme la cause, et le verdict de
  la lecture habituelle. Kill-switch : `ORGAN_CENSUS=0`. Le store **ne sert
  jamais une liste partielle** : un census muet est `success:false` avec la
  raison (`pgCensusWindow`).
  **Le census doit voir les deux formes.** L'organe accepte une déclaration
  ou une réparation par son tag **ou** par le jeton en tête du corps. Mesuré
  le 29/11 sur la fenêtre lue (95 clés, 5 851 entrées) : **97 réparations sur
  215** et 32 déclarations sur 75 n'ont **que** le jeton. Un census qui ne lit
  que la colonne `tags` rend la déclaration taguée d'il y a dix jours sans la
  réparation non taguée qui la ferme : la passe réelle comptait 107 échéances
  dépassées contre 18 sur la fenêtre seule, sans pouvoir dire lesquelles
  étaient fausses. Le serveur
  annonce donc `leadingTokens: true` quand il lit aussi le jeton de tête ;
  sans cette annonce, le census n'est **pas servi** et la fenêtre reste la
  seule lecture.
  Témoins : `scripts/testing/python/test_degraded_escalations_window_exit.py`
  (sortie de fenêtre), `scripts/testing/python/test_degraded_escalations_census.py`
  (census).

---

**Voir aussi :** [`escalation-protocol.md`](escalation-protocol.md) (escalade de
**capacité**, 5 niveaux — axe différent) · [`deny-fallback-probe.md`](deny-fallback-probe.md)
(le repli deny qui n'existe pas) · [`tool-availability.md`](../../../.claude/rules/tool-availability.md)
(STOP & REPAIR).
