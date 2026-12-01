#!/usr/bin/env python3
"""Regenerate fixtures/golden.json — synthetic inputs, outputs of the REAL floor.

    python make_fixtures.py --dashboard-ts <dashboard.ts> --tsx-cli <tsx/dist/cli.mjs> [--node node]

The inputs are synthetic summaries shaped like production (a ## title, the four
### sections). The expected outputs come from the TypeScript functions that
ts-bridge.ts extracts from dashboard.ts — never from floor.py, so the golden
file is an independent witness of the port. Needs node + tsx; CI only reads it.
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import floor  # noqa: E402
import measure  # noqa: E402

SECTIONS = ["Thèmes principaux", "Actions et résultats", "Décisions et métriques", "États transverses"]
TITLE = "## Résumé des 10 messages archivés"
THEME = "- [thème] : synthèse factuelle d'un point stable."
ACTION = "- [DONE] livraison de la PR #1234, fusionnée le 28/11."
DECISION = "- Plafond conservé à 5 Ko (décision du 17/11)."
STATE = "- fenêtre UAC attendue sur po-2024 pour la tâche planifiée."


def build(bullets, title=TITLE, pre="", trail=""):
    lines = []
    if pre:
        lines += [pre, ""]
    if title:
        lines += [title, ""]
    for name in bullets:  # insertion order — a non-canonical heading (Blocages) must pass through
        lines += [f"### {name}"] + bullets[name] + [""]
    text = "\n".join(lines)
    return (text[:-1] if text.endswith("\n") else text) + trail


def std(n_each=3):
    pool = [THEME, ACTION, DECISION, STATE]
    return {name: [f"{pool[k % 4]} (ligne {i + 1})" for i in range(n_each)] for k, name in enumerate(SECTIONS)}


def cases():
    under = build(std(2))
    tie = build({name: ["- aa", "- aa", "- aa"] for name in SECTIONS})
    prot = build(std(4))
    prot = prot + "\n- " + "état vivant le plus long, dernière ligne du document, jamais removable" * 2
    many = build({name: ["- x"] * 12 for name in SECTIONS})
    utf8 = build({
        "Thèmes principaux": ["- 状态跨领域 ligne 1", "- 🚨 ligne 2 avec émoji"],
        "Actions et résultats": ["- ação décorée", "- ação décorée 2"],
        "Décisions et métriques": ["- décision : ño"],
        "États transverses": ["- état : fenêtre UAC prévue", "- état : question Q-po2024-9 ouverte au registre",
                              "- état : organe dégradé (exit 1)"],
    })
    blocages = build({"Thèmes principaux": ["- un", "- deux"], "Blocages": ["- trois [vérifié 28/11 10:00Z]", "- quatre"],
                      "États transverses": ["- cinq"]})
    return [
        {"id": "under_cap", "text": under, "cap": floor.byte_len(under) + 1},
        {"id": "exact_cap", "text": under, "cap": floor.byte_len(under)},
        {"id": "cap_minus_one", "text": under, "cap": floor.byte_len(under) - 1},
        {"id": "tie_later_section_pays", "text": tie, "cap": floor.byte_len(tie) - 40},
        {"id": "last_line_protected", "text": prot, "cap": floor.byte_len(prot) - floor.byte_len(STATE) - 30},
        {"id": "trailing_blank_lines", "text": under + "\n\n", "cap": floor.byte_len(under) - 60},
        {"id": "preamble_segment", "text": build(std(3), pre="Note de la passe : texte avant le titre."), "cap": 760},
        {"id": "digit_transition_two_passes", "text": many, "cap": 200},
        {"id": "utf8_byte_budget", "text": utf8, "cap": 230},
        {"id": "one_heading_tail_path", "text": "### Thèmes principaux\n- a\n- b\n- c", "cap": 30},
        {"id": "no_heading_tail_path", "text": "un\ndeux\ntrois", "cap": 26},
        {"id": "hard_cut_single_line", "text": "é" * 300, "cap": 100},
        {"id": "skeleton_over_cap_tail_path", "text": build(std(3)), "cap": 90},
        {"id": "budget_zero_empty_body", "text": "ligne un\nligne deux\nligne trois", "cap": 20},
        {"id": "tiny_cap_marker_over_cap", "text": "### Thèmes principaux\n- a\n- b\n- c", "cap": 12},
        {"id": "blocages_heading_unsupported", "text": blocages, "cap": floor.byte_len(blocages) - 50, "expect": "unsupported"},
    ]

# Outputs of the tail path / hard cut: not the input minus whole lines.
NOT_SUBSEQUENCE = {"hard_cut_single_line", "skeleton_over_cap_tail_path", "budget_zero_empty_body",
                   "tiny_cap_marker_over_cap"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dashboard-ts", required=True)
    ap.add_argument("--tsx-cli", required=True)
    ap.add_argument("--node", default=None)
    args = ap.parse_args(argv)
    cs = cases()
    data = measure.run_bridge([{k: c[k] for k in ("id", "text", "cap")} for c in cs],
                              tempfile.mkdtemp(prefix="g8b-golden-"), SimpleNamespace(**vars(args)))
    by_id = {r["id"]: r for r in data["responses"]}
    golden = {"source": data["source"], "node": data["node"], "cases": []}
    for c in cs:
        r = by_id[c["id"]]
        golden["cases"].append({**c, "ts_out": r.get("out"), "ts_error": r.get("error"), "expect": c.get("expect", "parity")})
    out = HERE / "fixtures" / "golden.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(golden, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"golden: {len(golden['cases'])} cases, dashboard.ts sha256 {data['source']['sha256'][:12]}, node {data['node']}")
    for c in golden["cases"]:
        got = c["ts_out"] if c["ts_out"] is not None else f"<error {c['ts_error']}>"
        print(f"  {c['id']:34s} cap={c['cap']:5d} -> {len(got.split(chr(10))):3d} lines, {floor.byte_len(got):5d} B")
    return 0


if __name__ == "__main__":
    sys.exit(main())
