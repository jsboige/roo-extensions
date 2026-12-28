#!/usr/bin/env python3
"""Relay a finished Mistral Vibe grain into a CoursIA PR (lane myia-po-2025:CoursIA).

Default = dry-run: measures and validates, prints a review sheet, writes nothing to git.
--go  = commit on a fresh branch from origin/main in the reusable relay worktree, push, open PR.

Source of truth for the grain: %TEMP%/vibe-feeder-payload-<grain>.json (baseSha, targetPath,
worktree). The edited files are read from the grain worktree; they are re-based on origin/main
(vibe_rebase.py: a notebook moved since the base is followed to its current path, and merged cell by
cell when main changed it too), files held by an open PR are dropped, and every gate the CoursIA CI
runs on a relay is replayed locally before the PR exists.
"""
import argparse
import collections
import datetime as dt
import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vibe_rebase  # noqa: E402  (sibling module: the tests load this file by path)
import vibe_review  # noqa: E402

RUNTIME = 'D:/dev/CoursIA-vibe-runtime'
RELAY = 'D:/dev/CoursIA-vibe/_relay'
AUDIT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vibe_twin_audit.py')
# relay state (lock, sub-series sidecars): outside the scripts tree, gitignored (roo-extensions #5541)
STATE = os.environ.get('VIBE_RELAY_STATE') or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'outputs', 'vibe', 'relay')
LANE = 'myia-po-2025:CoursIA'
REPO = 'jsboige/CoursIA'
MOJIBAKE = ('Ã©', 'Ã¨', 'Ã ', 'â€™', 'â€œ', 'Ã§', 'Ãª', '\ufffd')


FETCH_TIMEOUT_S = 600     # a relay started by hand has no other bound than this one


_TOOLS = {}


def tool(path, cwd=RELAY):
    """A CoursIA script by the path this organ knows, resolved against the tree it runs in.

    CoursIA moves its tools into sub-directories by batches (#32982, first batch merged 25/12
    14:41Z): curriculum_qualification.py and twin_open_claims.py left scripts/notebook_tools/, the
    interpreter answered exit 2 "can't open file" and every relay of the day was refused with no
    reason in its log. A known path that is no longer there resolves to the ONE tracked file of
    the same name under scripts/. None or several: the path comes back unchanged, the call fails
    on its own and the line printed here names the cause. Without a checkout there is nothing to
    resolve against: the path comes back as written, unrecorded."""
    if not os.path.isdir(cwd):
        return path
    key = (cwd, path)
    if key not in _TOOLS:
        found = path
        if not os.path.exists(os.path.join(cwd, path)):
            name = os.path.basename(path)
            try:
                # Popen, not run(): this lookup is the resolver's own, not one of the relay's commands
                with subprocess.Popen(['git', 'ls-files', '--', f':(glob)scripts/**/{name}'], cwd=cwd,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                      encoding='utf-8', errors='replace') as ls:
                    listed = ls.communicate()[0]
            except OSError:
                listed = ''
            same = [l for l in listed.splitlines() if os.path.basename(l) == name]
            if len(same) == 1:
                found = same[0]
                print(f'tool moved: {path} -> {found}')
            else:
                print(f'TOOL NOT FOUND: {path} ({len(same)} tracked file(s) named {name} under scripts/)')
        _TOOLS[key] = found
    return _TOOLS[key]


def with_tools(args, cwd=RELAY):
    """The command of a Python tool, its script path resolved; any other command unchanged."""
    if not args or args[0] != sys.executable:
        return args
    return [tool(a, cwd) if re.fullmatch(r'scripts/[\w./-]+\.py', str(a)) else a for a in args]


def run(args, cwd=RELAY, check=True, inp=None, binary=False, timeout=None):
    args = with_tools(args, cwd)
    try:
        p = subprocess.run(args, cwd=cwd, input=inp, capture_output=True, timeout=timeout,
                           text=not binary, encoding=None if binary else 'utf-8',
                           errors=None if binary else 'replace')
    except subprocess.TimeoutExpired:
        raise SystemExit(f'FAIL {" ".join(args)}\nno end after {timeout} s') from None
    if check and p.returncode != 0:
        err = p.stderr if not binary else p.stderr.decode('utf-8', 'replace')
        raise SystemExit(f'FAIL {" ".join(args)}\n{err[-2000:]}')
    return p


def git(*a, cwd=RELAY, check=True, binary=False):
    if a[0] == 'fetch':
        # the clone is shared with the seat's other producers: two fetches of the same ref at the same moment, and
        # git refuses the second ("cannot lock ref ... is at X but expected Y") although the ref is now up to date
        for _ in range(4):
            p = run(['git', *a], cwd=cwd, check=False, timeout=FETCH_TIMEOUT_S)
            if p.returncode == 0 or 'cannot lock ref' not in p.stderr:
                break
            time.sleep(2)
        if check and p.returncode != 0:
            raise SystemExit(f'FAIL git {" ".join(a)}\n{p.stderr[-2000:]}')
        return p
    return run(['git', *a], cwd=cwd, check=check, binary=binary)


def publish_pr(branch, title, body_file):
    """Publish with a process-local credential selected by login, not the mutable active gh account."""
    login = os.environ.get('VIBE_GH_LOGIN', 'jsboige')
    token_result = subprocess.run(['gh', 'auth', 'token', '--hostname', 'github.com', '--user', login],
                                  capture_output=True, text=True, encoding='utf-8', errors='replace')
    token = token_result.stdout.strip()
    if token_result.returncode or not token:
        raise SystemExit(f'Cannot load GitHub credential for {login}; publication stopped')
    env = {**os.environ, 'GH_TOKEN': token, 'GIT_TERMINAL_PROMPT': '0', 'GH_PROMPT_DISABLED': '1'}
    identity = subprocess.run(['gh', 'api', 'user', '--jq', '.login'], env=env, capture_output=True,
                              text=True, encoding='utf-8', errors='replace')
    if identity.returncode or identity.stdout.strip() != login:
        raise SystemExit(f'GitHub credential identity does not match {login}; publication stopped')
    # Reset generic and host-specific helpers for this process only. The gh helper inherits GH_TOKEN.
    commands = [
        ['git', '-c', 'credential.helper=', '-c', 'credential.https://github.com.helper=',
         '-c', 'credential.https://github.com.helper=!gh auth git-credential',
         'push', '-q', '-u', 'origin', branch],
        ['gh', 'pr', 'create', '--repo', REPO, '--base', 'main', '--head', branch,
         '--title', title, '--body-file', body_file],
    ]
    for index, command in enumerate(commands):
        result = subprocess.run(command, cwd=RELAY, env=env, capture_output=True, text=True,
                                encoding='utf-8', errors='replace')
        if result.returncode:
            # Never include credentials or child output in the failure report.
            raise SystemExit(f'{"push" if index == 0 else "PR creation after push"} failed (exit {result.returncode})')
    return result


def blob(ref, path):
    p = git('show', f'{ref}:{path}', check=False, binary=True)
    return p.stdout if p.returncode == 0 else None


AGENTS = {'vibe': ('Mistral Vibe', 'vibe-relay'), 'copilot': ('GitHub Copilot CLI', 'copilot-relay')}


def load_payload(grain, payload_file=None):
    f = payload_file or os.path.join(os.environ['TEMP'], f'vibe-feeder-payload-{grain}.json')
    content = json.load(open(f, encoding='utf-8'))['content']
    base = re.search(r'^baseSha:\s*([0-9a-f]{40})', content, re.M).group(1)
    wt = re.search(r'^worktree:\s*(\S+)', content, re.M).group(1)
    block = re.search(r'^targetPath:\n((?:- .+\n)+)', content, re.M).group(1)
    targets = [l[2:].strip() for l in block.splitlines()]
    return base, wt, targets


def nb_cells(text):
    return json.loads(text)['cells']


def md_src(c):
    return ''.join(c['source']) if isinstance(c['source'], list) else c['source']


def _joined(c):
    """Code cell with every list-of-strings value joined (nbformat line-split undone)."""
    if isinstance(c, dict):
        return {k: _joined(v) for k, v in c.items()}
    if isinstance(c, list):
        # an empty list is the line-split form of "" (g61 2026-11-29: "text/plain": [] vs "")
        return ''.join(c) if all(isinstance(x, str) for x in c) else [_joined(x) for x in c]
    return c


def detect_indent(text):
    m = re.search(r'\n( +)"', text)
    return len(m.group(1)) if m else 1


