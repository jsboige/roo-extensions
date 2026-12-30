#!/usr/bin/env python3
"""collect_open_user_questions.py — organe « questions ouvertes flotte » (#4821, volet b).

Directive owner 17/11 : « Il faudrait que tout le monde puisse me présenter les
questions de tout le monde car mon attention sur les 40 fenêtres ouvertes est
une ressource rare. » Depuis le mandat user du 05/12, l'entrée ASK-USER
de chaque lane sur le dashboard global EST son registre (plus de registre local) ;
cet organe RECONSTRUIT la vue transverse depuis les dashboards servis par le **store
PG** (autorité depuis #4131 G-DASH), en lecture seule, sans muter quoi que ce
soit. Le miroir G: n'est qu'un export dérivé : il reste un canal de rejeu
**explicitement dégradé** (`--mirror`, ou repli automatique quand le store est
illisible — la sortie est alors étiquetée, et l'exit code est 1 : le miroir
n'est pas une mesure, #5384) :

  - **vue global** : pour chaque lane, la **dernière** entrée ASK-USER du
    dashboard global (une entrée plus ancienne de la même lane est remplacée
    par la plus récente — la vue est repostée à chaque changement, #5051), avec
    ses questions parsées et leur âge tel que la lane le porte ;
  - **hors global** : les entrées qui posent une question au user sur un
    dashboard machine/workspace **sans** entrée ASK-USER global au moins aussi
    récente de la même lane — le trou exact que la directive nomme (cas
    fondateur Q-P2023-9 : invisible tant qu'aucun relais manuel).

L'organe ne statue jamais : pas de seuil de vétusté, pas de fermeture, pas de
« devrait ». Il rend des faits datés (âge par question, lane porteuse, entrée
remplacée ou non). L'entrée ASK-USER de chaque lane reste l'unique état ; la
sortie reste une vue, jamais un second état.

Entrées reconnues comme « question au user » (cf. check-degraded-escalations
#4517 — une mention en prose ne compte pas) :
  - premier token du corps utile : `[ASK-USER]` ou `[ASK USER]` ;
  - tag `ask-user` dans la ligne `[tags: ...]`, SAUF si le premier token est un
    autre en-tête (`[REPLY]`, `[DONE]`, `[MANDATE]`, `[DEGRADED]`, …) — un
    cross-post de réponse taggé `ask-user` masquait l'entrée de sa lane (#5104) ;
  - `[ASK-USER][CLOS]` = entrée de CLÔTURE : « 0 question ouverte », jamais
    « format non parsé ».

Formats de question lus (#5104, corpus réel du 07/12) : Qid en tête
(`- **Q4** (26 j) — …`, `### Q7 — …`), titre numéroté en gras (`**1. …**`),
titre en gras portant un Qid ou un âge (`**Nouvelle — Q92 : …** (0 j)`), champ
du mandat sur la ligne (`… Demandé : … Close quand : …` — le champ ne clôt
pas la question). Une question citée close (`Q89 — close le 07/12`) reste
visible mais n'est pas comptée ouverte. Les `[PART n/N]` d'un même append
(#1589) sont recollés ; une partie orpheline est déclarée.

Volet 3 (#5104, corpus du 08/12, 15 déclarations rendues « non parsées ») :
la numérotation de liste est tolérée devant les formes déjà lues (`### 1. Q-…`,
`1. **Q-P2026-1 (56 j)** — …`, `1. **#23276** — …`, `1) nom — … (2 j)`) ; une
question peut être portée par la ligne de déclaration elle-même — un Qid
unique hors gras (`Q-po2028-19 **étendue**`), les champs du mandat sur la
ligne (une seule ligne qui porte `Demandé/Sans réponse/Recommandation`), ou
les champs en dessous quand aucune question n'est listée ; un titre en gras
sans Qid est une question quand sa suite porte un âge déclaré (`**A7 — … ?**
Sans réponse depuis 2 j`). Une clôture peut être écrite **en prose**
(« plus aucune question ouverte ») : lue close seulement si rien ne la
contredit — ni question listée, ni question portée par la déclaration
elle-même, ni compte de questions ouvertes annoncé par l'entrée, ni champ de
demande (en tête de ligne ou en ligne sur la déclaration), ni « … restent
ouvertes » ; une question fermée à tort disparaît de la vue, la direction
coûteuse. Quand la déclaration porte un libellé de clôture (`**CLOSE : …**`),
la phrase de clôture peut vivre dans le corps (« n'a aucune autre question
ouverte ») : lue close, elle aussi sous les mêmes gardes. Une sous-ligne
`[ASK-USER][CLOS]
Q25 — …` citée dans une entrée qui liste encore des questions est lue close,
visible et non comptée ; un Qid annoncé sur la déclaration et listé dessous
compte une fois. Un corps qui annonce des questions sans ligne reconnue reste
« format non parsé », visible dans l'en-tête markdown (`unparsed_lanes`,
`warnings` en JSON) ; le compte que la lane annonce elle-même (« 3 questions
ouvertes », « 3 décisions ouvertes », « questions ouvertes (15) », « les 30
autres ouvertes ») ou qu'elle dit ne pas reposter (« ne reposte donc pas les
22 autres ») est confronté au compte lu (`declaration_note_lanes`) — une
déclaration lue à moitié se voit au lieu de se taire. L'organe ne statue pas :
il rend l'écart, daté ; l'entrée de la lane reste l'état.

Volet 7 (#5104, `global` 30 j au 20/12, 3 448 déclarations) : la déclaration
se lit aussi sous un titre ATX (`## [ASK-USER] <lane> — …`, 106 d'entre
elles) et le numéro d'un champ peut être entre parenthèses (`(1) Ce qui se
passe :`) — la question que le titre porte y restait « non parsée ». Un
titre qui s'ouvre sur une marque de clôture, ou qui couvre plusieurs blocs de
champs, n'est pas une question : c'est l'en-tête d'une vue consolidée, et
l'entrée reste « non parsée ». Les items de liste que la lane range sous une
rubrique « Répondues », et la réponse datée en tête d'un Qid (`Q34 —
répondue le 15/12`), sont lus closes : la question répondie comptait ouverte,
et l'écart « N lues pour M annoncées » venait de l'organe.

    python collect_open_user_questions.py                 # bloc markdown
    python collect_open_user_questions.py --json          # même matière en JSON
    python collect_open_user_questions.py --dashboard-file f.md   # fixture/test
    python collect_open_user_questions.py --now 2026-11-18T06:00:00Z

Codes de sortie :
    0   bloc rendu (avec ou sans questions — un « zéro question » n'est rendu
        que si TOUS les dashboards ont été lus)
    1   instrument cassé (import/transport levé) — distinct d'une lecture ratée
    2   instrument défaillant (dashboard illisible, source absente ou sans
        dashboard) — un fichier muet n'est jamais un « zéro question »
        (fail-closed)

Journal du `global` (#5104, volet 2) : la vue vivante ne retient que les
derniers posts — mesuré le 05/12 (ai-01) et le 08/12 : 6 lanes, une entrée
condensée quelques minutes après son post. L'organe lit donc AUSSI le journal
PG du `global` (census des rangées archivées portant une déclaration ASK-USER,
borné par `--journal-days`) et garde, par lane, la déclaration la plus
récente des DEUX lectures (`source` : `live` ou `journal`). Une entrée
condensée reste dans la vue ; les `[PART n/m]` d'un même append y sont
recollés comme sur la vue vivante.

Mesuré le 08/12 (3 297 rangées, 15/10 → 08/12) : 2 j = 3 pages, 7 j = 9 pages
(911 rangées, 62 lanes), 30 j = 21 pages (5,2 Mo de corps) — au-delà du plafond
de 20 pages de la primitive (`--journal-max-pages` le relève). Chaque page
d'un census re-tire toute la fenêtre depuis PG : l'horizon par défaut reste
court (7 j) et s'élargit sur demande.

Un journal non servi (PG muet, hôte ancien, plafond de pages) garde le code
de sortie et étiquette la vue « vivante seule » : c'est la vue d'avant, en
moins complet — jamais un « zéro question » ; une lane absente a donc pu
déclarer depuis l'horizon lu. Limites : (a) la vue vivante du dashboard
`global`, celle qu'un humain lit, ne change pas — la règle « relire et
reposter » (#5051) reste la sienne ; (b) une entrée global plus récente de la
même lane est lue comme couvrant les questions hors-global de cette lane sans
preuve de contenu.

Blocs épinglés du `global` (#5148) : un bloc par lane, écrit par son
propriétaire (`update section:"pinned"`, create-or-replace), que la
condensation ne réécrit jamais — ms#2097, servi depuis rx#5173. L'organe le
lit AUSSI (`read section:"pinned"` : un appel de plus, sur le store seul — un
bloc vit dans le journal PostgreSQL, ni le miroir ni `--dashboard-file` ne le
portent) et le fait entrer dans la MÊME liste que l'intercom : par lane, la
déclaration la plus récente des TROIS lectures l'emporte (`source` :
`pinned`). Seuls les blocs du `global` entrent dans la vue : l'extension aux
tableaux machine/workspace n'est pas établie (#5148). Un bloc ne porte aucun
tag — sa déclaration se lit au même jeton `[ASK-USER]` qu'une entrée de
l'intercom, en tête de sa première ligne (le cas échéant sous un titre ATX) ;
un bloc sans ce jeton n'est pas un registre (handover, lane arrêtée) et
n'entre pas dans la vue — sa lane est nommée : `pinned.without_token` en
JSON, sur la ligne de synthèse du markdown (#5863 ; `## ASK-USER — …` sans
crochets n'est pas le jeton). Aucun format de bloc n'est imposé : les
questions se lisent par les formes déjà reconnues.

Une vue épinglée non servie (PG muet, hôte sans moitié PG, hôte antérieur à
la section) garde le code de sortie et étiquette la vue « blocs épinglés non
lus » — jamais « aucun bloc » : une lane qui range son registre là n'est
simplement pas lue.
"""

import argparse
import importlib.util
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

DEFAULT_SHARED = Path("G:/Mon Drive/Synchronisation/RooSync/.shared-state")


def resolve_mirror_dashboards_dir(env=None):
    """Répertoire des dashboards du miroir — MÊME résolution que l'organe des
    escalades (check-degraded-escalations.py) : $ROOSYNC_SHARED_PATH d'abord,
    puis la disposition d'ai-01 (#5252 — un défaut figé sur G: rendait exit 2
    sans vue sur un siège dont le miroir vit ailleurs)."""
    env = os.environ if env is None else env
    return Path(env.get("ROOSYNC_SHARED_PATH") or DEFAULT_SHARED) / "dashboards"


_HERE = Path(__file__).resolve().parent


@lru_cache(maxsize=1)
def _load_store_reader():
    """Primitives de lecture store du lecteur d'escalades (#4517/#4519) :
    transport MCP `call_dashboard_tool`, parse JSON `entries_from_store_json`,
    resolution bearer `resolve_env_file` + `resolve_proxy_config` +
    `load_organ_env_file`. Meme transport, meme precedence — la lecture prend
    le chemin de l'ecriture."""
    spec = importlib.util.spec_from_file_location(
        "check_degraded_escalations", _HERE / "check-degraded-escalations.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

# Mêmes primitives que check-degraded-escalations.py (l.154-195) : le format
# intercom du miroir est un contrat partagé, pas une coïncidence.
ENTRY_RE = re.compile(r"^### \[(?P<ts>\d{4}-\d{2}-\d{2}T[^\]]+)\] (?P<lane>\S+)\s*$", re.M)
TAGS_RE = re.compile(r"^\[tags:\s*(?P<tags>[^\]]*)\]", re.M)
META_LINE_RE = re.compile(r"^\[(?:msg|reply-to|ack|tags):[^\]]*\]$")

ASK_USER_TAG = "ask-user"
# Journal du `global` (#5104, volet 2). Le census sert une rangée dont le tag
# OU le jeton de tête vaut un des tags demandés : les deux graphies de la
# déclaration sont demandées — mesuré le 08/12, `[ASK USER]` seul (sans le
# tag) porte 8 rangées de plus sur tout le journal, 3 sur les 7 derniers jours.
JOURNAL_TAGS = (ASK_USER_TAG, "ask user")
JOURNAL_KEY = "global"
# Horizon par défaut : 7 j = 9 pages mesurées le 08/12 (30 j en demandait 21,
# pour un plafond de 20). 0 = ne pas lire le journal.
DEFAULT_JOURNAL_DAYS = 7
# Plafond de budget d'une lecture du journal : 10 min, au-delà la vue reste
# « vivante seule » (jamais un blocage de l'organe sur un siège très lent).
JOURNAL_BUDGET_MAX_S = 600.0
ASK_USER_HEADER_RE = re.compile(r"^\[\s*ASK[- ]USER\s*\]", re.I)
# Blocs épinglés du `global` (#5148). La vue en est servie par `read
# section:"pinned"` sur la clé du journal : l'identification d'un `read`
# (type, machineId, workspace) est celle de `read_arguments_for_key`, seule
# la section change — même principe que `read_archive_arguments_for_key`.
PINNED_KEY = "global"

# --- Déclaration d'une question dans une entrée consolidée (#5104) ----------
#
# Trois formes vivent sur le `global` (corpus du 07/12, 21 entrées lues) :
#   canonique  `- **Q4** (26 j, EPIC #19571) — architecture`
#   numérotée  `**1. Q95 (posée ce 06/12) — …**`
#              `**2. Canal d'alerte de po-2023 — sans réponse depuis 4 j.**`
#   mandat     `- **Q1. Remplir les accès dans le coffre** (…) : …`
#              `### Q7 — NOUVELLE (sans réponse depuis 0 j) : …`
#              `**Nouvelle — Q92 : …** (0 j)`
# Une ligne-question OUVRE un bloc ; les lignes de CHAMP du mandat
# (`- Ce qui se passe`, `- Demandé`, `- Sans réponse`, …) décrivent, elles ne
# posent pas. Une question citée close (`Q89 — close le 07/12`) reste visible
# mais ne compte pas parmi les ouvertes.
# Trois formes mesurées sur le `global` du 07/12 (#5104) : la forme chiffrée
# historique (`Q18`, `Q-po2026-9`), la forme sans chiffre (`Q-GOOGLE`,
# `Q-NOUVEAU-DRIVE` — posée ainsi par les lanes, lue `None` avant le correctif)
# et l'identifiant `C-NNNNN` d'une Concern (`C-30393`). La forme chiffrée passe
# EN PREMIER : `Q-po2026-9` doit matcher entier avant que l'alternative
# `Q-NAME` ne le coupe à `Q-po`.
QID_PAT = r"(?:Q[A-Za-z0-9_-]*\d[A-Za-z0-9_-]*|Q(?:-[A-Za-z][A-Za-z0-9_-]*)+|C-\d+)"
QID_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])(" + QID_PAT + r")(?![A-Za-z0-9_])")
# #5810 : après le `+` qui suit un Qid en tête, un SECOND Qid fait un
# récapitulatif de plusieurs questions (`Q82 + Q84 + … = une seule fenêtre
# UAC`, qui n'en pose aucune) ; un jeton qui n'est pas un Qid est l'alias de
# LA question (`Q19 + Z16 — répondue le 21/12`), voir parse_question_line.
RECAP_NEXT_QID_RE = re.compile(r"\+\s*" + QID_PAT + r"(?![A-Za-z0-9_])")
# Numérotation de liste tolérée devant chaque forme de titre (#5104 volet 3,
# mesuré le 08/12 : `### 1. Q-2026-12-07-2 — …`, `1. **Q-P2026-1 (56 j)** —
# …`, `1. **#23276** — …` — trois lanes, 21 questions, rendues « non
# parsées » pour un numéro de liste).
LIST_PREFIX = r"(?:\d{1,3}[.)]\s+)?"
HEADING_PREFIX = r"(?:[-*]\s+|#{1,6}\s+)?" + LIST_PREFIX
# Le contenu d'une parenthèse s'arrête au `)` qui la ferme, sauf celui d'une
# citation entre guillemets : `(0 j ; répondue « Ok pour a) » le 06/12)`
# (#5224). Lu avec `[^)]*`, il s'arrêtait au `)` de la citation et la queue
# de la parenthèse passait dans le sujet. Un `«` que sa ligne ne ferme pas
# reste un caractère ordinaire : seule une citation fermée portant un `)`
# change la capture (store + journal, 08/12 : 20 436 lignes de déclaration à
# parenthèse, 54 captures contenant un `«`, aucune non fermée ; une seule
# ligne voit sa capture changer — celle de l'issue).
PAREN_CONTENT = r"(?:[^)«\n]|«[^»\n]*»|«(?![^»\n]*»))*"
QID_HEAD_RE = re.compile(
    r"^\s*" + HEADING_PREFIX + r"\*{0,2}(?P<qid>" + QID_PAT + r")\*{0,2}"
    r"\s*(?:[.):]\s*)?(?:\((?P<paren>" + PAREN_CONTENT + r")\))?\s*(?P<rest>.*)$")
NUM_BOLD_RE = re.compile(
    r"^\s*" + HEADING_PREFIX + r"\*{2}(?P<num>\d{1,3})[.)]\s+(?P<title>[^*]*?)\*{2}"
    r"\s*(?:\((?P<paren>" + PAREN_CONTENT + r")\))?\s*(?P<rest>.*)$")
BOLD_TITLE_RE = re.compile(
    r"^\s*" + HEADING_PREFIX + r"\*{2}(?P<title>[^*]+?)\*{2}"
    r"\s*(?:\((?P<paren>" + PAREN_CONTENT + r")\))?\s*(?P<rest>.*)$")
# Item de liste numéroté dont le NOM en gras n'est ni un Qid ni un libellé de
# champ : `1. **#23276** — Rotation du mot de passe…`, `3. **PATH machine
# `dotnet`** — GO donné…` (po-2028:CoursIA-2, 5 questions). Un libellé de
# champ se reconnaît à sa ponctuation (`**Ce qui se passe.** …`,
# `**Ce qui se passe** : …`) : il décrit, il ne pose pas.
NUM_NAME_BOLD_RE = re.compile(
    r"^\s*\d{1,3}[.)]\s+\*{2}(?P<name>[^*]+?)\*{2}(?P<after>.*)$")
# Marque de clôture qu'une parenthèse d'âge porte en queue : `(31 j, close)`,
# `(8 j, fermée)`. UNE définition, deux lecteurs — le bord de parenthèse
# (#5214, `PAREN_CLOSED_EDGE_RE`) et l'item numéroté que cette parenthèse
# clôture (`NUM_TAIL_AGE_RE`) : un vocabulaire recopié dériverait en silence.
CLOSED_MARK = r"(?:close?[sd]?|clos|ferm[ée]e?s?|retir[ée]e?s?)"
# Item de liste numéroté en clair, clos par une parenthèse d'âge : `1) Jumeau
# C# 03j — solveur LP pur-BCL … (2 j)`, `2) #27076 — texte McSherry … (8 j)`
# (po-2023:CoursIA-2, 4 questions). La parenthèse peut porter la clôture
# après l'âge — `(8 j, close)` : sans cette queue la ligne n'était NI ouverte
# NI fermée, elle sortait de la vue (fusion à blanc po-2024 ⊕ volet 3, 08/12).
NUM_TAIL_AGE_RE = re.compile(
    r"^\s*\d{1,3}[.)]\s+(?P<title>.+?)\s*"
    r"\((?P<paren>[^()]*?\d+\s*(?:j\b|d\b|jrs?\b|jours?\b|days?\b)\s*"
    r"(?:[,;]\s*" + CLOSED_MARK + r"\s*)?)\)\s*$",
    re.I)
ISSUE_REF_RE = re.compile(r"#\d{1,6}")
# --- Volet 4 : le tableau (#5104) --------------------------------------------
# La forme mesurée sur le `global` : l'IDENTIFIANT en première cellule
# (`| Q19 | oui/non : … | … |`, po-2024:roo-extensions 03/12 ; `| **Q4**
# (49 j) | EPIC #19571 : … | … |`, po-2028:CoursIA 10/12), le GROUPE en
# première cellule — une LETTRE seule, les issues dans la deuxième, l'âge
# dans une cellule pure (`| **A** | panel humain — #20222, #10355, #17578 |
# 0 j | … |`, ai-01:CoursIA-2 07/12). Les tableaux de suivi d'issues
# d'Epita/nanoclaw portent des issues en deuxième cellule eux aussi, MAIS
# PAS D'ÂGE pur dans la ligne (mesuré 10/12 : 41 lignes, 0 question) :
# c'est l'âge qui dit « question user en attente », pas les issues.
TABLE_AGE_CELL_RE = re.compile(
    r"^~?\s*\d+(?:[.,]\d+)?\s*(?:j\b|d\b|jrs?\b|jours?\b|days?\b)$", re.I)
TABLE_GROUP_RE = re.compile(r"^[A-Z]$")
# Volet 4 (T3) : le TITRE NUMÉROTÉ de section, sans gras et sans Qid en tête
# — `### 1. Paquet UAC prêt (2 j) — une seule fenêtre pour trois gestes`
# (po-2023:Maintenance, 08/12). Le titre ne pose une question QUE s'il porte
# un Qid (`### 2. Redémarrage de po-2028 (Q31, GO du 06/12) — fenêtre
# reprise`) ou un âge ; sans l'un ni l'autre c'est une rubrique de service
# (`### 1. Ce qui se passe (MESURÉ le 02/12, 21:21 → 22:40, lecture seule)`,
# web2 ; `### 1. Démarrer W3SVC (service web complet)`, ai-01 — mesuré 10/12 :
# elles restent non lues, l'heure n'est pas un âge).
NUMBERED_HEADING_RE = re.compile(
    r"^\s*#{1,6}\s+(?P<num>\d{1,3})[.)]\s+(?P<title>.*\S)\s*$")
# Âge déclaré avec un signe d'approximation ou de majoration : `~2 j`,
# `< 1 j` (po-2025:roo-extensions 05/12, 7 titres) — AGE_ANYWHERE_RE ne voit
# ni l'un ni l'autre. `< 1 j` = moins d'un jour = 0 ; `~n j` = n au plancher,
# comme partout ailleurs.
AGE_APPROX_RE = re.compile(
    r"(?:sans\s+r[ée]ponse\s+depuis|depuis|pos[ée]e\s+il\s+y\s+a)\s*"
    r"(?P<sign>[~<>≤]?)\s*(?P<n>\d+(?:[.,]\d+)?)\s*"
    r"(?:j\b|d\b|jrs?\b|jours?\b|days?\b)", re.I)
# Compte de questions ouvertes que la lane annonce elle-même : « 2 questions
# ouvertes », « 3 questions personnelles ouvertes », « questions ouvertes
# (15) », « 1 question ouverte », « 0 question ouverte », « les 30 autres
# ouvertes » (ai-01:CoursIA-2 : 29 autres lues dans le tableau + la question
# neuve, lue sur son titre de section = 30 lues ; l'annonce vaut 31 au
# total et le garde en retient le MAX — l'écart lu/annoncé est nul par
# construction).
# Le nom varie : « 3 décisions ouvertes » (po-2023:Maintenance, 08/12 — le
# garde ne voyait pas le compte, la déclaration était lue comme UNE question
# et le signal se taisait), « 4 points ouverts », « 2 choix ouverts ».
# C'est l'oracle de rappel de l'organe : confronté au compte lu, il rend
# visible une déclaration lue à moitié — le signal « non parsé » ne se lève
# que quand AUCUNE question n'est reconnue (constat web2, #5104).
ANNOUNCED_WORD = {"aucune": 0, "zéro": 0, "zero": 0, "un": 1, "une": 1,
                  "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6,
                  "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "onze": 11,
                  "douze": 12, "quinze": 15, "vingt": 20}
ANNOUNCED_RE = re.compile(
    r"(?<![\w-])(?P<quant>plus\s+aucune|aucune|z[ée]ro|\d{1,3}|"
    + r"|".join(re.escape(w) for w in ANNOUNCED_WORD if w not in ("un", "une"))
    + r"|une?)\s+"
    r"(?:(?:questions?|d[ée]cisions?|points?|choix|arbitrages?)"
    r"\s+(?:[A-Za-zÀ-ÿ'’_-]+\s+){0,2}?ouvert(?:e|es|s)"
    r"|autres?\s+ouvert(?:e|es|s))\b", re.I)
