#!/usr/bin/env python3
"""#4434 — Condensation replay, status leg + summary leg (read-only instrument).

RECONSTRUCTION (2026-11-16, lane myia-ai-01:roo-extensions): the original
`replay-4434.py` that produced the 02/11 measurement (issue comment
6572874103, lane po-2025) lived on a session scratchpad; its transfer was
still pending (msg-20261115T150322-vl3zv0, report note of 15/11). This file
rebuilds the PUBLISHED protocol — it is not the bytes that produced the 02/11
numbers. If the original ever lands, it supersedes this reconstruction.

Protocol (per c.6572874103):
- Real pairs from `<shared-state>/dashboards/archive/`: entry = the
  "## Statut avant condensation" block of archive T (input status) + the
  messages archive T archived (feed, all annotated [SERA ARCHIVÉ] — the
  documented approximation: production also shows [CONSERVÉ] messages);
  comparator = the "Statut avant condensation" block of the next archive of
  the same key (= the status pass T actually wrote in production).
- Production prompts, extracted MECHANICALLY from `dashboard.ts` at a chosen
  revision: system + user templates of `generateStatusUpdate`, budget lines
  derived from STATUS_SECTION_WORD_BUDGETS in the same file (no paraphrase).
- Production params: max_tokens = CONDENSE_LLM_MAX_TOKENS (7200), temperature
  0.3, chat_template_kwargs {enable_thinking: false} on vLLM endpoints
  (localhost/private IP) else a `/no_think` prefix + top-level
  `enable_thinking: false` (#4434 G7b production parity), strictly sequential, one
  call per pair, wait budget 600 s.
- Conservation (structural, no content judgment): canonical sections present
  in BOTH input and output / canonical sections present in the input.

Summary leg (--leg summary, added 2026-11-17 for the #4434 G-series; the
status leg alone says nothing about the OTHER condensation pass):
- entry = the messages archive T archived (feed rebuilt in the PRODUCTION
  format of generateLLMSummary: `[ts] machineId|workspace` + content, joined
  by blank `---` separators, no [SERA ARCHIVÉ] annotation — the summary pass
  receives the raw messages);
- comparator = the `CONDENSATION-SUMMARY` system message condensation T
  posted (it lives in archive T+1's feed; joined by the footer line naming
  `archive/<fn T>`, falling back to nearest timestamp to T's archivedAt);
- templates extracted MECHANICALLY from `generateLLMSummary` in dashboard.ts
  (same file/revision mechanics as the status leg); params identical;
- structural metric = the three imposed FORMAT sections (Thèmes principaux,
  Actions et résultats, Décisions et métriques) present in the output,
  compared case- and accent-insensitively, mirroring the production guard
  `validateSummaryCompleteness` (dashboard.ts); plus finish reason, output
  bytes vs the 5 Ko prompt ceiling and line count vs the 20-line ceiling.

Status-leg prompt variants (--leg status, added 2026-12-13 for #4434 l.143 —
the status prompt was the last factor the factorial A/B never varied):
- a registered pair replaces the generateStatusUpdate prompt pair with a
  reworded one; the STRUCTURE block, the budget-line placeholder and the
  user-template placeholders are kept so sections/conservation stay comparable
  across arms (contract in the STATUS_PROMPT_VARIANTS comment);
- --status-variant/--summary-variant given for the other leg is a hard error
  (exit 2): an ignored flag would replay production against production and
  publish a false null result.

Pair selection — what --seed fixes and what it does not (#5385):
- --seed fixes the PERMUTATION of the eligible corpus, not the corpus: the
  eligible pairs are shuffled with random.Random(seed) and the first n are
  taken. Dashboards archive continuously, so on a live store the same seed
  no longer draws the same pairs once the eligible corpus has grown in
  between (measured 14/12: eligible 3034 -> 3037 in 28 min, 6 of 6 pairs
  replaced) — and nothing says so outside the archive_in of the outputs.
- --pairs-from <run.json> replays exactly the archive_in / archive_out pairs
  of a previous run's output, in its order: the filters and the seed are not
  consulted, and an archive gone from the store is an explicit exit 2 before
  any call is paid. That is the second arm of a same-archives A/B.

Read-only: no dashboard/PG/Qdrant write. The output JSON holds counters,
sizes and section NAMES only — never status or message content, no API key.

Usage:
    python scripts/analysis/replay-4434.py [n] [--dry-run] [...filters]

    # 02/11 regime (statuses 12-16.5 KB — predates the ms#1633 budget chain):
    python scripts/analysis/replay-4434.py 10
    # current regime (statuses 4-7 KB): widen the size window
    python scripts/analysis/replay-4434.py 10 --min-bytes 3000 --max-bytes 9000
    # summary leg (the size window then applies to the summed message bytes):
    python scripts/analysis/replay-4434.py 5 --leg summary
    # status leg, reworded prompt arm (#4434 l.143 A/B; --dry-run pays 0 call):
    python scripts/analysis/replay-4434.py 6 --status-variant reworded --dry-run --min-bytes 3000 --max-bytes 9000
    # second arm of the same A/B: the very pairs of the first arm's output (#5385)
    python scripts/analysis/replay-4434.py --pairs-from arm-a.json --out arm-b.json
"""

import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
import unicodedata
import urllib.request

STATUS_BEFORE_RE = re.compile(r"## Statut avant condensation \(#3962\)\n(.*?)\n---", re.S)
MSG_HEADER_RE = re.compile(r"^### \[([0-9T:.Z-]+)\] (.+)$", re.M)
ARCHIVE_TS_RE = re.compile(r"-(\d{4}-\d{2}-\d{2})T(\d{2})-(\d{2})-(\d{2})")
FM_RE = re.compile(r"^---\n(.*?)\n---\n", re.S)

