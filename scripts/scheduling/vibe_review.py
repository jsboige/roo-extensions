#!/usr/bin/env python3
"""Second reading of the readings a Vibe grain adds, before its PR opens (roo-extensions #5541).

Why: the reviewer of the campaign refuses a number absent from the outputs, a comparison the code does not
make, and filler (ai01-c0396-vibe-rust-13410, 2026-12-22). The relay's own gate only sees numbers. Here a
model that did not write them reads each added or changed reading against the code and the outputs around
it. First 23 readings of the backlog: 19 accepted, 4 corrected, the 4 corrections confirmed by hand (a
truncated sentence, a cause the notebook does not establish, two false statements).

What it does: for each notebook of a grain, the version to relay is rebuilt on origin/main as the relay
would (vibe_rebase), the readings that are not on main are marked in the whole notebook sent to the local
chat endpoint (vibe_chat_bridge.py), and the verdicts go to <relay state>/review/<grain>.json:

  {"grain", "head", "model", "at", "attempts", "files": {grain's path: {cell: {"verdict", "motifs", "text"}}},
   "skipped": {path: why it could not be rebuilt}, "open": {path: why there is no answer yet}}

  verdict ok        relayed as written
          corriger  relayed with `text`, the same reading minus or with one sentence rewritten
          retirer   not relayed; an edited cell keeps main's version

The relay applies a review only on the grain's head it was made on, and to the notebook as that head holds it.
What is read is a commit: a grain with uncommitted edits is not reviewed. Nothing here writes to a repository.

Usage
  python scripts/scheduling/vibe_review.py [grain ...] [--port 8391] [--parallel 2] [--again]
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import html
import json
import os
import re
import subprocess
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import vibe_rebase as rb  # noqa: E402

MODEL = 'mistral-5-0-flash'
VERDICTS = ('ok', 'corriger', 'retirer')
OUT_CAP, SRC_CAP = 4000, 8000
SYSTEM = """Tu es relecteur pour un dépôt de cours. On ajoute à des carnets Jupyter déjà exécutés des « lectures » : des cellules de texte placées après une sortie, qui disent ce que cette sortie montre. Le carnet entier t'est donné. Tu relis chaque lecture face à son code et à ses sorties. Tu es exigeant et factuel ; tu ne complimentes pas.

Motifs de refus, et seulement ceux-là :
- "nombre" : un nombre qui ne figure ni dans les sorties, ni dans le code, ni dans le texte voisin, et qui ne s'en déduit pas par un calcul simple (différence, rapport, arrondi, pourcentage). Refais le calcul avant de refuser.
- "comparaison" : une comparaison, une cause ou une généralisation que ni le code ni la sortie n'établissent.
- "faux" : une affirmation contredite par le code, la sortie ou une connaissance sûre du domaine.
- "remplissage" : une phrase qui n'apprend rien sur le résultat (transition, paraphrase du code, « cette cellule prépare la suite », mise en garde évidente).
- "doublon" : la lecture répète une lecture voisine déjà présente.

Une lecture juste, même modeste, est acceptée. N'invente pas de défaut. Une réserve de style n'est pas un motif.
Avant d'écrire qu'une chose n'existe pas dans le carnet (un exercice, une section, une valeur), parcours toutes les cellules : une seule qui la porte suffit. Un passage marqué « coupé » n'est pas une absence, une figure non plus. Une citation d'article ou une date de publication se juge sur la vraisemblance : signale-la seulement si tu sais qu'elle est fausse.

Réponds par un seul objet JSON, sans texte autour :
{"cellules":[{"id":"<id>","verdict":"ok"|"corriger"|"retirer","motifs":[{"motif":"nombre|comparaison|faux|remplissage|doublon","citation":"<extrait exact de la lecture>","explication":"<une phrase, avec la valeur ou la ligne qui le prouve>"}],"texte_corrige":"<la lecture entière corrigée, sinon null>"}]}
"corriger" : le défaut est limité à une phrase ; donne alors "texte_corrige", identique à l'original sauf la phrase en cause (réécrite ou supprimée), sans jamais désigner une cellule par son numéro. "retirer" : la lecture entière est à rejeter."""