ANNOUNCED_PAREN_RE = re.compile(
    r"questions?\s+ouvert(?:e|es)?\s*\(\s*(?P<n>\d{1,3})\s*\)", re.I)
# #5104 volet 6 : « N question(s) nouvelle(s) / neuve(s) », lu seulement quand
# l'entrée ne donne AUCUN compte « ouvert » (announced_open) : une question
# nouvelle est une question ouverte, et c'est alors le seul compte de l'entrée.
# Mesuré : `[ASK-USER] myia-ai-01:CoursIA — 15/12 01:02Z — … 1 question
# nouvelle (Z30) — *Ce qui se passe* : … *Demandé* : …` : le compte n'était
# pas lu, la question écrite en paragraphe restait hors de la vue (0 lue,
# entrée « non parsée »). Les mots ZÉRO et le chiffre `0` restent hors du
# compte (« aucune question nouvelle », « 0 question nouvelle » sans compte
# ouvert ne disent pas combien restent ouvertes : lire 0 lèverait une note
# d'écart fausse) ; `pas de question nouvelle` et `sans question nouvelle`
# n'ont pas de numéral.
ANNOUNCED_NEW_RE = re.compile(
    r"(?<![\w-])(?P<quant>\d{1,3}|"
    + r"|".join(re.escape(w) for w in ANNOUNCED_WORD
                if ANNOUNCED_WORD[w] >= 1 and w not in ("un", "une"))
    + r"|une?)\s+questions?\s+(?:nouvelles?|neuves?)\b", re.I)
# Un compte de nouvelles que suit un compte OUVERT explicite n'est pas le
# total des ouvertes : « Incident Sonnet de la nuit : 2 questions nouvelles,
# 1 toujours ouverte (Terra) » (po-2025:claudish, 11/12) — y lire 2 levait une
# note « 3 lues pour 2 annoncées » sur une entrée saine. La tête d'annonce est
# alors coupée au premier « toujours / reste(nt) … ouverte(s) » ; sans lui, un
# compte de nouvelles est bien le compte des ouvertes de l'entrée. Revue ai-01
# du 18/12 (rx#5429) : ce compte ne se lit que dans la PHRASE du compte de
# nouvelles (borné par announced_open) — « Une question nouvelle. Le ticket
# reste ouvert. » annonce 1, le « reste ouvert » d'une phrase ultérieure
# n'étant le total de rien. Revue indépendante du 18/12 (6404162975) : dans la
# même phrase, le compte n'est éteint que par un renvoi SANS SUJET (« , 1
# toujours ouverte », « le reste est ouvert ») ; un « reste ouvert » qui a un
# sujet à lui n'est le total de rien — « Une question nouvelle, le ticket
# reste ouvert. » annonce 1.
ANNOUNCED_STILL_OPEN_RE = re.compile(
    r"\b(?:toujours|reste(?:nt)?|encore)\b[^.;]{0,60}\bouvert(?:e|es|s)?\b", re.I)
# Mots qui, entre le compte de nouvelles et le « toujours / reste … ouvert »,
# n'y introduisent aucun sujet : articles, copules, renvoi au reste.
STILL_OPEN_LINK_WORDS = frozenset(
    "autre autres est et encore la le les ne non ou pas plus reste restent "
    "sont toujours un une".split())
# Mesuré par l'oracle (corpus 08–15/12) : « **3 questions + 2 gestes.** Entrée
# reposée : deux questions nouvelles (Google Drive, mises à jour automatiques) ;
# le reste est inchangé. » (ai-01:LivresAgités, 09/12). Le TOTAL de la lane
# (« 3 questions ») n'est pas de la forme « N questions ouvertes » : il ne faut
# pas le remplacer par le compte de nouvelles (2) — les 4 questions lues
# lèveraient une note d'écart. Ce tour se reconnaît à la forme nominale
# « N questions + … » sans adjectif, où qu'il soit écrit AVANT le compte de
# nouvelles ; le compte de nouvelles est alors écarté et la lecture reste
# celle d'avant. Mesure du 18/12 (revue ai-01 de rx#5429) : dans l'entrée
# mesurée, six mots séparent le total du début de la ligne (« [ASK-USER] lane
# — date heure — 3 questions + 2 gestes. ») — une fenêtre de trois mots ne le
# voyait pas, et l'entrée n'était saine que par le « reste ouverte » d'une
# phrase ultérieure, que lisait le compte « toujours ouverte ».
# Revue indépendante du 18/12 (6404162975) : le total nu se lit sur la LIGNE
# DE DÉCLARATION et elle seule. Mesure du 18/12 (corpus des 15/12 et 18/12,
# 1 650 déclarations) : 82 totaux nus, tous sur cette ligne (80 en première
# ligne, 2 sous un filet `-----`), un seul suivi d'un compte de nouvelles ; un
# total cité dans le corps (« La note du 09/12 disait 3 questions + 2 gestes.
# ») est l'état d'un autre jour, pas celui de l'entrée.
ANNOUNCED_BARE_TOTAL_RE = re.compile(r"\d{1,3}\s+questions?\s*\+", re.I)
# Revue ai-01 du 18/12 (rx#5429, CHANGES_REQUESTED) : une mention CONDITIONNELLE
# n'annonce rien — « On ne repostera que si une question neuve apparaît. »
# suivie d'une ligne de suivi « Piste de suivi. Demandé : (a) ou (b). Sans
# réponse : … » : lue comme un compte (1), elle ouvrait une place et faisait
# remonter la ligne de suivi comme demande utilisateur, l'entrée « parsée » ;
# sur `main` elle reste « non parsée », donc visible. La condition se lit dans
# la PHRASE du compte (bornes `.` `;` `!` `?` et fin de ligne) AVANT lui : posée
# dans une phrase antérieure, elle ne retire rien à l'annonce qui suit. Sont
# des conditions : `si` (aussi `sauf si`, `que si`), `au cas où`, `cas
# échéant`, `à moins que`, `pourvu que`, `à condition que`, `en cas de`,
# `hypothèse` ; un verbe au conditionnel collé au numéral (« ouvrirait une
# question nouvelle ») ; un conjonctif temporel collé au numéral (« dès qu'une
# question nouvelle apparaît »). N'en sont pas : `dans ce cas`, `sauf` (« sauf
# une question nouvelle » annonce celle-là), ni aucun mot APRÈS le compte — un
# titre de question porte souvent un « si » ou un point d'interrogation.
# Revue indépendante du 18/12 (rx#5429, 6404162975) : le conditionnel se
# reconnaît au RADICAL du verbe, non au suffixe `rait` — « Suite au retrait
# d'une question nouvelle », « L'extrait d'une question nouvelle », « le
# portrait d'une question nouvelle » sont des phrases affirmatives ; un nom en
# `-trait` lu comme un conditionnel effaçait l'annonce. Deux finales de radical
# ne se rencontrent pas dans un nom : voyelle + r — le 1er groupe (`compterait`),
# `ouvrirait`, `aurait`, `serait`, `irait`, `suffirait`, `s'agirait`, `dirait`
# — et voyelle + une lettre facultative + dr — la famille en -dre
# (`prendrait`, `répondrait`, `craindrait`), qui couvre aussi `viendrait`,
# `tiendrait`, `faudrait`, `vaudrait`. Seuls les radicaux hors de ces deux
# finales sont listés (`pourrait`, `devrait`, `mettrait`, `verrait`,
# `recevrait`, `connaîtrait`…) ; un verbe hors liste (`battrait`) compte comme
# une annonce — la question reste visible.
ANNOUNCED_CONDITIONAL_RE = re.compile(
    r"\b(?:si\b|cas\s+o[ùu]\b|cas\s+[ée]ch[ée]ant\b|hypoth[èe]s\w*|"
    r"[àa]\s+moins\s+qu(?:e\b|['’])|pourvu\s+qu(?:e\b|['’])|"
    r"[àa]\s+condition\s+qu(?:e\b|['’])|en\s+cas\s+d(?:e\b|['’]))"
    r"|(?:quand|lorsqu(?:e|['’])|d[èe]s\s+qu(?:e|['’]))\s*(?:\w+\s+){0,2}?$"
    r"|(?:\w+[aeiouyàâäéèêëîïôöùûüœ]r|\w+[aeiouyàâäéèêëîïôöùûüœ]\w?dr"
    r"|pourr|devr|mettr|vivr|suivr|courr|mourr|verr|recevr|a[îi]tr"
    r"|vaincr|rompr)"
    r"(?:ais|ait|aient|ions|iez)\s+(?:y|l[ea]|les|d['’])?\s*$",
    re.I)
SENTENCE_MARKS = ".;!?\n"
# L'entrée dit elle-même qu'elle ne reposte pas les autres questions
# ouvertes : « Cette entrée ne reposte donc pas les 22 autres » (po-2027:CoursIA,
# 08/12). La dernière entrée d'une lane fait foi : lues dans l'entrée
# précédente du journal, les 22 autres ne sont plus dans la vue. L'organe les
# invente d'autant moins qu'il le dit.
NOT_REPOSTED_RE = re.compile(
    r"\b(?:ne|n['’])\s+(?:re)?post\w*\s+(?:donc\s+)?(?:pas|plus)\s+les\s+"
    r"(?P<n>\d{1,3})\s+autres?\b", re.I)
# Clôture écrite en prose sur la ligne de déclaration — sans le jeton
# `[CLOS]` : « plus aucune question ouverte » (ai-01:Argumentum, 06/12),
# « n'a aucune autre question ouverte » (po-2025:claudish, 08/12 — la clôture
# restait « non parsée »). La forme est GLOBALE : « aucune question d'infra
# ouverte » (un sous-ensemble) ne ferme rien, et « aucune NOUVELLE question
# ouverte » non plus : celles d'avant peuvent rester ouvertes, le mot n'est
# pas absorbé.
PROSE_CLOSURE_RE = re.compile(
    r"\b(?:plus\s+aucune|aucune|z[ée]ro|0)\s+(?:autres?\s+|de\s+plus\s+)?"
    r"questions?\s+ouvert(?:e|es)\b", re.I)
# Libellé de clôture porté par la ligne de déclaration, suivi de `:` ou d'un
# tiret (`**CLOSE : …**`, `CLOSED —`). Il autorise la lecture d'une clôture en
# prose écrite dans le CORPS de l'entrée — « Le coordinateur n'a aucune autre
# question ouverte » (po-2025:claudish, 08/12) — que la déclaration ne porte
# pas elle-même. Sans ce libellé, la même phrase reste ambiguë : dans une
# entrée ordinaire elle peut citer l'état du voisin, et ne ferme donc rien.
# `[ASK-USER][CLOS]` en tête d'entrée n'a pas besoin de ce libellé : l'entrée
# est déjà de type clôture (`question_kind`). `**CLOSE.**` (point) n'en est
# pas un : il nomme la chose fermée, pas la fin de l'ensemble ouvert —
# sous-fermer laisse le signal visible, sur-fermer cache une question.
CLOSURE_LABEL_RE = re.compile(r"\bclos(?:e|ed|es|ure)?\b\s*[:\-—–]", re.I)
# Ce qui contredit une clôture en prose : un champ de demande (la lane demande
# encore oui/non) ou une question déclarée ouverte dans le corps.
DEMAND_FIELD_RE = re.compile(
    r"^\s*(?:[-*]\s+|#{1,6}\s+)?(?:\d{1,3}[.)]\s+)?\*{0,2}(?:"
    r"ce qui (?:est|serait|vous est) demand[ée]|ce qui est demande|"
    r"ce que (?:je|la lane|tu|vous)\s+(?:te |vous )?demand[ée]|"
    r"demand[ée]|demande\b)", re.I)
# Le même champ, écrit EN LIGNE sur la déclaration : `[ASK-USER] … — plus
# aucune question ouverte ; ce qui est demandé : (a) …`. `DEMAND_FIELD_RE`
# est ancré en tête de ligne et ne le voit pas (revue indépendante du 08/12,
# F2) : la clôture était acceptée alors que la lane demande encore oui/non.
DEMAND_INLINE_RE = re.compile(
    r"\b(?:ce qui (?:est|serait|vous est) demand[ée]|"
    r"ce que (?:je|la lane|tu|vous)\s+(?:te |vous )?demand[ée]|"
    r"demand[ée]s?\s*:|demande\s*:)", re.I)
# Le champ de demande écrit n'importe où dans le CORPS, sous sa forme à deux
# points : `Et ce qui est demandé : (a) …`. Il ne s'applique QU'À la clôture
# lue dans le corps (revue indépendante du 08/12, 2ᵉ passe) : sans lui, une
# déclaration `**CLOSE : …**` dont le corps demande encore oui/non rendait
# l'entrée close alors que `main` la montre « non parsée ». La forme à points
# est exigée — un `DEMAND_INLINE_RE` nu sur tout le corps refuserait la seule
# vraie clôture du corpus (ai-01:Argumentum cite « Go … pour tout ce qui est
# demandé »), mesuré.
BODY_DEMAND_RE = re.compile(
    r"(?:ce qui (?:est|serait|vous est)\s+demand[ée]|demand[ée]s?|demande)\s*:",
    re.I)
AFFIRMATIVE_OPEN_RE = re.compile(
    r"(?:rest(?:e|ent)|sont?|toujours|demeure(?:nt)?)\s+ouvert(?:e|es)\b", re.I)
# Familles des champs du mandat, telles qu'une ligne de déclaration les porte
# en ligne quand l'entrée tient en un paragraphe : `… Demandé : … Sans
# réponse : … Recommandation : …`.
MANDATE_FAMILIES = (
    ("demande", re.compile(r"\bdemand(?:é|e)s?\b", re.I)),
    ("sans-reponse", re.compile(r"\bsans\s+r[ée]ponse\b", re.I)),
    ("reco", re.compile(r"\brecommandation\b|\breco\b", re.I)),
    ("echeance", re.compile(r"[ée]ch[ée]ance", re.I)),
    ("close", re.compile(r"\b(?:clos(?:e|es)?|morte?)\s+(?:quand|[àa]\b)", re.I)),
)
CLOSED_FORM_ASK_RE = re.compile(
    r"\boui\s*/\s*non\b|\boui\s+ou\s+non\b|\bchoix\s+\([a-c]\)|\([a-c]\)\s+ou\s+\([a-c]\)",
    re.I)
# #5384 (seconde PR, 23/12, revue NanoClaw de rx#5667) : même BORNE que
# AGE_TAIL_RE — quatre chiffres au plus avant l'unité. `(115029d, close)` en
# tête de parenthèse se lisait 115 029 jours ; une durée réelle ne dépasse
# pas quatre chiffres, au-delà c'est un identifiant (SHA court) ou un chiffre
# faux.
AGE_RE = re.compile(
    r"^\s*(?P<n>\d{1,4}(?:[.,]\d+)?)\s*(?:j\b|d\b|jrs?\b|jours?\b|days?\b)", re.I)
# L'âge vit souvent APRÈS la date dans la même parenthèse : `(posée le 07/12
# vers 15:20Z, sans réponse depuis 0 j)`, `(votre Concern du 04/12, sans
# réponse depuis 3 j)`. Sans ce repli la question était lue sans âge (#5104).
# La garde `(?<![A-Za-z0-9/:.])` écarte `07/12`, `15:20Z` et `5.3`.
# #5384 (ai-01, 23/12) : `#158 (commit local `115029d`)` se lisait 115 029
# jours. Deux gardes, et les formes réelles restent lues (`4 j`, `2,3 j`,
# `10 days`, `3d`) :
#   - le nombre est BORNÉ : quatre chiffres au plus avant l'unité — au-delà
#     c'est un identifiant, pas un âge ;
#   - le jeton n'est pas COLLÉ à un caractère hexadécimal : ni lettre ni
#     chiffre avant (garde de gauche, élargie à `_`), ni après (`\b` refuse
#     `3d5` : `d` y est suivi d'un chiffre).
AGE_TAIL_RE = re.compile(
    r"(?<![A-Za-z0-9/:.：_])(?P<n>\d{1,4}(?:[.,]\d+)?)"
    r"\s*(?:j\b|d\b|jrs?\b|jours?\b|days?\b)", re.I)
# La forme décimale (`2,3 j`, `1.0 j`) est réelle : 11 occurrences mesurées le
# 08/12 sur 2 798 parenthèses (store + journal 60 j, 3 349 rangées). Sans le
# groupe décimal, le repli attrapait le chiffre de queue — `0,7 j` se lisait 7,
# `2,3 j` : 3, un âge faux dans l'arbitrage utilisateur (#5214).
# #5384 (seconde PR, 23/12) : même borne que AGE_RE et AGE_TAIL_RE —
# `sans réponse depuis 115029d` se lisait 115 029 jours (revue NanoClaw de
# rx#5667).
AGE_ANYWHERE_RE = re.compile(
    r"(?:sans\s+r[ée]ponse\s+depuis|depuis|pos[ée]e\s+il\s+y\s+a)\s*"
    r"(?P<n>\d{1,4}(?:[.,]\d+)?)\s*(?:j\b|d\b|jrs?\b|jours?\b|days?\b)", re.I)
# L'âge ÉTIQUETÉ d'un paragraphe (`Âge : 0 j.`, ai-01:CoursIA 12/12) : `age_in`
# ne lit qu'un préfixe ou une parenthèse, pas un libellé (#5104, volet 5).
PARAGRAPH_AGE_RE = re.compile(
    r"\b[aâ]ge\s*:\s*(?P<n>\d+(?:[.,]\d+)?)\s*(?:j\b|jours?\b)", re.I)
# Une ligne qui DÉCRIT le format du registre n'est pas une question : « Chaque
# entrée porte, dans le registre : ce qui est demandé, ce qui arrive sans
# réponse, la recommandation… » (po-2024:CoursIA, 29/10, deux rédactions) et
# « Pour chaque question : ce qui est demandé · ma recommandation · ce qui se
# passe sans réponse. » (ai-01:roo-extensions, 30/11) portent trois familles du
# mandat — des NOMS de champs, pas une question (#5104, volet 5).
FORMAT_NOTE_RE = re.compile(
    r"^(?:pour\s+)?chaque\s+(?:entr[ée]e|question)s?\b", re.I)
# Libellés des champs du mandat (5 champs) et des rubriques de service : une
# ligne qui s'ouvre sur l'un d'eux décrit une question, elle n'en pose pas.
# Volet 4 (F3, revue du 08/12) : un libellé NUMÉROTÉ restait lu comme une
# question dès que la ponctuation ne le trahissait pas (`1. **Ce qui est
# passé** — …`, sur-compte ; aucune lane du corpus touchée — mesuré 10/12,
# 0 sur-compte dans le corpus gelé). La garde se durcit sur le NOM du
# libellé, jamais sur « gras + tiret » : le titre en gras suivi d'un tiret
# est aussi la forme légitime d'une question (revue du 08/12). Deux ajouts :
#   - le NUMÉRO peut vivre DANS le gras (`**1. Ce qui se passe.** La PR …`,
#     ai-01:CoursIA-2 08/12 : 5 champs lus comme 5 questions pour 1
#     question annoncée) ;
#   - le vocabulaire gagne les libellés mesurés qui manquaient : « ce qui
#     est passé » (sans réfléchi), « Recommandé », « Mort », « Clôture »,
#     « Comment cette question meurt », « Comment la savoir morte » (10/12 :
#     85 lignes du corpus portent l'un d'eux en tête, toutes des champs).
#   - #5104 volet 7 : le NUMÉRO peut être entre parenthèses (`(1) Ce qui se
#     passe : …`, po-2024:roo-extensions 04/12 ; `(1) **Ce qui se passe** :`,
#     po-2028:CoursIA-2 06/12 ; `**(1) Ce qui se passe.**`, po-2023:CoursIA-2
#     14/12 — mesuré le 20/12 sur le `global` 30 j : 28 lignes, 5 entrées,
#     aucune lue comme champ). La question que le titre porte (volet 3, les
#     champs en dessous quand aucune question n'est listée) restait « non
#     parsée » pour cette seule ponctuation.
# Le préfixe (puce ou titre, numéro de liste, gras) est partagé avec les
# champs d'OUVERTURE de bloc ci-dessous : un préfixe recopié dériverait en
# silence.
FIELD_LINE_PREFIX = (r"^\s*(?:[-*]\s+|#{1,6}\s+)?"
                     r"(?:\*{0,2}\(?\d{1,3}[.)]\s+)?\*{0,2}")
FIELD_LABEL_RE = re.compile(
    FIELD_LINE_PREFIX + r"(?:"
    r"ce qui (?:se passe|s['’]est pass[ée]|est pass[ée]|a [ée]t[ée] pass[ée]|est attendu|est demand[ée]|arrive)|"
    r"ce que\s+(?:(?:je|la lane|tu|vous)\s+)?(?:te |vous )?recommande|"
    r"comment (?:savoir|v[ée]rifier|cette question meurt|la savoir morte)|crit[èe]re de mort|"
    r"demand[ée]|sans (?:r[ée]ponse|action)|recommandation|recommand[ée]|reco\b|échéance|echeance|"
    r"close quand|morte quand|morte?\b|cl[ôo]ture\b|quand\b|pour info|pour m[ée]moire|messageid|message id|"
    r"d[ée]tail|lane\b|ordre\b|en pause\b|d[ée]j[àa] r[ée]pondue|qui porte quoi|"
    r"[ée]tat de cette lane|gain attendu|fait [àa] conna[îi]tre|action\b|"
    r"effet de bord|closes? cit[ée]es?)", re.I)