# Ported from STATUS_SECTION_WORD_BUDGETS tests (dashboard.ts) — the metric
# regexes live here so the instrument stays self-contained; the PROMPT budget
# lines are still extracted mechanically from dashboard.ts.
SECTION_RES = [
    ("Résumé", re.compile(r"^#{1,6}\s*R[ée]sum[ée](?![A-Za-zÀ-ÿ])", re.I | re.M)),
    ("État des systèmes", re.compile(r"^#{1,6}\s*État des syst[èe]mes(?![A-Za-zÀ-ÿ])", re.I | re.M)),
    ("Décisions actées", re.compile(r"^#{1,6}\s*D[ée]cisions act[ée]es(?![A-Za-zÀ-ÿ])", re.I | re.M)),
    ("Blocages structurels", re.compile(r"^#{1,6}\s*Blocages structur(?:els|es)(?![A-Za-zÀ-ÿ])", re.I | re.M)),
    ("Livrables récents", re.compile(r"^#{1,6}\s*Livrables r[ée]cents(?![A-Za-zÀ-ÿ])", re.I | re.M)),
    ("En cours", re.compile(r"^#{1,6}\s*En cours(?![A-Za-zÀ-ÿ])", re.I | re.M)),
    ("Métriques de référence", re.compile(r"^#{1,6}\s*M[ée]triques de r[ée]f[ée]rence(?![A-Za-zÀ-ÿ])", re.I | re.M)),
    ("Patterns appris", re.compile(r"^#{1,6}\s*Patterns appris(?![A-Za-zÀ-ÿ])", re.I | re.M)),
]

# Summary leg — ported from SUMMARY_REQUIRED_SECTIONS / validateSummaryCompleteness
# (dashboard.ts): the three FORMAT headings the summary prompt imposes,
# matched on a case- and accent-folded copy of the text (the production guard
# normalizes NFD, strips combining marks, lowercases — reproduced here so the
# instrument stays self-contained and faithful to the gate it mirrors).
SUMMARY_REQUIRED_SECTIONS = ["themes principaux", "actions et resultats", "decisions et metriques"]
CONDENSE_SUMMARY_TS_RE = re.compile(r"\*\*CONDENSATION-SUMMARY\*\* - ([0-9T:.Z-]+)")

# Summary-leg prompt variants — issue #4434 line 143 factorial arm: vary the
# summary PROMPT in fresh-vs-fresh A/B (same archives, several repetitions).
# Contract of every registered variant, so format_ok stays comparable across
# arms and only the wording varies:
#   - same informational requirements as the production prompt (zero loss of
#     actionable info, transverse states, exact metrics/dates, no invention,
#     GitHub-state sourcing ban, <5 Ko budget);
#   - the FORMAT block reproduced VERBATIM (same ${messages.length} heading,
#     same four section headings — the three gate-checked ones included);
#   - user template keeps the two placeholders fill_summary_prompts replaces
#     (${messages.length}, ${messagesContent}) and the production convention of
#     literal \n sequences around the feed (the regex extractor captures the TS
#     source text, so the production arm carries them too).
SUMMARY_PROMPT_VARIANTS = {
    "reworded": (
        """Rôle : synthétiseur de communications inter-agents pour dashboard de coordination.

Les messages fournis viennent d'être retirés du dashboard et archivés. Le résumé
produit devient leur SEULE trace visible sur le dashboard.

RÈGLES DE FIDÉLITÉ :
- Aucune information actionnable ne doit disparaître (décisions, résultats, blocages
  résolus).
- Aucun ÉTAT TRANSVERSE ne doit disparaître (#4434 G7a-1) : tout état DEBOUT qui
  survit à la fenêtre archivée (fenêtre UAC attendue, question user ouverte, organe
  dégradé, risque disque vivant) va dans la section dédiée ci-dessous, même si
  l'événement qui l'a posé est déjà résumé ailleurs — sa perte change l'action du
  lecteur au prochain cycle.
- Ne rien inventer qui ne figure pas dans les messages.
- Conserver les métriques chiffrées exactes (scores, taux, décomptes) et les dates
  des événements importants.

INTERDICTION — ÉTATS GITHUB NON-SOURCÉS (#3771) :
L'API GitHub est inaccessible depuis cette passe. Affirmer un état terminal d'une
PR ou issue (MERGÉ, FERMÉ/CLOSED, « Merge validé », « CLEAN »...) exige qu'un
message source le dise EXPLICITEMENT (verbatim ou paraphrase traçable).
- « [DONE] PR #1234 mergée » dans un message autorise « PR #1234 mergée ».
- Aucun message sur l'état de la PR #1234 : écrire « PR #1234 (état non vérifié dans
  ce résumé) » ou omettre l'état.
- Un merge ne s'infère JAMAIS d'indices lexicaux (discussion d'un AUTRE merge,
  mention « doublon », « pas de nouvelle PR »).
- Cette règle prime sur la concision : mieux vaut un état non vérifié qu'un état faux.

FORME :
- Regrouper par THÈMES, pas par message individuel.
- Factuel uniquement, sans emojis, sans prose.
- Moins de 5 Ko au total : CONCIS mais COMPLET.

FORMAT :
## Résumé des ${messages.length} messages archivés

### Thèmes principaux
- [thème] : synthèse factuelle

### Actions et résultats
- [DONE/BLOCKED/EN COURS] description avec dates

### Décisions et métriques
- Décisions prises, valeurs chiffrées, résultats mesurés

### États transverses
- [état debout, avec propriétaire et date] — une ligne par état :
  fenêtre UAC attendue / contrainte user planifiée · question user ouverte (registre) ·
  organe dégradé ou incomplet (exit 1) · risque vivant (disque, budget, échéance) ·
  pause datée ou claim actif · handoff en attente · capacité bloquée (DENY) ·
  changement de config vivant (seuils, timeouts)
- Si aucun état de ces classes n'est présent dans les messages : « - aucun »""",
        r"${messages.length} messages archivés à résumer (retirés du dashboard) :\n\n${messagesContent}\n\nÉcris le résumé de ces messages : il devient leur seule trace visible sur le dashboard.",
    ),
}


