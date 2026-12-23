#!/usr/bin/env python3
"""Re-base a finished Vibe grain on today's origin/main: moved files, notebooks enriched meanwhile.

roo-extensions #5541, measured 2026-12-22 on the landing backlog. A grain lands hours to days after its
base, and origin/main moves under it in two ways the relay used to answer by dropping paid work:

  - the notebook was moved or renamed (64 files of 47 grains): `Moves` follows the renames git recorded;
  - another PR added readings to the same notebook: a line merge conflicts as soon as both sides insert a
    cell at the same place, and one such place lost every other reading of the notebook. `merge_cells`
    merges cell by cell: at the same place origin/main wins, its reading is already reviewed.

Nothing here writes to git. `git` is injected: `git(*args) -> (returncode, stdout)`.
"""
import collections
import difflib
import hashlib
import json

MAX_HOPS = 5


class Moves:
    """Where a path of an older tree lives now on `ref`, from the renames git detects in the commits
    that removed it. A commit is read once: a directory move carries dozens of notebooks."""

    def __init__(self, git, ref='origin/main'):
        self.git = git
        self.ref = ref
        self._files = None
        self._renames = {}
        self._resolved = {}

    def files(self):
        """Paths of `ref`; an empty set means the tree could not be read."""
        if self._files is None:
            rc, out = self.git('ls-tree', '-r', '--name-only', '-z', self.ref)
            self._files = {p for p in out.split('\0') if p} if rc == 0 else set()
        return self._files

    def renames(self, commit):
        """{old path: new path} of one commit."""
        if commit not in self._renames:
            found = {}
            rc, out = self.git('-c', 'diff.renameLimit=0', 'show', '-M50%', '--name-status', '--diff-filter=R',
                               '--format=', '-z', commit)
            parts = [p for p in out.split('\0') if p.strip()] if rc == 0 else []
            for i in range(0, len(parts) - 2, 3):
                if parts[i].strip().startswith('R'):
                    found[parts[i + 1]] = parts[i + 2]
            self._renames[commit] = found
        return self._renames[commit]

    def resolve(self, path):
        """(path on `ref`, [commits that moved it]); (None, []) once deleted without a rename.

        An unreadable tree answers the path unchanged: the caller then reads it and reports what it sees,
        a mute instrument never turns into "deleted"."""
        if path not in self._resolved:
            self._resolved[path] = self._follow(path)
        return self._resolved[path]

    def _follow(self, path):
        files = self.files()
        if not files or path in files:
            return path, []
        seen, commits, cur = {path}, [], path
        for _ in range(MAX_HOPS):
            rc, out = self.git('log', '-1', '--diff-filter=D', '--no-renames', '--format=%H', self.ref, '--', cur)
            commit = out.strip()
            if rc != 0 or not commit:
                return None, []
            new = self.renames(commit).get(cur)
            if not new or new in seen:
                return None, []
            commits.append(commit)
            seen.add(new)
            cur = new
            if cur in files:
                return cur, commits
        return None, []


# ---------------------------------------------------------------- cell-level merge

def src(cell):
    s = cell.get('source') or ''
    return ''.join(s) if isinstance(s, list) else s


def key_of(cell):
    """What names a reading in a review: its id, or its text in the notebooks whose cells have none."""
    return cell.get('id') or 'text-' + hashlib.sha1(src(cell).encode('utf-8')).hexdigest()[:10]


def is_md(cell):
    return cell.get('cell_type') == 'markdown'


def joined(value):
    """A cell with every list-of-strings value joined: nbformat writers split the same text differently."""
    if isinstance(value, dict):
        return {k: joined(v) for k, v in value.items()}
    if isinstance(value, list):
        return ''.join(value) if all(isinstance(x, str) for x in value) else [joined(x) for x in value]
    return value


def shown(cell):
    """What a code cell displays: its outputs without the run's own counters."""
    return [{k: v for k, v in o.items() if k not in ('execution_count', 'metadata')}
            for o in joined(cell).get('outputs') or []]