# Champs qui OUVRENT un bloc du mandat : il y en a un seul de chaque sorte par
# question. Sous un titre qui ne liste aucune question, un seul bloc décrit LA
# question que le titre porte (#5104 volet 3) ; plusieurs décrivent plusieurs
# questions, et le titre est l'en-tête d'une vue consolidée. Mesuré le 20/12
# (volet 7, `global` 30 j, le titre ATX `# [ASK-USER] Vue consolidée des
# questions ouvertes — …` devenant une déclaration lue) : po-2027:roo-
# extensions 29/11, quatre puis trois blocs en deux PART, sept questions que
# l'organe ne lit pas — lues « une question portée par le titre », l'entrée
# perdait son signal « non parsé ». Deux sortes suffisent : le récit (« ce
# qui se passe ») et la demande, le plus grand compte fait foi. La garde vaut
# pour toute déclaration : le chemin hérité du volet 3 lisait de même
# l'en-tête d'une vue à deux questions (po-2024:CoursIA-3 23/11, ai-01:CoursIA
# 15/12 — une question de titre pour deux questions non lues) ; ces deux
# entrées du journal passent de cette lecture à « non parsé ».
FIELD_BLOCK_OPENER_RES = (
    re.compile(FIELD_LINE_PREFIX + r"ce qui (?:se passe|s['’]est pass[ée]|"
               r"est pass[ée]|a [ée]t[ée] pass[ée])", re.I),
    re.compile(FIELD_LINE_PREFIX + r"(?:ce qui est demand[ée]|demand[ée])", re.I),
)
# Une question citée close : `Q89 — close le 07/12`, `Q87 fermée le 06/12`.
# Pas de cue « répondu » : « po-2028 a répondu que son GPU est pris » dit qui a
# parlé, pas que la question est close (mesuré : Q2 de qdrant, ouverte).
# La marque se lit à la TÊTE du sujet (l'id, puis la marque ; l'id reste
# facultatif parce que la forme à titre en gras le garde) : cherchée librement,
# elle fermait aussi une question qui PARLE d'un monde fermé ou d'une chose
# retirée — « Le service est fermé : faut-il le rouvrir ? » — et la question
# disparaissait de la vue transversale, la direction coûteuse (ai-01, revue de
# rx#5188, 07/12). La tête est celle du texte déjà débarrassé de son id par
# QID_HEAD_RE et de ses astérisques par _finish_question.
# Une copule peut séparer l'id de la marque (#5199, mesuré sur le global :
# « Q34 est close », 10 occurrences) : lue ouverte, la question citée close
# sur-comptait la lane. La copule reste COLLÉE à la marque, en tête : ni une
# négation (« n'est pas close »), ni « reste ouverte », ni « Le service est
# fermé : faut-il le rouvrir ? » ne ferment une question. `semble` n'en fait
# pas partie — une clôture supposée n'est pas une clôture ; la question reste
# visible parmi les ouvertes.
COPULA_BEFORE_MARK = r"(?:(?:a été|est|reste)\s+)?"
# #5228 : la marque s'écrit aussi comme une réponse citée, collée à l'id en
# tête du sujet — `**Q3 répondue « b »**`. Elle n'entrait ni dans
# CLOSED_HINT_RE ni dans PAREN_ANSWERED_RE (#5224, qui lit la parenthèse
# d'âge). Mêmes gardes que #5224 : la CITATION est exigée — `répondue`,
# `répondue partiellement « … »` et `répondue le 06/12 « … »` restent
# ouverts — et la marque se lit en tête seulement : `n'est pas répondue`,
# `semble répondue` et une marque en milieu de sujet restent ouverts (une
# question fermée à tort disparaît de la vue, la direction coûteuse).
# Sonde du 08/12 (store + journal 30 j, 4 723 lignes question) : une seule
# ligne bascule — celle de l'issue — et aucune vue retenue ne change (6
# lignes portent la marque quelque part, les 5 autres dans une parenthèse).
# #5247 : la citation doit être NON VIDE — `Q42 répondue « »` ne répond rien,
# elle laisse la question ouverte (constat po-2024, 09/12).
ANSWERED_MARK = r"\br[ée]pondue\b\s*«\s*[^»\s][^»]*»"
# #5104 volet 7 : la réponse DATÉE, collée à l'id en tête — `**Q-po2023-34 —
# répondue le 15/12**, par le mainteneur, … La question sort des ouvertes`
# (myia-po-2023:roo-extensions, 15/12). Sans citation, la marque ci-dessus ne
# la lit pas : la question que l'entrée dit répondie comptait ouverte (2 lues
# pour 1 annoncée). La DATE est exigée, comme pour `close le 15/12` — « a
# répondu que… » dit qui a parlé, pas que la question est close. Mesuré le
# 20/12 sur le `global` 30 j : une seule question bascule ; les trois autres
# lignes qui portent la forme restent ouvertes, la marque y est en milieu de
# sujet (« Geste restant d'une question répondue le 06/12 : … », ai-01:hermes-
# agent, deux lignes ; « était déjà répondue le 19/11 », ai-01:Maintenance).
# PAS de garde de queue (#5228/#5247) sur cette marque (#5565, P3 de la revue
# pré-merge de rx#5553) : la garde ne joue que sur la réponse CITÉE
# (`ANSWERED_HEAD_RE`) ; une réponse datée PARTIELLE en tête du Qid ferme donc
# la question. La réutiliser n'est pas gratuit : la seule fermeture réelle du
# corpus porte « reste à préparer » en queue, que `\breste\b` rouvrirait.
# Épinglé par `test_a_dated_answer_at_the_head_has_no_tail_guard`.
ANSWERED_DATED_MARK = r"\br[ée]pondu(?:e|es)?\s+le\s+\d{1,2}/\d{1,2}\b"
# #5810 : la tête d'identifiant des MARQUES admet un ALIAS. Mesuré sur le
# `global` (myia-po-2023:vllm, 22/12) : `**Q19 / Z16 — répondue le 21/12**`.
# La réponse datée collée à l'identifiant n'était plus « en tête » : la
# question était lue OUVERTE alors que son entrée la dit répondue (2 lues
# pour 1 annoncée). Avec ` + `, la ligne était prise pour un récapitulatif
# de plusieurs questions et la question sortait de la vue sans rien dire.
# L'alias est un jeton qui n'est PAS un Qid (`Z16`) : un titre à DEUX Qid
# (`Q82 + Q84 + … = une seule fenêtre UAC`) reste un récapitulatif et ne
# pose aucune question (la famille reste hors périmètre, cf. l'issue).
# Deux positions : derrière l'identifiant (`Q19 / Z16 — …`, la déclaration)
# ou SEUL en tête (`/ Z16 — …`, la ligne d'où QID_HEAD_RE a déjà retiré
# l'identifiant). Sans alias, la tête est celle d'avant, à l'identique.
ALIAS_TOKEN = r"(?![Q][A-Za-z0-9_-]*\d)(?![Q]-)(?![C]-\d)[A-Za-z0-9][A-Za-z0-9_-]*"
ALIAS_LEAD = r"\s*[+/]\s*" + ALIAS_TOKEN
QID_MARK_HEAD = (r"^(?:Q[\w-]+)?(?:" + ALIAS_LEAD + r")?"
                 r"\s*(?:\([^)]*\))?\s*[—:-]?\s*")
CLOSED_HINT_RE = re.compile(
    QID_MARK_HEAD
    + COPULA_BEFORE_MARK +
    r"(?:\bclose?[sd]?\b|\bclos\b|\bferm[ée]e?s?\b|\bretir[ée]e?s?\b|"
    + ANSWERED_DATED_MARK + r"|"
    + ANSWERED_MARK + r")", re.I)
# #5228, garde de queue (revue CHANGES_REQUESTED d'ai-01, 08/12) : la marque
# `répondue « … »` fermait la question QUELLE QUE SOIT la suite de la ligne.
# Une réponse partielle sortait de la vue — `répondue « OK pour a) » — b) reste
# posé : faut-il X ?` — c'est le sens dangereux de l'erreur. Mesure des deux
# côtés (po-2027) : 12 lignes de reliquat ouvertes sur `main` et closes par la
# tête ; 15 fermetures attendues, aucune ouverte qui devait le rester.
# La garde est LIMITÉE aux marques de demande listées par ai-01 (un `?`, une
# réserve — `reste`, `en attente`, `ouvert(e)`, `posé(e)` — ou `à trancher`) :
# rouvrir sur TOUT texte APRÈS la citation rouvrirait `— merci`, variante trop
# large écartée sur rx#5230.
# #5247 (constat po-2024, 09/12) étend la garde aux quatre classes qui restaient
# closes sur les 12 lignes du reliquat de po-2027 (revue `6251360021`) :
# réponse partielle (`rien sur b)`), conditionnelle (`si le user confirme`,
# `sous réserve`), annulée (`la décision est annulée`) et contradictoire (le mot
# `contradictoire` — une seconde citation seule n'en est pas la preuve). Les
# tours concessifs `sauf si` / `même si` ne conditionnent pas la réponse et
# restent clos. La citation elle-même n'est plus entièrement hors de portée :
# une réserve qui y est écrite (`« OK pour b) sur po-2027, à étendre »`) rouvre,
# par la liste étroite des infinitifs de réserve — une citation pleine
# (`« OK, fait le 06/12 »`, `« oui, merci »`) reste close.
# La variante structurelle (« toute clause après la citation rouvre ») a été
# écartée sur rx#5230 par ai-01 (elle rouvre `— merci`) ; sa mesure sur le
# corpus 30 j est sans objet : une seule ligne y porte la marque en tête (celle
# de #5228, déjà rouverte par la garde de queue). L'oracle des six formes est
# le tableau synthétique de po-2027, rejoué dans le test de #5247.
# La marque portée par la PARENthèse d'âge passe par la même garde : voir
# `PAREN_ANSWERED_RE` et _finish_question (#5224, 7ᵉ ligne de #5247).
ANSWERED_HEAD_RE = re.compile(
    QID_MARK_HEAD
    + COPULA_BEFORE_MARK + ANSWERED_MARK, re.I)
ANSWERED_TAIL_DEMAND_RE = re.compile(
    r"\?|\brest(?:e|es|ent|ait)\b|\bouvert(?:e|es)?\b|\bpos[ée]e?s?\b|"
    r"en\s+attente|[àa]\s+trancher"
    # #5247 — réponse partielle : `à a), rien sur b)`. `sans réponse` est déjà
    # hors du sujet : FIELD_TAIL_RE y coupe avant.
    r"|\brien\s+(?:sur|pour)\b"
    r"|\b(?:pas\s+de|aucune)\s+r[ée]ponse\s+(?:sur|pour|[àa])\b"
    # #5247 — conditionnelle : `si le user confirme`, `sous réserve`. Deux
    # tours concessifs ne conditionnent pas la réponse : `sauf si`, `même si`.
    r"|(?<!sauf\s)(?<!même\s)\bsi\b|\bsous\s+r[ée]serve\b|[àa]\s+condition\b"
    r"|\bconditionnel(?:le)?(?:ment)?\b|[àa]\s+confirmer\b"
    # #5247 — annulée : `la décision est annulée`. Le retrait ne compte
    # qu'ancré à ce qui a été décidé — il est par ailleurs une marque de
    # clôture (CLOSED_MARK) : `demande retirée` ne rouvre pas.
    r"|\b(?:annul(?:[ée]e?s?|ations?)|r[ée]voqu[ée]e?s?)\b"
    r"|\b(?:d[ée]cision|r[ée]ponse|arbitrage|accord|consigne|go)\b[^,;—]{0,30}"
    r"\bretir[ée]e?s?\b"
    # #5247 — contradictoire : le mot même, qui seul distingue deux réponses
    # contraires d'une réponse double et cohérente (`« OK pour a) » et « b) »`).
    r"|\bcontradictoir(?:es|e)?\b", re.I)
# #5247 — réserve écrite DANS la citation : une clause séparée par `,`/`;`/`—`
# qui ouvre sur un infinitif de réserve, ou nomme un reste. Liste étroite :
# `« oui, merci »` et `« OK, fait le 06/12 »` restent closes.
ANSWERED_CITATION_RESERVE_RE = re.compile(
    r"[;,—]\s*(?:[àa]\s+(?:[ée]tendre|confirmer|v[ée]rifier|compl[ée]ter|"
    r"suivre|pr[ée]ciser|valider|trancher|revoir|r[ée]viser|rediscuter)\b"
    r"|sous\s+r[ée]serve\b|\brestants?\b|en\s+attente\b)", re.I)
# #5214 : une parenthèse porte parfois la clôture, `(31 j, close)` ou
# `(close 14:10Z)`. QID_HEAD_RE la retire avant _finish_question : sa marque se
# lit séparément, uniquement en tête ou en queue après l'âge. Une recherche
# libre fermerait à tort Q24 `(12 j, aucun choix fermé)` : là, « fermé »
# qualifie le choix, pas la question.
# La branche de tête exige une DATE derrière la marque (nue, ou après `le` /
# `depuis`) — pas « n'importe quoi » : `close quand : 3 votes` et `close à la
# fin du sprint` sont des CONDITIONS, elles ne ferment pas ; la forme nue
# `(close)` reste acceptée. Les formes réelles `(N j, close)` et
# `(close 14:10Z)` viennent du balayage de po-2028 sur `global.md` et les 469
# archives du miroir G:. Sur le store + le journal PG (08/12, 60 j, 3 349
# rangées, 2 798 parenthèses) cette regex n'en ferme aucune — elle ne change
# donc aucun état de la vue retenue (sonde `.tmp/c526-corpus.py`).
PAREN_CLOSED_EDGE_RE = re.compile(
    r"^\s*(?:"
    r"\d+(?:[.,]\d+)?\s*(?:j\b|d\b|jrs?\b|jours?\b|days?\b)\s*[,;]?\s*"
    + CLOSED_MARK + r"\s*$|"
    + CLOSED_MARK + r"\s*"
    r"(?:(?:le|depuis)\s+)?(?:\d[^)]*)?$)", re.I)
# #5224 : une clôture s'écrit aussi comme une réponse citée — `(6 j ; répondue
# « OK me le signaler sur les lanes de la machine »)`, `(0 j ; répondue « OK
# Go » le 06/12)` — la forme que donne le mandat (« close sur le global »,
# date, par quoi). Même garde qu'en #5214 : la marque compte collée à l'âge en
# tête, ou en tête nue, et seulement devant une citation. Ailleurs, « répond »
# est un verbe et « répondues » le pluriel qui parle d'autres questions —
# réel : « la machine répond depuis le 24/11 » (po-2024, Q46), « questions
# répondues ou sans objet sorties ce cycle » (po-2025). « approuvée », le GO
# donné pour un geste qui reste à faire (po-2023, Q-po2023-34), n'en est pas
# une. Mesuré le 08/12 sur le store + le journal (60 j, 6 016 questions) :
# seules les cinq lignes de l'issue changent d'état, et la vue retenue ne
# bouge pas.
# Même citation que la marque de tête (`ANSWERED_MARK`, non vide, #5247), et
# même garde de demande dans _finish_question : les deux chemins tranchent pareil
# (revue po-2023 sur `6ad972fd`).
PAREN_ANSWERED_RE = re.compile(
    r"^\s*(?:\d+(?:[.,]\d+)?\s*(?:j\b|d\b|jrs?\b|jours?\b|days?\b)\s*[,;]?\s*)?"
    + ANSWERED_MARK, re.I)
# Les champs du mandat vivent parfois SUR la ligne-question (« … (10 j). Demandé :
# … Close quand : … ») : l'état se lit avant le premier champ, sinon le
# « Close quand » de la question la déclarait close (mesuré : 14 questions
# ouvertes basculées en closes sur le corpus du 07/12).
FIELD_TAIL_RE = re.compile(
    r"\b(?:close quand|morte quand|demand[ée]|sans r[ée]ponse|ce qui|reco\b|"
    r"recommandation|gain attendu|[ée]ch[ée]ance|v[ée]rification)\b", re.I)
# #5104 volet 6 : le Qid et la parenthèse ATTACHÉE, quand le texte soumis
# commence par eux. La parenthèse d'âge porte parfois un mot de champ
# (« (ouverte le 12/12, sans réponse depuis 3 j) », po-2028:vllm, 14/12) :
# FIELD_TAIL_RE coupait le sujet AU MILIEU de la parenthèse et la marque de
# clôture écrite après elle (« …) est close ») n'était jamais atteinte — la
# question que l'entrée dit close était rendue OUVERTE. Les chemins qui
# retirent la tête avant _finish_question (forme à puce, QID_HEAD_RE) ne
# passent pas par ici et ne changent pas.
# #5810 : la tête admet aussi l'alias de l'identifiant (`Q19 / Z16 (…) — …`).
QID_PAREN_LEAD_RE = re.compile(r"\s*Q[\w-]+(?:" + ALIAS_LEAD + r")?\s*\([^()]*\)")
# #5104 volet 7 : le jeton se lit aussi sous un titre ATX (`## [ASK-USER] <lane>
# — <sujet>, <date>, ouverte depuis 0 j.`, po-2028:CoursIA-2 16/12). Mesuré le
# 20/12 sur le `global` 30 j (3 448 déclarations) : 106 portent le jeton sous
# `#`…`######`. Sans le préfixe, la ligne n'était jamais la déclaration : la
# question que le titre porte (volet 3, `declaration_carries_the_question`), la
# clôture en prose du titre (volet 3, `prose_closure`) et le compte des
# nouvelles borné à la déclaration (volet 6) ne s'y lisaient pas — l'entrée
# restait « non parsée » dès qu'elle titrait avec `## `.
ASK_USER_LINE_RE = re.compile(r"^\s*(?:#{1,6}\s+)?\*{0,2}\[\s*ASK[- ]USER\s*\]\s*", re.I)
PART_MARKER_RE = re.compile(
    r"^\s*\*\*\[PART\s+(?P<n>\d+)\s*/\s*(?P<total>\d+)\]\*\*\s*$")
# Index (dans `lines`, la liste réduite de `read_declaration`) de la ligne qui
# pose une question — interne au temps d'une lecture, retiré par
# `attach_question_text` ; la sortie porte `question_text`, jamais cet index.
QUESTION_LINE_KEY = "_question_line"
FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
# Un TITRE : la ligne où le texte d'une question s'arrête (roo-extensions
# #5509, volet 1 — point 4 de ms#2170). Un titre de rubrique (`### Répondues`,
# `**Pour info**`, `**Répondues** (relevé c0357) :`) ouvre une section qui
# n'est le texte d'aucune question. Sont des titres, mesuré le 18/12 sur le
# `global` (vue vivante + journal 7 j + blocs épinglés, 774 déclarations,
# 2 241 questions : 30 questions raccourcies, 163 lignes, 0 sonde détachée)
# : un titre ATX et une ligne tenue tout entière dans UN seul gras, suivie au
# plus d'une parenthèse et d'une ponctuation finale. Ne sont PAS des titres :
# une ligne numérotée ou en puce, un gras suivi de son texte, une ligne
# finissant par deux points (mesure d'avant la règle : 47 lignes finissant
# par deux points dans la suite d'une question, les champs du mandat presque
# toutes — `1. **Ce qui est demandé** :`, `- Ce qui est demandé :`). Aucune
# exception sur le libellé : un libellé de champ écrit comme un titre
# (`**Ce qui est demandé**`, une lane) coupe aussi — le sens sûr, une
# question ne peut que PERDRE une sonde (INDÉTERMINÉE, comptée), jamais
# prendre celle d'une autre.
RUBRIC_TITLE_RE = re.compile(
    r"^(?:#{1,6}\s+\S.*"
    r"|\*\*[^*]+\*\*\s*(?:\(.*\))?\s*[:.;,—–-]*)\s*$")
# La rubrique des questions RÉPONDUES (#5104 volet 7) : un titre dont le texte,
# dépouillé de ses marqueurs, s'ouvre sur « répondue(s) » — `**Répondues :**`,
# `**Répondues le 19/12** :`, `**Répondues** (relevé c0357, relayées par
# ai-01, 15/12) :`, `### Répondue`, `**Repondues, et ce qu'il en est fait :**`
# (sans accent). Les items de LISTE posés dessous (puce, numéro, rangée de
# tableau) sont lus CLOSES : la lane les a rangés sous cette rubrique, et la
# question répondie comptait ouverte — mesuré le 20/12 sur le `global` 30 j :
# 17 rubriques, 15 questions basculent (les 17 autres portaient déjà leur
# marque de clôture en tête), dont trois écarts restés sur la vue vivante
# (Argumentum 1 lue pour 0 annoncée, MyIA 7 pour 5, po-2025:CoursIA 6 pour 4).
# La section s'arrête au premier titre venu (`**Ouvertes** :` rouvre la liste
# des ouvertes) ET à la première ligne qui n'est pas un item de liste : la
# question répondie dont il RESTE un geste pour le user reste visible parmi
# les ouvertes — réel : « **Geste attendu de toi (Q-P2026-2) :** … »,
# po-2026:Embeddings 06/12, sous « **Repondues, et ce qu'il en est fait :** ».
# « Répondue partiellement » n'ouvre pas la section (même sens sûr que la
# marque citée, #5228). L'état se lit après `parse_question_line` ET après la
# dé-duplication (#5565 : lue avant, la rubrique effaçait une rangée ouverte
# du même Qid) : l'item reste visible, avec son âge et son texte, compté close.
# PAS de garde de queue (#5228) sur l'item de rubrique : la rubrique est la
# déclaration de la lane, et le texte de l'item décrit souvent un travail
# RESTANT, pas une demande au user. Mesuré sur les 15 items : trois portent
# une marque de la garde, tous trois à tort rouverts — « chantier ouvert ;
# inventaire en cours » (po-2026:Embeddings 06/12), « 143 restent refusés »
# (po-2025:CoursIA 15/12), « Si ce n'est pas ce que tu voulais, réponds
# "Q8 b" » (po-2024:MyIA 19/12, qui annonce lui-même Q16 et Q8 répondues).
ANSWERED_RUBRIC_RE = re.compile(
    r"r[ée]pondu(?:e|es)?s?\b(?!\s+(?:partiel|en\s+partie))", re.I)
# Une rubrique « Répondues » écrite AUTREMENT qu'en titre (#5999) : le pluriel
# en tête d'une ligne qui porte la suite de sa phrase, avec ou sans gras —
# `Répondues le 28/12 (relais …) :`, `**Répondues** — closes sur le `global`.`,
# `**Répondues le 28/12 — option (b) pour les trois** : réponse du user …`.
# Mesuré le 30/12 : les quatre écarts de la vue vivante viennent de là, les
# quatre lanes annoncent le bon compte et 16 questions closes comptaient
# ouvertes. Trois conditions, toutes exigées : le PLURIEL (« Répondue par … »
# est une phrase sur une question), aucune question nommée sur la ligne, et un
# item de liste à la ligne suivante.
ANSWERED_LEAD_RE = re.compile(
    r"r[ée]pondues\b(?!\s+(?:partiel|en\s+partie))", re.I)
LISTED_LINE_RE = re.compile(r"^(?:[-*+]\s+|\d{1,3}[.)]\s+|\|)")
# Une LIGNE DE SONDE : mêmes préfixes et mêmes marques de tête que la seule
# grammaire des sondes (RSM `user-question-death-probe.ts`, `parseDeathProbe`)
# — derrière aucun ou plusieurs marqueurs `- `/`* `/`> `. L'organe ne lit pas
# la sonde : il compte celles qui ne se rattachent à aucune question lue.
PROBE_PREFIXES = ("pr:", "issue:", "file:", "msg:", "label:")
# Le premier token d'une entrée qui n'est PAS une question au user : un
# cross-post taggé `ask-user` masquait l'entrée réelle de sa lane (#5104).
# Deux formes, parce qu'elles ne se lisent pas avec la même casse :
#   1. GÉNÉRALE, en capitales (un nouveau tag passe sans qu'on l'énumère) :
#      `[URGENT][DISK]`, `[WS-INSTALL-REFUSED]` ;
#   2. la liste historique, INSENSIBLE À LA CASSE : `[done]`, `[Reply]`, `[Ack]`
#      redeviennent des questions si on la perd (revue ai-01 du 08/12, mesuré).
# Ni un jeton d'identifiant (`[Q18]`, `[Q-GOOGLE]`, `[C-30393]`) ni un marqueur
# de fragmentation (`[PART 2/2]`, qui appartient à la déclaration de la lane)
# n'est un en-tête.
OTHER_HEADER_RE = re.compile(
    r"^\s*\[\s*(?!PART\b)(?!Q[A-Za-z0-9_-]*\d|Q-[A-Za-z]|C-\d+)"
    r"[A-Z][A-Z0-9 _/-]{1,28}\s*\]")
LEGACY_HEADER_RE = re.compile(
    r"^\s*\[\s*(?:REPLY|DONE|INFO|ACK|TASK|WARN|ERROR|ASK|META|PROPOSAL|"
    r"BLOCKED|CLAIMED|FRICTION|MANDATE|DEGRADED)\s*\]", re.I)
CLOS_HEADER_RE = re.compile(
    r"^\[\s*ASK[- ]USER\s*\]\s*\[\s*CLOS(?:E|ED|ES|URES?)?\s*\]", re.I)

EXCERPT_LEN = 90


def parse_ts(text):
    """ISO-8601 -> datetime UTC. Tolère le suffixe `Z` et les fractions."""
    cleaned = text.strip().replace("Z", "+00:00")
    stamp = datetime.fromisoformat(cleaned)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def tags_from_text(text):
    """Tags portés par une ligne `[tags: ...]` du corps, en minuscules."""
    match = TAGS_RE.search(text or "")
    if not match:
        return set()
    return {t.strip().lower() for t in match.group("tags").split(",") if t.strip()}


def declaration_text(body):
    """Corps privé des lignes de métadonnées de tête (`[msg: …]`) et vides."""
    lines = body.splitlines()
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped and not META_LINE_RE.match(stripped):
            break
        index += 1
    return "\n".join(lines[index:])


def parse_entries(text):
    """Découpe un dashboard en messages intercom, dans l'ordre du fichier.

    Chaque entrée : {ts, lane, tags:set, body}. Un fichier sans entête
    intercom rend une liste vide.
    """
    entries = []
    cur = None
    for line in text.splitlines():
        match = ENTRY_RE.match(line)
        if match:
            if cur is not None:
                entries.append(cur)
            cur = {"ts": parse_ts(match.group("ts")),
                   "lane": match.group("lane"),
                   "lines": []}
            continue
        if cur is not None:
            cur["lines"].append(line)
    if cur is not None:
        entries.append(cur)

    for entry in entries:
        entry["body"] = "\n".join(entry.pop("lines"))
        entry["tags"] = tags_from_text(entry["body"])
    return entries