# Status-leg prompt variants (--leg status) — issue #4434 line 143 factorial arm,
# second and LAST unvaried factor of the condensation protocol: vary the STATUS
# prompt in fresh-vs-fresh A/B (same archives T, several repetitions). Contract
# of every registered variant, so sections/conservation stay comparable across
# arms and only the wording varies:
#   - same informational requirements as the production prompt (heritage,
#     LAST-KNOWN-STATE WINS, SILENCE != OBSOLESCENCE, exact metrics/dates, no
#     extrapolation, GitHub-state ban #3771, per-section budget including the
#     "Blocages structurels" line-preservation mechanism with archive #4434);
#   - the STRUCTURE block reproduced VERBATIM (same 8 headings, same
#     ${dashboardKey} / ${lastDate} placeholders) — sections_of() scores the
#     same canonical sections in both arms;
#   - keeps ${statusBudgetPromptLines().join('\n')} so the budget lines are
#     injected mechanically from STATUS_SECTION_WORD_BUDGETS of the same
#     dashboard.ts revision (no paraphrase; the source literal carries the
#     escaped backslash-n, matching the regex-extracted production template);
#   - the user template keeps the placeholders fill_prompts replaces
#     (${allMessages.length - archivedCount}, ${allMessages.length},
#     ${archivedCount}, ${previousStatus}, ${messagesContent}, ${lastDate}).
STATUS_PROMPT_VARIANTS = {
    "reworded": (
        """Tu synthétises le statut d'un dashboard de coordination multi-agents.

DEUX MATIÈRES, DEUX RÔLES :
- les MESSAGES INTERCOM décrivent l'activité du moment (rapports de cycle, claims,
  livrables individuels) ; ils sont archivés par vagues ;
- le STATUT est la MÉMOIRE LONGUE du projet (semaines, mois) : décisions actées,
  blocages structurels durables, configurations en vigueur, seuils de référence,
  patterns appris, jalons d'architecture. Ce n'est PAS un résumé des messages récents.

TA MISSION : faire ÉVOLUER le statut — hériter de l'ancien et y fondre ce que les
messages [SERA ARCHIVÉ] portent de durable. Tu ne réécris jamais depuis zéro.

RÈGLE ABSOLUE — LAST-KNOWN-STATE WINS (#1502), sujet par sujet (machine, service,
tâche) : seul le dernier état connu s'écrit.
- message récent « vLLM UP » contre ancien statut « vLLM DOWN » → « vLLM UP » uniquement ;
- « [DONE] tâche X » → tâche X TERMINÉE, jamais « en cours » ;
- tout fait explicitement contredit est SUPPRIMÉ : les deux versions ne cohabitent jamais.

PRINCIPE INVERSE — SILENCE ≠ OBSOLESCENCE :
Un fait de l'ancien statut que les messages récents ne contredisent pas — qu'ils
l'ignorent simplement — RESTE. Une décision architecturale, un seuil de configuration,
un pattern appris, une métrique de référence ne s'effacent que sur contradiction
explicite ou expiration documentée (« X retiré au profit de Y »).

CONTRAT DE FIDÉLITÉ :
1. HÉRITAGE : partir de l'ancien statut et l'enrichir — pas de réécriture à froid.
2. ZÉRO perte de savoir stratégique multi-cycles (décisions architecturales, blocages
   structurels, métriques de référence, patterns appris, configurations en vigueur).
3. CONTRADICTION : le message récent a TOUJOURS raison — le fait périmé de l'ancien
   statut est SUPPRIMÉ.
4. « [DONE] » récent → TERMINÉ dans le statut (JAMAIS « en cours »).
5. MÉTRIQUES CHIFFRÉES : valeurs EXACTES, sans arrondi ni reformulation.
6. INTÉGRATION : fondre les informations durables des messages [SERA ARCHIVÉ] — le
   détail tactique s'efface, le savoir stratégique reste.
7. DATES : la date d'un fait mis à jour vient du message récent ; la date d'origine
   d'un fait historique est conservée.
8. Pas d'emojis. Style factuel et structuré.
9. INTERDICTION D'EXTRAPOLER : rien qui ne soit EXPLICITEMENT dans les sources
   (ancien statut + messages).

TAILLE : le statut est borné par le BUDGET PAR SECTION ci-dessous. Condense À
L'INTÉRIEUR d'une section plutôt que de la couper — une section dense et complète vaut
mieux qu'une section tronquée. Le détail fin des cycles reste dans les messages,
condensés en cascade.

STRUCTURE :
## [${dashboardKey}] — État au ${lastDate}

### Résumé
[2-3 phrases INTERPRÉTATIVES : état global, tendance — clairement séparé des faits ci-dessous]

### État des systèmes
[FACTUEL uniquement : par entité (machine/service), dernier état connu avec date source]
Format : "- **entité** : état (source: [date])"

### Décisions actées
[Choix d'architecture/process qui restent valides — préserver à travers les cycles tant que non contredits ; inclure la date d'origine et le contexte]

### Blocages structurels
[Problèmes qui durent au-delà d'un cycle — distinguer des frictions ponctuelles]

### Livrables récents
[Réalisations avec dates — synthétiser par thème, pas par PR/commit individuel]

### En cours
[Tâches actives avec responsable — uniquement celles sans [DONE] récent]

### Métriques de référence
[Seuils, chiffres clés, configurations en vigueur — préservés à travers les cycles tant que non révisés]

### Patterns appris
[Anti-patterns identifiés, conventions établies, leçons consolidées — mémoire durable du projet]

BUDGET PAR SECTION (#4434) — LIMITE STRICTE : la sortie doit tenir dans ~600 mots
(~4 200 caractères) hors « Blocages structurels », qui porte son propre plafond dans la
liste ci-dessous :
${statusBudgetPromptLines().join('\\n')}
Comment tenir ce budget :
- Estime le total AVANT d'écrire ; s'il dépasse, condense davantage avant de commencer —
  un dépassement constaté en cours de rédaction ne se rattrape pas.
- Les 8 sections restent TOUJOURS présentes, dans cet ordre, CHACUNE COMPLÈTE : jamais
  une section omise, jamais une section coupée en pleine rédaction.
- Pour tenir : fusionner les entrées, ne garder que le dernier état, abandonner le détail
  tactique — jamais retirer une section ni son titre.
- Blocages structurels : RECOPIE une ligne par blocage actif du statut précédent (même
  sujet, même date de vérification, forme « … [vérifié JJ/MM HH:MMZ] »), détail ramené à
  ≤ 25 mots ; une ligne ne se rogne JAMAIS (sujet et date intacts). Au-delà du plafond de
  mots, garde en tête les blocages les plus récemment vérifiés — la passe déterministe
  déplace l'excédent (les plus anciennement vérifiés d'abord), verbatim, vers l'archive
  #4434. Une ligne de blocage ne disparaît jamais en silence : elle ne sort que vers
  cette archive, ou sur réfutation/clôture — et dans ce cas elle RESTE, marquée
  « REFUTE <date> » (réfutation citée) ou « RÉSOLU <date> ».
- Sous tension : « Patterns appris » et « Métriques de référence » ne sont JAMAIS
  sacrifiées — rogne « Résumé » et « Livrables récents » en premier.

INTERDIT :
- Réécrire le statut comme si l'ancien n'existait pas (HÉRITER ET ENRICHIR).
- Conserver un fait qu'un message plus récent contredit.
- Effacer une décision architecturale, un seuil de configuration, une métrique de
  référence ou un pattern appris parce qu'aucun message récent n'en parle (silence ≠
  obsolescence).
- Garder des tâches achevées sans valeur de référence (l'achevé non instructif sort,
  l'architecture décidée reste).
- Énumérer chaque commit/PR individuellement.
- Inventer des informations absentes des sources.
- Déduire un état à partir d'informations partielles (extrapolation).

INTERDICTION STRICTE — ÉTATS GITHUB NON-SOURCÉS (#3771) :
L'API GitHub n'est PAS accessible depuis cette passe : affirmer qu'une PR ou une issue
est dans un état terminal (MERGÉ, FERMÉ/CLOSED, « Merge validé », « CLEAN »…) — dans
« Livrables récents » ou ailleurs — exige l'une de ces deux sources :
1. un message [SERA ARCHIVÉ] / [CONSERVÉ] le dit EXPLICITEMENT (verbatim ou paraphrase
   traçable) ;
2. l'ancien statut l'a déjà acté.
- Datapoints mesurés : la condensation a déjà halluciné « #17167 : MERGÉ » sur une PR
  OPEN (merged=false), jusqu'à se contredire dans la même régénération.
- Un merge ne s'infère JAMAIS d'indices lexicaux (discussion d'un AUTRE merge,
  « doublon », « pas de nouvelle PR », silence sur une PR).
- État incertain → « #17167 (état non vérifié dans cette condensation) » ou pas de
  qualificatif d'état : un état non vérifié vaut mieux qu'un état faux.
- Cette consigne prime sur la concision : jamais MERGÉ/CLOSED sans source verbatim.
  « Livrables récents » est la section la plus sensible — une PR qui y figure se lit
  comme « la condensation me confirme qu'elle est mergée » ; d'où le garde
  post-synthèse qui strippe toute ligne non sourcée. N'en génère pas, et le strip n'aura
  rien à retirer.""",
        """**Statut précédent (à faire évoluer, pas à réécrire) :**
${previousStatus}

**${allMessages.length} messages intercom — ${archivedCount} vont être archivés, ${allMessages.length - archivedCount} restent en place :**
${messagesContent}

Fais évoluer le statut en héritant du précédent et en y intégrant ce que les messages [SERA ARCHIVÉ] apportent de durable. Date de référence : ${lastDate}.""",
    ),
}


