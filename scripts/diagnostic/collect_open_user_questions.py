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
illisible — la sortie est alors étiquetée) :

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
(#1589) sont recollés ; une partie orpheline est déclarée. Un corps qui
annonce des questions sans ligne reconnue est marqué « format non parsé » —
visible dans l'en-tête markdown (`unparsed_lanes`, `warnings` en JSON).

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
"""

import argparse
import importlib.util
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_SHARED = Path("G:/Mon Drive/Synchronisation/RooSync/.shared-state")

_HERE = Path(__file__).resolve().parent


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
HEADING_PREFIX = r"(?:[-*]\s+|#{1,6}\s+)?"
QID_HEAD_RE = re.compile(
    r"^\s*" + HEADING_PREFIX + r"\*{0,2}(?P<qid>" + QID_PAT + r")\*{0,2}"
    r"\s*(?:[.):]\s*)?(?:\((?P<paren>[^)]*)\))?\s*(?P<rest>.*)$")
NUM_BOLD_RE = re.compile(
    r"^\s*" + HEADING_PREFIX + r"\*{2}(?P<num>\d{1,3})[.)]\s+(?P<title>[^*]*?)\*{2}"
    r"\s*(?:\((?P<paren>[^)]*)\))?\s*(?P<rest>.*)$")
BOLD_TITLE_RE = re.compile(
    r"^\s*" + HEADING_PREFIX + r"\*{2}(?P<title>[^*]+?)\*{2}"
    r"\s*(?:\((?P<paren>[^)]*)\))?\s*(?P<rest>.*)$")
AGE_RE = re.compile(
    r"^\s*(?P<n>\d+(?:[.,]\d+)?)\s*(?:j\b|d\b|jrs?\b|jours?\b|days?\b)", re.I)
# L'âge vit souvent APRÈS la date dans la même parenthèse : `(posée le 07/12
# vers 15:20Z, sans réponse depuis 0 j)`, `(votre Concern du 04/12, sans
# réponse depuis 3 j)`. Sans ce repli la question était lue sans âge (#5104).
# La garde `(?<![A-Za-z0-9/:.])` écarte `07/12`, `15:20Z` et `5.3`.
AGE_TAIL_RE = re.compile(
    r"(?<![A-Za-z0-9/:.：])(?P<n>\d+(?:[.,]\d+)?)"
    r"\s*(?:j\b|d\b|jrs?\b|jours?\b|days?\b)", re.I)
# La forme décimale (`2,3 j`, `1.0 j`) est réelle : 11 occurrences mesurées le
# 08/12 sur 2 798 parenthèses (store + journal 60 j, 3 349 rangées). Sans le
# groupe décimal, le repli attrapait le chiffre de queue — `0,7 j` se lisait 7,
# `2,3 j` : 3, un âge faux dans l'arbitrage utilisateur (#5214).
AGE_ANYWHERE_RE = re.compile(
    r"(?:sans\s+r[ée]ponse\s+depuis|depuis|pos[ée]e\s+il\s+y\s+a)\s*"
    r"(?P<n>\d+(?:[.,]\d+)?)\s*(?:j\b|d\b|jrs?\b|jours?\b|days?\b)", re.I)
# Libellés des champs du mandat (5 champs) et des rubriques de service : une
# ligne qui s'ouvre sur l'un d'eux décrit une question, elle n'en pose pas.
FIELD_LABEL_RE = re.compile(
    r"^\s*(?:[-*]\s+|#{1,6}\s+)?(?:\d{1,3}[.)]\s+)?\*{0,2}(?:"
    r"ce qui (?:se passe|est attendu|est demand[ée]|arrive)|ce que je recommande|"
    r"demand[ée]|sans (?:r[ée]ponse|action)|recommandation|reco\b|échéance|echeance|"
    r"close quand|morte quand|quand\b|pour info|pour m[ée]moire|messageid|message id|"
    r"d[ée]tail|lane\b|ordre\b|en pause\b|d[ée]j[àa] r[ée]pondue|qui porte quoi|"
    r"[ée]tat de cette lane|gain attendu|fait [àa] conna[îi]tre|action\b|"
    r"effet de bord|closes? cit[ée]es?)", re.I)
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
ANSWERED_MARK = r"\br[ée]pondue\b\s*«[^»]*»"
CLOSED_HINT_RE = re.compile(
    r"^(?:Q[\w-]+\s*(?:\([^)]*\))?\s*[—:-]?\s*)?"
    + COPULA_BEFORE_MARK +
    r"(?:\bclose?[sd]?\b|\bclos\b|\bferm[ée]e?s?\b|\bretir[ée]e?s?\b|"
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
# large écartée sur rx#5230. Elle ne lit que la queue du sujet (la citation
# elle-même reste hors de portée : `répondue « OK pour b) sur po-2027, à
# étendre »` reste close).
ANSWERED_HEAD_RE = re.compile(
    r"^(?:Q[\w-]+\s*(?:\([^)]*\))?\s*[—:-]?\s*)?"
    + COPULA_BEFORE_MARK + ANSWERED_MARK, re.I)
ANSWERED_TAIL_DEMAND_RE = re.compile(
    r"\?|\brest(?:e|es|ent|ait)\b|\bouvert(?:e|es)?\b|\bpos[ée]e?s?\b|"
    r"en\s+attente|[àa]\s+trancher", re.I)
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
    r"(?:close?[sd]?|clos|ferm[ée]e?s?|retir[ée]e?s?)\s*$|"
    r"(?:close?[sd]?|clos|ferm[ée]e?s?|retir[ée]e?s?)\s*"
    r"(?:(?:le|depuis)\s+)?(?:\d[^)]*)?$)", re.I)
# Les champs du mandat vivent parfois SUR la ligne-question (« … (10 j). Demandé :
# … Close quand : … ») : l'état se lit avant le premier champ, sinon le
# « Close quand » de la question la déclarait close (mesuré : 14 questions
# ouvertes basculées en closes sur le corpus du 07/12).
FIELD_TAIL_RE = re.compile(
    r"\b(?:close quand|morte quand|demand[ée]|sans r[ée]ponse|ce qui|reco\b|"
    r"recommandation|gain attendu|[ée]ch[ée]ance|v[ée]rification)\b", re.I)
ASK_USER_LINE_RE = re.compile(r"^\s*\*{0,2}\[\s*ASK[- ]USER\s*\]\s*", re.I)
PART_MARKER_RE = re.compile(
    r"^\s*\*\*\[PART\s+(?P<n>\d+)\s*/\s*(?P<total>\d+)\]\*\*\s*$")
FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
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
    (revue ai-01 du 08/12, mesuré).
    """
    head = declaration_text(entry["body"]).lstrip().lstrip("*").lstrip()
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
    if ASK_USER_TAG in entry["tags"] and not OTHER_HEADER_RE.match(head) \
            and not LEGACY_HEADER_RE.match(head):
        return "question"
    return None


def is_user_question(entry):
    """Compat (#4517) : l'entrée DÉCLARE une question au user, ouverte ou close."""
    return question_kind(entry) is not None


def _age_value(raw):
    """`26` -> 26, `2,3` -> 2, `1.5` -> 1. Plancher, comme `age_days_since`
    (`.days` d'un delta) : le même âge quel que soit le chemin de lecture."""
    return int(float(raw.replace(",", ".")))


def parse_age_days(paren):
    """`(26 j, EPIC #x)` -> 26. `(3 days)`, `(15d)` tolérés. Sinon None.

    Repli (#5104) : l'âge n'est pas toujours en tête de parenthèse —
    `(posée le 07/12 vers 15:20Z, sans réponse depuis 0 j)` et
    `(votre Concern du 04/12, sans réponse depuis 3 j)` étaient lus SANS âge.
    AGE_TAIL_RE écarte les jetons de date (`07/12`, `15:20Z`). La forme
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


def _finish_question(qid, age, text, paren=None):
    clean = re.sub(r"\*+", "", text or "").strip()
    clean = clean.lstrip(":—-| ").strip()
    subject = FIELD_TAIL_RE.split(clean, 1)[0]
    state = "closed" if (CLOSED_HINT_RE.search(subject)
                         or PAREN_CLOSED_EDGE_RE.search(paren or "")) else "open"
    # #5228 : une réponse citée en tête ne ferme plus la question si sa queue
    # (après le `»` fermant) porte une marque de demande. La queue est lue même
    # quand une parenthèse ferme, parce que la direction chère est la question
    # encore ouverte qui disparaît de la vue (ai-01).
    head = ANSWERED_HEAD_RE.match(subject) if state == "closed" else None
    if head and ANSWERED_TAIL_DEMAND_RE.search(subject[head.end():]):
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
            attached = re.match(r"[\s*]*\(([^)]*)\)", tail)
            paren = attached.group(1) if attached else None
            return _finish_question(qids[0], age_in(remainder), span + " " + tail,
                                    paren=paren)
    return None


def parse_question_line(line):
    """{qid, age_days, excerpt, state} pour une ligne-question, sinon None.

    Trois formes éprouvées sur le corpus (#5104) : Qid en tête (canonique,
    `### Q7 — …`, `- **Q81 — …** (10 j)`), titre numéroté en gras
    (`**1. Q95 …**`), titre en gras portant un Qid ou un âge
    (`**Nouvelle — Q92 : …** (0 j)`, `- **Purge …** (0 j) — Q-po2026-9`).
    Un titre en gras SANS Qid ni âge est une rubrique (`**Pour info.**`,
    `**Anciennes, toujours ouvertes**`) ; un titre nommant PLUSIEURS Qids
    est un récapitulatif (`**Q82 + Q84 + … = une fenêtre UAC**`), pas une
    question. Les lignes de champ du mandat (`- Demandé : …`) ne posent pas.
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
        if rest.lstrip("* ").startswith(("+", ",")):
            # Récapitulatif de plusieurs questions (`**Q82 + Q84 + … = une
            # seule fenêtre UAC**`) : il n'en pose aucune.
            return None
        age = parse_age_days(paren) if paren else None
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
        if not qids and paren_age is None:
            return None
        if qids:
            qid = qids[0]
        else:
            anywhere = QID_TOKEN_RE.findall(rest)
            qid = anywhere[0] if anywhere else "~" + title[:24]
        return _finish_question(qid, paren_age, title + " " + rest, paren=paren)
    return None


def parse_questions(body):
    """Questions listées dans une entrée consolidée (#5104 : formes multiples).

    Rend (questions, unparsed). `questions` : [{qid, age_days, excerpt,
    state}] — `state` = "closed" pour une question citée close (`Q89 — close
    le 07/12`), qui reste visible mais ne compte pas parmi les ouvertes.
    `unparsed` = True quand le corps porte du texte mais AUCUNE ligne n'ouvre
    une question — l'entrée reste visible (« format non parsé, voir
    l'entrée ») sans que l'organe n'invente une question.
    """
    questions = []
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
        found = parse_question_line(stripped)
        if found:
            questions.append(found)
        else:
            saw_content = True
    return questions, (saw_content and not questions)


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


def load_dashboards_from_store(url, bearer, timeout=10.0, intercom_limit=500):
    """(boards, errors) — dashboards servis par le STORE (PG), autorite depuis
    #4131 G-DASH : le miroir G: est un export derive, repare toutes les 6 h,
    sans marqueur de vétusté ; une vue ASK-USER lue sur le miroir serait
    presentee comme fraiche alors qu'elle peut etre vide ou gelee.

    Lecture JSON (`entries_from_store_json`) : les tags du CHAMP sont unis a
    ceux du CORPS par cette primitive (review #4519 SHOULD-2) — une entree
    declaree par `[tags: ask-user]` dans le corps est reconnue sur les deux
    surfaces.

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
        boards.append({"path": key, "type": type_from_name(key),
                       "entries": entries})
    return boards, errors


def collect(boards, now, journal=None):
    """La matière de la sortie. boards = sortie de load_dashboards().

    `journal` = sortie de read_global_journal() (#5104, volet 2), None = vue
    vivante seule (rejeu miroir / --dashboard-file, lecture inchangée).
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
    # Une condensation archive un message que le store sert ENCORE dans le
    # vif : la même rangée arrive deux fois. On garde l'exemplaire du vivant
    # (identité = messageId), sinon un [PART 2/2] dupliqué se place APRÈS la
    # famille re-collée à horodatage égal et reprend la place de la
    # déclaration complète (revue #5104, reproduction exécutée). Une rangée
    # sans id n'est pas dédupliquée — elle n'a pas d'identité à comparer.
    seen_live_ids = {e.get("id") for e in global_entries if e.get("id")}
    for entry in journal_entries:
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
    for entry in merged_global:
        kind = question_kind(entry)
        if kind is None:
            continue
        lane = entry["lane"]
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
    for lane in sorted(views):
        entry = views[lane]
        parts = list(entry["parts"]) if entry.get("parts") else None
        common = {
            "lane": lane,
            "entry_ts": entry["ts"].isoformat(),
            "entry_age_days": age_days_since(entry["ts"], now),
            "source": "journal" if entry.get("journal") else "live",
            "parts": parts,
            "parts_orphan": bool(entry.get("parts_orphan")),
            "excerpt": excerpt_of(entry),
        }
        if kinds[lane] == "closure":
            # Une entrée de clôture dit « 0 question ouverte » — la compter
            # « format non parsé » était le défaut #5104.
            lanes.append(dict(common, questions=[], question_count_open=0,
                              question_count_closed=0, unparsed_format=False,
                              status="closed"))
            continue
        questions, unparsed = parse_questions(entry["body"])
        open_count = sum(1 for q in questions if q.get("state") != "closed")
        lanes.append(dict(common, questions=questions,
                          question_count_open=open_count,
                          question_count_closed=len(questions) - open_count,
                          unparsed_format=unparsed, status="open"))
        if unparsed:
            warnings.append(f"{lane} : entrée du {entry['ts'].isoformat()} "
                            "annonce des questions, aucune ligne reconnue")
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
            view = views.get(entry["lane"])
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
            "unparsed_lanes": [l["lane"] for l in lanes if l["unparsed_format"]],
            "warnings": warnings}
    if journal_report is not None:
        data["journal"] = journal_report
        journal_lanes = sum(1 for l in lanes if l["source"] == "journal")
        if journal_lanes:
            data["journal"]["lanes_restored"] = journal_lanes
        if not journal_report.get("served"):
            reason = (journal_report.get("reason")
                      or journal_report.get("instrument_error") or "sans motif")
            data["warnings"].append(
                f"journal du global non servi ({reason}) — vue vivante seule : "
                "les entrées déjà condensées n'y sont pas lues")
    return data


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
    if data.get("unparsed_lanes"):
        # Un défaut de lecture se voit, il ne se tait pas (#5104) : la lane
        # reste listée, ses questions sont déclarées non lues.
        lines.append(f"**⚠ {len(data['unparsed_lanes'])} entrée(s) non parsée(s) — "
                     "lane visible, questions non lues : "
                     + ", ".join(data["unparsed_lanes"]) + "**")
        lines.append("")
    if data["lanes"]:
        lines.append("## Vue global consolidée (dernière entrée ASK-USER par lane)")
        lines.append("")
        for lane in data["lanes"]:
            age = lane["entry_age_days"]
            suffix = f", entrée âgée de {age} j" if age else ""
            status = lane.get("status", "open")
            closed_suffix = ", clôture" if status == "closed" else ""
            lines.append(f"### {lane['lane']} (entrée du {lane['entry_ts']}"
                         f"{suffix}{closed_suffix}, {lane.get('source', 'live')})")
            if status == "closed":
                lines.append("- (entrée de clôture — 0 question ouverte)")
            elif lane["questions"]:
                for q in lane["questions"]:
                    qage = f"{q['age_days']} j" if q["age_days"] is not None else "âge non porté"
                    qstate = " — **(close)**" if q.get("state") == "closed" else ""
                    lines.append(f"- **{q['qid']}** — {qage} — "
                                 f"{q['excerpt'] or '—'}{qstate}")
            elif lane["unparsed_format"]:
                lines.append(f"- (format non parsé — voir l'entrée : {lane['excerpt']})")
            else:
                lines.append("- (entrée sans question listée)")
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
    parser.add_argument("--dashboards-dir", default=str(DEFAULT_SHARED / "dashboards"),
                        help="répertoire des dashboards (défaut : miroir G: RooSync)")
    parser.add_argument("--dashboard-file", action="append", default=None,
                        dest="dashboard_files", metavar="FILE",
                        help="dashboard explicite (répétable ; remplace --dashboards-dir) "
                             "— canal fixtures/tests, sans réseau")
    parser.add_argument("--mirror", action="store_true",
                        help="forcer la lecture du miroir G: au lieu du store PG — "
                             "canal de rejeu DEGRADE (export derive, sans marqueur de "
                             "vétusté) ; la sortie est etiquetee")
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
    args = parser.parse_args(argv)

    now = parse_ts(args.now) if args.now else datetime.now(timezone.utc)
    if args.journal_days < 0:
        print("--journal-days : un horizon négatif ne se mesure pas", file=sys.stderr)
        return 2
    if args.journal_max_pages is not None and args.journal_max_pages < 1:
        print("--journal-max-pages : au moins 1", file=sys.stderr)
        return 2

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

    data = collect(boards, now, journal=journal)
    if degraded_source:
        data["degraded_source"] = degraded_source
    # Le label d'une vue moins complète va sur stderr QUEL QUE SOIT le format
    # (revue #5104) : en --json, stdout reste du JSON pur, le défaut se lit
    # sur stderr ET dans data["warnings"].
    journal_note = journal_degraded_note(data.get("journal"))
    if journal_note:
        print(f"[VUE VIVANTE SEULE : {journal_note}]", file=sys.stderr)
    if args.as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        if degraded_source:
            print(f"[SOURCE DEGRADEE : {degraded_source} — la vue peut etre "
                  "stale ou incomplete]", file=sys.stderr)
        print(render_markdown(data))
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