def question_kind(entry):
    """'question' | 'closure' | None — la DÉCLARATION portée par l'entrée.

    Trois chemins, dans cet ordre : le token `[ASK-USER][CLOS]` (clôture), le
    token `[ASK-USER]`/`[ASK USER]` en tête du corps utile, le tag `ask-user`
    — ce dernier seulement quand le premier token n'est PAS un autre en-tête
    (`[REPLY]`, `[DONE]`, `[MANDATE]`, `[DEGRADED]`, …) : un cross-post de
    réponse taggé `ask-user` prenait la place de l'entrée réelle de sa lane
    (#5104). Une mention en prose reste une mention.

    Même après un `[ASK-USER]` explicite, un SECOND jeton entre crochets
    (`[ASK-USER][DEGRADED-ESCALATION]`, `[ASK-USER][URGENT]`) fait de l'entrée
    une sonnerie/cross-post, pas la déclaration de la lane : la sonnerie
    d'escalade prenait la place de l'entrée d'une lane (#5104, mesuré).
    `[ASK-USER][CLOS…]` est déjà traité plus haut, un jeton d'identifiant
    (`[Q18]`) reste une question, et `[PART n/N]` appartient à la déclaration
    fragmentée de la lane — le rejeter faisait disparaître l'entrée entière
    (revue ai-01 du 08/12, mesuré). Conséquence du volet 7 (#5565, P3) : sous
    un titre ATX, un anneau tagué `ask-user` (`### [ASK-USER][DEGRADED-
    ESCALATION] …`) n'est plus une déclaration — avant, le chemin du tag le
    lisait « question » ; la lane retombe sur son entrée de registre, l'anneau
    ne la masque plus (`test_a_tagged_atx_ring_is_not_a_declaration`).

    #5104 volet 7 : les deux premiers chemins lisent le jeton aussi sous un
    titre ATX (`## [ASK-USER] <lane> — …`, `### [ASK-USER] …` — mesuré le
    20/12 : 106 déclarations sur 3 448). Sans le tag `ask-user`, l'entrée
    titrée n'était reconnue par aucun chemin, et son `[CLOS]` non plus.
    """
    text = declaration_text(entry["body"]).lstrip()
    head = text.lstrip("#*").lstrip()
    if CLOS_HEADER_RE.match(head):
        return "closure"
    match = ASK_USER_HEADER_RE.match(head)
    if match:
        second = re.match(r"\[\s*([^\]\n]{1,40})\s*\]", head[match.end():].lstrip())
        if second:
            token = second.group(1)
            if not QID_TOKEN_RE.search(token) and not re.match(r"^PART\b", token, re.I):
                return None
        return "question"
    # Le chemin du tag garde la tête SANS le `#` (lecture inchangée) :
    # `### [ASK][ASK-USER] <lane> — questions ouvertes au user` (ai-01:vllm,
    # 15/12, 6 questions) n'y est reconnu que par le tag — `[ASK]` en premier
    # jeton est un en-tête pour les deux gardes, que le `#` de tête lui cache.
    tagged = text.lstrip("*").lstrip()
    if ASK_USER_TAG in entry["tags"] and not OTHER_HEADER_RE.match(tagged) \
            and not LEGACY_HEADER_RE.match(tagged):
        return "question"
    return None


def is_user_question(entry):
    """Compat (#4517) : l'entrée DÉCLARE une question au user, ouverte ou close."""
    return question_kind(entry) is not None


def _age_value(raw):
    """`26` -> 26, `2,3` -> 2, `1.5` -> 1. Plancher, comme `age_days_since`
    (`.days` d'un delta) : le même âge quel que soit le chemin de lecture."""
    return int(float(raw.replace(",", ".")))


# #5384 (seconde PR, 23/12 — décision user du 23/12, #5057) : une lane garde
# UNE entrée fixe et écrit `**Q-<nom>** (23/12) …` — la date tient lieu d'âge,
# personne ne réécrit l'entrée pour la rafraîchir. Lue seule, la parenthèse ne
# donnait aucun âge (`age_days: null`), et une durée écrite plus loin dans le
# texte de la question prenait sa place (« 3 j »). Une `(dd/mm)` directement
# après l'identifiant DONNE donc l'âge, et l'emporte sur toute durée de la
# ligne. Année : l'occurrence la plus récente qui n'est pas dans l'avenir (le
# 02/01, `23/12` a 10 jours) ; une date d'au plus un jour dans le futur lit 0
# (heure locale de la lane, UTC+1 chez ai-01). Limite assumée : une date
# d'échéance écrite juste après l'identifiant se lirait comme la date de pose
# de l'an dernier — la forme n'est pas faite pour une échéance.
QID_DATE_RE = re.compile(r"^\s*(?P<d>\d{1,2})\s*/\s*(?P<m>\d{1,2})\s*$")


def date_age(paren, now):
    """`(23/12)` -> âge en jours à `now` ; None si la parenthèse n'est pas une
    date seule, ou si `now` manque. Jour calendaire, comme `age_days_since`
    (`.days` d'un delta) : la date est prise à minuit UTC."""
    if now is None:
        return None
    match = QID_DATE_RE.match(paren or "")
    if not match:
        return None
    day, month = int(match.group("d")), int(match.group("m"))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    for year in (now.year, now.year - 1):
        try:
            posed = datetime(year, month, day, tzinfo=timezone.utc)
        except ValueError:
            continue  # 29/02 d'une année non bissextile, 31/04 : pas une date
        if (posed - now).total_seconds() <= 86400:
            return max(0, (now - posed).days)
    return None


def parse_age_days(paren):
    """`(26 j, EPIC #x)` -> 26. `(3 days)`, `(15d)` tolérés. Sinon None.

    Repli (#5104) : l'âge n'est pas toujours en tête de parenthèse —
    `(posée le 07/12 vers 15:20Z, sans réponse depuis 0 j)` et
    `(votre Concern du 04/12, sans réponse depuis 3 j)` étaient lus SANS âge.
    AGE_TAIL_RE écarte les jetons de date (`07/12`, `15:20Z`) et les
    identifiants hexadécimaux (`commit local `115029d``, #5384). La forme
    décimale est lue au plancher (`2,3 j` -> 2, `0,7 j` -> 0), jamais le
    chiffre de queue (#5214, mesuré).
    """
    match = AGE_RE.match(paren or "")
    if match:
        return _age_value(match.group("n"))
    match = AGE_TAIL_RE.search(paren or "")
    return _age_value(match.group("n")) if match else None


def age_in(text):
    """Premier âge lisible d'un texte : `sans réponse depuis 4 j`, `(0 j)`, `(10 j).`"""
    match = AGE_ANYWHERE_RE.search(text or "")
    if match:
        return _age_value(match.group("n"))
    for paren in re.findall(r"\(([^)]*)\)", text or ""):
        age = parse_age_days(paren)
        if age is not None:
            return age
    return None


def _carried_paren(text, attached=None):
    """La parenthèse dont le bord peut porter la clôture (#5214).

    Celle que la forme ATTACHE au titre quand elle en a une ; sinon la dernière
    parenthèse d'âge du texte. Les chemins du volet 3 n'ont pas de groupe
    `paren` — `1. **#23276** — Rotation du mot de passe (31 j, close)` était
    lue ouverte sur l'arbre fusionné (mesure po-2024, 08/12). Seule une
    parenthèse qui PORTE un âge est retenue : `(close)` seul ne suffit pas, et
    la marque se lit au bord, par `PAREN_CLOSED_EDGE_RE` — `(12 j, aucun choix
    fermé)` ne ferme pas plus ici que sur la forme d'origine.
    """
    if attached:
        return attached
    for inner in reversed(re.findall(r"\(([^()]*)\)", text or "")):
        if parse_age_days(inner) is not None:
            return inner
    return None


def _finish_question(qid, age, text, paren=None):
    clean = re.sub(r"\*+", "", text or "").strip()
    clean = clean.lstrip(":—-| ").strip()
    # #5104 volet 6 : le sujet se lit APRÈS le Qid et sa parenthèse attachée
    # (QID_PAREN_LEAD_RE) — un mot de champ DANS la parenthèse ne coupe plus
    # le sujet avant la marque. Sans tête `Qid (…)`, rien ne change.
    lead = QID_PAREN_LEAD_RE.match(clean)
    cut = lead.end() if lead else 0
    subject = clean[:cut] + FIELD_TAIL_RE.split(clean[cut:], 1)[0]
    by_hint = CLOSED_HINT_RE.search(subject)
    by_edge = PAREN_CLOSED_EDGE_RE.search(paren or "")
    by_answer = PAREN_ANSWERED_RE.search(paren or "")
    state = "closed" if (by_hint or by_edge or by_answer) else "open"
    # #5228 : une réponse citée en tête ne ferme plus la question si sa queue
    # (après le `»` fermant) porte une marque de demande. La queue est lue même
    # quand une parenthèse ferme, parce que la direction chère est la question
    # encore ouverte qui disparaît de la vue (ai-01). #5247 : la réserve peut
    # vivre DANS la citation (`« OK pour b) sur po-2027, à étendre »`).
    head = ANSWERED_HEAD_RE.match(subject) if state == "closed" else None
    if head:
        marked = head.group(0)
        citation = marked[marked.rfind("«"):]
        if (ANSWERED_CITATION_RESERVE_RE.search(citation)
                or ANSWERED_TAIL_DEMAND_RE.search(subject[head.end():])):
            state = "open"
    elif by_answer and not (by_hint or by_edge):
        # #5224 : clôture portée par la seule parenthèse — même garde. La queue
        # est celle de la parenthèse après le `»`, puis tout le sujet, qui suit
        # la parenthèse : `(0 j ; répondue « OK pour a) ») — b) reste posé ?`
        # rouvre, `(6 j ; répondue « OK ») — merci` reste close.
        marked = by_answer.group(0)
        citation = marked[marked.rfind("«"):]
        if (ANSWERED_CITATION_RESERVE_RE.search(citation)
                or ANSWERED_TAIL_DEMAND_RE.search(paren[by_answer.end():])
                or ANSWERED_TAIL_DEMAND_RE.search(subject)):
            state = "open"
    readable_age = age_in(subject)
    if readable_age is None:
        readable_age = age_in(clean)  # `— sans réponse depuis 4 j` vit dans le champ
    return {"qid": qid,
            "age_days": age if age is not None else readable_age,
            "excerpt": clean[:EXCERPT_LEN],
            "state": state}


def parse_declaration_line(line):
    """La ligne de déclaration porte elle-même la question.

    Forme mesurée (po-2028:claudish, 11/11) : `[ASK-USER] prêt au clic —
    **Q80, collecteur d'événements Docker** (mandat user…)`, le reste du corps
    étant les champs. Un titre en gras SANS Qid (`[ASK-USER] … — **9 questions
    ouvertes** au 07/12`) n'est pas une question : la ligne de déclaration
    d'un bloc consolidé reste une déclaration.
    """
    match = ASK_USER_LINE_RE.match(line.strip())
    if not match:
        return None
    remainder = line.strip()[match.end():]
    for span in re.findall(r"\*\*([^*]+)\*\*", remainder):
        qids = QID_TOKEN_RE.findall(span)
        if len(qids) == 1:
            tail = remainder.split(span, 1)[1] if span in remainder else ""
            # #5214 : la parenthèse ATTACHÉE au titre porte parfois la
            # clôture (`**Q80, collecteur Docker** (31 j, close)`). Sans elle,
            # ce quatrième chemin laissait la question ouverte — les trois
            # autres appels de _finish_question la transmettent (revue
            # NanoClaw du 08/12, reproduction exécutée). `tail` s'ouvre sur les
            # `**` de fermeture du titre en gras : ils se sautent.
            attached = re.match(r"[\s*]*\((" + PAREN_CONTENT + r")\)", tail)
            paren = attached.group(1) if attached else None
            return _finish_question(qids[0], age_in(remainder), span + " " + tail,
                                    paren=paren)
    return None


def parse_question_line(line, now=None):
    """{qid, age_days, excerpt, state} pour une ligne-question, sinon None.

    Formes éprouvées sur le corpus (#5104) : Qid en tête (canonique,
    `### Q7 — …`, `- **Q81 — …** (10 j)`), titre numéroté en gras
    (`**1. Q95 …**`), titre en gras portant un Qid ou un âge
    (`**Nouvelle — Q92 : …** (0 j)`, `- **Purge …** (0 j) — Q-po2026-9`),
    et depuis le volet 3 les formes que la numérotation de liste précédait
    sans les lire (`### 1. Q-…`, `1. **QID (56 j)**`, `1. **#23276** — …`,
    `1) nom — … (2 j)`), et depuis le volet 4 le TITRE NUMÉROTÉ DE SECTION
    sans gras (`### 1. Paquet UAC prêt (2 j) — …`, po-2023:Maintenance) :
    voir les branches de la fonction.
    Un titre en gras SANS Qid ni âge est une rubrique (`**Pour info.**`,
    `**Anciennes, toujours ouvertes**`) ; un titre nommant PLUSIEURS Qids
    est un récapitulatif (`**Q82 + Q84 + … = une fenêtre UAC**`), pas une
    question. Les lignes de champ du mandat (`- Demandé : …`) ne posent pas,
    même numérotées en gras (`**1. Ce qui se passe.**`, F3).
    """
    if not line.strip() or FIELD_LABEL_RE.match(line):
        return None
    found = parse_declaration_line(line)
    if found:
        return found
    match = QID_HEAD_RE.match(line)
    if match:
        paren = match.group("paren")
        rest = match.group("rest") or ""
        bare = rest.lstrip("* ")
        # Récapitulatif de plusieurs questions (`**Q82 + Q84 + … = une seule
        # fenêtre UAC**`) : il n'en pose aucune. #5810 : un `+` suivi d'un
        # jeton qui n'est PAS un Qid est l'ALIAS de la question (`**Q19 + Z16
        # — répondue le 21/12**`) — elle reste une question. La virgule garde
        # son refus, inchangé.
        if bare.startswith(",") or (bare.startswith("+") and RECAP_NEXT_QID_RE.match(bare)):
            return None
        age = parse_age_days(paren) if paren else None
        if age is None:
            # #5384 : `(dd/mm)` juste après l'identifiant donne l'âge et
            # l'emporte sur toute durée écrite plus loin dans la ligne.
            age = date_age(paren, now)
        return _finish_question(match.group("qid"), age, rest, paren=paren)
    match = NUM_BOLD_RE.match(line)
    if match:
        title = match.group("title").strip()
        rest = match.group("rest") or ""
        qids = QID_TOKEN_RE.findall(title)
        if len(qids) > 1:
            return None
        paren = match.group("paren")
        age = parse_age_days(paren) if paren else None
        qid = qids[0] if qids else f"#{match.group('num')}"
        return _finish_question(qid, age, title + " " + rest, paren=paren)
    match = BOLD_TITLE_RE.match(line)
    if match:
        title = match.group("title").strip()
        rest = match.group("rest") or ""
        qids = QID_TOKEN_RE.findall(title)
        if len(qids) > 1:
            return None
        paren = match.group("paren")
        paren_age = parse_age_days(paren) if paren else None
        carried = qids or paren_age is not None
        if not carried:
            # Sans Qid ni âge de parenthèse, un titre en gras est une
            # rubrique — SAUF si sa suite DÉCLARE l'âge d'une question
            # (`**A7 — une GitHub App … ?** Sans réponse depuis 2 j (posée le
            # 05/12).`, ai-01:Epita). C'est l'âge DÉCLARÉ qui décide ; une
            # rubrique qui porte un âge de parenthèse est lue question par la
            # forme d'origine, ce volet ne la change pas.
            tail_age = AGE_ANYWHERE_RE.search(rest)
            if tail_age:
                anywhere = QID_TOKEN_RE.findall(rest)
                qid = anywhere[0] if len(anywhere) == 1 else "~" + title[:24]
                # `_age_value`, comme `parse_age_days` et `age_in` : le groupe
                # est décimal depuis rx#5219 (`2,3 j`) — un `int()` nu ici
                # faisait tomber le collecteur entier (mesure 08/12).
                return _finish_question(qid, _age_value(tail_age.group("n")),
                                        title + " " + rest,
                                        paren=_carried_paren(rest, paren))
        else:
            if qids:
                qid = qids[0]
            else:
                anywhere = QID_TOKEN_RE.findall(rest)
                qid = anywhere[0] if anywhere else "~" + title[:24]
            return _finish_question(qid, paren_age, title + " " + rest, paren=paren)
        # Rubrique ou item numéroté : les formes suivantes décident — un item
        # `1. **#23276** — …` est un nom de question, pas une rubrique.
    match = NUM_NAME_BOLD_RE.match(line)
    if match:
        name = match.group("name").strip()
        after = match.group("after") or ""
        if name.endswith((".", ":")) or after.lstrip().startswith((".", ":")):
            return None  # libellé de champ (`**Ce que la lane recommande.** …`)
        refs = ISSUE_REF_RE.findall(name)
        qid = refs[0] if refs else "~" + name[:24]
        after = after.strip()
        return _finish_question(qid, age_in(after),
                                name + (" " + after if after else ""),
                                paren=_carried_paren(after))
    match = NUM_TAIL_AGE_RE.match(line)
    if match:
        title = match.group("title").strip()
        refs = ISSUE_REF_RE.findall(title[:12])
        qid = refs[0] if refs else "~" + title[:24]
        return _finish_question(qid, parse_age_days(match.group("paren")), title,
                                paren=match.group("paren"))
    # Volet 4 (T3) : le titre numéroté de SECTION, sans gras — la forme
    # « titre + champs » de po-2023:Maintenance (`### 1. Paquet UAC prêt
    # (2 j) — une seule fenêtre pour trois gestes`, 08/12) et celle, plus
    # vieille, de po-2025:roo-extensions (`## 0. Relancer la lane — sans
    # réponse depuis < 1 j`, 05/12, 7 titres pour 7 demandes). Le titre ne
    # pose une question QUE s'il porte un Qid (`### 2. Redémarrage de
    # po-2028 (Q31, GO du 06/12)`) ou un âge — ni l'un ni l'autre, c'est
    # une rubrique de service (`### 1. Démarrer W3SVC (service web
    # complet)`, ai-01 ; `### 1. Ce qui se passe (MESURÉ le 02/12, 21:21 →
    # 22:40)`, web2 — mesuré 10/12 : elles restent non lues, une heure
    # n'est pas un âge). `< 1 j` vaut 0, `~n j` vaut n au plancher.
    match = NUMBERED_HEADING_RE.match(line)
    if match:
        title = match.group("title").strip()
        qids = QID_TOKEN_RE.findall(title)
        if len(qids) > 1:
            return None
        age = age_in(title)
        if age is None:
            approx = AGE_APPROX_RE.search(title)
            if approx:
                age = (0 if approx.group("sign") in ("<", "≤")
                       else _age_value(approx.group("n")))
        if not qids and age is None:
            return None
        qid = qids[0] if qids else "~" + title[:24]
        return _finish_question(qid, age, title, paren=_carried_paren(title))
    return None


def _table_cells(line):
    """Cellules (dépouillées) d'une ligne de tableau ; None si la ligne n'en
    est pas une (ou n'existe pas : dernière ligne de l'entrée)."""
    stripped = (line or "").strip()
    if not stripped.startswith("|"):
        return None
    return [c.strip() for c in stripped.strip("|").split("|")]


def _is_table_separator(cells):
    """`|---|:--:|` : la rangée de séparation d'un tableau, pas du contenu."""
    return bool(cells) and all(not c or set(c) <= set("-: ") for c in cells)


def _is_table_header(line, following):
    """L'en-tête d'un tableau : une rangée de cellules que suit sa séparation.
    Les rangées de valeurs ne le sont pas — elles restent lisibles."""
    return (_table_cells(line) is not None
            and _is_table_separator(_table_cells(following) or []))


def parse_table_row(line, now=None):
    """Questions portées par une LIGNE DE TABLEAU (#5104, volet 4). Liste.

    Deux formes mesurées sur le `global` :
      - l'IDENTIFIANT en première cellule — `| Q19 | oui/non : … | … |`
        (po-2024:roo-extensions 03/12 : 7 lignes, 7 questions annoncées) ou
        `| **Q4** (49 j) | … | … |` (po-2028:CoursIA 10/12 : 16 + 6 lignes
        en deux PART, 22 annoncées) : UNE question par ligne ;
      - le GROUPE en première cellule — une LETTRE seule, les issues dans la
        deuxième, l'âge dans une cellule pure : `| **A** | panel humain —
        #20222, #10355, #17578 | 0 j | … |` (ai-01:CoursIA-2 07/12, en DEUX
        PART : 22 issues en 7 groupes A→G + 7 lignes Q-0xx = les 29 « autres
        ouvertes » du tableau ; la question NEUVE, lue sur son titre de
        section, porte le total lu à 30 — l'annonce de la lane, « 1 question
        neuve … les 30 autres ouvertes », vaut 31 au total, et
        `announced_open()` en retient le MAX (30) : l'écart lu/annoncé est
        donc nul par construction, pas par égalité arithmétique) : UNE
        question PAR issue — le groupe regroupe, il n'est pas la question.
        La rangée `| **H** | *(constat, pas une question)* — … | — | — |` de
        cette même entrée est REFUSÉE : pas d'âge pur, et la lane dit
        elle-même qu'elle ne pose pas de question.

    Tout le reste reste non lu : l'en-tête et la séparation (première
    cellule `#`, `Q (âge)`, `Groupe`), la première cellule CHIFFRE (le
    planning d'ai-01:Maintenance 10/12, 6 lignes) et les tableaux de suivi
    d'issues d'Epita ou de nanoclaw — des issues en deuxième cellule eux
    aussi, mais PAS D'ÂGE PUR dans la ligne (mesuré 10/12 : 41 lignes,
    0 question) : c'est l'âge pur qui dit « question user en attente », pas
    les issues.
    """
    stripped = line.strip()
    cells = _table_cells(line)
    if cells is None or len(cells) < 2 or not any(cells):
        return []
    if _is_table_separator(cells):
        return []  # `|---|---|` : la séparation, pas du contenu
    first = _plain(cells[0]).strip()
    qids = QID_TOKEN_RE.findall(first)
    if qids:
        if len(qids) > 1:
            return []  # ligne récapitulative (`| Q32 + Q29 | …`)
        # La parenthèse ATTACHÉE au Qid de la première cellule se transmet
        # comme sur la forme à puce (revue po-2028 de rx#5279, B2) : sans
        # elle, seules étaient retenues les parenthèses qui portent un âge —
        # `**Q63** (close)`, `**Q64** (close le 10/12)` rouvraient une
        # question close, la première cellule n'entrant pas dans le sujet.
        head = QID_HEAD_RE.match(first)
        head_paren = head.group("paren") if head else None
        paren = _carried_paren(first, head_paren)
        age = parse_age_days(paren) if paren else None
        if age is None:
            # #5384 : la `(dd/mm)` attachée au Qid de la première cellule
            # donne l'âge, comme sur la forme à puce.
            age = date_age(head_paren, now)
        if age is None:
            age_cell = next((c for c in cells[1:]
                             if TABLE_AGE_CELL_RE.match(_plain(c))), None)
            if age_cell is not None:
                age = parse_age_days(_plain(age_cell))
        if age is None:
            age = age_in(stripped)
        subject = " — ".join(c for c in (_plain(x) for x in cells[1:]) if c)
        return [_finish_question(qids[0], age, subject, paren=paren)]
    if TABLE_GROUP_RE.match(first):
        label = _plain(cells[1]) if len(cells) > 1 else ""
        refs = ISSUE_REF_RE.findall(label)
        age_cell = next((c for c in cells[2:]
                         if TABLE_AGE_CELL_RE.match(_plain(c))), None)
        if refs and age_cell is not None:
            age = parse_age_days(_plain(age_cell))
            subject = first + " — " + label
            return [_finish_question(ref, age, subject,
                                     paren=_carried_paren(subject))
                    for ref in refs]
    return []