def outputs(cell, cap=OUT_CAP):
    """What the reader sees under a code cell: text, and the fact that a figure is there."""
    out = []
    for o in cell.get('outputs') or []:
        o = rb.joined(o)
        if o.get('output_type') == 'stream':
            out.append(o.get('text') or '')
        elif o.get('output_type') == 'error':
            out.append(f"{o.get('ename')}: {o.get('evalue')}")
        else:
            data = o.get('data') or {}
            page = re.sub(r'<(style|script)\b.*?</\1>|<!--.*?-->', '', data.get('text/html') or '', flags=re.S | re.I)
            page = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', page))).strip()
            out.append(page or data.get('text/markdown') or data.get('text/plain') or '')
            out += [f'<figure {k}>' for k in data if k.startswith('image/')][:1]
    s = '\n'.join(x for x in out if x)
    return s if len(s) <= cap else s[:cap * 2 // 3] + '\n[… coupé …]\n' + s[-cap // 3:]


def clip(s, cap):
    return s if len(s) <= cap else s[:cap] + '\n[… coupé …]'


def shown_cells(raw):
    """(type, text) of every cell: two versions with the same list show the reader the same notebook."""
    return [(c.get('cell_type'), rb.src(c)) for c in json.loads(raw)['cells']]


def to_judge(main_nb, new_nb):
    """Indices of the markdown cells of the version to relay that main does not hold as they are."""
    held = {rb.key_of(c): rb.src(c) for c in main_nb['cells']}
    return [i for i, c in enumerate(new_nb['cells']) if rb.is_md(c) and held.get(rb.key_of(c)) != rb.src(c)]


def document(main_nb, new_nb, judged):
    """The whole notebook, the readings to judge marked.

    Whole, and with the HTML outputs: shown two code cells around each reading, the reader denied an exercise
    that was further down and a package list that was in an HTML output (2026-12-22, some ten verdicts of 107)."""
    held, doc = {rb.key_of(c): rb.src(c) for c in main_nb['cells']}, []
    for i, c in enumerate(new_nb['cells']):
        if c['cell_type'] == 'code':
            shown = outputs(c)
            doc.append(f'## Cellule {i} — code\n```\n{clip(rb.src(c), SRC_CAP)}\n```\n'
                       + (f'Sortie :\n```\n{shown}\n```' if shown else 'Sortie : aucune'))
        elif i in judged:
            was = held.get(rb.key_of(c))
            if was is not None:        # a section of its own: quoted after the reading, it was judged as part of it
                doc.append(f'## Cellule {i} — texte que cette lecture remplace (pour mémoire, à ne pas juger)\n{was}')
            doc.append(f'## Cellule {i} — LECTURE À JUGER, id={rb.key_of(c)}\n{rb.src(c)}')
        else:
            doc.append(f'## Cellule {i} — texte déjà présent\n{clip(rb.src(c), SRC_CAP)}')
    return '\n\n'.join(doc)


def flaw(was, text, known=''):
    """What a corrected reading must not bring in, or None. Measured on the first 24 corrections: one word cut
    short ("établ" for "établit") and one reference to a cell number, which the next insertion makes false."""
    words = re.compile(r'[^\W\d_]{3,}')
    before, after = set(words.findall(was)), set(words.findall(text))
    near = set(words.findall(known))
    for w in sorted(after - before - near):
        if any(0 < len(o) - len(w) <= 3 and o.startswith(w) for o in before - after):
            return f'the word "{w}" is cut short'
    for ref in re.findall(r'cellules?\s+\d+', text, re.I):
        if ref not in was:
            return f'it refers to "{ref}" by its number'
    return None


def parse(answer, texts, known=''):
    """{cell id: {verdict, motifs, text}} of an answer that judges every reading of `texts`, else ValueError.

    Any other shape is a ValueError too: only that one is asked again, then recorded as no answer."""
    m = re.search(r'\{.*\}', answer, re.S) if isinstance(answer, str) else None
    told = json.loads(m.group(0)) if m else {}
    cells = told.get('cellules')
    if not isinstance(cells, list) or not all(isinstance(c, dict) for c in cells):
        raise ValueError('no list of verdicts in the answer')
    json.dumps(told, ensure_ascii=False).encode('utf-8')      # a lone surrogate could not be recorded
    found = {str(c.get('id')): c for c in cells}
    got = {}
    for cid in texts:
        c = found.get(str(cid))
        if c is None or c.get('verdict') not in VERDICTS:
            raise ValueError(f'no verdict for the reading {cid}')
        text = c.get('texte_corrige') if c['verdict'] == 'corriger' else None
        if c['verdict'] == 'corriger' and not (isinstance(text, str) and text.strip()):
            raise ValueError(f'the reading {cid} is to correct and no text is given')
        motifs = c.get('motifs') or []
        if not isinstance(motifs, list) or not all(isinstance(x, dict) for x in motifs):
            raise ValueError(f'the grounds given for the reading {cid} are not a list')
        wrong = flaw(texts[cid], text, known) if text else None
        if wrong:
            raise ValueError(f'the corrected reading {cid} is not usable: {wrong}')
        got[cid] = {'verdict': c['verdict'], 'motifs': motifs, 'text': text}
    return got


class NotRebuilt(Exception):
    """The version to relay cannot be rebuilt: the relay meets the same obstacle and gives its verdict on it."""


class NoAnswer(Exception):
    """The reader answered, twice, nothing usable on this notebook."""


class Reviewer:
    def __init__(self, git, ask, ref):
        self.git, self.ask, self.ref = git, ask, ref     # git(*args) -> (rc, bytes); ask(system, user) -> text

    def notebook(self, base, head, path, now):
        """One notebook of a grain -> {reading: verdict}; {} when nothing of it would be relayed."""
        blobs = [self.git('show', f'{ref}:{p}') for ref, p in ((base, path), (self.ref, now), (head, path))]
        if any(rc for rc, _ in blobs):
            raise NotRebuilt('base, main or grain version not readable')
        merged, info = rb.merge_notebook(*(b for _, b in blobs))
        if merged is None:
            raise NotRebuilt(info['problem'])
        main_nb, new_nb = json.loads(blobs[1][1]), json.loads(merged)
        judged = to_judge(main_nb, new_nb)
        if not judged:
            return {}
        texts = {rb.key_of(new_nb['cells'][i]): rb.src(new_nb['cells'][i]) for i in judged}
        doc = document(main_nb, new_nb, set(judged))
        user = f'Carnet : {now}\nLectures à juger : {", ".join(texts)}\n\n{doc}'
        why = None
        for _ in range(2):
            try:
                return parse(self.ask(SYSTEM, user), texts, doc)
            except ValueError as e:      # json.JSONDecodeError included
                why = e
        raise NoAnswer(f'answer not usable twice: {why}')


def endpoint(port, timeout=1500):
    def ask(system, user):
        body = json.dumps({'model': MODEL, 'messages': [{'role': 'system', 'content': system},
                                                        {'role': 'user', 'content': user}]}).encode('utf-8')
        req = urllib.request.Request(f'http://127.0.0.1:{port}/v1/chat/completions', body,
                                     {'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            reply = json.load(r)
        try:
            return reply['choices'][0]['message']['content']
        except (KeyError, IndexError, TypeError):
            raise ValueError('the endpoint answered without a message') from None
    return ask


def review_path(state, gid):
    return os.path.join(state, 'review', f'{gid}.json')


def uncommitted(head):
    """The ledger writes `<commit>*` for a grain edited since that commit: nothing names what it holds."""
    return str(head or '').endswith('*')


def load_review(state, gid, head, partial=False):
    """The review of a grain made on this very head, or None. `partial`: also one that still has notebooks
    without an answer (`open`), which the landing does not accept."""
    if uncommitted(head):
        return None
    try:
        with open(review_path(state, gid), encoding='utf-8') as fh:
            rec = json.load(fh)
    except (OSError, ValueError):
        return None
    return rec if head and rec.get('head') == head and (partial or not rec.get('open')) else None


def review_grain(reviewer, state, gid, entry, resolve, again=False):
    """Review every notebook of a grain and record it -> one line for the log.

    Verdicts are filed under the grain's own path, which does not move when main renames the notebook. A
    notebook that cannot be rebuilt is named and left to the relay's own verdict. One the reader gave no
    usable answer on stays `open`: the review counts for nothing yet, what is read is not asked again."""
    if uncommitted(entry['head']):
        return f'{gid}: NOT REVIEWED - uncommitted edits in its worktree'
    before = {} if again else load_review(state, gid, entry['head'], partial=True) or {}
    files, skipped, open_ = dict(before.get('files') or {}), {}, {}
    for path in entry.get('files') or []:
        now = resolve(path)
        if path in files or not now or not now.endswith('.ipynb') or now.endswith('_en.ipynb'):
            continue
        try:
            files[path] = reviewer.notebook(entry['base'], entry['head'], path, now)
        except NotRebuilt as e:
            skipped[path] = str(e)
        except NoAnswer as e:
            open_[path] = str(e)
    rec = {'grain': gid, 'head': entry['head'], 'model': MODEL, 'attempts': int(before.get('attempts') or 0) + 1,
           'at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), 'files': files,
           'skipped': skipped, 'open': open_}
    dest = review_path(state, gid)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = f'{dest}.{os.getpid()}.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(rec, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, dest)
    vs = [c['verdict'] for f in files.values() for c in f.values()]
    line = f'{gid}: {len(vs)} reading(s), ' + ', '.join(f'{vs.count(v)} {v}' for v in VERDICTS)
    for name, some in (('not rebuilt', skipped), ('NO USABLE ANSWER', open_)):
        line += ''.join(f'; {name}: {p.rsplit("/", 1)[-1]} ({why[:200]})' for p, why in some.items())
    return line


def main(argv=None):
    import vibe_landing as landing     # the ledger, the queue of grains to land and the runtime clone
    ap = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    ap.add_argument('grain', nargs='*', help='default: every grain of a series campaign that waits for its PR')
    ap.add_argument('--port', type=int, default=8391)
    ap.add_argument('--parallel', type=int, default=2)
    ap.add_argument('--again', action='store_true', help='review anew what is already reviewed on its head')
    ap.add_argument('--ledger')
    a = ap.parse_args(argv)
    org = landing.Landing({'ledger': a.ledger} if a.ledger else None)
    state, runtime = org.cfg['relay_state'], org.cfg['runtime']
    with open(org.cfg['ledger'], encoding='utf-8-sig') as fh:
        grains = json.load(fh)['grains']
    todo = a.grain or [g for g, e in grains.items() if e.get('state') in landing.LANDABLE | {'HELD'}
                       and str(e.get('issue')) in landing.SERIES_ISSUES]
    # A finished grain enters the ledger only at the next `vibe_landing.py status`: say so instead of
    # counting it as "to review" and writing nothing.
    unknown = [g for g in todo if g not in grains]
    for g in unknown:
        print(f'{g}: NOT REVIEWED - not in the landing ledger, run `vibe_landing.py status` first', flush=True)
    todo = [g for g in todo if g in grains
            and (a.again or not load_review(state, g, grains[g].get('head')))]

    def git(*args):
        p = subprocess.run(['git', '-C', runtime, *args], capture_output=True)
        return p.returncode, p.stdout
    moves = rb.Moves(lambda *c: org.git(runtime, *c)[:2], landing.TARGET_REF)
    rev = Reviewer(git, endpoint(a.port), landing.TARGET_REF)
    print(f'{len(todo)} grain(s) to review', flush=True)
    failed = len(unknown)
    with cf.ThreadPoolExecutor(a.parallel) as pool:
        futs = {pool.submit(review_grain, rev, state, g, grains[g], lambda p: moves.resolve(p)[0], a.again): g
                for g in todo}
        for f in cf.as_completed(futs):
            try:
                print(f.result(), flush=True)
            except Exception as e:  # noqa: BLE001 - the endpoint is down or out of plan: no fault of the grain
                failed += 1
                print(f'{futs[f]}: NOT REVIEWED - {type(e).__name__}: {str(e)[:300]}', flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
