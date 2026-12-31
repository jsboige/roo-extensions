#!/usr/bin/env python3
"""config-view-fleet.py — aggregated fleet config view + consensus drift verdict
(#3833 step 4 / #603 cases 17-18).

Each seat publishes, on its own cadence (hourly by default, installer
``install-config-view-publisher-schtask.ps1``), ``<shared>/config-view/
<machine>.json`` (producer: config-view.py — whitelist-masked: mcp server
names, allow-listed settings env keys, permissions, identity keys, flags).
This reader prints ONE table, one line per expected machine:

    MACHINE          ETAT        FRAICHEUR  MCP  DERIVE

``ETAT`` follows the session-view-fleet vocabulary (``frais`` / ``en-retard`` /
``absent`` / ``illisible``). ``MCP`` is the published server count
(informational: server sets legitimately vary per seat). ``DERIVE`` lists the
keys on which the machine disagrees with the fleet consensus.

Consensus drift (case 18): among FRAIS machines only — a stale snapshot does
not vote — each judged key's fleet value is the value held by a strict
majority of fresh machines, requiring at least 2 holders. With fewer than 2
fresh machines there is no witness quorum and NO drift verdict is emitted
(the summary says so; exit reflects freshness only). A key on which NO value
reaches a strict majority (2 seats disagreeing, a 2-2 tie, any split fleet)
is reported as ``SANS MAJORITE`` with its value counts — never silently
skipped (review B1 on PR #4764: a split fleet must not be certified as a
healthy one). Judged keys:

* every published ``env`` key except the observe-only set, reported per machine
  but never drift-judged: ``ANTHROPIC_BASE_URL`` (#4347) and
  ``ANTHROPIC_CUSTOM_MODEL_OPTION``, the extra entry of the ``/model`` menu,
  which the template and the deployment script both leave to the seat;
* ``permissions.deny`` — judged by INCLUSION of the canonical ENSURE-list
  (``permissions.deny`` of ``.claude/configs/settings.template.json``, override
  with ``--template``): a seat MISSING a canonical entry drifts, a seat holding
  an EXTRA local entry does not (#5162 — deployment only ever adds canon, it
  never removes a local deny, so an extra entry is a preserved machine choice).
  When the template is unreadable the key falls back to consensus equality and
  the JSON reports it (``summary.denyJudgedBy``): a missing canon is never read
  silently as "no drift";
* ``permissions.mode``;
* ``outputStyle``, ``effortLevel``;
* each ``flags`` boolean.

``model`` is observe-only too (#5510, ai-01 decision of 23/12, approved by the
maintainer): published per seat (``machines[].config.model``) but never
drift-judged — never a drift, never a split. A seat's ``model`` is set by the
maintainer (a request or ``/model``), never written by a lane; judged by
majority, a legitimately different seat read as drift and the automatic repair
switched it to the fleet role (18/12, 06:53Z→10:07Z). The model identifiers
(``env:ANTHROPIC_DEFAULT_*_MODEL``) stay judged.

A seat may DECLARE a judged value as its deliberate choice (#5277):
``machines.<machine>.choices`` in the fleet manifest maps a judged key
(``env:KEY``, ``outputStyle``, ``effortLevel``, ``permissions:mode``,
``flag:name``) to the value that seat chose. A declared ``model`` is inert
(#5510: never judged). A seat holding its declared value is rendered
``choisi`` and is never blamed as drift; it still counts in the consensus,
the declared value being a legitimate fleet value. A declaration the seat
does NOT honour (its actual value differs from the declared one) stays DRIFT
— a stale declaration never blinds the reader. Choices do not waive the
ENSURE-list rule on ``permissions:deny``: a missing canonical entry is drift
whatever a seat declares.

A key absent on one machine and present on the others IS drift (absence is a
value). Roster and freshness threshold behave exactly like session-view-fleet.

Exit codes, fail-closed (same discipline):

* ``0`` — every expected machine is ``frais`` AND no drift was detected AND
  no key is split (without majority).
* ``1`` — at least one machine is ``en-retard``/``absent``/``illisible``, OR at
  least one drift was detected, OR at least one key is split without majority.
* ``2`` — the instrument itself cannot measure: no shared path, no state
  directory, or no usable roster.

``--json`` emits the same data machine-readable; ``--now`` freezes the clock
for tests. Case 19 (scheduled check) wires this exit code into an existing
cadence — the reader never posts to the dashboard itself (quiet channel).
The case-19 consumer distinguishes the three exit-1 causes via ``--json``:
``summary.driftingMachines`` > 0 → config drift (machines contradicting the
majority; names in ``machines[].driftKeys``), ``summary.splitKeys`` non-empty
→ fleet-wide disagreement with no majority and no machine to blame, and
``summary`` freshness fields (``enRetard``/``absent``/``illisible``) → seats
not publishing (not installed yet, or the publisher died).
``summary.denyJudgedBy`` says which rule produced the ``permissions:deny``
verdict (``canon-inclusion`` or the ``consensus-equality`` fallback), and
``summary.denyMissingCanon`` names the canonical entries a seat lacks
(``{entry: [seats]}``) — the consumer tells "the canon moved ahead of the
fleet" from "these seats are stale". It is ``None`` when the rule was not
inclusion: the canonical entries were then never compared, so nothing was
measured.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.abspath(os.path.join(_SCRIPT_DIR, "..", ".."))
DEFAULT_MANIFEST = os.path.join(_REPO_ROOT, ".claude", "configs", "fleet-manifest.json")
# Canonical ENSURE-list for permissions.deny (#5162, __deny_semantics__ #3924).
DEFAULT_TEMPLATE = os.path.join(_REPO_ROOT, ".claude", "configs", "settings.template.json")

# Reuse session-view-fleet.py (roster + timestamp parsing) and, through it,
# session-view.py (age formatter). Dashes in filenames forbid plain imports;
# load by path, same pattern as the tests.
_FLEET_SPEC = importlib.util.spec_from_file_location(
    "session_view_fleet", os.path.join(_SCRIPT_DIR, "session-view-fleet.py")
)
session_view_fleet = importlib.util.module_from_spec(_FLEET_SPEC)
_FLEET_SPEC.loader.exec_module(session_view_fleet)

DEFAULT_SUBDIR = "config-view"
DEFAULT_MAX_AGE_MINUTES = 120.0  # hourly cadence: 2 missed ticks

STATE_FRAIS = session_view_fleet.STATE_FRAIS
STATE_EN_RETARD = session_view_fleet.STATE_EN_RETARD
STATE_ABSENT = session_view_fleet.STATE_ABSENT
STATE_ILLISIBLE = session_view_fleet.STATE_ILLISIBLE

# Published but never drift-judged (legitimate per-seat variance).
OBSERVE_ONLY_ENV_KEYS = frozenset({"ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_MODEL_OPTION"})

# Top-level config keys published per seat but never drift-judged (#5510): a
# seat's model belongs to the maintainer (a request or /model), never to a
# lane — so seats legitimately differ. The model identifiers
# (env:ANTHROPIC_DEFAULT_*_MODEL) stay judged.
OBSERVE_ONLY_KEYS = frozenset({"model"})


# ---------------------------------------------------------------------------
# One machine's snapshot
# ---------------------------------------------------------------------------

def read_machine(state_dir, machine, now_s, max_age_s):
    """Classify one machine's snapshot. Never raises for a missing or broken
    file: those ARE the states the view exists to show."""
    path = os.path.join(state_dir, f"{machine}.json")
    row = {
        "machine": machine,
        "path": path,
        "state": STATE_ABSENT,
        "ageSeconds": None,
        "generatedAt": None,
        "config": None,
        "error": None,
        # Declared choices the seat holds (#5277); filled by detect_drift.
        "chosenKeys": [],
    }
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError:
        return row
    except (OSError, ValueError) as exc:
        row["state"] = STATE_ILLISIBLE
        row["error"] = str(exc)
        return row
    if not isinstance(payload, dict):
        row["state"] = STATE_ILLISIBLE
        row["error"] = "not a JSON object"
        return row

    stamp = session_view_fleet._parse_generated_at(payload.get("generatedAt"))
    if stamp is None:
        row["state"] = STATE_ILLISIBLE
        row["error"] = "missing or unparseable generatedAt"
        return row
    age_s = max(0.0, now_s - stamp)
    row["ageSeconds"] = age_s
    row["generatedAt"] = payload.get("generatedAt")
    row["state"] = STATE_FRAIS if age_s <= max_age_s else STATE_EN_RETARD

    config = payload.get("config")
    if isinstance(config, dict):
        row["config"] = config
    else:
        row["state"] = STATE_ILLISIBLE
        row["error"] = "missing config object"
    return row


# ---------------------------------------------------------------------------
# Consensus drift (case 18)
# ---------------------------------------------------------------------------

def _judged_values(config):
    """Flatten one snapshot's config into {judged key: hashable value}.
    Absence of a key the OTHER machines hold is produced by the flatten loop
    itself (get with default), so every snapshot votes on every key seen
    anywhere in the fleet. ``OBSERVE_ONLY_KEYS`` (``model``, #5510) stays in
    the published config but is never a judged key."""
    values = {}
    env = config.get("env")
    if isinstance(env, dict):
        for key, value in env.items():
            if isinstance(key, str) and key not in OBSERVE_ONLY_ENV_KEYS:
                values[f"env:{key}"] = _hashable(value)
    permissions = config.get("permissions")
    if isinstance(permissions, dict):
        mode = permissions.get("mode")
        values["permissions:mode"] = _hashable(mode)
        deny = permissions.get("deny")
        values["permissions:deny"] = _hashable(tuple(sorted(deny)) if isinstance(deny, list) else deny)
    for key in ("model", "outputStyle", "effortLevel"):
        if key not in OBSERVE_ONLY_KEYS:
            values[key] = _hashable(config.get(key))
    flags = config.get("flags")
    if isinstance(flags, dict):
        for key, value in flags.items():
            if isinstance(key, str):
                values[f"flag:{key}"] = _hashable(value)
    return values


def _hashable(value):
    if isinstance(value, list):
        return tuple(value)
    if isinstance(value, dict):
        return tuple(sorted((k, _hashable(v)) for k, v in value.items()))
    return value


# Distinct from every JSON value (including None): "no choice declared".
_NO_CHOICE = object()

# A declared choice never exempts these keys. The deny list carries the harness
# invariants (AskUserQuestion, NotebookEdit): it is judged by canon inclusion
# (#5162) or, canon unreadable, by consensus equality — never by declaration.
NEVER_EXEMPT_KEYS = frozenset({"permissions:deny"})


def load_machine_choices(path):
    """Per-machine declared choices from the fleet manifest (#5277).

    ``machines.<machine>.choices`` maps a judged key (``env:KEY``,
    ``outputStyle``, ``effortLevel``, ``permissions:mode``, ``flag:name``) to
    the value that seat CHOSE — a deliberate value, not a drift. A declared
    ``model`` is inert (#5510: ``model`` is observe-only, never judged).
    Returns
    ``{machine: {key: hashable value}}``. An unreadable manifest or a
    non-object ``choices`` yields ``{}``: the reader then judges exactly as
    before — no choice is invented and no drift is hidden. Read as
    ``utf-8-sig`` like ``load_roster``: a BOM written by PowerShell 5.1 must
    not drop every declaration in silence.
    """
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return {}
    machines = payload.get("machines") if isinstance(payload, dict) else None
    if not isinstance(machines, dict):
        return {}
    choices = {}
    for machine, spec in machines.items():
        if not isinstance(spec, dict):
            continue
        raw = spec.get("choices")
        if not isinstance(raw, dict):
            continue
        declared = {}
        for key, value in raw.items():
            if isinstance(key, str) and key:
                declared[key] = _hashable(value)
        if declared:
            choices[machine] = declared
    return choices


def _deny_entries(config):
    """The local ``permissions.deny`` entries of one snapshot, as a set.
    A missing or non-list deny is the empty set: under the ENSURE-list rule
    that seat then misses every canonical entry (drift), never a free pass."""
    permissions = config.get("permissions")
    if not isinstance(permissions, dict):
        return frozenset()
    deny = permissions.get("deny")
    if not isinstance(deny, list):
        return frozenset()
    return frozenset(entry for entry in deny if isinstance(entry, str))


def load_deny_canon(path):
    """Read the canonical ``permissions.deny`` ENSURE-list from the template.

    Returns ``None`` when the template is missing, unreadable, or carries no
    usable list — the caller then keeps the pre-#5162 consensus equality: an
    unreadable canon must never be silently read as "no drift"."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    permissions = payload.get("permissions")
    if not isinstance(permissions, dict):
        return None
    deny = permissions.get("deny")
    if not isinstance(deny, list):
        return None
    canon = frozenset(entry for entry in deny if isinstance(entry, str))
    return canon or None


ABSENT = "<<absent>>"


def _display_value(value):
    """One-line rendering of a judged value (for the split detail line and
    JSON, where tuple keys are not representable)."""
    if isinstance(value, tuple):
        return "[" + ", ".join(_display_value(v) for v in value) + "]"
    return str(value)


def detect_drift(rows, deny_canon=None, choices=None):
    """Consensus drift among FRAIS machines. Returns (drift, split, quorum):

    * ``drift`` — {machine: [key, ...]}: machines contradicting a strict
      majority value;
    * ``split`` — {key: [(value, holders), ...] sorted most-held first}: keys
      on which NO value reaches a strict majority (a fleet in open
      disagreement). Reported, never silently skipped (review B1 on PR #4764);
    * ``quorum`` — True when at least 2 fresh machines voted (without quorum
      there is no verdict at all).

    ``deny_canon`` (a set of entries, or None) switches ``permissions:deny``
    from consensus equality to ENSURE-list inclusion (#5162): only a canonical
    entry MISSING on a seat is drift, an extra local entry is not.

    ``choices`` ({machine: {judged key: value}}, from ``load_machine_choices``)
    exempts a seat that HOLDS the value it DECLARED (#5277): this is its
    deliberate choice, rendered ``choisi`` through ``row["chosenKeys"]`` and
    never blamed as drift. The seat still votes in the consensus — a declared
    value is a legitimate fleet value. A declared value the seat no longer
    holds is drift (a stale declaration never blinds the reader). Choices do
    not waive the ENSURE-list rule on ``permissions:deny``, nor the consensus
    fallback when the canon is unreadable (``NEVER_EXEMPT_KEYS``). Every fresh
    row receives ``chosenKeys`` (possibly empty).
    """
    choices = choices or {}
    fresh = [row for row in rows if row["state"] == STATE_FRAIS and row["config"]]
    for row in fresh:
        row["chosenKeys"] = []
    if len(fresh) < 2:
        return {}, {}, False

    # Union of judged keys across fresh snapshots.
    all_keys = set()
    per_machine = {}
    for row in fresh:
        values = _judged_values(row["config"])
        per_machine[row["machine"]] = values
        all_keys.update(values.keys())

    drift = {row["machine"]: [] for row in fresh}
    split = {}
    for key in sorted(all_keys):
        if deny_canon is not None and key == "permissions:deny":
            # Judged by inclusion below, not by consensus (#5162).
            continue
        # Canon unreadable: the fallback judges every key by consensus, but a
        # declaration still exempts nothing on a never-exempt key.
        declared_by = {} if key in NEVER_EXEMPT_KEYS else choices
        counts = {}
        chosen_here = set()
        for row in fresh:
            machine = row["machine"]
            value = per_machine[machine].get(key, ABSENT)
            declared = declared_by.get(machine, {}).get(key, _NO_CHOICE)
            # A seat holding exactly the value it DECLARED chose it (#5277):
            # rendered choisi, never blamed — it still votes below.
            if declared is not _NO_CHOICE and value != ABSENT and value == declared:
                chosen_here.add(machine)
                row["chosenKeys"].append(key)
            counts[value] = counts.get(value, 0) + 1
        fleet_value, holders = max(counts.items(), key=lambda item: item[1])
        if holders < 2 or holders <= len(fresh) / 2:
            # No strict majority: the fleet is in open disagreement on this
            # key. There is no majority to contradict, so no machine is
            # blamed — but the disagreement itself is the alert (B1).
            split[key] = sorted(counts.items(), key=lambda kv: (-kv[1], str(kv[0])))
            continue
        for row in fresh:
            if row["machine"] in chosen_here:
                continue
            value = per_machine[row["machine"]].get(key, ABSENT)
            if value != fleet_value:
                drift[row["machine"]].append(key)
    if deny_canon is not None:
        # ENSURE-list semantics (#5162, __deny_semantics__ #3924): the
        # deployment ADDS the canonical entries and never removes a local one,
        # so only a MISSING canonical entry is drift. An extra local entry
        # (e.g. ScheduleWakeup) is a preserved seat choice — equality would
        # flag it on every cycle of a 5/4 split, forever.
        for row in fresh:
            missing = sorted(deny_canon - _deny_entries(row["config"]))
            # Kept on the row: build_json turns it into the fleet view of
            # WHICH canonical entry is missing (#5162 review, remark LOW).
            row["denyMissingCanon"] = missing
            if missing:
                drift[row["machine"]].append("permissions:deny")
    return {m: keys for m, keys in drift.items() if keys}, split, True


def _deny_missing_by_entry(rows):
    """{canonical entry: [seats lacking it]} over the rows judged by inclusion.

    ``None`` when the rule that produced the verdict was NOT inclusion (the
    consensus-equality fallback, or no quorum): the canonical entries were
    never compared, so nothing was measured — never an empty dict that would
    read as "nothing is missing".
    """
    judged = [row for row in rows if "denyMissingCanon" in row]
    if not judged:
        return None
    missing = {}
    for row in judged:
        for entry in row["denyMissingCanon"]:
            missing.setdefault(entry, []).append(row["machine"])
    return missing


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def _format_drift(keys, limit=3):
    if not keys:
        return "-"
    shown = keys[:limit]
    text = ", ".join(shown)
    if len(keys) > limit:
        text += f" +{len(keys) - limit}"
    return text


def render_table(rows, drift, split, quorum, max_age_minutes):
    header = (
        f"{'MACHINE':<16} {'ETAT':<10} {'FRAICHEUR':>9}  "
        f"{'MCP':>3}  DERIVE"
    )
    lines = [header, "-" * len(header)]
    for row in rows:
        age_ms = None if row["ageSeconds"] is None else row["ageSeconds"] * 1000.0
        freshness = session_view_fleet.session_view._format_age(age_ms)
        config = row["config"] or {}
        servers = config.get("mcpServers")
        mcp = str(len(servers)) if isinstance(servers, list) else "?"
        keys = drift.get(row["machine"], [])
        chosen = row.get("chosenKeys") or []
        cell = _format_drift(keys)
        if chosen:
            # A declared choice is NOT a drift (#5277) — it is shown as the
            # seat's deliberate value so a reader tells "chosen" from "clean".
            chosen_text = "choisi: " + _format_drift(chosen)
            cell = chosen_text if not keys else f"{cell}; {chosen_text}"
        lines.append(
            f"{row['machine']:<16} {row['state']:<10} {freshness:>9}  "
            f"{mcp:>3}  {cell}"
        )
    fresh = sum(1 for row in rows if row["state"] == STATE_FRAIS)
    late = sum(
        1 for row in rows if row["state"] in (STATE_EN_RETARD, STATE_ABSENT, STATE_ILLISIBLE)
    )
    lines.append(
        f"\n{len(rows)} machines: {fresh} frais, {late} en retard/absent/illisible "
        f"(seuil de fraicheur: {max_age_minutes:g} min)"
    )
    if quorum:
        drifting = len(drift)
        if split:
            # Never let a split fleet read as "0 en derive" (B1): lead with
            # the disagreement itself.
            lines.append(
                f"consensus ({fresh} temoins): {len(split)} cle(s) SANS majorite "
                f"(flotte en desaccord ouvert) ; {drifting} machine(s) en derive "
                f"sur les autres cles"
            )
            for key in sorted(split):
                detail = " / ".join(
                    f"{_display_value(value)} ({holders})"
                    for value, holders in split[key]
                )
                lines.append(f"  sans majorite: {key}: {detail}")
        else:
            total_keys = sum(len(keys) for keys in drift.values())
            lines.append(
                f"consensus ({fresh} temoins): {drifting} machine(s) en derive, "
                f"{total_keys} key(s) en desaccord"
            )
    else:
        lines.append(
            f"consensus: PAS de verdict ({fresh} temoin(s) frais — quorum 2 requis)"
        )
    # Which canonical entry is missing, and where (#5162 review, remark LOW):
    # the table names it too, so a reader can tell a canon that moved ahead
    # of the fleet from seats that went stale.
    deny_missing = _deny_missing_by_entry(rows)
    if deny_missing:
        for entry, holders in sorted(deny_missing.items()):
            lines.append(
                f"  permissions:deny — entree canon manquante: {entry} "
                f"sur {len(holders)}/{fresh} siege(s): {', '.join(holders)}"
            )
    return "\n".join(lines)


def build_json(rows, drift, split, quorum, max_age_minutes, now_iso,
               deny_judged_by="consensus-equality"):
    summary = {
        "machines": len(rows),
        "frais": sum(1 for row in rows if row["state"] == STATE_FRAIS),
        "enRetard": sum(1 for row in rows if row["state"] == STATE_EN_RETARD),
        "absent": sum(1 for row in rows if row["state"] == STATE_ABSENT),
        "illisible": sum(1 for row in rows if row["state"] == STATE_ILLISIBLE),
        "driftQuorum": quorum,
        "driftingMachines": len(drift),
        # Which rule produced the permissions:deny verdict (#5162): the
        # canonical ENSURE-list by inclusion, or the equality fallback when
        # the template could not be read.
        "denyJudgedBy": deny_judged_by,
        # WHICH canonical entry is missing on which seat (#5162 review, remark
        # LOW): it separates "the canon moved ahead, no seat redeployed yet"
        # (the same entry missing everywhere) from "these seats are stale"
        # (different entries per seat). None when the rule was not inclusion —
        # the canonical entries were then never compared, so nothing measured.
        "denyMissingCanon": _deny_missing_by_entry(rows),
        # Keys with NO strict majority: fleet-wide disagreement, no machine to
        # blame. The case-19 alert consumer reads this field (see docstring).
        "splitKeys": sorted(split.keys()),
    }
    machines = []
    for row in rows:
        entry = {key: value for key, value in row.items() if key != "path"}
        entry["driftKeys"] = drift.get(row["machine"], [])
        machines.append(entry)
    splits = {
        key: [
            {"value": _display_value(value), "machines": holders}
            for value, holders in split[key]
        ]
        for key in sorted(split)
    }
    return {
        "view": "config-view-fleet",
        "generatedAt": now_iso,
        "maxAgeMinutes": max_age_minutes,
        "summary": summary,
        "splits": splits,
        "machines": machines,
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog="config-view-fleet.py",
        description=(
            "Aggregated fleet config view + consensus drift verdict over the "
            "per-seat snapshots (<shared>/%s/<machine>.json, producer "
            "config-view.py). One line per expected machine; drifting keys are "
            "listed; keys with no strict majority are reported SANS MAJORITE; "
            "exit 1 when any machine is late/absent/unreadable OR any drift is "
            "detected OR any key is split without majority." % DEFAULT_SUBDIR
        ),
    )
    parser.add_argument("--shared-path", default=os.environ.get("ROOSYNC_SHARED_PATH"),
                        help="shared state root (default: $ROOSYNC_SHARED_PATH)")
    parser.add_argument("--subdir", default=DEFAULT_SUBDIR,
                        help="subfolder under the shared path (default: %(default)s)")
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST,
                        help="fleet manifest providing the roster and the "
                             "per-machine declared choices (#5277, "
                             "machines.<machine>.choices) "
                             "(default: .claude/configs/fleet-manifest.json)")
    parser.add_argument("--template", default=DEFAULT_TEMPLATE,
                        help="settings template carrying the canonical "
                             "permissions.deny ENSURE-list (#5162); when it "
                             "cannot be read, deny falls back to consensus "
                             "equality (summary.denyJudgedBy) "
                             "(default: .claude/configs/settings.template.json)")
    parser.add_argument("--machines",
                        help="comma-separated roster overriding the manifest")
    parser.add_argument("--max-age-minutes", type=float, default=DEFAULT_MAX_AGE_MINUTES,
                        help="freshness threshold in minutes (default: %(default)s = "
                             "2 missed hourly publishing ticks)")
    parser.add_argument("--json", action="store_true", dest="json_output",
                        help="emit the view as JSON instead of the table")
    parser.add_argument("--now", help="freeze the clock (ISO 8601, tests only)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.shared_path:
        print("error: --shared-path or $ROOSYNC_SHARED_PATH is required", file=sys.stderr)
        return 2
    state_dir = os.path.join(args.shared_path, args.subdir)
    if not os.path.isdir(state_dir):
        print(f"error: state directory not found: {state_dir!r} "
              "(no seat is publishing yet?)", file=sys.stderr)
        return 2

    roster = session_view_fleet.load_roster(args.manifest, args.machines)
    now_s = session_view_fleet._parse_now(args.now) if args.now else session_view_fleet.datetime.datetime.now(
        session_view_fleet.datetime.timezone.utc
    ).timestamp()
    max_age_s = args.max_age_minutes * 60.0

    rows = [read_machine(state_dir, machine, now_s, max_age_s) for machine in roster]
    deny_canon = load_deny_canon(args.template)
    choices = load_machine_choices(args.manifest)
    drift, split, quorum = detect_drift(rows, deny_canon, choices)
    deny_judged_by = "canon-inclusion" if deny_canon is not None else "consensus-equality"

    if args.json_output:
        now_iso = session_view_fleet.datetime.datetime.fromtimestamp(
            now_s, tz=session_view_fleet.datetime.timezone.utc
        ).isoformat(timespec="seconds")
        print(json.dumps(build_json(rows, drift, split, quorum, args.max_age_minutes, now_iso,
                                    deny_judged_by),
                         indent=2, ensure_ascii=False))
    else:
        print(render_table(rows, drift, split, quorum, args.max_age_minutes))

    all_fresh = all(row["state"] == STATE_FRAIS for row in rows)
    return 0 if (all_fresh and not drift and not split) else 1


if __name__ == "__main__":
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