def parse_questions(body, now=None):
    """Questions listées dans une entrée consolidée (#5104 : formes multiples).

    Rend (questions, unparsed). `questions` : [{qid, age_days, excerpt,
    state}] — `state` = "closed" pour une question citée close (`Q89 — close
    le 07/12`), qui reste visible mais ne compte pas parmi les ouvertes.
    `unparsed` = True quand le corps porte du texte mais AUCUNE ligne n'ouvre
    une question — l'entrée reste visible (« format non parsé, voir
    l'entrée ») sans que l'organe n'invente une question.

    La lecture elle-même est `read_declaration` (volet 3), qui rend aussi le
    compte annoncé et la clôture en prose ; ce tuple est le contrat d'origine.
    """
    reading = read_declaration(body, now)
    return reading["questions"], reading["unparsed"]


def _plain(text):
    """Texte sans marque d'emphase ni de code : le compte se lit à travers
    `**30 autres** ouvertes`, il ne se lit pas à travers les astérisques."""
    return re.sub(r"[*`]", "", text or "")


def _sentence_start(text, index):
    """Début de la phrase qui contient `index` — bornes : fin de phrase
    (`.`, `;`, `!`, `?`) et fin de ligne."""
    return max(text.rfind(mark, 0, index) for mark in SENTENCE_MARKS) + 1


def _sentence_end(text, index):
    """Fin de la phrase qui contient `index` (mêmes bornes)."""
    ends = [pos for pos in (text.find(mark, index) for mark in SENTENCE_MARKS)
            if pos >= 0]
    return min(ends) if ends else len(text)


def _declaration_line_range(text):
    """Bornes (début, fin) de la ligne de déclaration d'un texte : la première
    ligne d'en-tête `[ASK-USER]`, sinon la première ligne."""
    lines = text.split("\n")
    index = next((rank for rank, line in enumerate(lines)
                  if ASK_USER_LINE_RE.match(line.strip())), 0)
    start = sum(len(line) + 1 for line in lines[:index])
    return start, start + len(lines[index])


def _still_open_has_subject(between):
    """Le « toujours / reste … ouvert » a-t-il un sujet à lui ? Un mot d'au
    moins deux lettres qui ne soit pas un mot de liaison sépare alors le
    compte de nouvelles du verbe (« , le ticket est ») ; rien, ou des mots de
    liaison seuls (« , 1 », « le reste ») : c'est un renvoi, le compte est
    éteint."""
    return any(word.lower() not in STILL_OPEN_LINK_WORDS
               for word in re.findall(r"[^\W\d_]{2,}", between))


def announced_open(text):
    """Nombre de questions ouvertes que le texte annonce, None s'il n'en
    annonce pas. Maximum des occurrences : « 3 questions personnelles
    ouvertes … Aucune question d'infra ouverte » annonce 3, pas 0. Le compte
    s'écrit en chiffres ou en toutes lettres (« Deux questions ouvertes »,
    po-2025:Maintenance, 04/12). #5104 volet 6 : à défaut de compte « ouvert »,
    le compte des questions NOUVELLES en tient lieu (ANNOUNCED_NEW_RE) —
    seulement alors : un compte « ouvert » explicite reste ce qui fait foi,
    même devant un compte « nouvelles » plus grand ou conditionnel (« si une
    question neuve apparaît », myia-web1, 09/12) ; et une mention conditionnelle
    sans compte « ouvert » n'annonce rien (ANNOUNCED_CONDITIONAL_RE, revue
    ai-01 du 18/12)."""
    plain = _plain(text)
    counts = [int(m.group("n")) for m in ANNOUNCED_PAREN_RE.finditer(plain)]
    for match in ANNOUNCED_RE.finditer(plain):
        quant = match.group("quant").lower()
        if quant.startswith("plus"):
            counts.append(0)
        elif quant.isdigit():
            counts.append(int(quant))
        else:
            counts.append(ANNOUNCED_WORD[quant])
    if not counts:
        declaration_start, declaration_end = _declaration_line_range(plain)
        for match in ANNOUNCED_NEW_RE.finditer(plain):
            if ANNOUNCED_CONDITIONAL_RE.search(
                    plain[_sentence_start(plain, match.start()):match.start()]):
                continue  # mention conditionnelle : ce n'est pas une annonce
            quant = match.group("quant").lower()
            if quant.isdigit():
                if int(quant) == 0:
                    continue  # « 0 question nouvelle » n'est pas un compte ouvert
                counts.append(int(quant))
            else:
                counts.append(ANNOUNCED_WORD[quant])
            # Un total explicite fait foi : un renvoi « toujours / reste …
            # ouverte » SANS SUJET qui suit, dans la phrase du compte de
            # nouvelles, ou un total nu « N questions + … » écrit avant lui sur
            # la ligne de déclaration.
            still_open = ANNOUNCED_STILL_OPEN_RE.search(
                plain, match.end(), _sentence_end(plain, match.end()))
            bare_total = ANNOUNCED_BARE_TOTAL_RE.search(plain[
                declaration_start:min(match.start(), declaration_end)])
            if ((still_open is not None and not _still_open_has_subject(
                    plain[match.end():still_open.start()])) or bare_total):
                counts.pop()  # un total explicite existe : il fait foi
    return max(counts) if counts else None


def mandate_families(text):
    """Familles des champs du mandat portées par un texte (voir MANDATE_FAMILIES)."""
    return {name for name, pattern in MANDATE_FAMILIES if pattern.search(text)}


def carries_inline_mandate(text):
    """La ligne de déclaration porte elle-même les champs du mandat ?

    Mesuré (po-2025:roo-extensions, po-2025:vllm, web2:Argumentum) : l'entrée
    tient en un paragraphe — `… Demandé : … Sans réponse : … Recommandation :
    …`. Il faut au moins deux familles distinctes, ou une famille ET une
    demande en forme fermée (`choix (a) ou (b)`) : un « Échéance de repost »
    isolé sur une déclaration consolidée n'en fait pas une question.
    """
    families = mandate_families(text)
    if len(families) >= 2:
        return True
    return bool(families) and bool(CLOSED_FORM_ASK_RE.search(text))


def _carried_title(remainder):
    return "~" + re.sub(r"\*+", "", remainder).strip()[:24]


def declaration_carries_the_question(line, listed, lines):
    """La ligne de déclaration EST la question (#5104, volet 3) — quand la
    forme à Qid en gras (`parse_declaration_line`) ne l'a pas reconnue.

    Mesuré le 08/12 sur six déclarations : un Qid unique hors gras
    (`[ASK-USER] po-2028:vllm — Q-po2028-19 **étendue**`), les champs du
    mandat sur la ligne même (entrée d'un paragraphe), ou les champs en
    dessous alors qu'aucune question n'est listée (`**[ASK-USER] po-2024 —
    une fenêtre UAC de ~10 s…**` puis Ce qui se passe / Ce qui est demandé).

    Ne le devient JAMAIS quand la déclaration annonce un bloc consolidé
    (deux questions ou plus) : la ligne d'en-tête d'un bloc reste une
    déclaration. Les champs en dessous ne suffisent pas seuls non plus quand
    une question est listée — ils la décrivent.
    """
    match = ASK_USER_LINE_RE.match(line.strip())
    if not match:
        return None
    remainder = line.strip()[match.end():].strip()
    if not remainder or OTHER_HEADER_RE.match(remainder):
        return None  # sonnerie, cross-post ou jeton de service : pas la question
    announced = announced_open(remainder)
    if announced is not None and announced >= 2:
        return None
    qids = QID_TOKEN_RE.findall(remainder)
    listed_qids = {q["qid"] for q in listed}
    if len(qids) == 1 and qids[0] not in listed_qids:
        return _finish_question(qids[0], age_in(remainder),
                                remainder[remainder.find(qids[0]):],
                                paren=_carried_paren(remainder))
    if listed:
        return None
    if carries_inline_mandate(remainder):
        return _finish_question(_carried_title(remainder), age_in(remainder),
                                remainder, paren=_carried_paren(remainder))
    others = [other for other in lines if not ASK_USER_LINE_RE.match(other)]
    # #5104 volet 7, deux gardes sur ce troisième chemin — le titre sous
    # titreur ATX (`## [ASK-USER] …`) y entre désormais, et le corpus du `global`
    # 30 j y a montré les deux lectures fausses qu'il faut refuser :
    #   - UN SEUL bloc de champs : plusieurs blocs décrivent plusieurs
    #     questions, le titre est l'en-tête d'une vue consolidée
    #     (`FIELD_BLOCK_OPENER_RES`) ;
    #   - un titre qui s'ouvre sur une marque de clôture parle d'une AUTRE
    #     question (« Q17-A close (décision régie : (b)) — reste Q17-B : … »,
    #     po-2023:vllm 06/12) : lu close, il masquait la question ouverte que
    #     l'entrée porte. L'entrée reste ce qu'elle était sans ce chemin —
    #     « non parsée », donc visible.
    fields = [other for other in others if FIELD_LABEL_RE.match(other)]
    if (any(mandate_families(field) for field in fields)
            and field_blocks(others) <= 1):
        question = _finish_question(_carried_title(remainder),
                                    age_in(remainder), remainder,
                                    paren=_carried_paren(remainder))
        return None if question["state"] == "closed" else question
    return None


def field_blocks(lines):
    """Nombre de blocs du mandat d'une entrée : le plus grand nombre de lignes
    qui portent un même champ d'OUVERTURE (`FIELD_BLOCK_OPENER_RES`) — il y en
    a un de chaque sorte par question."""
    return max((sum(1 for line in lines if pattern.match(line))
                for pattern in FIELD_BLOCK_OPENER_RES), default=0)


def _paragraph_age(text):
    """Âge d'un paragraphe : celui que lit `age_in` (`sans réponse depuis 4 j`),
    sinon celui que le paragraphe ÉTIQUETTE (`Âge : 0 j.`, mesuré sur
    ai-01:CoursIA le 12/12 — `age_in` ne lit qu'un préfixe ou une
    parenthèse, pas un libellé)."""
    age = age_in(text)
    if age is not None:
        return age
    match = PARAGRAPH_AGE_RE.search(_plain(text))
    return _age_value(match.group("n")) if match else None


def _is_bold_title(line):
    """Une ligne tenue tout entière dans UN seul gras : un titre (`**Ce qui
    demande une décision simple (oui/non)**`, po-2024:CoursIA 29/10), pas un
    paragraphe. Le titre en gras suivi d'un tiret reste la forme légitime d'une
    question (volet 3) : il porte du texte après son gras."""
    stripped = line.strip()
    return (len(stripped) > 4 and stripped.startswith("**") and stripped.endswith("**")
            and "**" not in stripped[2:-2])


def _paragraph_service_line(line, following):
    """Une ligne de SERVICE annonce ou introduit : elle n'est pas la question.

    Mesuré le 13/12 sur le corpus d'archives (1 052 instantanés, 2 968 entrées
    « question » ; sans les gardes de service, 131 entrées lues autrement que
    `main` et 253 lignes par ce chemin) : un en-tête de tableau (`| # | Ce qui
    se passe | … |`, 25 lignes), une phrase qui décrit le format du registre,
    un titre tout en gras et une ligne qui finit par deux points étaient lus
    comme questions — 0 vraie question ne porte l'une de ces formes : gardes
    posées, 51 entrées, 137 lignes, aucune perdue. Un en-tête intercom
    (`[DONE] …`) vient d'une fixture de revue, pas du corpus.
    Les rangées de VALEURS d'un tableau ne sont pas des lignes de service : une
    rangée à deux Qid (`| **Q-…-1** + **Q-…-1** | … |`), refusée par
    `parse_table_row`, reste lue ici comme une question.
    """
    plain = _plain(line)
    return bool(
        _is_table_header(line, following)
        or OTHER_HEADER_RE.match(line) or LEGACY_HEADER_RE.match(line)
        or _is_bold_title(line)
        or plain.rstrip().endswith(":")
        or FORMAT_NOTE_RE.match(plain.strip()))


def paragraph_questions(lines, questions, announced, not_reposted=None):
    """Les questions écrites en PARAGRAPHE sous la déclaration (#5104, volet 5).

    Mesuré le 13/12 sur la vue du global : deux entrées annoncent « 1 question
    ouverte » et sont lues 0, rendues « non parsées ». La question tient en un
    paragraphe placé SOUS la déclaration, ses champs de mandat EN LIGNE
    (`… Demande : … Sans réponse : … Recommandation : …`, po-2025:CoursIA
    12/12 ; `Z23 — … Choix : … Recommandation : … Sans réponse : … Âge : 0 j.`,
    ai-01:CoursIA 12/12). Ni la déclaration ni une ligne listée ne la portent :
    les chemins de `declaration_carries_the_question` passent à côté.

    Un paragraphe fait UNE question, sans identifiant (`~` + sa tête). Les
    gardes sont soustractives :
      - une ligne de déclaration, de question listée ou un libellé de champ
        (`FIELD_LABEL_RE`) n'est pas un paragraphe : la première annonce, les
        autres décrivent une question lue ailleurs ;
      - une ligne de service non plus (`_paragraph_service_line`) ;
      - il faut le mandat en ligne (`carries_inline_mandate`, la règle de la
        déclaration qui porte la question) : deux familles distinctes, ou une
        famille ET une demande en forme fermée (`oui/non`, `choix (a)`) — un
        « Échéance » isolé, c'est du texte ;
      - la lecture est bornée à la place que la lane annonce elle-même
        (`room`) : son compte annoncé, diminué des questions qu'elle dit ne pas
        reposter (« ne reposte pas les 22 autres », po-2027:CoursIA 08/12) et
        de ses questions listées OUVERTES — une listée close n'en consomme pas
        (ai-01:CoursIA 31/10 : annonce 1, `Q153 … (répondue « Go »)` close, et
        la question en paragraphe). Quand la place est prise, un paragraphe de
        mandat n'est PAS lu — mesuré le 13/12 : `myia-ai-01|LivresAgités`
        annonce 4, en liste 4, et porte deux « gestes » en paragraphe ; l'entrée
        est saine et doit le rester. Borne connue : au-delà du compte annoncé,
        un paragraphe n'est ni lu ni signalé — la lane a dit son compte, et la
        borne croit le compte de ses questions LISTÉES (1 cas mesuré, 2 968
        entrées : ai-01:CoursIA 08/11, 2 annoncées — une listée « reste
        reportée à ta demande » compte pour une ouverte, et la note d'écart se
        lève sans que la seconde question annoncée soit lue).
      - une déclaration qui dit elle-même la clôture en prose (« plus aucune
        question ouverte ici ; les 30 autres ouvertes sont dans l'entrée
        précédente ») ne laisse aucune place : le compte qui reste vient
        d'AILLEURS (fixture de revue B13, 13/12 ; 0 occurrence sur le corpus).
    """
    if announced is None:
        return []
    declaration = next((l for l in lines if ASK_USER_LINE_RE.match(l)), None)
    if declaration is not None and PROSE_CLOSURE_RE.search(
            declaration[ASK_USER_LINE_RE.match(declaration).end():]):
        return []
    room = (announced - (not_reposted or 0)
            - sum(1 for q in questions if q.get("state") != "closed"))
    found = []
    for index, line in enumerate(lines):
        if room <= 0:
            break
        following = lines[index + 1] if index + 1 < len(lines) else None
        if (ASK_USER_LINE_RE.match(line) or FIELD_LABEL_RE.match(line)
                or parse_table_row(line) or parse_question_line(line)
                or _paragraph_service_line(line, following)):
            continue
        if not carries_inline_mandate(line):
            continue
        question = _finish_question(_carried_title(line), _paragraph_age(line),
                                    line, paren=_carried_paren(line))
        question[QUESTION_LINE_KEY] = index
        found.append(question)
        room -= 1
    return found


def prose_closure(lines, listed, read_questions=(), announced=None):
    """Clôture écrite en prose : l'entrée dit zéro question ouverte ET rien
    ne le contredit.

    La phrase vit sur la ligne de déclaration (« plus aucune question
    ouverte ») ou, quand la déclaration porte un libellé de clôture
    (`**CLOSE : …**`), dans le corps de l'entrée — « Le coordinateur n'a
    aucune autre question ouverte » (po-2025:claudish, 08/12 : la clôture
    restait « non parsée », l'entrée était lue comme une déclaration ouverte
    à zéro question).

    Une question fermée à tort disparaît de la vue — la direction coûteuse.
    Contredisent la clôture : une question listée OU portée par la ligne de
    déclaration elle-même (`read_questions` — sans cette garde la clôture
    effaçait la question que la même entrée venait d'ouvrir), une entrée qui
    annonce des questions ouvertes (`announced` : « plus aucune question
    ouverte ici ; les 30 autres ouvertes sont dans l'entrée précédente »), un
    champ de demande écrit en tête de ligne OU sur la ligne de déclaration
    (« … ouverte ; ce qui est demandé : (a) … », la lane demande encore
    oui/non) — et, quand la clôture vient du corps, un champ de demande écrit
    n'importe où dans le corps sous sa forme à deux points.

    Un `?` sur une ligne du corps qui n'est pas la déclaration refuse la
    clôture (revue ai-01 du 08/12) : une question posée en prose (« Le
    coordinateur n'a aucune autre question ouverte. De mon côté, faut-il
    renommer … ? ») se lisait close — sur `main` elle restait « non
    parsée », donc visible. Le parseur ne sait pas lire la question en
    prose ; il sait au moins refuser de fermer par-dessus. Le corps de la
    vraie clôture de po-2025:claudish ne porte aucun `?` (mesuré, revue du
    08/12). Reste non couvert, assumé : une question posée en prose SANS
    point d'interrogation.

    Un `?` sur la ligne de déclaration refuse aussi la clôture écrite sur
    cette même ligne (« … plus aucune question ouverte ; dois-je reposter ? »,
    revue web2 du 08/12) : la même classe que la garde du corps, un cran plus
    tôt — sur `main` cette forme restait « non parsée », donc visible. Quand
    la clôture vient du corps, la ligne de déclaration reste exclue de cette
    garde : son `?` peut être le titre de la question qu'elle clôt.

    La garde du corps vaut pour les DEUX closures (#5898, 28/12) : elle était
    bornée à la closure lue dans le corps (`via_body`), et la closure portée
    par la ligne de déclaration la laissait passer — un `?` posé plus bas
    (« Faut-il renommer le module ? ») sous une ligne de déclaration qui
    clôt n'effaçait rien. Mesuré sur le journal du `global` (store PG, lecture
    seule, 30 j : 3 721 entrées) : 59 entrées sont lues « closes » par cette
    clôture en prose — 57 sur leur ligne de déclaration, 2 lues dans le corps
    — ; 4 d'entre elles portent un `?` dans le corps, et ces 4-là changent de
    verdict. Elles ont toutes la même forme : le `?` appartient à une question
    DÉJÀ POSÉE ET DÉJÀ RÉPONDUE, citée dans le corps de l'entrée de clôture
    (ai-01:Argumentum 06/12 — « l'owner a demandé « Pourquoi on a besoin
    d'une coupure … avant? » » ; web1 09/12 — « Approuver rx#5216 et ms#2124
    : oui, et dans quel ordre ? » ; po-2024:claudish 18/12 — « … quel
    créneau ? » ; web2 27/12 — « Tu peux faire une passation ? »). Elles
    repassent « non parsées » : l'entrée reste VISIBLE — une entrée close qui
    reste visible gêne, une question fermée à tort disparaît (direction
    coûteuse). La vue du collecteur (journal de 7 j servi) ne change sur
    aucune lane : ces quatre entrées sont lues closes par un autre chemin
    (compte annoncé à 0, `[ASK-USER][CLOS]`).
    """
    if listed or read_questions:
        return False
    if announced:
        return False
    declaration = next((l for l in lines if ASK_USER_LINE_RE.match(l)), None)
    if declaration is None:
        return False
    tail = declaration[ASK_USER_LINE_RE.match(declaration).end():]
    via_body = False
    stated = PROSE_CLOSURE_RE.search(tail) is not None
    if not stated:
        via_body = (CLOSURE_LABEL_RE.search(tail) is not None
                    and any(PROSE_CLOSURE_RE.search(line)
                            for line in lines
                            if not ASK_USER_LINE_RE.match(line)))
        stated = via_body
    if not stated:
        return False
    if DEMAND_INLINE_RE.search(tail):
        return False
    if not via_body and "?" in tail:
        # Une question posée SUR la ligne de déclaration (« … plus aucune
        # question ouverte ; dois-je reposter ? ») contredisait la clôture que
        # la même ligne écrit, et l'entrée disparaissait (revue web2 du 08/12).
        # La garde `?` du corps ne couvrait que la clôture lue dans le corps ;
        # sur `main` cette forme restait « non parsée », donc visible. Le
        # chemin `via_body` garde son exclusion de la ligne de déclaration :
        # son `?` peut être le titre de la question qu'elle clôt.
        return False
    for line in lines:
        if DEMAND_FIELD_RE.match(line) or AFFIRMATIVE_OPEN_RE.search(line):
            return False
        if via_body and BODY_DEMAND_RE.search(line):
            return False
        if not ASK_USER_LINE_RE.match(line) and "?" in line:
            # Une question posée en prose dans le corps contredit une clôture :
            # la fermer la faisait disparaître (revue ai-01 du 08/12). L'entrée
            # reste « non parsée », visible. La garde vaut pour les DEUX
            # closures (#5898, 28/12) : bornée à `via_body`, elle laissait
            # passer la clôture écrite SUR la ligne de déclaration — un `?` posé
            # plus bas (« Faut-il renommer le module ? ») sous une ligne qui
            # clôt n'effaçait rien. La ligne de déclaration garde sa propre
            # garde (ci-dessus), son `?` peut être le titre de la question
            # qu'elle clôt.
            return False
    return True


def closure_citation(line):
    """Sous-ligne de clôture DANS une entrée qui liste encore des questions :
    `[ASK-USER][CLOS] Q25 — …, close le 08/12 … Elle sort des ouvertes.`
    (web2:roo-extensions, 08/12).

    La question citée reste visible et non comptée, comme `Q89 — close le
    07/12`. Lue par la règle du Qid unique de déclaration, elle repassait
    OUVERTE (mesuré sur le corpus gelé : 2 questions pour 1 annoncée) —
    l'écart que la confrontation des comptes existe pour rendre visible.
    """
    stripped = line.strip().lstrip("*")
    head = CLOS_HEADER_RE.match(stripped)
    if not head:
        return None
    text = stripped[head.end():].strip()
    qids = QID_TOKEN_RE.findall(text)
    if len(qids) != 1:
        return None
    question = _finish_question(qids[0], age_in(text), text[text.find(qids[0]):],
                                paren=_carried_paren(text))
    question["state"] = "closed"
    return question