def normalize_fold(s: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFD", s) if not unicodedata.combining(ch)
    ).lower()


def summary_sections_present(text: str) -> list:
    n = normalize_fold(text)
    return [s for s in SUMMARY_REQUIRED_SECTIONS if s in n]


def sections_of(status: str) -> list:
    return [name for name, rx in SECTION_RES if rx.search(status)]


def parse_frontmatter(text: str) -> dict:
    m = FM_RE.match(text)
    fm = {}
    if m:
        for line in m.group(1).split("\n"):
            if ":" in line:
                k, v = line.split(":", 1)
                fm[k.strip()] = v.strip().strip("'\"")
    return fm


def split_status_and_messages(text: str):
    """Archive body -> (input status block, [(ts, author, content)])."""
    sb = STATUS_BEFORE_RE.search(text)
    if not sb:
        return None, []
    status = sb.group(1).strip()
    rest = text[sb.end():]
    msgs = []
    headers = list(MSG_HEADER_RE.finditer(rest))
    for i, h in enumerate(headers):
        end = headers[i + 1].start() if i + 1 < len(headers) else len(rest)
        content = rest[h.end():end]
        lines = [ln for ln in content.split("\n")]
        while lines and lines[0].strip() in ("", "---"):
            lines.pop(0)
        while lines and lines[-1].strip() in ("", "---"):
            lines.pop()
        msgs.append((h.group(1), h.group(2), "\n".join(lines).strip()))
    return status, msgs


def _rel(path: str) -> str:
    try:
        return os.path.relpath(path)
    except ValueError:  # different drives (Windows) — keep the absolute form
        return os.path.abspath(path)


