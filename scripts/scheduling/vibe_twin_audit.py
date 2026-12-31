"""Audit mesure avant re-attestation jumelle (#22267).

Usage : python -I vibe_twin_audit.py <notebook1.ipynb> [<notebook2.ipynb> ...]

Pour chaque carnet modifie par le relais, prouve que la modification est du
markdown SEUL : la sequence des cellules non-markdown (type, source, et
empreinte des sorties) doit etre identique a origin/main. C'est la mesure qui
permet de nommer la raison d'une re-attestation sur variation asymetrique
(`--reason ... --audit-kind manual`) au lieu de re-stamper a l'aveugle.

Sortie : une ligne JSON par carnet + une ligne verdict (derniere ligne).
Exit 0 = tous les carnets sont markdown-seul ; 1 = au moins un carnet bouge en
code/raw ou en sorties (le relais doit alors s'arreter, pas attester).
"""
import hashlib
import json
import subprocess
import sys

RELAY = r"D:/dev/CoursIA-vibe/_relay"


def blob(path, rev):
    p = subprocess.run(["git", "-C", RELAY, "show", f"{rev}:{path}"],
                       capture_output=True)
    if p.returncode != 0:
        raise SystemExit(f"git show {rev}:{path} -> {p.stderr[-300:]}")
    return json.loads(p.stdout.decode("utf-8"))


def sig(cell):
    src = "".join(cell.get("source", []))
    outs = cell.get("outputs", [])
    return (cell["cell_type"], src,
            hashlib.sha256(json.dumps(outs, sort_keys=True).encode()).hexdigest(),
            len(outs))


def audit(path):
    base = blob(path, "origin/main")["cells"]
    head = blob(path, "HEAD")["cells"]
    b_code = [sig(c) for c in base if c["cell_type"] != "markdown"]
    h_code = [sig(c) for c in head if c["cell_type"] != "markdown"]
    same = b_code == h_code
    added_md = sum(1 for c in head if c["cell_type"] == "markdown") - \
        sum(1 for c in base if c["cell_type"] == "markdown")
    rec = {
        "notebook": path.split("/")[-1],
        "non_markdown_base": len(b_code),
        "non_markdown_head": len(h_code),
        "code_outputs_identical": same,
        "added_markdown": added_md,
    }
    print(json.dumps(rec, ensure_ascii=False))
    return same


def main(argv):
    if not argv:
        print("usage: vibe_twin_audit.py <notebook.ipynb> [...]", file=sys.stderr)
        return 2
    results = [audit(p) for p in argv]
    ok = all(results)
    print(("AUDIT OK: markdown seul, cellules non-markdown identiques a origin/main"
           if ok else "AUDIT KO: des cellules non-markdown ou des sorties ont change"))
    return 0 if ok else 1


if __name__ == "__main__":
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))