def read_declaration(body, now=None):
    """Lecture d'une entrée-déclaration (#5104, volet 3).

    `now` (datetime) sert au seul âge lu sur une DATE (#5384 : `**Q-<nom>**
    (23/12)`) ; sans lui, la lecture est inchangée.

    Rend {"questions", "unparsed", "announced_open", "not_reposted",
    "prose_closure", "notes", "unattached_probes"}. `announced_open` =
    compte de questions ouvertes que l'entrée annonce (None si elle n'en
    annonce pas) ; `not_reposted` = nombre d'autres questions que l'entrée
    dit ne pas reposter ; `notes` = ce que le compte lu doit rendre visible :
    moins de questions lues que l'annoncé (lecture partielle ou questions
    non listées), ou davantage (sur-lecture à examiner), ou une entrée qui
    déclare zéro question tout en portant une demande. L'organe ne statue
    pas : il rend l'écart daté.

    `unattached_probes` (#5509, volet 1) = {"lost", "orphan"} quand une
    ligne de sonde de l'entrée ne se rattache à aucune question lue, None
    sinon — `unattached_probes()`.
    """
    lines = []
    saw_content = False
    in_fence = False
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if FENCE_RE.match(line):
            in_fence = not in_fence
            saw_content = True
            continue
        if in_fence or PART_MARKER_RE.match(stripped) or META_LINE_RE.match(stripped):
            saw_content = True
            continue
        saw_content = True
        lines.append(stripped)

    # Rubrique « Répondues » (#5104, volet 7) : les items de liste lus dans la
    # seconde passe, sous cette rubrique, sont comptés closes — la clôture est
    # appliquée APRÈS la dé-duplication (#5565, P2) : voir plus bas.
    answered = answered_items(lines)

    listed = []
    for line in lines:
        if ASK_USER_LINE_RE.match(line):
            continue
        row = parse_table_row(line, now)
        if row:
            listed.extend(row)
            continue
        found = parse_question_line(line, now)
        if found:
            listed.append(found)

    questions = []  # (lue sur une déclaration, question de tableau, question)
    for index, line in enumerate(lines):
        on_declaration = bool(ASK_USER_LINE_RE.match(line))
        if on_declaration:
            found = closure_citation(line)
            if not found:
                found = parse_declaration_line(line)
            if not found:
                found = declaration_carries_the_question(line, listed, lines)
            if found:
                found[QUESTION_LINE_KEY] = index
                questions.append((True, False, found))
            continue
        # Volet 4 : la ligne de tableau d'abord — une ligne `| Qid | … |`
        # ne peut plus tomber dans les formes de `parse_question_line` (le
        # `|` de tête bloque chacune), la passe table est purement additive.
        row = parse_table_row(line, now)
        if row:
            for found in row:
                found[QUESTION_LINE_KEY] = index
                questions.append((False, True, found))
            continue
        found = parse_question_line(line, now)
        if found:
            found[QUESTION_LINE_KEY] = index
            questions.append((False, False, found))

    # Un Qid annoncé sur la déclaration ET listé dessous n'est qu'UNE question :
    # la ligne listée porte l'âge et le sujet, la déclaration ne fait qu'annoncer
    # (« **1 question ouverte (Q18), aucune réponse user.** » puis `- **Q18
    # (1 j…)** — GPU 0 : …`, po-2023:vllm — 2 lues pour 1 annoncée avant).
    # Soustractive : rien ne disparaît, la question listée reste.
    listed_qids = {q["qid"] for q in listed}
    # Volet 4 : une question citée en prose (« **Fait neuf sur Q9** », une
    # relance, un état) puis LISTÉE en tableau n'est qu'UNE question — la
    # ligne du tableau porte l'âge et le champ demandé, la mention s'efface
    # devant elle (po-2028:CoursIA 10/12 : 23 lues pour 22 annoncées sans
    # cette garde). La garde joue au Qid, pas à la paire : deux lignes de
    # prose OUVERTE du même Qid face à une rangée sont TOUTES DEUX absorbées
    # (1 lue pour 2 annoncées — l'écart reste rendu par la note d'écart).
    # HORS tableau, rien ne se soustrait : deux sous-questions qui partagent un
    # identifiant restent deux lectures (web2, `1. **Q23 a**` / `2. **Q23 b**`,
    # 09/12 — leur compte ne change pas).
    # Une CLÔTURE écrite hors du tableau fait exception (revue po-2028 de
    # rx#5279, B1) : la garde absorbait `**Q9 CLOSE le 10/12** — …` face à sa
    # rangée, et la rangée, restée seule, rouvrait la question — une
    # régression par rapport à `main`, qui lit la ligne de clôture seule.
    # Même défaut, même remède, quand la clôture vit sur la ligne de
    # déclaration (`[ASK-USER] … — **Q9 CLOSE le 10/12**`, `[ASK-USER][CLOS]
    # Q9 — …`) : les rangées entrent dans `listed`, la première garde
    # l'absorbait aussi. La clôture l'emporte dans les deux cas : la mention
    # close reste, la rangée du même Qid s'efface devant elle. Hors tableau,
    # la déclaration reste une annonce : une question listée en puce garde
    # sa lecture (volet 3, inchangé).
    table_qids = {q["qid"] for _on, from_table, q in questions if from_table}
    closed_qids = {q["qid"] for _on, _ft, q in questions
                   if q.get("state") == "closed"}
    closed_off_table = {q["qid"] for _on, from_table, q in questions
                        if not from_table and q.get("state") == "closed"}
    read_before_dedup = [q for _on, _ft, q in questions]
    questions = [q for on_declaration, from_table, q in questions
                 # une rangée OUVERTE s'efface devant toute clôture du même
                 # Qid écrite ailleurs — hors tableau, ou sur une autre rangée
                 if not (from_table and q["qid"] in closed_off_table)
                 and not (from_table and q.get("state") != "closed"
                          and q["qid"] in closed_qids)
                 # devant une rangée, seule une mention close survit
                 and not (not from_table and q["qid"] in table_qids
                          and q.get("state") != "closed")
                 # la déclaration ne fait qu'annoncer une question listée
                 and not (on_declaration and q["qid"] in listed_qids
                          and q["qid"] not in table_qids)]

    # La rubrique « Répondues » ferme APRÈS la dé-duplication (#5565, P2 de la
    # revue pré-merge de rx#5553) : lue avant, la clôture de rubrique entrait
    # dans `closed_off_table` / `closed_qids` et EFFAÇAIT une rangée OUVERTE
    # du même Qid — l'entrée annonçait « 1 question ouverte », l'organe en
    # lisait 0 (sonde : rangée `**Q1**` ouverte + item `- **Q1**` sous
    # « Répondues »). Elle ne participe donc plus à la dé-duplication : devant
    # une rangée, l'item de rubrique est une mention comme une autre et la
    # rangée reste ; une rangée close par la rubrique n'efface pas non plus
    # une autre rangée ouverte du même Qid (les deux restent, comme hors
    # tableau). Appliquée ici, elle voit les questions qui ont survécu.
    for found in questions:
        close_under_rubric(found, found[QUESTION_LINE_KEY], answered)

    plain = "\n".join(lines)
    announced = announced_open(plain)
    not_reposted = [int(m.group("n")) for m in NOT_REPOSTED_RE.finditer(_plain(plain))]
    not_reposted = max(not_reposted) if not_reposted else None
    # La question écrite en PARAGRAPHE sous la déclaration (#5104, volet 5).
    questions = questions + paragraph_questions(lines, questions, announced,
                                                not_reposted)
    # #5295 découpe `question_text` dans l'ordre de la liste (chaque question
    # court jusqu'à l'index de ligne SUIVANT) : les paragraphes, lus après la
    # boucle, se replacent à leur ligne.
    questions.sort(key=lambda q: q.get(QUESTION_LINE_KEY, len(lines)))
    # Les questions lues AVANT la clôture sont une garde : une clôture ne
    # ferme jamais ce que la même entrée vient d'ouvrir (revue indépendante
    # du 08/12, F1 — la ligne de déclaration portait une question et
    # `questions = []` l'effaçait).
    closure = prose_closure(lines, listed, questions, announced)
    # Une sonde écrite sous une question que la dé-duplication a absorbée
    # (cas (ii) de ms#2170 : la puce reprise en rangée de tableau) est comptée
    # perdue — la question qui reste ne la porte pas. Lu AVANT que
    # `attach_question_text` ne retire l'index de ligne.
    kept = {id(q) for q in questions}
    dropped_starts = [q[QUESTION_LINE_KEY] for q in read_before_dedup
                      if id(q) not in kept]
    unattached = None
    if not closure:
        unattached = unattached_probes(questions, dropped_starts, lines)
        attach_question_text(questions, lines)
    else:
        questions = []
    carries_demand = any(
        DEMAND_FIELD_RE.match(line)
        or (ASK_USER_LINE_RE.match(line)
            and DEMAND_INLINE_RE.search(line[ASK_USER_LINE_RE.match(line).end():]))
        for line in lines)
    notes = []
    open_count = sum(1 for q in questions if q.get("state") != "closed")
    if not closure:
        if not_reposted:
            notes.append(f"l'entrée ne reposte pas {not_reposted} autre(s) "
                         f"question(s) : {open_count} lue(s) ici")
        if announced is not None:
            if open_count < announced:
                notes.append(f"annonce {announced} question(s) ouverte(s), "
                             f"{open_count} lue(s)")
            elif open_count > announced:
                if announced == 0 and carries_demand:
                    notes.append("déclare 0 question ouverte mais porte une "
                                 f"demande : {open_count} question(s) lue(s)")
                elif announced == 0:
                    # Une question LISTÉE sous une déclaration qui annonce 0 :
                    # l'écart se rend, la cause ne s'invente pas (revue
                    # indépendante du 08/12, F6).
                    notes.append("déclare 0 question ouverte, "
                                 f"{open_count} question(s) lue(s) — écart à examiner")
                else:
                    notes.append(f"{open_count} question(s) lue(s) pour "
                                 f"{announced} annoncée(s) — écart à examiner")
    unparsed = saw_content and not questions and not closure
    return {"questions": questions, "unparsed": unparsed,
            "announced_open": announced, "not_reposted": not_reposted,
            "prose_closure": closure, "notes": notes,
            "unattached_probes": unattached}


def is_rubric_title(line):
    """Un titre (`RUBRIC_TITLE_RE`) : la ligne où s'arrête le texte d'une
    question. La ligne qui POSE la question n'est jamais sa propre borne."""
    return RUBRIC_TITLE_RE.match(line.strip()) is not None


def is_answered_rubric(line):
    """Le titre ouvre la section des questions RÉPONDUES (#5104, volet 7) :
    `**Répondues :**`, `### Répondue`, `**Répondues le 19/12** :` — voir
    `ANSWERED_RUBRIC_RE`."""
    if not is_rubric_title(line):
        return False
    plain = re.sub(r"[*#`]", "", line).strip()
    return ANSWERED_RUBRIC_RE.match(plain) is not None


def opens_answered_list(line, following):
    """La ligne ouvre la liste des RÉPONDUES sans être un titre (#5999) — voir
    `ANSWERED_LEAD_RE`."""
    if following is None or LISTED_LINE_RE.match(line):
        return False
    plain = re.sub(r"[*#`]", "", line).strip()
    return (ANSWERED_LEAD_RE.match(plain) is not None
            and QID_TOKEN_RE.search(plain) is None
            and LISTED_LINE_RE.match(following) is not None)


def answered_items(lines):
    """Indices (dans `lines`) des items de liste posés sous une rubrique de
    questions RÉPONDUES (#5104, volet 7).

    La rubrique gouverne les items de liste qui la suivent directement ; elle
    s'arrête au premier titre (`**Ouvertes** :` rouvre la liste des ouvertes)
    et à la première ligne qui n'est pas un item de liste — un titre en gras
    suivi de son texte reste une question à part entière, lue par les règles
    ordinaires. Les lignes réduites de `read_declaration` ne portent ni vide
    ni métadonnée : les indices sont ceux des deux passes de lecture.
    """
    indices = set()
    inside = False
    for index, line in enumerate(lines):
        if ASK_USER_LINE_RE.match(line):
            inside = False
        elif is_rubric_title(line):
            inside = is_answered_rubric(line)
        elif opens_answered_list(
                line, lines[index + 1] if index + 1 < len(lines) else None):
            inside = True
        elif inside and LISTED_LINE_RE.match(line):
            indices.add(index)
        else:
            inside = False
    return indices


def close_under_rubric(question, index, answered):
    """Un item lu sous la rubrique « Répondues » est compté close ; il reste
    visible avec son âge et son texte."""
    if index in answered:
        question["state"] = "closed"
    return question


def probe_line(line):
    """Une ligne de sonde écrite : un préfixe de sonde (`PROBE_PREFIXES`) en
    tête, derrière aucun ou plusieurs marqueurs — la reconnaissance de LIGNE
    du RSM, sans en lire la grammaire : `pr:owner#7` compte comme
    `pr:owner/repo#7 merged`."""
    line = line.strip()
    while line.startswith("> ") or line.startswith("- ") or line.startswith("* "):
        line = line[2:].strip()
    return line.startswith(PROBE_PREFIXES)


def text_end(lines, start, later_starts):
    """Index de la première ligne qui n'est plus le texte de la question posée
    en `lines[start]` : le premier titre rencontré, sinon la question suivante,
    sinon la fin de l'entrée."""
    end = next((later for later in later_starts
                if later is not None and later > start), len(lines))
    for index in range(start + 1, end):
        if is_rubric_title(lines[index]):
            return index
    return end


def unattached_probes(questions, dropped_starts, lines):
    """Les lignes de sonde rattachées à aucune question lue (#5509, volet 1).

    Rend None si toute ligne de sonde de l'entrée se rattache à une question
    lue — et s'il n'y en a aucune. Sinon {"lost": n, "orphan": m} :
    `orphan` = une sonde sans question avant elle (cas (iii) de ms#2170),
    ou séparée de la question qui la précède par un titre de rubrique (cas
    (i)) ; `lost` = une sonde écrite sous une question lue puis absorbée par
    la dé-duplication, à qui elle n'appartenait pas (cas (ii)). À lire avant
    `attach_question_text`, qui retire l'index de ligne des questions.
    """
    probes = [index for index, line in enumerate(lines) if probe_line(line)]
    if not probes:
        return None
    starts = [q[QUESTION_LINE_KEY] for q in questions
              if q.get(QUESTION_LINE_KEY) is not None]
    dropped = [start for start in dropped_starts if start is not None]
    lost = orphan = 0
    for index in probes:
        owner = max((start for start in starts + dropped if start < index),
                    default=None)
        if (owner is None
                or any(is_rubric_title(lines[between])
                       for between in range(owner + 1, index))):
            orphan += 1
        elif owner not in starts:
            # La ligne qui précède ne porte plus aucune question lue — une
            # question de la même ligne (rangée, groupe) la retient.
            lost += 1
    return {"lost": lost, "orphan": orphan} if lost or orphan else None


def attach_question_text(questions, lines):
    """Donne à chaque question son `question_text` (roo-extensions #5295).

    Le texte d'une question, tel que CE parseur la délimite : la ligne qui la
    pose, puis toutes celles qui la suivent jusqu'à la ligne de la question
    suivante, au premier titre rencontré (`is_rubric_title`, #5509), ou à la
    fin de l'entrée pour la dernière. Deux questions portées par une même
    ligne de tableau (un groupe) partagent cette ligne seule.

    L'organe ne lit aucune sonde : il rend le texte brut pour que l'action
    `user_questions` du RSM y applique la seule grammaire des sondes (décision
    `myia-ai-01` du 12/12 — un parseur par grammaire). Il compte seulement les
    lignes de sonde rattachées à personne (`unattached_probes`). Le texte est
    celui que le parseur a LU : lignes réduites, sans les lignes de
    métadonnées ni l'intérieur d'un clauseau de code. Une question sans index
    de ligne n'a pas de texte — le champ est alors absent, jamais fabriqué.
    """
    starts = [q.pop(QUESTION_LINE_KEY, None) for q in questions]
    for position, q in enumerate(questions):
        start = starts[position]
        if start is None:
            continue
        q["question_text"] = "\n".join(
            lines[start:text_end(lines, start, starts[position + 1:])])


def part_marker(body):
    """(n, total) si le corps s'ouvre sur `**[PART n/N]**`, sinon None.

    Sur le miroir markdown, la ligne `[tags: …]` précède le marqueur : elle est
    sautée comme une ligne de métadonnées, sinon une entrée découpée n'était
    jamais recollée (mesuré en test, pas en store).
    """
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped or META_LINE_RE.match(stripped):
            continue
        match = PART_MARKER_RE.match(stripped)
        return (int(match.group("n")), int(match.group("total"))) if match else None
    return None


def without_part_marker(body):
    seen_marker = False
    kept = []
    for line in body.splitlines():
        stripped = line.strip()
        if not seen_marker:
            if not stripped or META_LINE_RE.match(stripped):
                continue
            if PART_MARKER_RE.match(stripped):
                seen_marker = True
            continue
        kept.append(line)
    return "\n".join(kept).lstrip("\r\n")


def merge_split_entries(entries):
    """Recolle les `[PART n/N]` d'un même append (#5104).

    `append` découpe tout message au-delà de 4 Kio (#1589) : chaque partie est
    un message indépendant, horodatée à +1 ms, et la première porte seule les
    tokens de déclaration. Lire « la dernière entrée de la lane » sans recoller
    prenait la DERNIÈRE PARTIE pour l'entrée — mesuré le 06/12 : 6 questions
    devenues 2 (po-2024), et po-2028:Maintenance rendu deux fois le 07/12.
    Une partie 2..N orpheline (la 1 a été condensée) reste une entrée, marquée
    `parts` pour que le trou se voie.
    """
    merged = []
    index = 0
    total_entries = len(entries)
    while index < total_entries:
        entry = entries[index]
        marker = part_marker(entry["body"])
        if marker is None or marker[0] != 1:
            lone = dict(entry)
            if marker is not None:
                # Partie 2..N orpheline : la 1 a été condensée. Le trou se dit.
                lone["parts"] = marker
                lone["parts_orphan"] = True
            merged.append(lone)
            index += 1
            continue
        total = marker[1]
        family = [entry]
        probe = index + 1
        while probe < total_entries and len(family) < total:
            nxt = entries[probe]
            nxt_marker = part_marker(nxt["body"])
            contiguous = (nxt["ts"] - family[-1]["ts"]).total_seconds() <= 5
            if (nxt_marker != (len(family) + 1, total)
                    or nxt["lane"] != entry["lane"]
                    or not contiguous):
                break
            family.append(nxt)
            probe += 1
        joined = dict(entry)
        joined["body"] = "\n\n".join(without_part_marker(e["body"]) for e in family)
        tags = set()
        for member in family:
            tags |= member["tags"]
        joined["tags"] = tags
        joined["parts"] = (len(family), total)
        joined["parts_orphan"] = len(family) < total
        merged.append(joined)
        index = probe
    return merged


def excerpt_of(entry):
    text = declaration_text(entry["body"]).strip().splitlines()
    first = next((l.strip() for l in text if l.strip()), "")
    return first[:EXCERPT_LEN]


def age_days_since(ts, now):
    delta = now - ts
    return max(0, delta.days)


# ---------------------------------------------------------------------------
# Gestes de siège (#5412, option (a) — décision ai-01 du 23/12 07:46Z)
#
# Un geste (reconnecter GitHub, donner un clic, poser un secret, ouvrir un
# créneau de redémarrage, consentir un accès Google) est souvent demandé par
# PLUSIEURS lanes d'un même siège : un seul geste les ferme toutes. Cette vue
# regroupe les questions ouvertes par (siège, famille devinée par mots-clés).
# Lecture seule : le format d'entrée ne change pas, l'heuristique est marquée
# comme telle. Une question rejoint au plus UNE famille — la première qui
# matche, les plus spécifiques d'abord (GitHub avant « jeton »).
# ---------------------------------------------------------------------------

SEAT_GESTURE_FAMILIES = (
    # Motifs volontairement étroits : un simple « GitHub » ou « clés » dans
    # le texte n'est pas un geste du user (un dépôt, une URL, des jetons de
    # contexte, des clés archivées) — la famille demande le geste lui-même.
    ("github", "identifiants GitHub / git",
     r"gh auth|gh[- ]as|\bgithub cli\b"
     r"|reconnecter (?:github|ton compte github|le compte github)"
     r"|identifiants? (?:github|git)|compte github|jeton github|token github"
     r"|git (?:credential|push|pull|auth|remote)",
     "reconnecter l'identité GitHub du siège (ex. `gh auth login`, ou le jeton du siège)"),
    ("google", "Google / OAuth",
     r"\boauth\b|consentement google|autorisation google|connexion google"
     r"|compte google|jeton google|google credential",
     "un seul consentement Google / OAuth sur le siège"),
    ("uac", "UAC / clic",
     r"\buac\b|élévation|\bdouble-clic\b|\bclic (?:à|a) donner\b",
     "un seul clic UAC sur le siège (les demandes du siège batchées ensemble)"),
    ("restart", "créneau / redémarrage",
     r"cr[ée]neau (?:de|pour|d'un) (?:un )?red[ée]marrage"
     r"|red[ée]marrage (?:de la machine|du si[èe]ge|du poste|de l'h[ôo]te"
     r"|des h[ôo]tes|planifi[ée]|demand[ée])"
     r"|red[ée]marrer (?:la machine|le si[èe]ge|le poste|l'h[ôo]te)"
     r"|\breboot (?:de la machine|du si[èe]ge|planifi[ée])",
     "un seul créneau de redémarrage du siège"),
    ("secret", "jeton / clé / secret",
     r"jetons? d'accès|jeton (?:github|api|du siège|local)|api[ _-]?key"
     r"|\bcl[ée]s? (?:api|d'accès|du siège|du serveur)|mot de passe"
     r"|\bpassword\b|\bbearer\b",
     "poser le secret demandé sur le siège (jeton / clé)"),
)


def seat_of(lane):
    """Le siège d'une lane : la machine, avant le séparateur (`|` ou `:`).

    Les écritures malformées (`MYIA-PO-2028`, `~myia-po-2028:CoursIA-2`)
    retombent sur la même clé (casse et `~` ignorés)."""
    name = str(lane or "").strip().lstrip("~")
    for sep in ("|", ":"):
        if sep in name:
            name = name.split(sep, 1)[0]
            break
    return name.strip().lower()


# ---------------------------------------------------------------------------
# Alias de lanes renommées (#5836 — décision ai-01 du 26/12, option (b))
#
# Une lane renommée (`myia-po-2026|Embeddings` → `myia-po-2026|vllm` le 22/12)
# laissait sa dernière entrée sous l'ancienne clé : la vue comptait deux
# lanes, dont une morte (questions ouvertes d'un workspace qui n'existe plus).
# La table versionnée `lane-aliases.json`, à côté de l'organe, porte les
# renommages : `machine`, `from`, `to`, `since`. Les deux clés fusionnent
# sous `to`, la plus récente gagne, et la sortie le nomme (`renommée depuis
# Embeddings`). Une entrée postée sous l'ancienne clé APRÈS `since` est
# signalée : elle dit qu'une session tourne encore sous l'ancien nom — elle
# n'est pas repliée en silence.
# ---------------------------------------------------------------------------

DEFAULT_ALIASES_FILE = Path(__file__).with_name("lane-aliases.json")
ALIAS_FIELDS = ("machine", "from", "to", "since")


def split_lane(lane):
    """(siège, séparateur, workspace) d'une lane — ('myia-po-2026', '|',
    'Embeddings') ; ('myia-po-2026', '', '') sans séparateur. Le siège est
    normalisé comme seat_of (casse et `~` ignorés)."""
    name = str(lane or "").strip().lstrip("~")
    for sep in ("|", ":"):
        if sep in name:
            seat, workspace = name.split(sep, 1)
            return seat.strip().lstrip("~").lower(), sep, workspace.strip()
    return name.strip().lower(), "", ""


def load_lane_aliases(path=None):
    """Table d'alias de lanes renommées -> (aliases, errors).

    `path` : None = le fichier par défaut `lane-aliases.json` à côté de
    l'organe (absent = pas de table, pas une erreur) ; "" = aucune table ;
    un chemin = ce fichier, dont l'absence est une erreur (un chemin demandé
    ne se tait pas). Chaque ligne valide est normalisée : `machine` en
    minuscules (comme seat_of), `since` en datetime UTC. Une ligne écartée
    laisse les autres servies et se rapporte dans `errors`."""
    if path == "":
        return [], []
    explicit = path is not None
    file_path = Path(path) if explicit else DEFAULT_ALIASES_FILE
    if not file_path.exists():
        if explicit:
            return [], [f"table introuvable : {file_path}"]
        return [], []
    try:
        with open(file_path, encoding="utf-8-sig") as handle:
            raw = json.load(handle)
    except (OSError, ValueError) as exc:
        return [], [f"table illisible ({file_path} : {type(exc).__name__}: {exc})"]
    rows = raw.get("aliases") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return [], [f"table sans liste « aliases » ({file_path})"]
    aliases, errors = [], []
    for index, row in enumerate(rows):
        where = f"ligne {index + 1}"
        if not isinstance(row, dict):
            errors.append(f"{where} : pas un objet")
            continue
        missing = [f for f in ALIAS_FIELDS if not str(row.get(f) or "").strip()]
        if missing:
            errors.append(f"{where} : champ(s) manquant(s) : {', '.join(missing)}")
            continue
        machine = str(row["machine"]).strip().lstrip("~").lower()
        ws_from = str(row["from"]).strip()
        ws_to = str(row["to"]).strip()
        if not machine or any(sep in machine for sep in ("|", ":")):
            errors.append(f"{where} : « machine » invalide ({row['machine']!r})")
            continue
        if not ws_from or not ws_to or ws_from.casefold() == ws_to.casefold():
            errors.append(f"{where} : « from »/« to » invalides "
                          f"({ws_from!r} → {ws_to!r})")
            continue
        try:
            since = parse_ts(str(row["since"]))
        except (AttributeError, TypeError, ValueError, OverflowError):
            errors.append(f"{where} : « since » illisible ({row['since']!r})")
            continue
        aliases.append({"machine": machine, "from": ws_from, "to": ws_to,
                        "since": since})
    return aliases, errors