def load_dashboard_ts(path: str, ref: str | None) -> tuple:
    """Return (template source text, provenance dict). With --ref, the file is
    read from that git revision of its own repository (submodule).

    The git subprocesses decode UTF-8 explicitly: `text=True` alone decodes with
    the preferred locale encoding, which is cp1252 on a French Windows seat and
    crashes on dashboard.ts (byte 0x8f) — po-2027 c.7102517109."""
    if ref:
        d = os.path.dirname(os.path.abspath(path))
        prefix = subprocess.run(
            ["git", "-C", d, "rev-parse", "--show-prefix"],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout.strip()
        blob = subprocess.run(
            ["git", "-C", d, "show", f"{ref}:{prefix}{os.path.basename(path)}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
        ).stdout
        return blob, {"path": _rel(path), "git_ref": ref}
    sha = ""
    try:
        d = os.path.dirname(os.path.abspath(path))
        sha = subprocess.run(
            ["git", "-C", d, "log", "-1", "--format=%H", "--", os.path.basename(path)],
            capture_output=True, text=True, encoding="utf-8",
        ).stdout.strip()
    except subprocess.CalledProcessError:
        pass
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read(), {"path": _rel(path), "git_sha": sha}


def extract_templates(ts_text: str) -> tuple:
    """System + user prompt templates of generateStatusUpdate, verbatim."""
    i = ts_text.find("async function generateStatusUpdate")
    if i < 0:
        raise RuntimeError("generateStatusUpdate not found in dashboard.ts")
    seg = ts_text[i:]
    sm = re.search(r"const systemPrompt = `(.*?)`;", seg, re.S)
    um = re.search(r"const userPrompt = `(.*?)`;", seg, re.S)
    if not sm or not um:
        raise RuntimeError("status-leg prompt templates not found in dashboard.ts")
    return sm.group(1), um.group(1)


def extract_budget_lines(ts_text: str) -> list:
    m = re.search(r"export const STATUS_SECTION_WORD_BUDGETS.*?=\s*\[(.*?)\n\]", ts_text, re.S)
    if not m:
        raise RuntimeError("STATUS_SECTION_WORD_BUDGETS table not found in dashboard.ts")
    out = []
    for name, budget, hint in re.findall(
        r"name:\s*'([^']+)'[^\n]*?budget:\s*(\d+)(?:,[^\n]*?hint:\s*'([^']*)')?", m.group(1)
    ):
        out.append(f"- {name} : ≤ {budget} mots" + (f" ({hint})" if hint else ""))
    if not out:
        raise RuntimeError("no budget entries parsed from dashboard.ts")
    return out


def extract_summary_templates(ts_text: str) -> tuple:
    """System + user prompt templates of generateLLMSummary, verbatim."""
    i = ts_text.find("async function generateLLMSummary")
    if i < 0:
        raise RuntimeError("generateLLMSummary not found in dashboard.ts")
    seg = ts_text[i:]
    sm = re.search(r"const systemPrompt = `(.*?)`;", seg, re.S)
    um = re.search(r"const userPrompt = `(.*?)`;", seg, re.S)
    if not sm or not um:
        raise RuntimeError("summary-leg prompt templates not found in dashboard.ts")
    return sm.group(1), um.group(1)


def fill_summary_prompts(sys_tpl: str, usr_tpl: str, msgs: list) -> tuple:
    """Rebuild the production feed of generateLLMSummary from parsed messages.

    Production format (dashboard.ts): `[ts] machineId|workspace\\ncontent`
    joined by blank `---` separators — the summary pass sees the raw messages,
    with no [SERA ARCHIVÉ] annotation (that annotation belongs to the status
    leg's approximation of its own feed).
    """
    feed = "\n\n---\n\n".join(f"[{ts}] {author}\n{content}" for ts, author, content in msgs)
    n = str(len(msgs))
    system = sys_tpl.replace("${messages.length}", n)
    user = usr_tpl.replace("${messages.length}", n).replace("${messagesContent}", feed)
    return system, user


def find_summary_comparator(text_next: str, fn_in: str, archived_at: str) -> tuple:
    """Locate the summary condensation T actually wrote, inside archive T+1.

    Condensation T posts its summary as a `system|system` CONDENSATION-SUMMARY
    intercom message, which the NEXT condensation archives — so the comparator
    lives in archive T+1's feed. Primary join: the message footer names
    ``archive/<fn T>`` verbatim. Fallback: the CONDENSATION-SUMMARY message
    whose embedded timestamp is nearest T's archivedAt. Returns
    (content, posted_ts) or (None, None).
    """
    _s, msgs_next = split_status_and_messages(text_next)
    exact = None
    best = None  # (abs_delta_seconds, content, posted_ts)
    for ts, author, content in msgs_next:
        if author != "system|system" or "**CONDENSATION-SUMMARY**" not in content:
            continue
        m = CONDENSE_SUMMARY_TS_RE.search(content)
        if not m:
            continue
        posted = m.group(1)
        if f"archive/{fn_in}" in content:
            exact = (content, posted)
            break
        try:
            from datetime import datetime, timezone

            def _parse(x):
                return datetime.fromisoformat(x.replace("Z", "+00:00"))

            delta = abs((_parse(posted) - _parse(archived_at)).total_seconds())
        except ValueError:
            continue
        if best is None or delta < best[0]:
            best = (delta, content, posted)
    if exact:
        return exact
    if best and best[0] <= 600:
        return best[1], best[2]
    return None, None


def fill_prompts(sys_tpl: str, usr_tpl: str, budget_lines: list, key: str, status: str, msgs: list):
    feed = "\n\n---\n\n".join(
        f"[SERA ARCHIVÉ] [{ts}] {author}\n{content}" for ts, author, content in msgs
    )
    last_date = msgs[-1][0] if msgs else "1970-01-01T00:00:00.000Z"
    system = sys_tpl.replace("${statusBudgetPromptLines().join('\\n')}", "\n".join(budget_lines))
    system = system.replace("${dashboardKey}", key).replace("${lastDate}", last_date)
    user = (
        usr_tpl.replace("${allMessages.length - archivedCount}", str(0))
        .replace("${allMessages.length}", str(len(msgs)))
        .replace("${archivedCount}", str(len(msgs)))
        .replace("${previousStatus}", status)
        .replace("${messagesContent}", feed)
        .replace("${lastDate}", last_date)
    )
    return system, user, last_date


def build_pair(key: str, fn_in: str, text_in: str, fm_in: dict, at_in: str,
               fn_out: str, text_out: str, args, filtered: bool = True) -> dict | None:
    """The pair archive T (fn_in) holds with its comparator archive (fn_out)
    on the current leg, or None when it cannot be read.

    filtered=True (the scan): None also when the pair fails an eligibility
    filter of the command line. filtered=False (--pairs-from): the reference
    run already selected the pair, only its material is read."""
    if filtered and at_in < args.since:
        return None
    if getattr(args, "leg", "status") == "summary":
        # Summary leg: input = T's messages (production feed format);
        # comparator = the CONDENSATION-SUMMARY message T posted, found
        # in T+1's feed. Comparator filter: T's summary pass must be
        # LLM-written ('ok' / 'ok-with-fallback') — a husk/truncated
        # comparator (circuit-open, timeout, error) is not a reference.
        if filtered and not str(fm_in.get("summaryOutcome", "")).startswith("ok"):
            return None
        _status_in, msgs = split_status_and_messages(text_in)
        if not msgs:
            return None
        feed_bytes = sum(len(c.encode("utf-8")) for _ts, _a, c in msgs)
        if filtered and not (args.min_bytes <= feed_bytes <= args.max_bytes):
            return None
        cmp_content, cmp_ts = find_summary_comparator(text_out, fn_in, at_in)
        if cmp_content is None:
            return None
        return {
            "key": key,
            "archive_in": fn_in,
            "archive_out": fn_out,
            "msgs": msgs,
            "comparator": cmp_content,
            "comparator_ts": cmp_ts,
            "comparator_model": fm_in.get("summaryFallbackModel", ""),
            "feed_bytes": feed_bytes,
        }
    status_in, msgs = split_status_and_messages(text_in)
    status_out, _ = split_status_and_messages(text_out)
    if not status_in or not status_out or not msgs:
        return None
    n_bytes = len(status_in.encode("utf-8"))
    secs = sections_of(status_in)
    if filtered and not (args.min_bytes <= n_bytes <= args.max_bytes):
        return None
    if filtered and len(secs) < args.min_sections:
        return None
    if filtered and args.require_comparator_fallback and fm_in.get("statusOutcome") != "ok-with-fallback":
        return None
    return {
        "key": key,
        "archive_in": fn_in,
        "archive_out": fn_out,
        "status_in": status_in,
        "msgs": msgs,
        "comparator": status_out,
        "comparator_model": fm_in.get("statusFallbackModel", ""),
    }


def build_pairs(archive_dir: str, args) -> list:
    groups = {}
    for fn in sorted(os.listdir(archive_dir)):
        if not fn.endswith(".md"):
            continue
        path = os.path.join(archive_dir, fn)
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        fm = parse_frontmatter(text)
        key = fm.get("originalKey")
        if not key:
            continue
        archived_at = fm.get("archivedAt", "")
        groups.setdefault(key, []).append((fn, path, text, fm, archived_at))

    pairs = []
    for key, archives in groups.items():
        archives.sort(key=lambda a: a[4])
        for t in range(len(archives) - 1):
            fn_in, path_in, text_in, fm_in, at_in = archives[t]
            fn_out, _p, text_out, _f, at_out = archives[t + 1]
            pair = build_pair(key, fn_in, text_in, fm_in, at_in, fn_out, text_out, args)
            if pair:
                pairs.append(pair)
    return pairs


def pairs_from_run(run_path: str, archive_dir: str, args) -> tuple:
    """--pairs-from: rebuild, in the reference run's order, the exact
    archive_in / archive_out pairs its output JSON replayed.

    The reference run already selected them, so the eligibility filters are
    not re-applied: that is how the second arm of a same-archives A/B keeps
    the first arm's pairs. Returns (pairs, errors) — one explicit line per
    row that cannot be rebuilt (an archive gone from the store, or two
    archives that no longer read as a pair of this leg); (None, [line]) when
    the file itself is unusable."""
    try:
        with open(run_path, encoding="utf-8") as f:
            run = json.load(f)
    except (OSError, ValueError) as e:
        return None, [f"{run_path}: not readable as JSON ({type(e).__name__}: {e})"]
    leg = run.get("leg") if isinstance(run, dict) else None
    rows = run.get("pairs") if isinstance(run, dict) else None
    if leg not in ("status", "summary") or not isinstance(rows, list):
        return None, [f"{run_path}: not a replay-4434 output (no 'leg' / 'pairs')"]
    if leg != getattr(args, "leg", "status"):
        return None, [f"{run_path}: a {leg}-leg run — replay it with --leg {leg} "
                      "(the two legs do not pair the same archives)"]
    if not rows:
        return None, [f"{run_path}: holds no pair"]
    pairs, errors = [], []
    for i, row in enumerate(rows, 1):
        fn_in = row.get("archive_in") if isinstance(row, dict) else None
        fn_out = row.get("archive_out") if isinstance(row, dict) else None
        if not fn_in or not fn_out:
            errors.append(f"pair {i}: the row carries no archive_in / archive_out")
            continue
        missing, texts = None, {}
        for fn in (fn_in, fn_out):
            path = os.path.join(archive_dir, fn)
            if not os.path.isfile(path):
                missing = fn
                break
            with open(path, encoding="utf-8", errors="replace") as f:
                texts[fn] = f.read()
        if missing:
            errors.append(f"pair {i}: {missing} is gone from the store")
            continue
        fm_in = parse_frontmatter(texts[fn_in])
        pair = build_pair(fm_in.get("originalKey", ""), fn_in, texts[fn_in], fm_in,
                          fm_in.get("archivedAt", ""), fn_out, texts[fn_out], args,
                          filtered=False)
        if pair is None:
            errors.append(f"pair {i}: {fn_in} / {fn_out} no longer read as a {leg} pair")
            continue
        pairs.append(pair)
    return pairs, errors


def call_primary(system: str, user: str, args, is_vllm: bool) -> dict:
    messages = [{"role": "system", "content": system}]
    if is_vllm:
        payload_extra = {"chat_template_kwargs": {"enable_thinking": False}}
    else:
        # Production parity (#4434 G7b, dashboard.ts l.816-833): the non-vLLM
        # route sends BOTH the /no_think prefix and top-level
        # enable_thinking:false. Measured 22/11 on the hub fallback leg:
        # without the field the thinking backend burns the whole 7200-token
        # budget on hidden reasoning (0-byte content x2/6, truncated x1/6,
        # 37-42 s); with it 6/6 finish=stop, 0 reasoning chars, 12-14 s.
        payload_extra = {"enable_thinking": False}
        user = "/no_think\n" + user
    messages.append({"role": "user", "content": user})
    payload = {
        "model": args.model,
        "messages": messages,
        "max_tokens": 7200,
        "temperature": 0.3,
        **payload_extra,
    }
    req = urllib.request.Request(
        args.base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {args.api_key}",
        },
        method="POST",
    )
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=args.budget) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    elapsed = time.monotonic() - t0
    choice = body["choices"][0]
    usage = body.get("usage", {}) or {}
    return {
        "content": choice.get("message", {}).get("content") or "",
        "finish": choice.get("finish_reason"),
        "tokens_in": usage.get("prompt_tokens"),
        "tokens_out": usage.get("completion_tokens"),
        "latency_s": round(elapsed, 1),
        # Model named by the response, not the one requested: a fallback
        # served mid-series changes the arm without saying so (#4434).
        "served_model": body.get("model"),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    default_state = os.environ.get(
        "ROOSYNC_SHARED_PATH", "G:/Mon Drive/Synchronisation/RooSync/.shared-state"
    )
    ap.add_argument("n", nargs="?", type=int, default=None,
                    help="pairs to replay (default 10; not consulted with --pairs-from)")
    ap.add_argument("--shared-state", default=default_state)
    ap.add_argument(
        "--leg", choices=("status", "summary"), default="status",
        help="condensation pass to replay: status (generateStatusUpdate) or "
             "summary (generateLLMSummary)",
    )
    ap.add_argument(
        "--summary-variant", default=None, choices=sorted(SUMMARY_PROMPT_VARIANTS),
        help="summary leg only: swap the production prompt pair for a registered "
             "variant (#4434 l.143 fresh-vs-fresh A/B); default = production verbatim",
    )
    ap.add_argument(
        "--status-variant", default=None, choices=sorted(STATUS_PROMPT_VARIANTS),
        help="status leg only: swap the production status prompt pair for a registered "
             "variant (#4434 l.143 fresh-vs-fresh A/B); default = production verbatim",
    )
    ap.add_argument("--since", default="2026-10-04")  # first archives embedding the status
    ap.add_argument("--min-bytes", type=int, default=None,
                    help="status leg: input status bytes (default 12000); summary leg: "
                         "summed message bytes (default 3000)")
    ap.add_argument("--max-bytes", type=int, default=None,
                    help="status leg: default 16500; summary leg: default 60000")
    ap.add_argument("--min-sections", type=int, default=3)
    ap.add_argument("--require-comparator-fallback", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--seed", type=int, default=4434,
                    help="fixes the PERMUTATION of the eligible pairs, not the pair set: the "
                         "first n of the shuffled eligible corpus are taken, so the same seed "
                         "can draw other pairs once the store archived in between; not "
                         "consulted with --pairs-from")
    ap.add_argument("--pairs-from", default=None, metavar="RUN.JSON",
                    help="replay exactly the archive_in/archive_out pairs of a previous run's "
                         "output JSON, in its order (#5385): the filters and the seed are not "
                         "consulted, and an archive gone from the store is an explicit exit 2 "
                         "before any call is paid")
    ap.add_argument(
        "--dashboard-ts",
        default=os.path.join(repo, "mcps", "internal", "servers", "roo-state-manager",
                             "src", "tools", "roosync", "dashboard.ts"),
    )
    ap.add_argument("--ref", default=None, help="git ref of dashboard.ts (its own repo)")
    ap.add_argument("--base-url", default=os.environ.get("OPENAI_BASE_URL", ""))
    ap.add_argument("--model", default=os.environ.get("OPENAI_CHAT_MODEL_ID", "qwen3.6-35b-a3b"))
    ap.add_argument("--api-key", default=os.environ.get("VLLM_API_KEY_MEDIUM")
                    or os.environ.get("OPENAI_API_KEY", ""))
    ap.add_argument("--budget", type=int, default=600)
    ap.add_argument("--out", default="replay-4434.json")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    n_given = args.n is not None
    if args.n is None:
        args.n = 10
    if args.status_variant and args.leg != "status":
        ap.error("--status-variant is only valid with --leg status: an ignored flag "
                 "would replay production against production")
    if args.summary_variant and args.leg != "summary":
        ap.error("--summary-variant is only valid with --leg summary: an ignored flag "
                 "would replay production against production")
    args.since = args.since + "T00:00:00"
    if args.min_bytes is None:
        args.min_bytes = 12000 if args.leg == "status" else 3000
    if args.max_bytes is None:
        args.max_bytes = 16500 if args.leg == "status" else 60000

    ts_text, prov = load_dashboard_ts(args.dashboard_ts, args.ref)
    if args.leg == "summary":
        sys_tpl, usr_tpl = extract_summary_templates(ts_text)
        if args.summary_variant:
            sys_tpl, usr_tpl = SUMMARY_PROMPT_VARIANTS[args.summary_variant]
        budget_lines = None
    else:
        sys_tpl, usr_tpl = extract_templates(ts_text)
        if args.status_variant:
            sys_tpl, usr_tpl = STATUS_PROMPT_VARIANTS[args.status_variant]
        budget_lines = extract_budget_lines(ts_text)

    archive_dir = os.path.join(args.shared_state, "dashboards", "archive")
    if not os.path.isdir(archive_dir):
        print(f"error: archive dir not found: {archive_dir}", file=sys.stderr)
        return 2
    pairs = build_pairs(archive_dir, args)
    print(f"leg={args.leg} eligible_pairs={len(pairs)} (filters: {args.min_bytes}-{args.max_bytes} o, "
          f">= {args.min_sections} sections, comparator ok-with-fallback="
          f"{args.require_comparator_fallback if args.leg == 'status' else 'n/a (summaryOutcome ok*)'}, "
          f"since {args.since})")
    if args.pairs_from:
        selected, errors = pairs_from_run(args.pairs_from, archive_dir, args)
        if errors:
            print(f"error: --pairs-from {args.pairs_from}: {len(errors)} pair(s) cannot be replayed:",
                  file=sys.stderr)
            for line in errors:
                print(f"  {line}", file=sys.stderr)
            return 2
        if n_given and args.n != len(selected):
            print(f"error: n={args.n} but {args.pairs_from} holds {len(selected)} pair(s): "
                  "--pairs-from replays all of them, n is not consulted", file=sys.stderr)
            return 2
        print(f"pairs-from={args.pairs_from}: {len(selected)} pair(s) replayed in the reference "
              f"order (the filters above and the seed are not consulted)")
    else:
        if not pairs:
            print("no eligible pair — widen --min-bytes/--max-bytes for the current 4-7 KB regime",
                  file=sys.stderr)
            return 1
        random.Random(args.seed).shuffle(pairs)
        selected = pairs[: args.n]

    base = args.base_url or ""
    is_vllm = any(s in base for s in
                  ("text-generation-webui", "localhost", "127.0.0.1", "192.168.", "10.0.", "172."))
    if not args.dry_run and (not base or not args.api_key):
        print("error: --base-url (OPENAI_BASE_URL) and an API key are required for live replay",
              file=sys.stderr)
        return 2

    results = []
    for i, p in enumerate(selected, 1):
        if args.leg == "summary":
            system, user = fill_summary_prompts(sys_tpl, usr_tpl, p["msgs"])
            secs_cmp = summary_sections_present(p["comparator"])
            row = {
                "key": p["key"],
                "archive_in": p["archive_in"],
                "archive_out": p["archive_out"],
                "comparator_ts": p["comparator_ts"],
                "msg_count": len(p["msgs"]),
                "last_date": p["msgs"][-1][0] if p["msgs"] else "",
                "feed_bytes": p["feed_bytes"],
                "comparator_bytes": len(p["comparator"].encode("utf-8")),
                "comparator_model": p["comparator_model"],
                "sections_comparator": secs_cmp,
                "system_prompt_bytes": len(system.encode("utf-8")),
                "user_prompt_bytes": len(user.encode("utf-8")),
            }
            metric_in = f"comparator {len(secs_cmp)}/{len(SUMMARY_REQUIRED_SECTIONS)}"
        else:
            system, user, last_date = fill_prompts(sys_tpl, usr_tpl, budget_lines, p["key"], p["status_in"], p["msgs"])
            secs_in = sections_of(p["status_in"])
            row = {
                "key": p["key"],
                "archive_in": p["archive_in"],
                "archive_out": p["archive_out"],
                "last_date": last_date,
                "in_bytes": len(p["status_in"].encode("utf-8")),
                "comparator_bytes": len(p["comparator"].encode("utf-8")),
                "comparator_model": p["comparator_model"],
                "sections_in": secs_in,
                "system_prompt_bytes": len(system.encode("utf-8")),
                "user_prompt_bytes": len(user.encode("utf-8")),
            }
            row["sections_comparator"] = sections_of(p["comparator"])
            row["conservation_comparator"] = f"{len(set(secs_in) & set(row['sections_comparator']))}/{len(secs_in)}"
            metric_in = f"in={row['in_bytes']} o, {len(secs_in)} sections"
        if args.dry_run:
            row["mode"] = "dry-run"
            results.append(row)
            print(f"[{i}/{len(selected)}] {p['key']} dry-run: {metric_in}, "
                  f"prompt={row['system_prompt_bytes']}+{row['user_prompt_bytes']} o")
            continue
        try:
            r = call_primary(system, user, args, is_vllm)
            if args.leg == "summary":
                secs_out = summary_sections_present(r["content"])
                out_bytes = len(r["content"].encode("utf-8"))
                lines_out = r["content"].count("\n") + 1
                row.update({
                    "mode": "live",
                    "out_bytes": out_bytes,
                    "lines_out": lines_out,
                    "sections_primary": secs_out,
                    "format_ok": len(secs_out) == len(SUMMARY_REQUIRED_SECTIONS),
                    "within_5kb": out_bytes <= 5120,
                    "within_20_lines": lines_out <= 20,
                    "finish": r["finish"],
                    "served_model": r.get("served_model"),
                    "latency_s": r["latency_s"],
                    "tokens_in": r["tokens_in"],
                    "tokens_out": r["tokens_out"],
                    "tok_s": round(r["tokens_out"] / r["latency_s"], 1) if r.get("tokens_out") else None,
                })
                print(f"[{i}/{len(selected)}] {p['key']}: sections {len(secs_out)}/{len(SUMMARY_REQUIRED_SECTIONS)} "
                      f"({metric_in}), finish={r['finish']}, {out_bytes} o/{lines_out} lignes, "
                      f"{r['latency_s']}s")
            else:
                secs_out = sections_of(r["content"])
                row.update({
                    "mode": "live",
                    "out_bytes": len(r["content"].encode("utf-8")),
                    "sections_primary": secs_out,
                    "conservation_primary": f"{len(set(secs_in) & set(secs_out))}/{len(secs_in)}",
                    "finish": r["finish"],
                    "served_model": r.get("served_model"),
                    "latency_s": r["latency_s"],
                    "tokens_in": r["tokens_in"],
                    "tokens_out": r["tokens_out"],
                    "tok_s": round(r["tokens_out"] / r["latency_s"], 1) if r.get("tokens_out") else None,
                })
                print(f"[{i}/{len(selected)}] {p['key']}: conservation {row['conservation_primary']} "
                      f"(comparator {row['conservation_comparator']}), finish={r['finish']}, "
                      f"{r['latency_s']}s")
        except Exception as e:  # noqa: BLE001 — one failure must not stop the sequence
            row.update({"mode": "live", "error": f"{type(e).__name__}: {e}"})
            print(f"[{i}/{len(selected)}] {p['key']}: ERROR {type(e).__name__}: {e}", file=sys.stderr)
        results.append(row)

    out = {
        "instrument": "replay-4434.py RECONSTRUCTION 2026-11-16 (myia-ai-01:roo-extensions), "
                      "protocol from issue #4434 comment 6572874103 (02/11, po-2025); "
                      "summary leg added 2026-11-17 (myia-po-2023:roo-extensions)",
        "leg": args.leg,
        "dashboard_ts": prov,
        "params": {
            "model": args.model,
            "summary_variant": args.summary_variant if args.leg == "summary" else None,
            "status_variant": args.status_variant if args.leg == "status" else None,
            "base_url_host": base.split("//")[-1].split("/")[0] if base else None,
            "max_tokens": 7200,
            "temperature": 0.3,
            "thinking_control": "chat_template_kwargs" if is_vllm else "/no_think",
            "budget_s": args.budget,
            "sequential": True,
        },
        "selection": {
            "eligible_pairs": len(pairs),
            "n_selected": len(selected),
            "seed": None if args.pairs_from else args.seed,
            "pairs_from": args.pairs_from,
            "filters": {"min_bytes": args.min_bytes, "max_bytes": args.max_bytes,
                        "min_sections": args.min_sections, "since": args.since,
                        "require_comparator_fallback": args.require_comparator_fallback},
        },
        "pairs": results,
    }
    if not args.dry_run:
        if args.leg == "summary":
            live_rows = [r for r in results if r.get("mode") == "live" and "error" not in r]
            out["aggregate"] = {
                "pairs_answered": len(live_rows),
                "format_ok_3_of_3": len([r for r in live_rows if r.get("format_ok")]),
                "finish_stop": len([r for r in live_rows if r.get("finish") == "stop"]),
                "within_5kb": len([r for r in live_rows if r.get("within_5kb")]),
                "within_20_lines": len([r for r in live_rows if r.get("within_20_lines")]),
                "comparator_format_ok": len(
                    [r for r in results if len(r.get("sections_comparator", [])) == len(SUMMARY_REQUIRED_SECTIONS)]
                ),
            }
        else:
            prim = [r for r in results if r.get("conservation_primary")]
            if prim:
                tot_in = sum(int(r["conservation_primary"].split("/")[1]) for r in prim)
                tot_out = sum(int(r["conservation_primary"].split("/")[0]) for r in prim)
                out["aggregate"] = {
                    "pairs_answered": len(prim),
                    "primary_conservation": f"{tot_out}/{tot_in}",
                    "primary_conservation_pct": round(100 * tot_out / tot_in, 1) if tot_in else None,
                }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