def edits(old, new):
    """Changes from the cell list `old` to `new`: (same, changed, removed, inserted).

    same     {old index: new index}, identical type and source
    changed  {old index: new index}, same cell id (or one cell facing one cell), another source
    removed  set of old indices
    inserted [(gap, new index)]: the new cell sits before old[gap], after everything older than it
    """
    def key(c):
        return c.get('cell_type'), src(c)

    same, changed, removed, inserted = {}, {}, set(), []
    matcher = difflib.SequenceMatcher(None, [key(c) for c in old], [key(c) for c in new], autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == 'equal':
            same.update({i1 + k: j1 + k for k in range(i2 - i1)})
            continue
        by_id = {old[i].get('id'): i for i in range(i1, i2) if old[i].get('id')}
        pairs = {}
        for j in range(j1, j2):
            i = by_id.get(new[j].get('id')) if new[j].get('id') else None
            if i is not None and old[i].get('cell_type') == new[j].get('cell_type') \
                    and i > max(pairs, default=i1 - 1):
                pairs[i] = j
        if not pairs and i2 - i1 == 1 and j2 - j1 == 1 and old[i1].get('cell_type') == new[j1].get('cell_type') \
                and not (old[i1].get('id') and new[j1].get('id')):
            pairs = {i1: j1}
        changed.update(pairs)
        removed.update(i for i in range(i1, i2) if i not in pairs)
        back = {j: i for i, j in pairs.items()}
        gap = i1
        for j in range(j1, j2):
            if j in back:
                gap = back[j] + 1
            else:
                inserted.append((gap, j))
    return same, changed, removed, inserted


def merge_cells(base_nb, main_nb, grain_nb):
    """Bring the grain's markdown edits onto main's notebook -> (notebook or None, info).

    The grain may only add, edit or remove markdown cells: a changed code cell returns (None, problem).
    info counts what was carried and what main keeps:
      added / edited / removed   the grain's edits present in the result
      main_wins                  the same place already received as many cells on main, or main removed the place
      unplaced                   readings the grain has beyond what main received at that place, and cells both
                                 sides edited: main wins there too, but nothing on main stands for them
      code_changed               the reading follows a code cell whose source or outputs main changed since:
                                 it describes a result the reader no longer sees
    """
    base, main, grain = base_nb['cells'], main_nb['cells'], grain_nb['cells']
    info = {'added': 0, 'edited': 0, 'removed': 0, 'main_wins': 0, 'unplaced': 0, 'code_changed': 0}
    if [joined(c) for c in base if not is_md(c)] != [joined(c) for c in grain if not is_md(c)]:
        return None, {'problem': 'the grain changed code/raw cells'}
    m_same, m_changed, _, m_inserted = edits(base, main)
    g_same, g_changed, g_removed, g_inserted = edits(base, grain)
    taken = collections.Counter(gap for gap, j in m_inserted if is_md(main[j]))
    for gap, n in collections.Counter(gap for gap, _ in g_inserted if gap in taken).items():
        info['main_wins'] += min(n, taken[gap])
        info['unplaced'] += max(0, n - taken[gap])

    def anchor_moved(gap):
        """The code cell a reading at `gap` follows is not the one the grain read."""
        i = next((i for i in range(gap - 1, -1, -1) if not is_md(base[i])), None)
        if i is None:
            return False
        return i not in m_same or shown(base[i]) != shown(main[m_same[i]])

    after, replace, drop = {}, {}, set()      # keyed by main index; -1 = before the first cell
    for gap, j in g_inserted:
        if gap in taken:
            continue
        if anchor_moved(gap):
            info['code_changed'] += 1
            continue
        where = m_same.get(gap - 1, m_changed.get(gap - 1)) if gap else -1
        if where is None:
            nxt = m_same.get(gap, m_changed.get(gap)) if gap < len(base) else None
            if nxt is None:
                info['main_wins'] += 1        # main removed both neighbours: that place no longer exists
                continue
            where = nxt - 1
        after.setdefault(where, []).append(grain[j])
        info['added'] += 1
    for i, j in g_changed.items():
        if i in m_same and anchor_moved(i):
            info['code_changed'] += 1
        elif i in m_same:
            replace[m_same[i]] = grain[j]
            info['edited'] += 1
        else:
            info['unplaced' if i in m_changed else 'main_wins'] += 1
    for i in g_removed:
        if i in m_same:
            drop.add(m_same[i])
            info['removed'] += 1
        else:
            info['main_wins'] += 1
    cells = list(after.get(-1, []))
    for k, cell in enumerate(main):
        if k not in drop:
            new = replace.get(k)
            cells.append(cell if new is None else {**cell, 'source': new.get('source')})
        cells.extend(after.get(k, []))
    return {**main_nb, 'cells': cells}, info


def apply_review(main_b, new_b, judged):
    """The verdicts of a second reading applied to the notebook to relay -> (bytes or None, info).

    judged: {key_of(cell): {'verdict', 'text'}} (vibe_review.py). Only the readings main does not hold are
    concerned. A reading without a verdict is kept and counted `unread`. None: a reading is refused in a
    notebook without cell ids, where nothing tells whether it replaced one of main's."""
    main, new = (json.loads(b.decode('utf-8')) for b in (main_b, new_b))
    held = {key_of(c): c for c in main['cells']}
    info, cells = {'read': 0, 'corrected': 0, 'refused': 0, 'unread': 0}, []
    for cell in new['cells']:
        was = held.get(key_of(cell))
        if not is_md(cell) or (was is not None and src(was) == src(cell)):
            cells.append(cell)
            continue
        j = judged.get(key_of(cell))
        if j is None:
            info['unread'] += 1
        else:
            info['read'] += 1
            if j['verdict'] == 'retirer':
                info['refused'] += 1
                if not cell.get('id'):
                    return None, {'problem': 'a reading is refused and the cells have no id to put main\'s back'}
                cell = was
            elif j['verdict'] == 'corriger':
                info['corrected'] += 1
                cell = {**cell, 'source': j['text'].splitlines(keepends=True)}
        if cell is not None:
            cells.append(cell)
    if not info['corrected'] + info['refused']:
        return new_b, info
    return (json.dumps({**new, 'cells': cells}, indent=1, ensure_ascii=False) + '\n').encode('utf-8'), info


def merge_notebook(base_b, main_b, grain_b):
    """merge_cells on the raw bytes of the three versions -> (bytes or None, info)."""
    try:
        nbs = [json.loads(b.decode('utf-8')) for b in (base_b, main_b, grain_b)]
        if not all(isinstance(nb.get('cells'), list) for nb in nbs):
            return None, {'problem': 'no cell list'}
    except (UnicodeDecodeError, ValueError, AttributeError) as e:
        return None, {'problem': f'unreadable notebook: {e}'}
    merged, info = merge_cells(*nbs)
    if merged is None:
        return None, info
    return (json.dumps(merged, indent=1, ensure_ascii=False) + '\n').encode('utf-8'), info