def alias_for_lane(lane, aliases):
    """L'alias qui vise cette lane (machine = siège, from = workspace), ou
    None. Workspace comparé sans casse ; aucune table -> None."""
    if not aliases:
        return None
    seat, sep, workspace = split_lane(lane)
    if not sep or not workspace:
        return None
    for alias in aliases:
        if (alias["machine"] == seat
                and alias["from"].casefold() == workspace.casefold()):
            return alias
    return None


def renamed_from_for_lane(lane, aliases):
    """Les anciens noms de workspace dont cette lane est la cible (`to`),
    triés — vide si aucun alias ne la vise."""
    if not aliases:
        return []
    seat, sep, workspace = split_lane(lane)
    if not sep or not workspace:
        return []
    return sorted(alias["from"] for alias in aliases
                  if alias["machine"] == seat
                  and alias["to"].casefold() == workspace.casefold())


def renamed_lane_key(lane, alias):
    """La clé sous laquelle une entrée de l'ancienne clé est repliée :
    <machine><séparateur><to> (le séparateur de l'entrée est gardé)."""
    _seat, sep, _workspace = split_lane(lane)
    return f"{alias['machine']}{sep}{alias['to']}"


NEGATION_BEFORE_RE = re.compile(
    r"(?:sans|ni|pas d['’]|pas de|aucune?)\s*$", re.I)


def gesture_family(text):
    """(clé, libellé, geste) de la première famille dont un mot-clé matche, ou
    None. Heuristique assumée : la famille est devinée sur le texte. Un
    mot-clé nié sur-le-champ (« sans élévation », « pas d'UAC », « aucune
    élévation ») ne compte pas — sinon une phrase qui dit qu'aucun geste
    n'a lieu demanderait ce geste."""
    text = text or ""
    for key, label, pattern, gesture in SEAT_GESTURE_FAMILIES:
        for match in re.finditer(pattern, text, re.I):
            before = text[max(0, match.start() - 12):match.start()]
            if NEGATION_BEFORE_RE.search(before):
                continue
            return key, label, gesture
    return None


def seat_gestures(lanes):
    """Bloc « gestes de siège » (#5412, option (a)).

    Par (siège, famille), les lanes qui attendent le même geste. Seuls les
    couples demandés par AU MOINS DEUX lanes sortent : une demande isolée
    reste dans la section de sa lane, elle n'est pas un geste partagé."""
    order = {key: i for i, (key, *_rest) in enumerate(SEAT_GESTURE_FAMILIES)}
    groups = {}
    for lane in lanes:
        if lane.get("status") != "open":
            continue
        seat = seat_of(lane["lane"])
        if not seat:
            continue
        for q in lane.get("questions") or []:
            if q.get("state") == "closed":
                continue
            found = gesture_family(q.get("question_text") or q.get("excerpt"))
            if found is None:
                continue
            key, label, gesture = found
            group = groups.setdefault((seat, key),
                                      {"seat": seat, "family": key,
                                       "label": label, "gesture": gesture,
                                       "lanes": {}})
            group["lanes"].setdefault(lane["lane"], []).append(str(q["qid"]))
    out = []
    for (seat, key), group in groups.items():
        if len(group["lanes"]) < 2:
            continue
        out.append({
            "seat": seat, "family": key, "label": group["label"],
            "family_source": "keywords-heuristic",
            "gesture": group["gesture"],
            "lanes": [{"lane": name, "qids": sorted(qids)}
                      for name, qids in sorted(group["lanes"].items())],
            "lane_count": len(group["lanes"]),
            "question_count": sum(len(q) for q in group["lanes"].values()),
        })
    out.sort(key=lambda g: (g["seat"], order[g["family"]]))
    return out


def load_dashboards(paths):
    """(boards, errors). Un fichier illisible ne masque pas les autres —
    mais il est rapporté, et main() rend exit 2 (fail-closed)."""
    boards = []
    errors = []
    for path in paths:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            errors.append(f"{path}: {exc}")
            continue
        boards.append({"path": str(path), "type": type_from_name(Path(path).name),
                       "entries": parse_entries(text)})
    return boards, errors


def type_from_name(name):
    """global | machine | workspace — le nom de fichier porte le type."""
    stem = name[:-3] if name.endswith(".md") else name
    if stem == "global":
        return "global"
    if stem.startswith("machine-"):
        return "machine"
    return "workspace"


def default_dashboard_files(dashboard_dir):
    """Dashboards de premier niveau ; copies de conflit DriveFS exclues
    (`workspace-x (1).md` dupliquerait chaque question, #4439)."""
    root = Path(dashboard_dir)
    return sorted(p for p in root.glob("*.md")
                  if " (" not in p.name and p.name != "mcp-dashboard.md")


def read_global_journal(organ, url, bearer, now, days=DEFAULT_JOURNAL_DAYS,
                        timeout=30.0, max_pages=None, call=None):
    """(entries, report) du journal archivé du `global` (#5104, volet 2).

    Le census (#5002) sert les rangées ARCHIVÉES portant la déclaration, ce
    que la fenêtre intercom vivante ne fait plus : une entrée condensée y
    reste lisible. `days` borne l'horizon (None = tout le journal) ; chaque
    page re-tire toute la fenêtre depuis PG — l'appelant choisit son horizon,
    le défaut est court. `call` est le transport (défaut : celui de
    l'organe), injectable pour un rejeu sans réseau. `report` décrit ce qui a
    été lu (`served`, `since`, `paged`, `reason`) : un journal non servi est
    un constat, pas une absence de déclaration.

    Le budget hérite de la primitive (plancher 60 s pour une clé, calibré sur
    des pages de 10 s) JETAIT les pages déjà lues dès que la latence moyenne
    dépassait ~6,7 s — mesuré en revue : 8 s/page, lecture stoppée en page 8,
    0 entrée rendue. Il est donc dimensionné sur la lecture demandée
    (`pages × timeout`, un siège lent doit pouvoir finir ses 9 pages) et
    borné par JOURNAL_BUDGET_MAX_S, rapporté dans `report["time_budget"]`.
    """
    since = None
    if days is not None:
        since = (now - timedelta(days=days)).isoformat(timespec="milliseconds")
    pages = organ.CENSUS_MAX_PAGES if max_pages is None else max_pages
    budget = min(JOURNAL_BUDGET_MAX_S,
                 max(organ.CENSUS_TIME_BUDGET_S, pages * timeout))
    report = {"key": JOURNAL_KEY, "days": days, "since": since,
              "time_budget": budget}
    entries, census = organ.read_journal_census(
        organ._load_transport() if call is None else call, url, bearer,
        timeout=timeout, tags=JOURNAL_TAGS, keys=[JOURNAL_KEY], since=since,
        max_pages=pages, time_budget=budget)
    report.update(census)
    return entries, report


def _pinned_unserved(reason):
    return {"served": False, "reason": reason, "entries": [], "unread": []}


def pinned_from_store_json(organ, text):
    """Rapport de la vue épinglée depuis l'enveloppe JSON d'un `read
    section:"pinned"` (#5148) : {"served", "reason", "entries", "unread"}.

    Servie : `entries` = les blocs, un par entrée, dans la forme de celles de
    l'intercom (`ts`, `lane` en `machine|workspace`, `body`, `id`, `tags`),
    plus `pinned: True`. Ils passent par `entries_from_messages`, la primitive
    PARTAGÉE du store vivant et des archives : le même auteur donne la même
    clé de lane sur les deux surfaces — sinon le bloc d'une lane et son
    entrée de l'intercom comptaient pour deux lanes. Un bloc qui ne se lit
    pas (horodatage, auteur ou contenu absent) est compté dans `unread` avec
    son motif, jamais sauté en silence.

    Non servie : `served: False` et le motif. Le serveur refuse une vue
    épinglée partielle (`success:false`, `pinnedWindow` = `no-url`,
    `timeout`, `error`) ; un hôte antérieur à la section (ms#2097) répond
    `success:false` sans `pinnedWindow`. « Je ne vois pas les blocs » n'est
    jamais « aucun bloc ».
    """
    if text is None:
        return _pinned_unserved("réponse sans contenu textuel")
    try:
        payload = organ.leading_json(text)
    except (TypeError, ValueError):
        return _pinned_unserved("réponse non-JSON (hôte sans section épinglée ?)")
    if not isinstance(payload, dict):
        return _pinned_unserved("enveloppe JSON sans objet racine")
    if payload.get("success") is not True:
        # Le motif des enveloppes d'échec de `handleRead` est dans `message`
        # (#4954) ; `pinnedWindow` nomme la cause côté PG.
        gap = payload.get("pinnedWindow")
        detail = payload.get("message") or payload.get("error") or "sans motif"
        return _pinned_unserved(f"{gap} — {detail}" if gap else detail)
    blocks = payload.get("pinned")
    if not isinstance(blocks, list):
        return _pinned_unserved("enveloppe sans pinned[]")
    entries, unread = [], []
    for block in blocks:
        if not isinstance(block, dict):
            unread.append(f"bloc non objet : {type(block).__name__}")
            continue
        who = block.get("lane") or "?"
        try:
            made = organ.entries_from_messages([{
                "id": None, "tags": [],
                "timestamp": block.get("updatedAt"),
                "author": {"machineId": block.get("machine"),
                           "workspace": block.get("workspace")},
                "content": block.get("content")}])
        except (ValueError, TypeError) as exc:
            unread.append(f"{who} : {exc}")
            continue
        entry = made[0]
        if not entry["lane"]:
            unread.append(f"{who} : bloc sans auteur")
            continue
        entry["id"] = "pinned:" + entry["lane"]
        entry["pinned"] = True
        entries.append(entry)
    return {"served": True, "reason": None, "entries": entries, "unread": unread}


def read_pinned_from_store(organ, call, url, bearer, timeout=10.0,
                           intercom_limit=500):
    """Vue épinglée du `global` servie par le store (#5148) — le rapport de
    `pinned_from_store_json`, jamais None : une lecture muette est un constat
    (« non servi »), pas « aucun bloc ». Un seul appel : les blocs d'un
    tableau se lisent sur SON `read`, et seuls ceux du `global` entrent dans
    la vue consolidée."""
    arguments = organ.read_arguments_for_key(PINNED_KEY, intercom_limit)
    arguments["section"] = "pinned"
    result = call(arguments, url, bearer, timeout=timeout)
    if result is None:
        return _pinned_unserved("lecture store muette")
    return pinned_from_store_json(organ, organ.tool_result_text(result))


def is_pinned_trace(entry):
    """Vrai pour la rangée de JOURNAL que laisse l'écriture d'un bloc épinglé
    (#5148) : l'écho du bloc, pas une déclaration.

    Chaque écriture d'un bloc (`update section:"pinned"`) insère une rangée
    née archivée — `tags ['PINNED']`, `created_at = archived_at = NOW()`, id
    `<machine>:<workspace>:pinned-<horodatage>-<aléa>` (
    PgUnifiedStoreWriter.writeRooSyncPinnedBlock, ms#2097). Le census la sert
    dès que le bloc porte le jeton ASK-USER (balise OU jeton de tête). Son
    horodatage est celui du bloc : au tri (vivant < bloc < journal, puis
    `>=` garde la dernière) elle passait devant lui — la lane se lisait
    « journal » alors que son bloc était vivant, et un bloc retiré par son
    propriétaire restait listé l'horizon du journal (revue ai-01 de rx#5353,
    trois cas mesurés).

    Deux marques, chacune suffisante (demande de la revue) : la trace porte
    les deux. L'id des entrées d'intercom suit une autre forme (`…:ic-…`) ;
    une rangée qui porterait l'une ou l'autre se lit du côté du bloc.
    """
    return (":pinned-" in (entry.get("id") or "")
            or "pinned" in (entry.get("tags") or ()))


def load_dashboards_from_store(url, bearer, timeout=10.0, intercom_limit=500):
    """(boards, errors) — dashboards servis par le STORE (PG), autorite depuis
    #4131 G-DASH : le miroir G: est un export derive, repare toutes les 6 h,
    sans marqueur de vétusté ; une vue ASK-USER lue sur le miroir serait
    presentee comme fraiche alors qu'elle peut etre vide ou gelee.

    Lecture JSON (`entries_from_store_json`) : les tags du CHAMP sont unis a
    ceux du CORPS par cette primitive (review #4519 SHOULD-2) — une entree
    declaree par `[tags: ask-user]` dans le corps est reconnue sur les deux
    surfaces.

    Le `global` porte en plus sa vue épinglée (#5148, `read_pinned_from_store`
    — `board["pinned"]`) : lue sur le même transport, au même moment que son
    intercom. Non servie n'est pas une erreur d'instrument : le reste de la
    vue est servi, et `collect` étiquette.

    Une lecture en echec ou un dashboard absent du listing est une erreur
    d'instrument : « je ne vois pas le dashboard » n'est jamais « zero
    question » (fail-closed)."""
    organ = _load_store_reader()
    call = organ._load_transport()
    boards, errors = [], []
    listing = call({"action": "list"}, url, bearer, timeout=timeout)
    if listing is None:
        return [], ["store injoignable (listing)"]
    keys = organ.store_keys_from_listing(listing)
    if not keys:
        return [], ["listing store vide ou illisible — aucun dashboard servi"]
    for key in keys:
        args = organ.read_arguments_for_key(key, intercom_limit)
        result = call(args, url, bearer, timeout=timeout)
        if result is None:
            errors.append(f"{key}: lecture store muette")
            continue
        text = organ.tool_result_text(result)
        try:
            entries = organ.entries_from_store_json(text)
        except Exception as exc:  # enveloppe inattendue = instrument, pas repli
            errors.append(f"{key}: {type(exc).__name__}: {exc}")
            continue
        if entries is None:  # hote ancien sans JSON — repli parse markdown
            entries = parse_entries(text)
        for entry in entries:
            if "tags" not in entry or entry["tags"] is None:
                entry["tags"] = set()
        board = {"path": key, "type": type_from_name(key), "entries": entries}
        if key == PINNED_KEY:
            board["pinned"] = read_pinned_from_store(
                organ, call, url, bearer, timeout, intercom_limit)
        boards.append(board)
    return boards, errors


def collect(boards, now, journal=None, aliases=None):
    """La matière de la sortie. boards = sortie de load_dashboards().

    `journal` = sortie de read_global_journal() (#5104, volet 2), None = vue
    vivante seule (rejeu miroir / --dashboard-file, lecture inchangée).

    `aliases` = sortie de load_lane_aliases() (#5836), None = pas de table :
    une entrée d'une ancienne clé renommée est repliée sous le nouveau nom
    (la plus récente des deux gagne), et une entrée postée sous l'ancienne
    clé après `since` est signalée.

    Les blocs épinglés du `global` (#5148) viennent du tableau lui-même
    (`board["pinned"]`, posé par load_dashboards_from_store) : absent = non
    lus sur ce chemin (miroir, --dashboard-file), lecture inchangée. La
    rangée de journal que laisse l'écriture d'un bloc en est l'écho, pas une
    déclaration : elle est écartée (`is_pinned_trace`) et comptée au rapport.
    """
    # Hors global : les [PART n/N] se recollent comme avant le volet 2, sur
    # l'ordre du tableau. Chaque partie porte la déclaration : lues séparément
    # dans le balayage « hors global », une déclaration en 2 parties comptait
    # 2 fois, avec pour seul extrait son marqueur, et sa 2e partie (+1 ms)
    # passait pour postée APRÈS la consolidation (mesuré en test, 08/12). Le
    # global, lui, se recolle sur l'union vivant + journal, triée (ci-dessous).
    boards = [dict(board, entries=(list(board["entries"])
                                   if board["type"] == "global"
                                   else merge_split_entries(board["entries"])))
              for board in boards]
    journal_entries = []
    journal_report = None
    if journal is not None:
        journal_entries, journal_report = journal
    # Blocs épinglés du `global` (#5148) : une troisième lecture de la même
    # lane, la même compétition — la déclaration la plus récente des trois
    # l'emporte, une seule liste (contrainte de web2 du 06/12 : intercom,
    # blocs et hors-global ne dérivent pas en trois listes). Le bloc est
    # vivant par construction : il n'est pas borné par l'horizon du journal.
    pinned = next((board["pinned"] for board in boards
                   if board["type"] == "global" and board.get("pinned")), None)
    pinned_entries = list(pinned["entries"]) if pinned and pinned.get("served") \
        else []
    # Les [PART n/N] se recollent sur l'UNION vivant + journal, triée par
    # horodatage (#5104 revue) : une condensation peut archiver la partie 1 et
    # laisser la 2 dans le vif. Recoller chaque source à part ferait gagner
    # l'orpheline vivante (horodatée à +1 ms) sur la déclaration complète du
    # journal — la perte de questions que le volet 2 doit supprimer. Chaque
    # rangée garde son drapeau `journal` pour rendre la provenance de la
    # déclaration retenue (une partie 1 vivante re-collée avec des parties
    # archivées reste une déclaration du vivant).
    global_entries = []
    for board in boards:
        if board["type"] != "global":
            continue
        for entry in board["entries"]:
            entry.setdefault("journal", False)
            global_entries.append(entry)
    for entry in pinned_entries:
        entry.setdefault("journal", False)
        global_entries.append(entry)
    # Une condensation archive un message que le store sert ENCORE dans le
    # vif : la même rangée arrive deux fois. On garde l'exemplaire du vivant
    # (identité = messageId), sinon un [PART 2/2] dupliqué se place APRÈS la
    # famille re-collée à horodatage égal et reprend la place de la
    # déclaration complète (revue #5104, reproduction exécutée). Une rangée
    # sans id n'est pas dédupliquée — elle n'a pas d'identité à comparer.
    seen_live_ids = {e.get("id") for e in global_entries if e.get("id")}
    # La trace d'un bloc épinglé n'est pas une déclaration (is_pinned_trace) :
    # le bloc est lu par la vue épinglée, sa rangée de journal n'entre pas
    # dans la compétition. Écarté À L'UNION — tout chemin de journal passe
    # par ici — et compté : l'écart se lit dans le rapport JSON.
    pinned_traces = 0
    for entry in journal_entries:
        if is_pinned_trace(entry):
            pinned_traces += 1
            continue
        if entry.get("id") and entry["id"] in seen_live_ids:
            continue
        entry["journal"] = True
        global_entries.append(entry)
    merged_global = merge_split_entries(sorted(global_entries,
                                               key=lambda e: e["ts"]))

    # 1. Vue global : dernière entrée-déclaration par lane, sur la vue vivante
    #    ET le journal (#5104). Le vivant passe d'abord : à horodatage égal,
    #    `>=` conserve la déclaration re-collée avec le vivant. Dans le journal
    #    (census trié `created_at ASC, id ASC`), le même `>=` garde la DERNIÈRE
    #    rangée à horodatage égal, pas la première. Une entrée plus ancienne de
    #    la même lane ne fait pas monter le compte des remplacées : sinon les
    #    milliers de rangées du journal gonfleraient ce compteur, qui décrit la
    #    vue vivante.
    views = {}
    kinds = {}
    superseded = 0
    alias_counts = {}
    late_alias_entries = []
    for entry in merged_global:
        kind = question_kind(entry)
        if kind is None:
            continue
        lane = entry["lane"]
        alias = alias_for_lane(lane, aliases)
        if alias is not None:
            # #5836 : l'ancienne clé d'un workspace renommé se replie sous le
            # nouveau nom — la plus récente des deux gagne, comme pour une
            # même lane. Une entrée postée après `since` dit qu'une session
            # tourne encore sous l'ancien nom : repliée, mais signalée.
            alias_key = (alias["machine"], alias["from"].casefold(),
                         alias["to"])
            alias_counts[alias_key] = alias_counts.get(alias_key, 0) + 1
            if entry["ts"] > alias["since"]:
                late_alias_entries.append({
                    "lane": lane, "ts": entry["ts"].isoformat(),
                    "since": alias["since"].isoformat(),
                    "merged_into": renamed_lane_key(lane, alias)})
            lane = renamed_lane_key(lane, alias)
        if lane in views:
            if entry["ts"] >= views[lane]["ts"]:
                if not entry.get("journal") and not views[lane].get("journal"):
                    superseded += 1
                views[lane] = entry
                kinds[lane] = kind
        else:
            views[lane] = entry
            kinds[lane] = kind
    lanes = []
    warnings = []
    for late in late_alias_entries:
        warnings.append(
            f"{late['lane']} : entrée du {late['ts']} postée sous l'ancienne "
            f"clé (renommée vers {late['merged_into']} depuis le "
            f"{late['since']}) — une session tourne encore sous l'ancien nom")
    for lane in sorted(views):
        entry = views[lane]
        parts = list(entry["parts"]) if entry.get("parts") else None
        common = {
            "lane": lane,
            "entry_ts": entry["ts"].isoformat(),
            "entry_age_days": age_days_since(entry["ts"], now),
            "source": ("pinned" if entry.get("pinned")
                       else "journal" if entry.get("journal") else "live"),
            "parts": parts,
            "parts_orphan": bool(entry.get("parts_orphan")),
            "excerpt": excerpt_of(entry),
        }
        renamed_from = renamed_from_for_lane(lane, aliases)
        if renamed_from:
            common["renamed_from"] = renamed_from
        if kinds[lane] == "closure":
            # Une entrée de clôture dit « 0 question ouverte » — la compter
            # « format non parsé » était le défaut #5104.
            lanes.append(dict(common, questions=[], question_count_open=0,
                              question_count_closed=0, unparsed_format=False,
                              status="closed", closure="token",
                              announced_open=None, declaration_notes=[]))
            continue
        reading = read_declaration(entry["body"], now)
        if reading["prose_closure"]:
            lanes.append(dict(common, questions=[], question_count_open=0,
                              question_count_closed=0, unparsed_format=False,
                              status="closed", closure="prose",
                              announced_open=reading["announced_open"],
                              declaration_notes=[]))
            continue
        questions, unparsed = reading["questions"], reading["unparsed"]
        open_count = sum(1 for q in questions if q.get("state") != "closed")
        notes = reading["notes"]
        lanes.append(dict(common, questions=questions,
                          question_count_open=open_count,
                          question_count_closed=len(questions) - open_count,
                          unparsed_format=unparsed, status="open", closure=None,
                          announced_open=reading["announced_open"],
                          declaration_notes=notes))
        unattached = reading["unattached_probes"]
        if unattached:
            # Une ligne de sonde rattachée à aucune question lue (#5509) : la
            # question qu'elle prétendait fermer reste SANS sonde — l'action
            # `user_questions` du RSM la rend INDÉTERMINÉE et relaie cette
            # ligne telle quelle. Le compte dit laquelle, l'écart ne se perd
            # pas en silence (cas (ii) et (iii) de ms#2170).
            lanes[-1]["unattached_probes"] = unattached
            warnings.append(
                f"{lane} : {unattached['lost'] + unattached['orphan']} "
                "ligne(s) de sonde rattachée(s) à aucune question lue — "
                f"{unattached['orphan']} orpheline(s), {unattached['lost']} "
                "perdue(s) d'une question absorbée (entrée du "
                f"{entry['ts'].isoformat()})")
        if unparsed:
            warnings.append(f"{lane} : entrée du {entry['ts'].isoformat()} "
                            "annonce des questions, aucune ligne reconnue")
        for note in notes:
            # Le compte que la lane annonce et celui que l'organe lit
            # diffèrent : l'écart se voit (une déclaration lue à moitié ne
            # lève pas le signal « non parsé », #5104 volet 3).
            warnings.append(f"{lane} : {note} (entrée du "
                            f"{entry['ts'].isoformat()})")
        if common["parts_orphan"] and parts:
            warnings.append(f"{lane} : partie {parts[0]}/{parts[1]} orpheline "
                            "(le reste est condensé hors de la vue)")

    # 2. Hors global : question au user sur machine/workspace, sans vue global
    #    de la même lane au moins aussi récente (= consolidée depuis). Les
    #    clôtures ne sont pas des questions ouvertes ; un même messageId
    #    cross-posté (workspace+machine, ou présent au global) ne compte qu'une
    #    fois (#5104 : `mandate-user-…` apparaissait deux fois).
    def message_key(entry):
        # Le store porte le messageId ; le miroir markdown ne le porte pas —
        # (lane, horodatage à la ms, première ligne) identifie le même message
        # copié sur deux dashboards (mesuré : `mandate-user-…` sur machine et
        # workspace, po-2026:Embeddings).
        if entry.get("id"):
            return entry["id"]
        return (entry["lane"], entry["ts"].isoformat(), excerpt_of(entry))

    global_ids = {message_key(entry) for entry in views.values()}
    seen_ids = set()
    off_global = []
    for board in boards:
        if board["type"] == "global":
            continue
        for entry in board["entries"]:
            if question_kind(entry) != "question":
                continue
            identifier = message_key(entry)
            if identifier in global_ids or identifier in seen_ids:
                continue
            view_key = entry["lane"]
            entry_alias = alias_for_lane(entry["lane"], aliases)
            if entry_alias is not None:
                # #5836 : une question hors global postée sous l'ancienne clé
                # se compare à la vue du nouveau nom.
                view_key = renamed_lane_key(entry["lane"], entry_alias)
            view = views.get(view_key)
            if view is not None and view["ts"] >= entry["ts"]:
                continue  # consolidée au global depuis
            seen_ids.add(identifier)
            off_global.append({
                "lane": entry["lane"],
                "dashboard": Path(board["path"]).name,
                "ts": entry["ts"].isoformat(),
                "age_days": age_days_since(entry["ts"], now),
                "excerpt": excerpt_of(entry),
            })
    off_global.sort(key=lambda q: q["ts"], reverse=True)
    data = {"generated_at": now.isoformat(),
            "lanes": lanes, "superseded_entries": superseded,
            "off_global": off_global,
            "seat_gestures": seat_gestures(lanes),
            "unparsed_lanes": [l["lane"] for l in lanes if l["unparsed_format"]],
            "declaration_note_lanes": [l["lane"] for l in lanes
                                       if l.get("declaration_notes")],
            "warnings": warnings}
    if aliases:
        # #5836 : le rapport des alias — les lignes qui ont replié au moins
        # une entrée (applied) et celles postées après `since` (late_entries).
        applied = []
        for alias in aliases:
            count = alias_counts.get(
                (alias["machine"], alias["from"].casefold(), alias["to"]), 0)
            if count:
                applied.append({"machine": alias["machine"],
                                "from": alias["from"], "to": alias["to"],
                                "since": alias["since"].isoformat(),
                                "entries": count})
        data["lane_aliases"] = {"applied": applied,
                                "late_entries": late_alias_entries}
    if journal_report is not None:
        data["journal"] = journal_report
        journal_lanes = sum(1 for l in lanes if l["source"] == "journal")
        if journal_lanes:
            data["journal"]["lanes_restored"] = journal_lanes
        if pinned_traces:
            data["journal"]["pinned_traces_dropped"] = pinned_traces
        if not journal_report.get("served"):
            reason = (journal_report.get("reason")
                      or journal_report.get("instrument_error") or "sans motif")
            data["warnings"].append(
                f"journal du global non servi ({reason}) — vue vivante seule : "
                "les entrées déjà condensées n'y sont pas lues")
    if pinned is not None:
        if pinned.get("served"):
            # Comptes séparés : un bloc sans jeton ASK-USER n'est pas un
            # registre (handover, lane arrêtée) — l'écart dit à une lane qui
            # épinglé un registre sans son jeton pourquoi sa vue n'y est
            # pas. Un compte ne le lui dit pas : sa lane est nommée (#5863 —
            # « 3 sans jeton » ne dit pas à une lane si elle est l'un des trois).
            without = [e["lane"] for e in pinned_entries
                       if question_kind(e) is None]
            data["pinned"] = {
                "served": True, "reason": None,
                "count": len(pinned_entries) + len(pinned["unread"]),
                "declarations": len(pinned_entries) - len(without),
                "lanes": sum(1 for l in lanes if l["source"] == "pinned"),
                "without_token": without,
                "unread": list(pinned["unread"])}
            for item in pinned["unread"]:
                data["warnings"].append(f"bloc épinglé illisible, non lu : {item}")
        else:
            data["pinned"] = {"served": False,
                              "reason": pinned.get("reason")}
            data["warnings"].append(pinned_degraded_note(data["pinned"]))
    return data


