#!/usr/bin/env python3
"""UZ-С1: the list of the phrases of the server for the translator, made by THE SAME reader as the processing at load (``src.core.uz.rewrite``):
what is extracted here is what is replaced there.  Not taken: the descriptions of schemas, the journal (``logger.*``), the regular expressions.

    PYTHONPATH=. python scripts/uz_extract.py [--out FILE] [--src DIR]

Prints the numbers; ``--out`` writes the JSON: ``phrases`` (templates of f-strings and ``.format``: ``ru`` with ``{0}``, ``places``, ``subs`` the kind of every
substitution, ``two_same`` = two or more substitutions: needs ``sample`` and ``read_by``, ``several`` = built in two or more functions: needs ``ctx`` or ``same``),
``constants`` (Russian constants of the code and where they stand), ``glue`` (every ``+``, ``+=``, ``join``, f-string without words of its own, method of a string)
and ``untouched`` (``%`` and ``*`` on a Russian literal, cuts of a phrase: the places nobody replaces).
"""
import argparse
import ast
import collections
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.core.uz import catalog, rewrite  # noqa: E402
from src.core.uz.registry import CYR  # noqa: E402

GLUE_KINDS = {"add", "iadd", "join", "glue-fstring", "method", "cap"}


def untouched(tree, rel):
    """The places the processing does not replace and that can carry a phrase: ``%`` / ``*`` on a Russian literal (the compiler folds ``*``), and the cuts ``x[:-1]``, ``x[1:]``."""
    found = []
    for n in ast.walk(tree):
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Mod, ast.Mult)) and isinstance(n.left, ast.Constant) and isinstance(n.left.value, str) and CYR.search(n.left.value):
            found.append({"file": rel, "line": n.lineno, "what": "% on a Russian literal" if isinstance(n.op, ast.Mod) else "* on a Russian literal"})
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Slice) and isinstance(n.value, (ast.Name, ast.Attribute, ast.Call)):
            lo, up = n.slice.lower, n.slice.upper
            neg = isinstance(up, ast.UnaryOp) or isinstance(lo, ast.UnaryOp)
            if neg or (isinstance(lo, ast.Constant) and lo.value == 1 and up is None):
                found.append({"file": rel, "line": n.lineno, "what": "a cut of a text: " + ast.unparse(n)[:60]})
    return found


def extract(src_dir: pathlib.Path = ROOT / "src"):
    phrases, constants, glue, cuts = {}, collections.defaultdict(set), [], []
    files = 0
    for path in sorted(src_dir.rglob("*.py")):
        rel = rewrite.relname(str(path))
        if rel.startswith("core/uz/") or rel == "core/config.py":
            continue
        source = path.read_text(encoding="utf-8")
        if not CYR.search(source):
            continue
        files += 1
        sites, found = rewrite.analyse(source, str(path))
        for text, places in found.items():
            constants[text] |= places
        for s in sites:
            if s.kind in GLUE_KINDS:
                glue.append({"place": s.place, "line": s.line, "kind": s.kind})
            elif s.kind in ("fstring", "format") and s.key is not None:
                e = phrases.setdefault(s.key, {"ru": s.key, "kind": s.kind, "places": set(), "lines": [], "subs": list(s.subkinds)})
                e["places"].add(s.place)
                e["lines"].append(s.place + ":" + str(s.line))
        cuts += untouched(ast.parse(source), rel)
    for e in phrases.values():
        e["places"] = sorted(e["places"])
        e["two_same"] = catalog.field_count(e["ru"]) >= 2
        e["several"] = len(e["places"]) >= 2
    consts = [{"ru": t, "places": sorted(p), "several": len(p) >= 2} for t, p in sorted(constants.items())]
    return {"files": files, "phrases": sorted(phrases.values(), key=lambda e: e["ru"]), "constants": consts, "glue": glue, "untouched": cuts}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--src", default=str(ROOT / "src"))
    args = ap.parse_args(argv)
    data = extract(pathlib.Path(args.src))
    print(f"files {data['files']}  templates {len(data['phrases'])}  (two substitutions: {sum(e['two_same'] for e in data['phrases'])}, several functions: {sum(e['several'] for e in data['phrases'])})  "
          f"constants {len(data['constants'])}  glue sites {len(data['glue'])}  untouched {len(data['untouched'])}")
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