def transplant(main_t, canon_main, canon_new):
    """Apply the canon_main -> canon_new line diff onto main's own bytes.

    main_t differs from canon_main only where main is not canonical (g9 2026-11-30:
    one empty list written over three lines in an output). A change whose lines do not
    map one-to-one onto main's lines would touch such a region: refused (None)."""
    a, b, c = (t.splitlines(keepends=True) for t in (main_t, canon_main, canon_new))
    m = {}
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == 'equal':
            m.update({j1 + k: i1 + k for k in range(i2 - i1)})
    out, pos = [], 0
    for tag, j1, j2, k1, k2 in difflib.SequenceMatcher(None, b, c, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        if j2 > j1:
            if any(j not in m for j in range(j1, j2)):
                return None
            s, e = m[j1], m[j2 - 1] + 1
            if e - s != j2 - j1:
                return None
        else:
            before = m.get(j1 - 1) if j1 > 0 else -1
            after = m.get(j1) if j1 < len(b) else len(a)
            if before is None or after is None or before + 1 != after:
                return None
            s = e = after
        if s < pos:
            return None
        out.extend(a[pos:s])
        out.extend(c[k1:k2])
        pos = e
    out.extend(a[pos:])
    res = ''.join(out)
    return res if json.loads(res) == json.loads(canon_new) else None


def validate(main_b, new_b):
    """Return (problems, info) for a markdown-only notebook edit."""
    probs, info = [], {}
    try:
        new_t = new_b.decode('utf-8')
    except UnicodeDecodeError as e:
        return [f'not strict UTF-8: {e}'], info
    main_t = main_b.decode('utf-8')
    try:
        new_nb, main_nb = json.loads(new_t), json.loads(main_t)
    except json.JSONDecodeError as e:
        return [f'invalid JSON: {e}'], info
    for k in ('metadata', 'nbformat', 'nbformat_minor'):
        if new_nb.get(k) != main_nb.get(k):
            probs.append(f'top-level {k} changed')
    code_m = [c for c in main_nb['cells'] if c['cell_type'] != 'markdown']
    code_n = [c for c in new_nb['cells'] if c['cell_type'] != 'markdown']
    # nbformat writers (papermill MCP) split multiline strings into line lists; a code
    # cell equal to main once joined is main's cell in another representation: keep
    # main's object so untouched code bytes stay identical (g59 2026-11-28, RL-10).
    if code_m != code_n and len(code_m) == len(code_n) and all(
            _joined(x) == _joined(y) for x, y in zip(code_m, code_n)):
        it = iter(code_m)
        new_nb['cells'] = [c if c['cell_type'] == 'markdown' else next(it) for c in new_nb['cells']]
        code_n = [c for c in new_nb['cells'] if c['cell_type'] != 'markdown']
        info['code_repr_restored'] = True
    if code_m != code_n:
        probs.append(f'code/raw cells changed ({len(code_m)} -> {len(code_n)}, or content/outputs/ids differ)')
    # Same for markdown: a papermill write re-orders keys ("id" before "source") on EVERY
    # cell; main may keep "id" last (RL-06c, g42 2026-11-30: 34 noise lines). An unchanged
    # cell takes main's object back; an edited one keeps main's key order.
    mmd = {c.get('id'): c for c in main_nb['cells'] if c['cell_type'] == 'markdown' and c.get('id')}
    for i, c in enumerate(new_nb['cells']):
        mc = mmd.get(c.get('id')) if c['cell_type'] == 'markdown' else None
        if mc is None or set(c) != set(mc):
            continue
        if md_src(c) == md_src(mc) and c.get('metadata') == mc.get('metadata') and c.get('attachments') == mc.get('attachments'):
            if c is not mc and c != mc or list(c) != list(mc):
                new_nb['cells'][i] = mc
                info['md_repr_restored'] = info.get('md_repr_restored', 0) + 1
        elif list(c) != list(mc):
            new_nb['cells'][i] = {k: c[k] for k in mc}
            info['md_repr_restored'] = info.get('md_repr_restored', 0) + 1
    # A string source is the agent's re-serialisation only if main does not already
    # hold that exact cell as a string (g29 2026-11-28: two string cells pre-existing
    # on main, shifted by the inserts, rejected a clean edit).
    str_m = collections.Counter(c.get('source') for c in main_nb['cells'] if isinstance(c.get('source'), str))
    for i, c in enumerate(new_nb['cells']):
        s = c.get('source')
        if isinstance(s, str) and str_m.get(s, 0) > 0:
            str_m[s] -= 1
        elif not isinstance(s, list):
            probs.append(f'cell {i}: source is not a list')
    # new markdown cells only: nbformat >= 4.5 cell id, Jupyter line split, sorted keys (nbformat writer)
    md_m0 = collections.Counter(md_src(c) for c in main_nb['cells'] if c['cell_type'] == 'markdown')
    want_ids = (main_nb.get('nbformat'), main_nb.get('nbformat_minor', 0)) >= (4, 5)
    used = {c.get('id') for c in new_nb['cells']}
    fixed = 0
    for i, c in enumerate(new_nb['cells']):
        if c['cell_type'] != 'markdown' or md_m0[md_src(c)] or not isinstance(c.get('source'), list):
            continue
        # shell-expansion damage: "$L=0$" through a PowerShell/bash double-quoted string becomes "=0$"
        txt = md_src(c).replace('\\$', '').replace('$$', '')
        # orphan "=0$" counts only OUTSIDE a math span (even number of $ before it): "$n = 3$" is fine
        orphan = any(txt[:m.start()].count('$') % 2 == 0
                     for m in re.finditer(r'(?<![\w$\\])[=<>]\s*-?\d[\d.,]*\s*\$', txt))
        if txt.count('$') % 2 or orphan:
            probs.append(f'cell {i}: unbalanced or orphan $ math (shell-expanded variable?) - '
                         f'{md_src(c)[:120]!r}')
        if want_ids and 'id' not in c:
            nid = uuid.uuid4().hex[:8]
            while nid in used:
                nid = uuid.uuid4().hex[:8]
            used.add(nid)
            c['id'] = nid
            fixed += 1
        lines = md_src(c).splitlines(keepends=True)
        if c['source'] != lines:
            c['source'] = lines
            fixed += 1
        mc = mmd.get(c.get('id'))
        order = list(mc) if mc is not None and set(mc) == set(c) else sorted(c)
        new_nb['cells'][i] = {k: c[k] for k in order}
    if fixed:
        info['new_cells_fixed'] = fixed
    for mk in MOJIBAKE:
        if new_t.count(mk) > main_t.count(mk):
            probs.append(f'mojibake marker {mk!r} increased {main_t.count(mk)} -> {new_t.count(mk)}')
    ind = detect_indent(main_t)
    # keep main's end-of-file convention: some notebooks on main have no trailing newline
    # (measured 28/11 on Search-02d / App-06: the ONLY byte that differed from canonical)
    eof = '\n' if main_t.endswith('\n') else ''
    reser = json.dumps(new_nb, indent=ind, ensure_ascii=False) + eof
    reser_main = json.dumps(main_nb, indent=ind, ensure_ascii=False) + eof
    if reser != new_t:
        if reser_main == main_t:
            # main is canonical for this style: re-serializing the edit keeps every
            # untouched cell byte-identical to main and fixes hand-inserted indentation
            info['normalized'] = True
            info['bytes'] = reser.encode('utf-8')
        else:
            spliced = transplant(main_t, reser_main, reser)
            if spliced is None:
                probs.append('serialization differs and main is not canonical - cannot normalize safely')
            else:
                # main keeps its own bytes outside the edited lines
                info['normalized'] = 'spliced'
                info['bytes'] = spliced.encode('utf-8')
    md_m = collections.Counter(md_src(c) for c in main_nb['cells'] if c['cell_type'] == 'markdown')
    md_n = collections.Counter(md_src(c) for c in new_nb['cells'] if c['cell_type'] == 'markdown')
    info['removed_md'] = sum((md_m - md_n).values())
    info['added_md'] = sum((md_n - md_m).values())
    # stacking: two consecutive markdown cells that both are new, right after a code cell
    stacked = 0
    cells = new_nb['cells']
    newset = md_n - md_m
    for i in range(1, len(cells) - 1):
        if (cells[i - 1]['cell_type'] == 'code' and cells[i]['cell_type'] == 'markdown'
                and cells[i + 1]['cell_type'] == 'markdown'
                and md_src(cells[i]) in newset and md_src(cells[i + 1]) in newset):
            stacked += 1
    info['stacked_new_after_code'] = stacked
    return probs, info


def outputs_text(nb):
    out = []
    for c in nb['cells']:
        out.append(md_src(c))
        for o in c.get('outputs', []) or []:
            if 'text' in o:
                out.append(''.join(o['text']) if isinstance(o['text'], list) else o['text'])
            for k, v in (o.get('data') or {}).items():
                if k.startswith('text/'):
                    out.append(''.join(v) if isinstance(v, list) else v)
    return '\n'.join(out)


NUM = re.compile(r'(?<![\w.])-?\d+(?:[.,]\d+)?(?![\w])')


def review_sheet(path, main_b, new_b):
    main_nb, new_nb = json.loads(main_b), json.loads(new_b)
    md_m = collections.Counter(md_src(c) for c in main_nb['cells'] if c['cell_type'] == 'markdown')
    corpus = outputs_text(main_nb)
    corpus_norm = corpus.replace(',', '.')
    lines = [f'### {path}']
    prev_code = None
    for i, c in enumerate(new_nb['cells']):
        if c['cell_type'] == 'code':
            prev_code = (i, c)
            continue
        s = md_src(c)
        if c['cell_type'] != 'markdown' or md_m.get(s, 0) > 0:
            continue
        anchor = f'after code cell {prev_code[0]}' if prev_code else 'no code before'
        nums = [n for n in NUM.findall(s) if len(n.strip('-')) > 1 or n not in '0123456789']
        unseen = sorted({n for n in nums if n not in corpus and n.replace(',', '.') not in corpus_norm})
        lines.append(f'- cell {i} ({anchor}) {len(s)} chars' + (f'  NUMBERS NOT IN NOTEBOOK: {unseen}' if unseen else ''))
        lines.append('    > ' + s[:700].replace('\n', '\n    > '))
        UNSEEN_TOTAL[path] = UNSEEN_TOTAL.get(path, 0) + len(unseen)
    return '\n'.join(lines)


UNSEEN_TOTAL = {}
# verdict of a notebook with nothing left to add: main already carries a reading at each edited place, or
# changed the code the reading was about. Read by vibe_landing.classify_relay as "nothing lost".
COVERED = 'every edited place already covered or changed on origin/main'


def md_table_defects(path, ref=None):
    """scan_md_table_syntax.py total for path in the relay worktree, or for ref:path via a temp copy."""
    target = path
    if ref:
        b = blob(ref, path)
        if b is None:
            return '?'
        fd, target = tempfile.mkstemp(suffix='-' + os.path.basename(path))
        os.write(fd, b)
        os.close(fd)
    p = run([sys.executable, 'scripts/notebook_tools/scan_md_table_syntax.py', target], check=False)
    if ref:
        os.remove(target)
    m = re.search(r'Total: (\d+)', p.stdout + p.stderr)
    return m.group(1) if m else '?'


def tool_json(args):
    p = run([sys.executable, *args], check=False)
    try:
        return json.loads(p.stdout), p
    except json.JSONDecodeError:
        return None, p


def leak_high(path):
    """HIGH solution-leak count of `path` as it stands in the relay worktree (None = unreadable)."""
    p = run([sys.executable, 'scripts/notebook_tools/detect_solution_leaks.py', '--scan', path], check=False)
    m = re.search(r'Results:\s*(\d+) HIGH', p.stdout)
    return int(m.group(1)) if m else None


def density(path):
    data, p = tool_json(['scripts/notebook_tools/pedagogy_density.py', '--json', '--paths', path])
    if data is None:
        return f'? ({p.stdout[-200:]}{p.stderr[-200:]})'
    for bucket in ('below_threshold', 'ok', 'exempt', 'unmeasured'):
        for r in data.get(bucket, []):
            if str(r.get('path', '')).replace('\\', '/') == path:
                return r
    return f'? (not in density report)'


GH_FILES_CAP = 100      # `gh pr list --json files` stops there without a word (11 open PRs on 2026-12-22)
GH_PR_LIMIT = 1000


def pr_paths(number, head):
    """Every path a PR touches, read from git: exact on any size (#33150: 168 files, gh listed 100; the REST
    listing itself stops at 3000). Renames count on both sides. Kept per head sha under STATE."""
    memo = os.path.join(STATE, 'pr-paths', f'{head}.json')
    if os.path.exists(memo):
        with open(memo, encoding='utf-8') as fh:
            return json.load(fh)
    git('fetch', '-q', '--no-tags', 'origin', f'pull/{number}/head')
    out = git('diff', '--name-only', '--no-renames', '-z', 'origin/main...FETCH_HEAD').stdout
    paths = [p for p in out.split('\0') if p]
    if len(paths) < GH_FILES_CAP:
        raise SystemExit(f'PR #{number}: git reads {len(paths)} files where gh listed {GH_FILES_CAP} - stop (fail-closed)')
    if git('rev-parse', 'FETCH_HEAD').stdout.strip() == head:
        os.makedirs(os.path.dirname(memo), exist_ok=True)
        with open(memo, 'w', encoding='utf-8') as fh:
            json.dump(paths, fh)
    return paths


def open_pr_files():
    env = dict(os.environ)
    p = subprocess.run(['gh', 'pr', 'list', '--repo', REPO, '--state', 'open', '--limit', str(GH_PR_LIMIT),
                        '--json', 'number,headRefOid,files'], capture_output=True, text=True, encoding='utf-8', env=env)
    if p.returncode != 0:
        raise SystemExit(f'FAIL gh pr list: {p.stderr[-500:]}')
    prs = json.loads(p.stdout)
    if len(prs) >= GH_PR_LIMIT:
        raise SystemExit(f'gh pr list returned {len(prs)} PRs, its limit: the list may be truncated - stop (fail-closed)')
    held = collections.defaultdict(list)
    for pr in prs:
        paths = [f['path'] for f in pr.get('files') or []]
        if len(paths) >= GH_FILES_CAP:
            paths = pr_paths(pr['number'], pr['headRefOid'])
        for path in paths:
            held[path].append(pr['number'])
    return held


_PINNED = None


def pinned_spec(path):
    """Name of the rust_conformance spec (at origin/main) that pins `path`, or None."""
    global _PINNED
    if _PINNED is None:
        _PINNED = {}
        d = 'scripts/notebook_tools/rust_conformance.d'
        names = git('ls-tree', '--name-only', 'origin/main', d + '/').stdout.split()
        for fn in names:
            if not fn.endswith('.yaml'):
                continue
            text = git('show', f'origin/main:{fn}').stdout
            for line in text.splitlines():
                m = re.match(r'\s*(?:python|csharp|rust):\s*(MyIA\.AI\.Notebooks/\S+\.ipynb)\s*$', line)
                if m:
                    _PINNED.setdefault(m.group(1), os.path.basename(fn))
        if not _PINNED:
            raise SystemExit('rust_conformance registry unreadable at origin/main - stop (fail-closed)')
    return _PINNED.get(path)


TWIN_REGISTRY = 'scripts/notebook_tools/twin_pairs.d'
_TWINS = None


def twin_pairs():
    """{slug: {'family': name, 'sides': [paths]}} of the twin registry at origin/main. The grain worktree carries
    the registry of its base: a pair moved since is registered there under paths nobody holds any more.

    Read at any depth: CoursIA#32023 files the pairs under their family and leaves three of the 615 at the root,
    enough to pass for a registry. Attestations (NNNN-date-lane.yaml) are not pairs."""
    global _TWINS
    if _TWINS is None:
        out = git('grep', '-E', r'^\s*(family|python|csharp|rust):', 'origin/main', '--',
                  f':(glob){TWIN_REGISTRY}/**/*.yaml',
                  f':(exclude,glob){TWIN_REGISTRY}/**/[0-9][0-9][0-9][0-9]-20[0-9][0-9]-*', check=False).stdout
        _TWINS = {}
        for line in out.splitlines():
            m = re.match(r'origin/main:.*/([^/:]+)\.yaml:\s*(family|python|csharp|rust):\s*(\S+)', line)
            if m and not m.group(1).startswith('_'):
                pair = _TWINS.setdefault(m.group(1), {'family': None, 'sides': []})
                if m.group(2) == 'family':
                    pair['family'] = m.group(3)
                else:
                    pair['sides'].append(m.group(3))
        if not _TWINS:
            raise SystemExit('twin registry unreadable at origin/main - stop (fail-closed)')
    return _TWINS


#: The registry holds about 500 pairs (CoursIA, 25/12): a PR touching more than this moves the registry.
MIGRATION_PAIRS = 25


def registry_migrations(held):
    """Open PRs that touch the registry of more than MIGRATION_PAIRS pairs: a change of layout, not work on a pair
    (CoursIA#32023 moves all of them). main keeps receiving attestations while such a PR is open and its author
    carries them over, so its registry files hold nothing; its notebooks still do."""
    touched = collections.defaultdict(set)
    for f, nums in held.items():
        if f.startswith(TWIN_REGISTRY + '/'):
            name = os.path.basename(f)
            slug = os.path.basename(os.path.dirname(f)) if re.match(r'\d{4}-20', name) else name
            for n in nums:
                touched[n].add(slug.removesuffix('.yaml'))
    return {n for n, slugs in touched.items() if len(slugs) > MIGRATION_PAIRS}


def twin_holds(path, held):
    """Open PRs that touch the twin pair of `path` (another of its twins or its attestation dir)."""
    prs, migrations = set(), registry_migrations(held)
    for slug, pair in twin_pairs().items():
        if path not in pair['sides']:
            continue
        for f, nums in held.items():
            if f in pair['sides'] and f != path:
                prs.update(nums)
            elif f.startswith(TWIN_REGISTRY + '/') and f'/{slug}/' in f:
                prs.update(set(nums) - migrations)
    return sorted(prs)


def twin_families(paths):
    """Families of the twin pairs that hold one of `paths`."""
    return sorted({p['family'] for p in twin_pairs().values() if p['family'] and set(p['sides']) & set(paths)})


def last_lane_grain():
    p = subprocess.run(['gh', 'pr', 'list', '--repo', REPO, '--state', 'merged', '--limit', '10',
                        '--search', f'"lane {LANE}"', '--json', 'number,body,mergedAt'],
                       capture_output=True, text=True, encoding='utf-8')
    prs = sorted(json.loads(p.stdout or '[]'), key=lambda x: x['mergedAt'], reverse=True)
    for pr in prs:
        m = re.match(r'Grain:\s*(DEEP|MED|LIGHT)/([a-z-]+)', pr['body'] or '')
        if m:
            return f'{m.group(1)}/{m.group(2)} #{pr["number"]}'
    return None


def genre_for(paths):
    kinds = set()
    for p in paths:
        if p.endswith('.ipynb'):
            low = p.lower()
            kinds.add('notebook-dotnet' if ('csharp' in low or 'fsharp' in low or '-cs' in low)
                      else 'notebook-lean' if 'lean' in low and 'python' not in low else 'notebook-python')
        else:
            kinds.add('docs')
    return sorted(kinds)[0] if len(kinds) == 1 else 'notebook-python'


def twin_ordinal_gate(base_sha, head_sha):
    """CI guard `Twin index collision gate (#23208)` replayed locally WITH the open-PR claims layer.

    The tool's OPEN-PR layer speaks only for `--head-pr`, among PRs that already exist: a branch without a
    PR is absent from the claims (measured 06/12: the layer returned 0 reason on the very head that CI
    refused). The attestations this head ADDS are therefore appended as the claims of a synthetic PR (0),
    and that PR is the one interrogated. Returns {'fail': bool, 'line': str, 'reasons': [...]}. An unreadable
    claims API does not fail the relay (CI keeps its base gate and says so too), but the line says the layer
    was NOT measured; a crashing or refusing collision tool fails it (nothing is declared green by a mute
    instrument)."""
    env = {**os.environ, 'PYTHONUTF8': '1'}
    c = subprocess.run(with_tools([sys.executable, '-X', 'utf8', 'scripts/notebook_tools/twin_open_claims.py',
                                   '--repo', REPO, '--json']), cwd=RELAY, capture_output=True, text=True, encoding='utf-8', errors='replace',
                       env=env)
    try:
        claims = json.loads(c.stdout).get('claims') or []
    except (ValueError, AttributeError):
        return {'fail': False, 'reasons': [],
                'line': f'NOT MEASURED (claims unreadable, rc={c.returncode}: {c.stderr.strip()[-200:]})'}
    own = []
    for line in git('diff', '--name-status', '--diff-filter=AR', base_sha, head_sha, '--',
                    'scripts/notebook_tools/twin_pairs.d').stdout.split('\n'):
        path = line.split('\t')[-1].strip()
        name = os.path.basename(path)
        if name.endswith('.yaml') and name[:4].isdigit():
            own.append({'pair': os.path.basename(os.path.dirname(path)), 'index': name[:4], 'path': path,
                        'pr': 0, 'status': 'added'})
    # The checker alone consumes this closed, private file; unique per invocation, never in the checkout.
    with tempfile.TemporaryDirectory(prefix='vibe-twin-claims-') as tmp:
        claims_path = os.path.join(tmp, 'claims.json')
        with open(claims_path, 'w', encoding='utf-8') as f:
            json.dump({'claims': claims + own}, f, ensure_ascii=False)
        g = subprocess.run(with_tools([sys.executable, '-X', 'utf8',
                                       'scripts/notebook_tools/check_twin_index_collisions.py',
                                       '--base', base_sha, '--head', head_sha, '--in-tree', '--gate', '--json',
                                       '--open-claims', claims_path, '--head-pr', '0']), cwd=RELAY, capture_output=True, text=True,
                           encoding='utf-8', errors='replace', env=env)
    try:
        data = json.loads(g.stdout)
    except ValueError:
        return {'fail': True, 'reasons': [],
                'line': f'UNREADABLE report (exit {g.returncode}: {g.stderr.strip()[-200:]})'}
    reasons = data.get('gate_reasons') or []
    return {'fail': bool(data.get('gate_fail')) or g.returncode != 0, 'reasons': reasons,
            'line': f"exit {g.returncode}, gate_fail={bool(data.get('gate_fail'))}, {len(reasons)} collision(s), "
                    f"{len(own)} attestation(s) added by this head, {len(claims)} open-PR claim(s) read"}


# The full fast lane is a hundred guards and several minutes. In a sub-series batch it runs once, on the series
# head, in @open; per grain only the guards a markdown relay has ever failed are replayed (92 replays read on
# 2026-12-22), so that the refused grain is the one that leaves the branch. A name CoursIA renames selects nothing
# here: @open still runs it.
GRAIN_GUARDS = ('twin-parity-guard', 'prose-counts', 'Split-reading ratchet (base vs PR)',
                'Rust conformance (grandeurs-pivots vs jumeaux)', 'No markdown content loss in changed notebooks',
                'No notebook plan loss in changed notebooks')


# Guards that read the pull request itself (its comments): the relay runs before the PR exists, they have no
# subject and exit 2 on the missing number. CI runs them on the opened PR.
NEEDS_A_PR = ('No local-path waiver bodies',)


def ci_guards(only=()):
    """The CI's own guards on the head of the relay worktree, all of them or `only` -> (run, failed names)."""
    # --base-sha as CI passes it: without it fast_lane drops every `--base {base_sha}` pair (the guard then
    # exits on a missing argument, or runs on its default) and skips the delta guards
    base = git('merge-base', 'origin/main', 'HEAD').stdout.strip()
    runs = [subprocess.run(with_tools([sys.executable, '-X', 'utf8', 'scripts/ci/fast_lane.py', '--dry-run',
                                       '--base-ref', 'origin/main', '--base-sha', base, '--head-sha', 'HEAD',
                                       '--repo', REPO, *(['--only', name] if name else [])]),
                           cwd=RELAY, capture_output=True, text=True, encoding='utf-8', errors='replace',
                           env={**os.environ, 'PYTHONUTF8': '1'}) for name in only or ('',)]
    codes, failed = [], []
    for r in runs:
        names = re.findall(r"check-run ['\"](.+?)['\"] -> failure", r.stdout or '')
        kept = [n for n in names if n not in NEEDS_A_PR]
        # exit 1 with that verdict line = a blocking guard failed; all of them needing a PR, nothing blocks
        only_pr = r.returncode == 1 and names and not kept and 'au moins un bloquant en echec' in r.stdout
        codes.append(0 if only_pr else abs(r.returncode))
        failed += kept
    fl = subprocess.CompletedProcess(runs[0].args, max(codes), '\n'.join(r.stdout or '' for r in runs),
                                     '\n'.join(r.stderr or '' for r in runs))
    return fl, failed


def review_line(rows):
    """The PR body's line on the second reading, over the notebooks that had one."""
    done = [r['review'] for r in rows if r.get('review')]
    if not done:
        return []
    n = {k: sum(d[k] for d in done) for k in ('read', 'corrected', 'refused', 'unread')}
    # No reviewer is named: a record may hold the bridge model's verdicts, then a later reader's corrections.
    return ['- Relecture avant ouverture, chaque lecture face au code et aux sorties : '
            f'{n["read"]} relue(s), {n["corrected"]} corrigée(s), '
            f'{n["refused"]} écartée(s)' + (f', {n["unread"]} non relue(s)' if n['unread'] else '') + '.']


def perimeter_line(treated, changed):
    """The PR body's file count. CoursIA's perimeter guard reads "N fichiers" against the whole diff, and a
    series also carries the twin attestations its grains wrote (#34714: 5 announced, 9 changed)."""
    extra = [p for p in changed if p not in treated]
    if not extra:
        return f'{len(changed)} fichier(s), chacun traité en entier une seule fois.'
    what = ('attestation(s) de parité jumelle'
            if all(p.startswith('scripts/notebook_tools/twin_pairs.d/') for p in extra) else 'autre(s)')
    return f'{len(changed)} fichier(s) : {len(treated)} traités en entier une seule fois et {len(extra)} {what}.'


CAMPAIGN_NAMES = {'table': 'md-table sweep', 'prose': 'prose-counts', 'density': 'density', 'other': 'campaign'}


def campaign_kind(issue, branch=''):
    """Campaign of a grain: md-table sweep (#15719, wt/mistral-table-*), prose-counts (#17636,
    wt/mistral-prose-*), density (#13410) or another one. The density wording on every non-table grain
    titled the #17636 prose-counts grains "densite pedagogique" (19/12)."""
    if branch.startswith('wt/mistral-table-') or str(issue) == '15719':
        return 'table'
    if branch.startswith('wt/mistral-prose-') or str(issue) == '17636':
        return 'prose'
    return 'density' if str(issue) == '13410' else 'other'


def campaign_text(kind, issue):
    return {
        'table': f'sweep des tableaux markdown cassés, organe `scripts/notebook_tools/scan_md_table_syntax.py`, '
                 f'campagne #{issue}',
        'prose': f'compteurs quantitatifs en prose (classe `artifact`), organe '
                 f'`scripts/notebook_tools/check_prose_quantitative_claims.py`, campagne #{issue}',
        'density': f'campagne densité pédagogique #{issue}',
    }.get(kind, f'campagne #{issue}')


def series_title(kind, issue, label, n_grains, n_files, summary=''):
    tail = f'{(" -- " + summary) if summary else ""}'
    return {
        'table': f'Fix(notebooks,#{issue}): sweep tables markdown {label} -- fournee de {n_grains} grains '
                 f'({n_files} fichiers){tail}',
        'prose': f'Docs(notebooks,#{issue}): prose-counts {label} -- fournee de {n_grains} grains ({n_files} fichiers){tail}',
        'density': f'Docs(notebooks,#{issue}): densite pedagogique {label} -- fournee par sous-serie ({n_files} carnets){tail}',
    }.get(kind, f'Docs(notebooks,#{issue}): fournee {label} -- {n_grains} grains Vibe ({n_files} fichiers){tail}')


def short_names(paths):
    """Title names: a notebook by its stem, a text file by its directory (README.md alone says nothing)."""
    return ', '.join(os.path.basename(p)[:-len('.ipynb')] if p.endswith('.ipynb') else
                     '/'.join(p.replace('\\', '/').split('/')[-2:]) for p in paths)


def numstat(text):
    """{path: (added, removed)} from `git diff --numstat` output."""
    out = {}
    for line in text.split('\n'):
        parts = line.split('\t')
        if len(parts) == 3 and parts[2].strip():
            out[parts[2].strip()] = (parts[0], parts[1])
    return out


def series_open(a):
    """Push the series branch and open ONE PR for the whole sub-series (#13410 contract, 2026-11-30: one PR =
    one sub-series, every notebook treated in full once). The grains were committed on that branch by
    `vibe_relay.py <grain> --series <label> --go`, each with its sidecar <STATE>/series-<label>/<grain>.json."""
    label = a.series
    agent_name, branch_prefix = AGENTS[a.agent]
    branch = f'wt/{branch_prefix}-series-{label}'
    git('fetch', '-q', 'origin', 'main')
    main_sha = git('rev-parse', 'origin/main').stdout.strip()
    if git('status', '--porcelain').stdout.strip():
        raise SystemExit(f'relay worktree {RELAY} is dirty - stop')
    if git('rev-parse', '--abbrev-ref', 'HEAD').stdout.strip() != branch:
        # a batch committed by an earlier pass (the landing organ reopens it after a crash or a gate): the
        # relay worktree was put back on origin/main since; the local series branch carries the commits
        if git('rev-parse', '--verify', '-q', branch, check=False).returncode != 0:
            raise SystemExit(f'relay worktree is not on {branch} and the branch does not exist - stop')
        git('checkout', '-q', branch)
    head = git('rev-parse', 'HEAD').stdout.strip()
    side_dir = os.path.join(STATE, f'series-{label}')
    sides = sorted((json.load(open(os.path.join(side_dir, f), encoding='utf-8'))
                    for f in os.listdir(side_dir) if f.endswith('.json')), key=lambda s: s['grain'])
    if not sides:
        raise SystemExit(f'no sidecar in {side_dir} - relay the grains with --series {label} first')
    for s in sides:
        if git('merge-base', '--is-ancestor', s['sha'], 'HEAD', check=False).returncode != 0:
            raise SystemExit(f'grain {s["grain"]} commit {s["sha"][:10]} is not on {branch} - stop')
    ns = git('diff', '--numstat', 'origin/main...HEAD').stdout.split('\n')
    diff_lines = sum(int(x) for l in ns if l.strip() for x in l.split('\t')[:2] if x.isdigit())
    print(f'series {label}: {len(sides)} grains, head {head[:10]}, {diff_lines} diff lines against origin/main')
    fl, failed = ci_guards()
    print(f'fast_lane --dry-run (CI guards, series head): exit {fl.returncode}; failures {failed}')
    cq = run([sys.executable, '-X', 'utf8', 'scripts/notebook_tools/curriculum_qualification.py',
              '--check'], check=False)
    print(f'curriculum qualification --check (series head): exit {cq.returncode}')
    # Ordinal claims of the OPEN PRs (#23208): the guard replays above judge base x head only, so two parallel
    # PRs taking the same attestation ordinal both pass here and collide in CI only (06/12: #30892 vs #30886
    # on ordinal 0073 of gametheory-15-cooperativegames -> red PR gate, one re-push).
    tg = twin_ordinal_gate(main_sha, head)
    print(f"twin index collision gate + open-PR claims: {tg['line']}")
    if fl.returncode != 0 or cq.returncode != 0 or tg['fail']:
        print((fl.stdout + fl.stderr + cq.stdout)[-1800:])
        for r in tg['reasons'][:6]:
            print(f"  ordinal {r.get('index')} of {r.get('pair')} ({r.get('kind')}): "
                  f"{', '.join(r.get('names') or [])}")
            print(f"    {r.get('gist')}")
        print(f'SERIES GATE FAIL: {branch} kept local and unpushed (head {head[:10]})')
        return 4
    if not a.go:
        print('DRY-RUN: the series head passes every guard; re-run with --go to push it and open the PR')
        return 0
    paths = [r['path'] for s in sides for r in s['rows']]
    prev = a.prev or last_lane_grain() or 'MED/notebook-python #16706'
    genre = a.genre or genre_for(paths)
    kind = campaign_kind(a.issue)
    per_file = numstat(git('diff', '--numstat', 'origin/main...HEAD').stdout)
    if kind == 'density':
        table_rows = [
            '| carnet | grain | densité avant | densité après | lectures ajoutées | cellules retirées |',
            '|---|---|---|---|---|---|',
            *[f'| `{r["path"]}` | `{s["grain"]}` | {r["before"]} | {r["after"]} | {r["added"]} | {r["removed"]} |'
              for s in sides for r in s['rows']], '',
            'Le seuil 1 200 est un repère de mesure, pas une cible.']
        form = (f'C\'est la forme de livraison du contrat de campagne #{a.issue} (30/11 : une PR = une sous-série).')
    else:
        table_rows = [
            '| fichier | grain | lignes ajoutées | lignes retirées |', '|---|---|---|---|',
            *[f'| `{r["path"]}` | `{s["grain"]}` | {per_file.get(r["path"], ("?", "?"))[0]} | '
              f'{per_file.get(r["path"], ("?", "?"))[1]} |' for s in sides for r in s['rows']]]
        form = (f'Campagne : {campaign_text(kind, a.issue)}. Les grains sont groupés par famille parce qu\'une PR de '
                'moins de 20 lignes de diff n\'ouvre pas seule (règle CoursIA §A bis, décision user du 03/11).')
    grains = [f'- `{s["grain"]}` : base `{s["base"][:10]}`, commit `{s["sha"][:10]}`' for s in sides]
    dropped = [d for s in sides for d in s['dropped']]
    leaks = {k: v for s in sides for k, v in s['leaks'].items()}
    title = series_title(kind, a.issue, label, len(sides), len(paths), a.summary)
    body = '\n'.join([
        f'Grain: {a.tier}/{genre} — lane {LANE} — prev: {prev}',
        '',
        f'Part of #{a.issue}',
        '',
        '## Ce que fait cette PR',
        '',
        f'Fournée par sous-série : un seul relais de {len(sides)} grains {agent_name} de la sous-série `{label}` — '
        f'{perimeter_line(paths, list(per_file))} {form} Édition **markdown seule** : '
        'cellules de code, sorties, `execution_count`, identifiants et métadonnées sont identiques à `origin/main` '
        '(contrôle structurel au relais). Aucune ré-exécution.',
        '',
        *table_rows,
        '',
        '## Grains relayés',
        '',
        *grains,
        *(['', '## Cibles non relayées', '', *dropped] if dropped else []),
        '',
        '## Contrôles rejoués au relais (outils à `origin/main`)',
        '',
        '- JSON valide, UTF-8 strict, aucun marqueur de mojibake ajouté, `source` en liste partout.',
        '- `check_split_reading_cells.py` : 0 constat ; ' + (
            '`detect_solution_leaks.py --check` : exit 0.' if not leaks else
            '`detect_solution_leaks.py` : aucun constat HIGH ajouté par ces grains ; constat(s) déjà présent(s) '
            'sur `origin/main` et inchangé(s) en nombre : '
            + ', '.join(f'`{k}` ({v})' for k, v in sorted(leaks.items())) + '.'),
        *(['- Chiffres des lectures confrontés aux sorties commitées du carnet (feuille de revue du relais, '
           'grain par grain).'] if kind == 'density' else []),
        *review_line([r for s in sides for r in s['rows']]),
        '- `scripts/ci/fast_lane.py --dry-run` sur la tête poussée : aucun garde bloquant en échec.',
        '- `curriculum_qualification.py --check` sur la tête poussée : exit 0.',
        '',
        f'Base `origin/main` `{main_sha[:10]}`, tête `{head[:10]}`.',
        '',
        f'Part of #{a.issue}',
        '',
        '🤖 Generated with [Claude Code](https://claude.com/claude-code)',
    ])
    bf = os.path.join(tempfile.gettempdir(), f'relay-body-series-{label}.md')
    open(bf, 'w', encoding='utf-8').write(body)
    vt = run([sys.executable, 'scripts/ci/variation_tag_required.py', '--body-file', bf], check=False)
    print(f'variation_tag_required: exit {vt.returncode} {vt.stdout.strip()[-300:]}')
    if vt.returncode != 0:
        raise SystemExit('Grain tag rejected - fix body before PR')
    pr = publish_pr(branch, title, bf)
    url = pr.stdout.strip().splitlines()[-1]
    num = url.rstrip('/').split('/')[-1]
    print(f'PR {url}')
    per = run([sys.executable, 'scripts/check_pr_perimeter.py', num, '--scan-thread'], check=False)
    print(f'perimeter: exit {per.returncode} {per.stdout.strip()[-300:]}')
    git('checkout', '-q', '--detach', 'origin/main')
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('grain')
    ap.add_argument('--go', action='store_true', help='commit, push and open the PR')
    ap.add_argument('--tier', default='MED')
    ap.add_argument('--genre')
    ap.add_argument('--prev', help='e.g. "MED/docs #28603" (default: last merged grain of the lane)')
    ap.add_argument('--issue', default='13410')
    ap.add_argument('--exclude', nargs='*', default=[])
    ap.add_argument('--exclude-note', default='',
                    help='reason recorded in the PR body / sidecar for --exclude targets '
                         '(default: "excluded by --exclude")')
    ap.add_argument('--summary', default='', help='short title suffix')
    ap.add_argument('--payload-file', help='payload JSON {"content": ...} (default: %%TEMP%%/vibe-feeder-payload-<grain>.json)')
    ap.add_argument('--agent', choices=sorted(AGENTS), default='vibe')
    ap.add_argument('--allow-small', action='store_true',
                    help='relay under 20 diff lines (grouped batch payload only, §A bis)')
    ap.add_argument('--allow-unseen-numbers', action='store_true',
                    help='do not gate on numbers absent from the notebook corpus (manual review done)')
    ap.add_argument('--reviewed', action='store_true',
                    help='leave out any notebook without a second reading (vibe_review.py) of the grain head')
    ap.add_argument('--series', help='sub-series label (#13410 contract, 2026-11-30: one PR = one sub-series). '
                                     'With a grain: commit it on the series branch, no push, no PR. '
                                     'With grain "@open": push the series branch and open the sub-series PR')
    a = ap.parse_args()
    agent_name, branch_prefix = AGENTS[a.agent]
    if a.grain == '@open':
        return series_open(a)

    base, wt, targets = load_payload(a.grain, a.payload_file)
    print(f'grain {a.grain} base {base[:10]} wt {wt}\ntargets: {targets}')
    git('fetch', '-q', 'origin', 'main')
    main_sha = git('rev-parse', 'origin/main').stdout.strip()
    st = git('status', '--porcelain', cwd=wt).stdout
    head = git('log', '-1', '--format=%h %s', cwd=wt).stdout.strip()
    print(f'grain HEAD: {head}\ngrain status:\n{st}')
    # md-table sweep grains (wt/mistral-table-*) belong to #15719, not the density campaign:
    # g31 went out as "densite pedagogique #13410" and had to be relabelled by hand (30/11).
    kind = campaign_kind(a.issue, git('rev-parse', '--abbrev-ref', 'HEAD', cwd=wt).stdout.strip())
    table_sweep = kind == 'table'
    if a.issue == '13410' and kind in ('table', 'prose'):
        a.issue = {'table': '15719', 'prose': '17636'}[kind]
    print(f'campaign: {CAMPAIGN_NAMES[kind]} #{a.issue}')
    review = vibe_review.load_review(STATE, a.grain, git('rev-parse', 'HEAD', cwd=wt).stdout.strip())
    if review:
        print(f'second reading of {review["at"]} by {review["model"]} on this head')

    # A grain branch that already merged origin/main (conflict resolved in the grain,
    # g52 2026-11-30) carries main's commits up to that merge: its own change is
    # merge-base..HEAD. Keeping the payload base would count main's commits as the
    # grain's and report false 3-way conflicts (3D-03) or an empty commit (03b).
    mb_main = git('merge-base', 'HEAD', 'origin/main', cwd=wt).stdout.strip()
    if mb_main and mb_main != base and git('merge-base', '--is-ancestor', base, mb_main,
                                           cwd=wt, check=False).returncode == 0:
        print(f'grain merged origin/main: 3-way base {base[:10]} -> merge-base {mb_main[:10]}')
        base = mb_main

    # A queue target can carry a stale path (directory renamed on main since the
    # scan: Argument_Analysis -> ArgumentAnalysis, g166 2026-11-28). Vibe finds and
    # edits the real file; resolve the stale target to the one changed file of the
    # grain with the same basename - never widen the perimeter beyond that.
    # The payload base predates the rename, so a resolved path has no blob there:
    # its 3-way base is the grain's merge-base with origin/main (never "no base",
    # which would overwrite main's newer commits with the grain's copy).
    changed = set(git('diff', '--name-only', base, 'HEAD', cwd=wt).stdout.split())
    changed |= {l[3:].strip() for l in st.splitlines() if l[3:].strip()}
    stale_base = {}
    resolved = []
    for path in targets:
        if not os.path.exists(os.path.join(wt, path)):
            live = [c for c in changed if os.path.exists(os.path.join(wt, c))]
            same = [c for c in live if os.path.basename(c) == os.path.basename(path)]
            if not same:
                # Renames also re-pad numbers and re-case words (Planners-5-Heuristics-Csharp
                # -> Planners-05-Heuristics-CSharp, g167): same directory, same key once
                # lowercased and with leading zeros dropped - still exactly one candidate.
                key = lambda p: re.sub(r'\d+', lambda m: str(int(m.group())), os.path.basename(p).lower())
                same = [c for c in live if key(c) == key(path)
                        and os.path.basename(os.path.dirname(c)) == os.path.basename(os.path.dirname(path))]
            if len(same) == 1:
                mb = git('merge-base', 'HEAD', 'origin/main', cwd=wt).stdout.strip()
                print(f'stale target {path} -> resolved to {same[0]} (same basename, changed by the grain; 3-way base {mb[:10]})')
                path = same[0]
                stale_base[path] = mb
        if path not in resolved:
            resolved.append(path)
    targets = resolved

    held = open_pr_files()
    moves = vibe_rebase.Moves(lambda *c: (lambda r: (r.returncode, r.stdout))(git(*c, check=False)))
    keep, report = {}, []
    for src in targets:
        # `src` is where the grain edited the file, `path` where origin/main keeps it today (22/12: 64 files
        # of 47 finished grains had moved and were dropped as "gone from origin/main")
        path, moved_by = moves.resolve(src)
        if path is None:
            report.append((src, 'deleted from origin/main (no rename recorded) - skip'))
            continue
        if src in a.exclude or path in a.exclude:
            report.append((path, a.exclude_note or 'excluded by --exclude'))
            continue
        fp = os.path.join(wt, src)
        if not os.path.exists(fp):
            report.append((path, 'missing in grain worktree'))
            continue
        if path in keep:
            report.append((src, f'INVALID: two targets of the grain are now the same file {path}'))
            continue
        left = unplaced = 0
        if moved_by:
            report.append((path, f'moved on origin/main from {src} ({", ".join(c[:10] for c in moved_by)})'))
        new_b = open(fp, 'rb').read()
        base_b, main_b = blob(stale_base.get(src, base), src), blob('origin/main', path)
        # papermill writes CRLF on Windows while git stores LF: without this, every line
        # differs and merge-file reports a conflict on a clean merge (g30, 30/11).
        if b'\r\n' in new_b and base_b is not None and b'\r\n' not in base_b:
            new_b = new_b.replace(b'\r\n', b'\n')
        if (review or a.reviewed) and path.endswith('.ipynb'):
            # the review read the commit, the relay takes the file: they must be the same notebook
            done = git('show', f'HEAD:{src}', cwd=wt, check=False, binary=True)
            if done.returncode or done.stdout.replace(b'\r\n', b'\n') != new_b.replace(b'\r\n', b'\n'):
                report.append((path, 'edited since the commit the second reading is made on - skip'))
                continue
        if main_b is None:
            report.append((path, 'unreadable at origin/main - skip'))
            continue
        if base_b is not None and new_b == base_b:
            report.append((path, 'unchanged by Vibe'))
            continue
        if base_b is not None and base_b != main_b and path.endswith('.ipynb'):
            # cell by cell: a line merge conflicts as soon as both sides insert at the same place, and
            # one such place dropped every other reading of the notebook
            merged, mi = vibe_rebase.merge_notebook(base_b, main_b, new_b)
            if merged is None:
                report.append((path, f'INVALID: {mi["problem"]}'))
                continue
            unplaced = mi['unplaced']
            left = mi['main_wins'] + mi['code_changed'] + unplaced
            if not mi['added'] + mi['edited'] + mi['removed']:
                report.append((path, f'{unplaced} reading(s) without a place on origin/main ({mi})' if unplaced
                               else f'{COVERED} ({mi})' if left else 'unchanged by Vibe'))
                continue
            new_b = merged
            report.append((path, f'origin/main moved: merged cell by cell ({mi})'))
        elif base_b is not None and base_b != main_b:
            with tempfile.TemporaryDirectory() as td:
                fo, fb, ft = (os.path.join(td, n) for n in ('ours', 'base', 'theirs'))
                for f, b in ((fo, main_b), (fb, base_b), (ft, new_b)):
                    open(f, 'wb').write(b)
                m = run(['git', 'merge-file', '-p', fo, fb, ft], check=False, binary=True)
                if m.returncode != 0:
                    report.append((path, 'origin/main moved and 3-way merge conflicts - skip'))
                    continue
                new_b = m.stdout
                report.append((path, 'origin/main moved: 3-way merged cleanly'))
        judged = ((review or {}).get('files') or {}).get(src)       # filed under the grain's path: main's may move
        reading = None
        if judged is not None and path.endswith('.ipynb'):
            new_b, reading = vibe_rebase.apply_review(main_b, new_b, judged)
            if new_b is None:
                report.append((path, f'INVALID: {reading["problem"]}'))
                continue
            report.append((path, f'second reading applied ({reading})'))
            if vibe_review.shown_cells(new_b) == vibe_review.shown_cells(main_b):
                report.append((path, f"nothing left after the second reading ({{'unplaced': {unplaced}}}) - skip"))
                continue
        if path in held:
            report.append((path, f'held by open PR {held[path]} - skip'))
            continue
        # Derived translations are parked behind the translation guard (#10332, hold #10038):
        # a density edit on *_en.ipynb fails CI and is overwritten at the next derivation (#29414).
        if path.endswith('_en.ipynb'):
            report.append((path, 'derived translation (_en) parked by #10332 - skip; densify the FR source'))
            continue
        # Twin pair already attested by an open PR (28/11, rlpt-00 #29221/#29224): each PR
        # attests the other twin's OLD content, so the second one to merge turns parity red
        # (measured: base=OK head=DRIFT). Hold the file until that PR merges.
        tw = twin_holds(path, held)
        if tw:
            report.append((path, f'twin pair held by open PR {tw} - hold until it merges'))
            continue
        # rust_conformance specs pin cell indices of the python, csharp AND rust twins, while the
        # CI guard only triggers on -Rust paths (30/11, g50-search-5 Search-12 csharp): a cell
        # insert or removal there turns main red after merge. In-place edits stay allowed.
        spec = pinned_spec(path)
        if spec:
            try:
                n_main, n_new = len(json.loads(main_b)['cells']), len(json.loads(new_b)['cells'])
            except (ValueError, KeyError):
                n_main = n_new = None
            if n_main != n_new:
                report.append((path, f'pinned by rust_conformance {spec}: cell count {n_main} -> {n_new} '
                                     f'shifts the pins - skip (keep in-place edits only)'))
                continue
        # validate() parses notebook JSON: a README.md target always came back
        # 'invalid JSON' and was silently left out of the PR (g31 30/11: 44 of 61
        # md-table fixes dropped). Text targets only need to stay strict UTF-8.
        if path.endswith('.ipynb'):
            probs, info = validate(main_b, new_b)
        else:
            probs, info = [], {}
            try:
                new_b.decode('utf-8')
            except UnicodeDecodeError as e:
                probs = [f'not strict UTF-8: {e}']
        if probs:
            report.append((path, f'INVALID: {probs}'))
            continue
        if (review or a.reviewed) and judged is None and path.endswith('.ipynb'):
            why = ((review.get('skipped') or {}).get(src) or 'not in the review') if review else 'no review of this head'
            report.append((path, f'without a second reading ({why}) - skip'))
            continue
        new_b = info.pop('bytes', new_b)
        if left:
            info['left_to_main'] = left
        if unplaced:
            info['unplaced'] = unplaced
        if reading:
            info['review'] = reading
        keep[path] = (main_b, new_b, info)
        report.append((path, f'OK {info}'))
    print('\n== per-file verdict')
    for p, v in report:
        print(f'  {p}: {v}')
    if not keep:
        print('NOTHING_TO_RELAY')
        return 3

    # measure on the relay worktree, at origin/main -- or on the series branch: one commit per grain there,
    # and ONE PR for the whole sub-series (contract #13410, 2026-11-30: single-notebook PRs are not approved).
    if git('status', '--porcelain').stdout.strip():
        raise SystemExit(f'relay worktree {RELAY} is dirty - stop')
    series_br = f'wt/{branch_prefix}-series-{a.series}' if a.series else None
    if series_br:
        if git('rev-parse', '--verify', '-q', series_br, check=False).returncode == 0:
            git('checkout', '-q', series_br)
        else:
            git('checkout', '-q', '-b', series_br, main_sha)
        print(f'series branch {series_br} at {git("rev-parse", "--short", "HEAD").stdout.strip()}')
    else:
        git('checkout', '-q', '--detach', main_sha)
    before = {p: density(p) for p in keep}
    # same delta as CI solution-leak-guard.yml (head vs base): a HIGH already on origin/main is
    # not the grain's; the gate fails only if the grain adds one (or the count is unreadable)
    base_leaks = {p: leak_high(p) for p in keep}
    for p, (mb, nb, _) in keep.items():
        open(os.path.join(RELAY, p), 'wb').write(nb)
    after = {p: density(p) for p in keep}
    gate_fail = []
    for p in keep:
        if not p.endswith('.ipynb'):
            # split readings, solution leaks and control chars in cells are notebook gates;
            # a text target (README.md, g31) has no cells - its md-table scan is the grain's own.
            keep[p][2]['notebook_gates'] = 'n/a (text file)'
            continue
        sr, srp = tool_json(['scripts/notebook_tools/check_split_reading_cells.py', '--json', p])
        n_split = (len(sr) if isinstance(sr, list) else sr.get('count', len(sr.get('findings', []))) if isinstance(sr, dict) else '?')
        head_leak, base_leak = leak_high(p), base_leaks[p]
        keep[p][2]['split_findings'] = n_split
        keep[p][2]['leaks_high'] = f'{base_leak}->{head_leak}'
        leak_bad = head_leak is None or base_leak is None or head_leak > base_leak
        # control-chars-in-cells-guard (CoursIA #18048), same rule: an added/modified cell source
        # carrying U+0007/8/B/C ("\alpha" written through an escape-interpreting tool, g28 28/11)
        base_srcs = {md_src(c) for c in nb_cells(mb)}
        ctrl = [i for i, c in enumerate(nb_cells(nb))
                if md_src(c) not in base_srcs and any(ch in md_src(c) for ch in '\x07\x08\x0b\x0c')]
        keep[p][2]['control_chars_cells'] = ctrl
        if n_split not in (0, '0') or leak_bad or ctrl:
            gate_fail.append(p)
    print('\n== measures (relay worktree, tools at origin/main)')
    for p in keep:
        b, af = before[p], after[p]
        bd = b.get('density') if isinstance(b, dict) else b
        ad = af.get('density') if isinstance(af, dict) else af
        print(f'  {p}: density {bd} -> {ad} | {keep[p][2]}')
    print('\n== review sheet (new markdown cells; check every number against the cited output)')
    for p, (mb, nb, _) in keep.items():
        if p.endswith('.ipynb'):
            print(review_sheet(p, mb, nb))
    unseen = {p: n for p, n in UNSEEN_TOTAL.items() if n}
    if unseen and not a.allow_unseen_numbers:
        print(f'\nFABRICATION GATE: numbers absent from the notebook corpus in {unseen} '
              '(review the sheet; re-run with --allow-unseen-numbers once each is justified)')
        gate_fail.extend(p for p in unseen if p not in gate_fail)
    # CoursIA §A bis (user decision 03/11, Q162 b): under 20 diff lines a PR does not open alone,
    # it joins its series' batch. Measured on what is actually relayed (held targets already
    # dropped), not on the raw grain (g26-probas-3 05/12: 9+/1- reached --go before a manual stop).
    ns = git('diff', '--numstat', '--', *keep).stdout.split('\n')
    per_file = numstat('\n'.join(ns))
    diff_lines = sum(int(x) for l in ns if l.strip() for x in l.split('\t')[:2] if x.isdigit())
    print(f'\n== relayed diff: {diff_lines} lines')
    if diff_lines < 20 and not a.allow_small:
        print(f'SMALL-DIFF GATE (§A bis): {diff_lines} < 20 lines - hold the grain for its series batch '
              '(re-run with --allow-small for a grouped payload)')
        gate_fail.append(f'small-diff:{diff_lines}')
    if gate_fail:
        print(f'\nGATE FAIL (split readings or leaks): {gate_fail}')
    if not a.go or gate_fail:
        for p in keep:
            git('checkout', '-q', '--', p)
        print('\nDRY-RUN: relay worktree restored to origin/main' if not gate_fail else 'stopped on gate failure')
        return 0 if not gate_fail else 4

    # twin parity: re-attest pairs whose content the edit moved
    families = twin_families(keep)
    intro = []
    for fam in families:
        tp = run([sys.executable, 'scripts/notebook_tools/check_twin_parity.py', '--check', '--per-pair',
                  '--base', 'origin/main', '--family', fam], check=False)
        # statuses carry a hyphen ([DRIFT-INTRO]); \w+ alone missed every one of them (CoursIA #29006)
        for st_, name in re.findall(r'^\[([\w-]+)\] (.+?) \(', tp.stdout, re.M):
            if 'INTRO' in st_.upper():
                intro.append(name)
        print(f'twin parity {fam}: {tp.stdout.strip().splitlines()[-1] if tp.stdout.strip() else tp.stderr[-300:]}')
    for name in intro:
        run([sys.executable, 'scripts/notebook_tools/check_twin_parity.py', '--update', '--pair', name, '--by', LANE])
    for fam in families if intro else []:
        tp = run([sys.executable, 'scripts/notebook_tools/check_twin_parity.py', '--check', '--per-pair',
                  '--base', 'origin/main', '--family', fam], check=False)
        last = tp.stdout.strip().splitlines()[-1] if tp.stdout.strip() else ''
        print(f'twin parity {fam} after update: {last}')
        if 'INTRO=0' not in last:
            raise SystemExit('twin parity still drifting after update - stop before commit')
    if intro:
        print(f'twin pairs re-attested: {intro}')

    stamp = dt.datetime.utcnow().strftime('%Y%m%d%H%M')
    prev_head = git('rev-parse', 'HEAD').stdout.strip()
    branch = series_br or f'wt/{branch_prefix}-{a.grain}-{stamp}'
    if not series_br:
        git('checkout', '-q', '-b', branch)
    git('add', '-A')
    names = short_names(keep)
    title = {
        'table': f'Fix(notebooks,#{a.issue}): sweep tables markdown {a.grain} -- {names}',
        'prose': f'Docs(notebooks,#{a.issue}): prose-counts {a.grain} -- {names}',
        'density': f'Docs(notebooks,#{a.issue}): densite pedagogique {names}{(" -- " + a.summary) if a.summary else ""}',
        'other': f'Docs(notebooks,#{a.issue}): relais Vibe {a.grain} -- {names}',
    }[kind]
    msg = (f'{title}\n\nRelais du grain {agent_name} {a.grain} (lane {LANE}).\n'
           f'Markdown seul : cellules de code, sorties et metadonnees inchangees.\n\n'
           f'Part of #{a.issue}\n\nLane: {LANE}\nCo-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>\n')
    if series_br:
        msg = msg.replace(f'Relais du grain {agent_name} {a.grain} (lane {LANE}).',
                          f'Relais du grain {agent_name} {a.grain} (lane {LANE}), fournee par sous-serie {a.series}.')
    run(['git', 'commit', '-q', '-F', '-'], inp=msg)
    sha = git('rev-parse', 'HEAD').stdout.strip()
    # the CI's own guards, replayed locally before any push: a red PR costs a CI slot and a review
    def guards():
        fl, failed = ci_guards(GRAIN_GUARDS if series_br else ())
        print(f'fast_lane --dry-run (CI guards): exit {fl.returncode}; failures {failed}')
        return fl, failed
    fl, failed = guards()
    if fl.returncode != 0 and failed == ['twin-parity-guard']:
        # Reading cells land on one twin only, so the guard reports DRIFT_INTRODUCED and
        # names its own remedy: a rebaseline of the pair's attestation (applied by hand
        # on six relay branches, 2026-11-28). Re-attest exactly the pairs it names, accept
        # attestation files as the only change, then replay every guard.
        tp = run([sys.executable, '-X', 'utf8', 'scripts/translation/check_twin_parity_changed.py',
                  '--diff', 'origin/main...HEAD'], check=False)
        kos = re.findall(r'^\s*\[KO\] (.+?) \([^)]*\) : (\S+)', tp.stdout, re.M)
        if kos and all(v == 'DRIFT_INTRODUCED' for _, v in kos):
            refused = []
            audited = []
            for pair, _ in kos:
                up = run([sys.executable, '-X', 'utf8', 'scripts/notebook_tools/check_twin_parity.py',
                          '--update', '--pair', pair, '--by', LANE], check=False)
                print(f'twin re-attest {pair!r}: exit {up.returncode}')
                if up.returncode != 0:
                    refused.append((pair, ((up.stdout or '') + (up.stderr or ''))))
            if refused:
                # #22267: an asymmetric variation (one twin moved, the other did not) is not
                # presumed re-stampable -- the registry asks for a first-hand reading, then
                # `--reason ... --audit-kind manual`. Measure it instead of asserting it:
                # a markdown-only edit keeps every non-markdown cell (source + outputs)
                # identical to origin/main. If the audit cannot say that, nothing is
                # attested and the branch stays local (the CI GATE FAIL path below).
                nbs = [p for p in keep if p.endswith('.ipynb')]
                au = run([sys.executable, '-I', AUDIT, *nbs], check=False)
                tail = (au.stdout.strip().splitlines() or ['(vide)'])[-1]
                print(f'twin audit (#22267, {len(nbs)} carnet(s)): exit {au.returncode} :: {tail}')
                if au.returncode == 0:
                    reason = ('Relais de lectures markdown sur un seul jumeau ; base certifiee OK '
                              'par l\'organe, delta mesure = markdown seul ; cellules non-markdown '
                              '(source + sorties) identiques a origin/main ; autre jumeau intact.')
                    for pair, msg in refused:
                        up = run([sys.executable, '-X', 'utf8',
                                  'scripts/notebook_tools/check_twin_parity.py',
                                  '--update', '--pair', pair, '--by', LANE,
                                  '--audit-kind', 'manual', '--reason', reason], check=False)
                        print(f'twin re-attest {pair!r} (manual, audited): exit {up.returncode}')
                        if up.returncode == 0:
                            audited.append(pair)
                        if up.returncode != 0:
                            print((((up.stdout or '') + (up.stderr or ''))[-1200:]))
            st2 = git('status', '--porcelain').stdout.splitlines()
            other = [l for l in st2 if 'scripts/notebook_tools/twin_pairs.d/' not in l]
            v = run([sys.executable, '-X', 'utf8', 'scripts/translation/check_twin_parity_changed.py',
                     '--diff', 'origin/main...HEAD'], check=False)
            if st2 and not other and re.search(r'verdict : PASS', v.stdout):
                git('add', 'scripts/notebook_tools/twin_pairs.d')
                pairs = ', '.join(p for p, _ in kos)
                audited_note = (
                    f'#22267: the registry refused to presume the asymmetric variation. Measured\n'
                    'before the manual re-attest (vibe_twin_audit.py): every non-markdown cell\n'
                    '(source + outputs) of each relayed notebook is identical to origin/main.\n'
                    if audited else '')
                run(['git', 'commit', '-q', '-F', '-'], inp=(
                    f'Chore(twin-parity,#{a.issue}): re-attest {pairs} after the relay reading cells\n\n'
                    'The relay added markdown reading cells to the notebooks of this pair\n'
                    '(one twin, or both in the same PR: attested once on a head carrying both).\n'
                    'twin-parity-guard reports DRIFT_INTRODUCED; its own remedy is a\n'
                    'rebaseline of the attestation.\n\n'
                    f'{audited_note}'
                    'check_twin_parity_changed.py --diff origin/main...HEAD: PASS.\n\n'
                    f'Part of #{a.issue}\n\nLane: {LANE}\n'
                    'Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>\n'))
                sha = git('rev-parse', 'HEAD').stdout.strip()
                fl, failed = guards()
            else:
                print(f'twin re-attest refused: other changes {other}, verdict {re.findall("verdict : [A-Z]+", v.stdout)}')
    # Curriculum qualification (#13410): reading cells raise prose_chars/densite of a notebook
    # recorded in the qualification manifest, and Scripts Tests' test_manifeste_livre_est_valide
    # fails on "mesures obsolete" -- fast_lane does not run it (#30661, 05/12). The organ's own
    # remedy for an enrichment is --refresh of the measures block (declared axes untouched).
    # Applied only when every drift names a relayed notebook and the manifest is the only change.
    qual_fail = False
    if fl.returncode == 0:
        cq_tool = 'scripts/notebook_tools/curriculum_qualification.py'
        manifest_rel = 'docs/curriculum/qualification/manifest.json'
        cq = run([sys.executable, '-X', 'utf8', cq_tool, '--check'], check=False)
        errors = [l for l in cq.stdout.splitlines() if l.startswith('[ERROR]')]
        drifted = re.findall(r'^\[ERROR\] derive (\S+) : mesures obsolete', cq.stdout, re.M)
        # Only an enrichment is re-measured: a drift where a measure went DOWN is a prose
        # loss to review (g9 05/12: densite 1121 -> 858), never refreshed away.
        moves = [(int(o), int(n)) for l in errors if ' derive ' in l
                 for o, n in re.findall(r'\w+ (\d+) -> (\d+)', l)]
        print(f'curriculum qualification --check: exit {cq.returncode}; drift {drifted}; moves {moves}')
        if cq.returncode != 0:
            if (drifted and len(drifted) == len(errors) and set(drifted) <= set(keep)
                    and moves and all(n >= o for o, n in moves)):
                rf = run([sys.executable, '-X', 'utf8', cq_tool, '--refresh'], check=False)
                changed = git('status', '--porcelain').stdout.splitlines()
                cq2 = run([sys.executable, '-X', 'utf8', cq_tool, '--check'], check=False)
                only_manifest = changed and all(l[3:].strip() == manifest_rel for l in changed)
                print(f'curriculum qualification --refresh: exit {rf.returncode}; changed {changed}; '
                      f're-check exit {cq2.returncode}')
                if rf.returncode == 0 and only_manifest and cq2.returncode == 0:
                    git('add', manifest_rel)
                    names_q = ', '.join(os.path.basename(p).replace('.ipynb', '') for p in drifted)
                    run(['git', 'commit', '-q', '-F', '-'], inp=(
                        f'Chore(qualification,#{a.issue}): re-measure {names_q} after the relay reading cells\n\n'
                        'The relay added prose to notebooks recorded in the curriculum\n'
                        'qualification manifest; test_manifeste_livre_est_valide reports their\n'
                        'measures as stale. curriculum_qualification.py --refresh re-measured\n'
                        'exactly these notebooks; the declared axes (difficulte, recherche) and\n'
                        'their justifications are unchanged (an enrichment of prose is not a\n'
                        'change of difficulty). --check after refresh: 0 error.\n\n'
                        f'Part of #{a.issue}\n\nLane: {LANE}\n'
                        'Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n'))
                    sha = git('rev-parse', 'HEAD').stdout.strip()
                    fl, failed = guards()
                else:
                    qual_fail = True
            else:
                print('\n'.join(errors[:8]))
                qual_fail = True
    if fl.returncode != 0 or qual_fail:
        print((fl.stdout + fl.stderr)[-1500:])
        if series_br:
            # the series branch is local: the refused grain commit leaves it (it stays reachable by its sha)
            git('reset', '-q', '--hard', prev_head)
            print(f'SERIES GATE FAIL: grain {a.grain} commit {sha[:10]} refused; {series_br} back to '
                  f'{prev_head[:10]} (kept in the reflog)')
            return 4
        git('checkout', '-q', '--detach', 'origin/main')
        print(f'CI GATE FAIL: branch {branch} kept local and unpushed (commit {sha[:10]})')
        return 4
    rows, rowd = [], []
    for p in keep:
        b, af = before[p], after[p]
        bd = b.get('density') if isinstance(b, dict) else b
        ad = af.get('density') if isinstance(af, dict) else af
        i = keep[p][2]
        # text targets (README.md) carry no cell counts: KeyError after the push left g31 PR-less (30/11)
        plus, minus = per_file.get(p, ('?', '?'))
        if table_sweep:
            rows.append(f'| `{p}` | {md_table_defects(p, main_sha)} | {md_table_defects(p)} | '
                        f'{i.get("removed_md", "n/a")} |')
        elif kind == 'density':
            rows.append(f'| `{p}` | {bd} | {ad} | {i.get("added_md", "n/a")} | {i.get("removed_md", "n/a")} |')
        else:
            rows.append(f'| `{p}` | {plus} | {minus} |')
        rowd.append({'path': p, 'before': bd, 'after': ad, 'added': i.get('added_md', 'n/a'),
                     'removed': i.get('removed_md', 'n/a'), 'lines_added': plus, 'lines_removed': minus,
                     'review': i.get('review')})
    if series_br:
        side_dir = os.path.join(STATE, f'series-{a.series}')
        os.makedirs(side_dir, exist_ok=True)
        side = {'grain': a.grain, 'branch': series_br, 'base': base, 'main': main_sha, 'sha': sha, 'title': title,
                'rows': rowd, 'leaks': {p.rsplit('/', 1)[-1]: base_leaks[p] for p in keep if base_leaks[p]},
                'dropped': [f'- `{p}` : {v}' for p, v in report if p not in keep]}
        side_f = os.path.join(side_dir, f'{a.grain}.json')
        with open(side_f, 'w', encoding='utf-8') as fh:
            json.dump(side, fh, ensure_ascii=False, indent=1)
        print(f'SERIES: grain {a.grain} committed {sha[:10]} on {series_br} '
              f'(head {git("rev-parse", "--short", "HEAD").stdout.strip()}); sidecar {side_f}')
        return 0
    # computed before the push: an undefined `genre` (and `prev`) here crashed every lone grain after its branch
    # was pushed, leaving a pushed branch and no PR (g62-quantconnect-4, 19/12). Same rule as series_open.
    genre = a.genre or genre_for(keep)
    prev = a.prev or last_lane_grain() or 'MED/notebook-python #16706'
    dropped = [f'- `{p}` : {v}' for p, v in report if p not in keep]
    campaign = campaign_text(kind, a.issue)
    table = {
        'table': ['| fichier | défauts `scan_md_table_syntax.py` avant | après | cellules markdown modifiées |',
                  '|---|---|---|---|', *rows, ''],
        'density': ['| carnet | densité avant | densité après | lectures ajoutées | cellules retirées |',
                    '|---|---|---|---|---|', *rows, '', 'Le seuil 1 200 est un repère de mesure, pas une cible.', ''],
    }.get(kind, ['| fichier | lignes ajoutées | lignes retirées |', '|---|---|---|', *rows, ''])
    body = '\n'.join([
        f'Grain: {a.tier}/{genre} — lane {LANE} — prev: {prev}',
        '',
        '## Ce que fait cette PR',
        '',
        f'Relais du grain {agent_name} `{a.grain}` ({campaign}). '
        'Édition **markdown seule** : cellules de code, sorties, `execution_count`, identifiants et '
        'métadonnées sont identiques à `origin/main` (contrôle structurel au relais). Aucune ré-exécution.',
        '',
        *table,
        '## Contrôles rejoués au relais (outils à `origin/main`)',
        '',
        '- JSON valide, UTF-8 strict, aucun marqueur de mojibake ajouté, `source` en liste partout.',
        '- `check_split_reading_cells.py` : 0 constat ; ' + (
            '`detect_solution_leaks.py --check` : exit 0.' if all(base_leaks[p] == 0 for p in keep) else
            '`detect_solution_leaks.py` : aucun constat HIGH ajouté par ce grain ; constat(s) déjà présent(s) '
            'sur `origin/main` et inchangé(s) en nombre : '
            + ', '.join(f'`{p.rsplit("/", 1)[-1]}` ({base_leaks[p]})' for p in keep if base_leaks[p]) + '.'),
        *(['- Chiffres des lectures confrontés aux sorties commitées du carnet (feuille de revue du relais).']
          if kind == 'density' else []),
        *review_line(rowd),
        '- `scripts/ci/fast_lane.py --dry-run` sur le commit poussé : aucun garde bloquant en échec.',
        *(['', '## Cibles du grain non relayées', '', *dropped] if dropped else []),
        '',
        f'Base du grain `{base[:10]}`, relais sur `origin/main` `{main_sha[:10]}`, commit `{sha[:10]}`.',
        '',
        f'{"Refs" if table_sweep else "Part of"} #{a.issue}',
        '',
        '🤖 Generated with [Claude Code](https://claude.com/claude-code)',
    ])
    bf = os.path.join(tempfile.gettempdir(), f'relay-body-{a.grain}.md')
    open(bf, 'w', encoding='utf-8').write(body)
    vt = run([sys.executable, 'scripts/ci/variation_tag_required.py', '--body-file', bf], check=False)
    print(f'variation_tag_required: exit {vt.returncode} {vt.stdout.strip()[-300:]}')
    if vt.returncode != 0:
        raise SystemExit('Grain tag rejected - fix body before PR')
    pr = publish_pr(branch, title, bf)
    url = pr.stdout.strip().splitlines()[-1]
    num = url.rstrip('/').split('/')[-1]
    print(f'PR {url}')
    per = run([sys.executable, 'scripts/check_pr_perimeter.py', num, '--scan-thread'], check=False)
    print(f'perimeter: exit {per.returncode} {per.stdout.strip()[-300:]}')
    git('checkout', '-q', '--detach', 'origin/main')
    return 0


LOCK = os.path.join(STATE, 'relay.lock')


def _lock_owner_dead():
    """A lock whose writer PID no longer runs (crash, fork exhaustion, reboot) is stale.

    Unknown (unreadable lock, tasklist failure, empty output) counts as alive: wait, never steal.
    """
    try:
        pid = open(LOCK, encoding='utf-8').read().split()[0]
    except (OSError, IndexError):
        return False
    if not pid.isdigit():
        return False
    r = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH', '/FO', 'CSV'],
                       capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        return False
    return f'"{pid}"' not in r.stdout


def guarded():
    """One relay at a time on the shared relay worktree; an aborted relay is stashed, never lost."""
    t0 = time.time()
    os.makedirs(STATE, exist_ok=True)
    while True:
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f'{os.getpid()} {sys.argv[1:]}'.encode())
            os.close(fd)
            break
        except FileExistsError:
            if _lock_owner_dead():
                print(f'relay lock {LOCK} left by a process that no longer runs - taken over')
                os.remove(LOCK)
                continue
            if time.time() - t0 > 1800:
                raise SystemExit(f'relay lock {LOCK} held for 30 min - stop')
            time.sleep(15)
    rc = 1
    try:
        rc = main()
        return rc
    finally:
        try:
            if rc not in (0, 3, 4) and git('status', '--porcelain', check=False).stdout.strip():
                git('stash', 'push', '-u', '-q', '-m', f'relay-abort {sys.argv[1:]}', check=False)
                print('relay aborted: relay worktree state preserved in git stash (relay-abort ...)')
            if rc not in (0, 3, 4):
                git('checkout', '-q', '--detach', 'origin/main', check=False)
        finally:
            os.remove(LOCK)


if __name__ == '__main__':
    sys.exit(guarded())