def pinned_degraded_note(pinned):
    """Texte du label quand la vue épinglée n'a pas été servie (règle 4 : une
    sortie moins complète se rapporte avec son défaut, jamais comme un
    résultat normal). None si servie, ou non lue sur ce chemin."""
    if not pinned or pinned.get("served"):
        return None
    return (f"blocs épinglés du global non lus "
            f"({pinned.get('reason') or 'sans motif'}) — une lane qui y range "
            "son registre n'est pas dans cette vue")


def journal_degraded_note(journal):
    """Texte du label quand le journal n'a pas été servi (règle 4 : une sortie
    moins complète se rapporte avec son défaut, jamais comme un résultat
    normal). None si le journal a été servi."""
    if not journal or journal.get("served"):
        return None
    reason = (journal.get("reason") or journal.get("instrument_error")
              or "sans motif")
    horizon = f"{journal['days']} j" if journal.get("days") is not None else "tout le journal"
    return (f"journal du global non servi ({reason}) — vue vivante seule, "
            f"horizon {horizon} : une lane absente a pu déclarer, ses questions "
            "ne sont simplement pas lues ici")


def render_markdown(data):
    total = sum(l.get("question_count_open", len(l["questions"]))
                for l in data["lanes"])
    lines = []
    if data.get("degraded_source"):
        # Règle 4 degraded-escalation (#4826) : une sortie dégradée ne se
        # rapporte jamais comme un résultat normal — le label vit dans le
        # bloc stdout lui-même, pas seulement en stderr/JSON.
        lines.append(f"**[SOURCE DÉGRADÉE : {data['degraded_source']}]**")
        lines.append("")
    journal_note = journal_degraded_note(data.get("journal"))
    if journal_note:
        lines.append(f"**[VUE VIVANTE SEULE : {journal_note}]**")
        lines.append("")
    pinned_note = pinned_degraded_note(data.get("pinned"))
    if pinned_note:
        lines.append(f"**[BLOCS ÉPINGLÉS NON LUS : {pinned_note}]**")
        lines.append("")
    lines += [
        "# Questions ouvertes flotte",
        f"(reconstruit {data['generated_at']} par collect_open_user_questions.py — "
        "lecture seule, source : dashboards + journal du global ; l'entrée ASK-USER "
        "de chaque lane reste l'état, ceci est une vue)",
        "",
        f"**{len(data['lanes'])} lane(s), {total} question(s) ouverte(s) dans la vue "
        f"global consolidée** ; {len(data['off_global'])} question(s) vivant hors global.",
        "",
    ]
    journal = data.get("journal")
    if journal:
        if journal.get("served"):
            horizon = (f"{journal['days']} j" if journal.get("days") is not None
                       else "tout le journal")
            pages = journal.get("paged", {}).get(JOURNAL_KEY)
            pages_text = f", {pages} pages" if pages else ""
            restored = journal.get("lanes_restored", 0)
            restored_text = (f" ; {restored} lane(s) lue(s) au journal"
                             if restored else "")
            lines.append(f"_Journal du global : {journal.get('count', 0)} "
                         f"rangée(s) archivée(s) lue(s), horizon {horizon}"
                         f"{pages_text}{restored_text}._")
            lines.append("")
    pinned = data.get("pinned")
    if pinned and pinned.get("served") and pinned.get("count"):
        # Les blocs épinglés ne s'affichent que s'il y en a : une flotte sans
        # bloc (l'état d'aujourd'hui) rend le même markdown qu'avant.
        # `count` = lus + illisibles : les illisibles ne sont ni « lu(s) » ni
        # « sans jeton ASK-USER » (on n'a pas pu lire leur jeton) — ils ont
        # leur compte et leur motif, sur la ligne (le markdown ne rend pas
        # `warnings`).
        unread = pinned.get("unread") or []
        without = pinned.get("without_token") or []
        read = pinned["count"] - len(unread)
        # #5863 : le compte seul ne dit pas à une lane qu'elle est du lot —
        # la ligne nomme les lanes lues sans leur jeton.
        gap_text = (f" ; {len(without)} sans jeton ASK-USER (pas un registre, "
                    "non lu comme tel) : " + " ; ".join(without)
                    if without else "")
        if unread:
            gap_text += (f" ; {len(unread)} illisible(s), non lu(s) : "
                         + " ; ".join(unread))
        lines.append(f"_Blocs épinglés du global : {read} lu(s), "
                     f"{pinned['declarations']} déclaration(s) ASK-USER, "
                     f"{pinned['lanes']} retenu(s) comme état de la lane"
                     f"{gap_text}._")
        lines.append("")
    aliases_report = data.get("lane_aliases") or {}
    applied_aliases = aliases_report.get("applied") or []
    if applied_aliases:
        # #5836 : la fusion ne se tait pas — dite en une ligne, avant les
        # lanes (qui portent aussi « renommée depuis … »).
        lines.append("_Alias de lanes (#5836) : " + " ; ".join(
            f"{a['machine']}|{a['from']} → {a['machine']}|{a['to']} "
            f"({a['entries']} entrée(s) repliée(s))"
            for a in applied_aliases) + "._")
        lines.append("")
    late_aliases = aliases_report.get("late_entries") or []
    if late_aliases:
        # Une entrée postée sous l'ancienne clé après le renommage : une
        # session tourne encore sous l'ancien nom — repliée, mais signalée.
        lines.append(f"**⚠ {len(late_aliases)} entrée(s) postée(s) sous une "
                     "ancienne clé après le renommage — une session tourne "
                     "encore sous l'ancien nom :**")
        for item in late_aliases:
            lines.append(f"- `{item['lane']}` — entrée du {item['ts']} "
                         f"(renommée vers `{item['merged_into']}` depuis le "
                         f"{item['since']})")
        lines.append("")
    if data.get("unparsed_lanes"):
        # Un défaut de lecture se voit, il ne se tait pas (#5104) : la lane
        # reste listée, ses questions sont déclarées non lues.
        lines.append(f"**⚠ {len(data['unparsed_lanes'])} entrée(s) non parsée(s) — "
                     "lane visible, questions non lues : "
                     + ", ".join(data["unparsed_lanes"]) + "**")
        lines.append("")
    if data.get("declaration_note_lanes"):
        # Volet 3 : le signal « non parsé » ne se lève que quand AUCUNE
        # question n'est reconnue. Une entrée lue à moitié (la lane annonce
        # 5 questions, l'organe en lit 3 ; ou elle ne reposte pas les 22
        # autres) se voit ici, elle ne se tait pas. L'organe ne statue pas :
        # l'écart se rend, daté, la lane reste l'état.
        lines.append(f"**⚠ {len(data['declaration_note_lanes'])} entrée(s) dont "
                     "la lecture diffère de ce que la lane annonce — "
                     + ", ".join(data["declaration_note_lanes"]) + "**")
        lines.append("")
    gestures = data.get("seat_gestures") or []
    if gestures:
        # #5412 (a) : un geste demandé par plusieurs lanes d'un même siège —
        # une ligne par (siège, famille) ; la famille est devinée par
        # mots-clés, et le dit. Une demande isolée ne sort pas ici.
        lines.append("## Gestes de siège (heuristique par mots-clés — familles "
                     "estimées ; l'entrée de chaque lane reste l'état)")
        lines.append("")
        for g in gestures:
            lanes_text = ", ".join(
                f"`{item['lane']}` ({', '.join(item['qids'])})"
                for item in g["lanes"])
            lines.append(f"- **{g['seat']} — {g['label']}** — "
                         f"{g['lane_count']} lane(s) en attente : {lanes_text} — "
                         f"un seul geste peut suffire : {g['gesture']}.")
        lines.append("")
    if data["lanes"]:
        lines.append("## Vue global consolidée (dernière entrée ASK-USER par lane)")
        lines.append("")
        for lane in data["lanes"]:
            age = lane["entry_age_days"]
            # Un bloc épinglé n'est pas une « entrée » : le dire, pour que la
            # provenance se lise sans deviner.
            pinned_lane = lane.get("source") == "pinned"
            what = "bloc épinglé" if pinned_lane else "entrée"
            if age:
                suffix = (f", bloc âgé de {age} j" if pinned_lane
                          else f", entrée âgée de {age} j")
            else:
                suffix = ""
            status = lane.get("status", "open")
            closed_suffix = ", clôture" if status == "closed" else ""
            renamed = lane.get("renamed_from") or []
            renamed_suffix = (f", renommée depuis {', '.join(renamed)}"
                              if renamed else "")
            lines.append(f"### {lane['lane']} ({what} du {lane['entry_ts']}"
                         f"{suffix}{closed_suffix}, {lane.get('source', 'live')}"
                         f"{renamed_suffix})")
            if status == "closed":
                prose = " en prose" if lane.get("closure") == "prose" else ""
                lines.append(f"- (entrée de clôture{prose} — 0 question ouverte)")
            elif lane["questions"]:
                for q in lane["questions"]:
                    qage = f"{q['age_days']} j" if q["age_days"] is not None else "âge non porté"
                    qstate = " — **(close)**" if q.get("state") == "closed" else ""
                    if str(q["qid"]).startswith("~"):
                        # Sans identifiant chez la lane : pas de colonne d'id,
                        # le titre suffit (l'id `~…` du JSON reste une clé).
                        lines.append(f"- {qage} — {q['excerpt'] or '—'}{qstate}")
                    else:
                        lines.append(f"- **{q['qid']}** — {qage} — "
                                     f"{q['excerpt'] or '—'}{qstate}")
            elif lane["unparsed_format"]:
                lines.append(f"- (format non parsé — voir l'entrée : {lane['excerpt']})")
            else:
                lines.append("- (entrée sans question listée)")
            for note in lane.get("declaration_notes") or []:
                lines.append(f"- _(écart de lecture : {note})_")
            parts = lane.get("parts")
            if parts and lane.get("parts_orphan"):
                lines.append(f"- _(parties : {parts[0]}/{parts[1]} lue(s) — "
                             "le reste a été condensé)_")
            lines.append("")
    else:
        lines.append("## Vue global consolidée")
        lines.append("")
        lines.append("(aucune entrée ASK-USER au global — rien consolidé)")
        lines.append("")

    lines.append("## Hors global (question au user sans entrée ASK-USER au moins aussi récente)")
    lines.append("")
    if data["off_global"]:
        for q in data["off_global"]:
            lines.append(f"- **{q['lane']}** — {q['dashboard']} — {q['ts']} "
                         f"({q['age_days']} j) : {q['excerpt']}")
    else:
        lines.append("(aucune)")
    lines.append("")
    if data["superseded_entries"]:
        lines.append(f"_Entrées remplacées par une plus récente de la même lane : "
                     f"{data['superseded_entries']}._")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Organe lecture seule « questions ouvertes flotte » (#4821).")
    parser.add_argument("--dashboards-dir",
                        default=str(resolve_mirror_dashboards_dir()),
                        help="répertoire des dashboards du miroir (défaut : "
                             "$ROOSYNC_SHARED_PATH/dashboards si la variable est "
                             "définie et non vide, sinon le miroir G: d'ai-01 — "
                             "même résolution que l'organe des escalades, #5252)")
    parser.add_argument("--dashboard-file", action="append", default=None,
                        dest="dashboard_files", metavar="FILE",
                        help="dashboard explicite (répétable ; remplace --dashboards-dir) "
                             "— canal fixtures/tests, sans réseau")
    parser.add_argument("--mirror", action="store_true",
                        help="forcer la lecture du miroir G: au lieu du store PG — "
                             "canal de rejeu DEGRADE (export derive, sans marqueur de "
                             "vétusté) ; la sortie est etiquetee et l'exit code "
                             "est 1 (lire le miroir n'est pas une mesure)")
    parser.add_argument("--env-file", default=None,
                        help="fichier CLE=valeur lu pour le bearer "
                             "(defaut : la variable ORGAN_ENV_FILE, qui porte le "
                             "CHEMIN du fichier du siege, puis "
                             "~/.roo-state-manager/stall-detector.env ; "
                             "valeur vide = aucun fichier, le pointeur compris "
                             "— meme ordre que l'organe des escalades, #4901)")
    parser.add_argument("--now", default=None,
                        help="horloge (ISO-8601) — déterminisme des tests")
    parser.add_argument("--journal-days", type=int, default=DEFAULT_JOURNAL_DAYS,
                        metavar="N",
                        help=f"horizon en jours du journal archivé du global "
                             f"(défaut {DEFAULT_JOURNAL_DAYS}) ; 0 = ne pas le lire "
                             f"(rejeu miroir/vivant seul). Mesuré le 08/12 : 2 j = "
                             f"3 pages, 7 j = 9, 30 j = 21")
    parser.add_argument("--journal-max-pages", type=int, default=None,
                        metavar="N",
                        help=f"plafond de pages du census du journal "
                             f"(défaut : celui de la primitive, 20) — à relever "
                             f"pour un horizon > {DEFAULT_JOURNAL_DAYS} j")
    parser.add_argument("--json", action="store_true", dest="as_json",
                        help="sortie JSON au lieu du bloc markdown")
    parser.add_argument("--aliases-file", default=None, metavar="FILE",
                        help="table d'alias de lanes renommées (#5836), JSON "
                             "versionné (défaut : lane-aliases.json à côté de "
                             "l'organe ; valeur vide = aucune table)")
    args = parser.parse_args(argv)

    now = parse_ts(args.now) if args.now else datetime.now(timezone.utc)
    if args.journal_days < 0:
        print("--journal-days : un horizon négatif ne se mesure pas", file=sys.stderr)
        return 2
    if args.journal_max_pages is not None and args.journal_max_pages < 1:
        print("--journal-max-pages : au moins 1", file=sys.stderr)
        return 2

    # #5836 : table d'alias de lanes renommées. Une ligne illisible n'arrête
    # pas la vue — toutes les entrées restent lues, l'alias ne fait que
    # replier une clé — mais elle se voit (stderr + warnings, jamais en
    # silence).
    aliases, alias_errors = load_lane_aliases(args.aliases_file)
    for err in alias_errors:
        print(f"table d'alias : {err}", file=sys.stderr)

    degraded_source = None
    journal = None
    if args.dashboard_files:
        paths = [Path(p) for p in args.dashboard_files]
        if not paths:
            print("aucun dashboard source — aucun verdict de fond n'est rendu",
                  file=sys.stderr)
            return 2
        boards, errors = load_dashboards(paths)
    elif args.mirror:
        paths = default_dashboard_files(args.dashboards_dir)
        if not paths:
            print("source miroir absente ou sans dashboard — un repertoire vide "
                  "n'est pas un « zero question »", file=sys.stderr)
            return 2
        boards, errors = load_dashboards(paths)
        degraded_source = "miroir G: (export derive, peut etre stale/vide)"
    else:
        try:
            organ = _load_store_reader()
            # #4907 : MEME resolution que l'organe des escalades (#4901), sans
            # dupliquer l'ordre — --env-file > pointeur ORGAN_ENV_FILE > defaut.
            # Un --env-file "" explicite signifie « aucun fichier » et coupe
            # aussi le pointeur (un rejeu ne doit pas relire la config du siege).
            env_file, env_file_source = organ.resolve_env_file(args.env_file)
            file_values, env_warning = organ.load_organ_env_file(
                env_file, explicit=env_file_source == "pointer")
            if env_warning:
                print(f"env-file : {env_warning}", file=sys.stderr)
            url, bearer = organ.resolve_proxy_config(None, None, file_values)
            boards, errors = load_dashboards_from_store(url, bearer)
            if args.journal_days > 0:
                journal = read_global_journal(
                    organ, url, bearer, now, days=args.journal_days,
                    max_pages=args.journal_max_pages)
        except Exception as exc:
            # Exception d'import (lecteur store absent/cassé) ou de transport
            # (appel levé, pas retour None) : instrument cassé, pas une lecture
            # ratée — exit 1, distinct du 2 (review #4826).
            print(f"exception d'import ou de transport : "
                  f"{type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        if errors and not boards:
            print("store PG illisible — repli miroir G: DEGRADE", file=sys.stderr)
            for err in errors:
                print(f"erreur de lecture store : {err}", file=sys.stderr)
            paths = default_dashboard_files(args.dashboards_dir)
            if not paths:
                print("source miroir absente ou sans dashboard — aucun verdict "
                      "de fond n'est rendu (un dashboard muet n'est pas un "
                      "« zero question »)", file=sys.stderr)
                return 2
            boards, mirror_errors = load_dashboards(paths)
            if boards and not mirror_errors:
                # Repli miroir RÉUSSI : rendu 0 dégradé, label en tête du bloc
                # (review #4826) — la panne store est la RAISON du repli
                # (stderr ci-dessus), pas un échec de l'instrument (exit 2).
                errors = []
            else:
                errors = errors + mirror_errors
            degraded_source = "miroir G: (repli — store PG illisible)"
            journal = None  # le miroir ne sert pas le journal PG

    if errors:
        for err in errors:
            print(f"erreur de lecture : {err}", file=sys.stderr)
        print("instrument défaillant — aucun verdict de fond n'est rendu "
              "(un dashboard muet n'est pas un « zéro question »)", file=sys.stderr)
        return 2

    data = collect(boards, now, journal=journal, aliases=aliases)
    for err in alias_errors:
        data["warnings"].append(f"table d'alias : {err}")
    if degraded_source:
        data["degraded_source"] = degraded_source
    # Le label d'une vue moins complète va sur stderr QUEL QUE SOIT le format
    # (revue #5104) : en --json, stdout reste du JSON pur, le défaut se lit
    # sur stderr ET dans data["warnings"].
    journal_note = journal_degraded_note(data.get("journal"))
    if journal_note:
        print(f"[VUE VIVANTE SEULE : {journal_note}]", file=sys.stderr)
    pinned_note = pinned_degraded_note(data.get("pinned"))
    if pinned_note:
        print(f"[BLOCS ÉPINGLÉS NON LUS : {pinned_note}]", file=sys.stderr)
    if args.as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        if degraded_source:
            print(f"[SOURCE DEGRADEE : {degraded_source} — la vue peut etre "
                  "stale ou incomplete]", file=sys.stderr)
        print(render_markdown(data))
    if degraded_source:
        # #5384 (ai-01, 23/12) : lire le miroir n'est PAS une mesure — le
        # collecteur rendait 0 et une lane concluait « registre vide » sur un
        # export dérivé. Même convention que l'organe des escalades (« mesure
        # DÉGRADÉE → sortie 1 quoi qu'il lise ») : la vue reste servie sur
        # stdout, étiquetée, mais l'exit code dit qu'on ne conclut pas.
        return 1
    return 0


if __name__ == "__main__":
    # A cp1252 console or pipe cannot encode every character a lane writes
    # (U+21D2 in one entry made --json exit 1 for every lane, po-2028 05/12).
    # Same loop as check-degraded-escalations.py; kept out of main() so the
    # tests' redirected StringIO is untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
