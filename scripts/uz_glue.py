#!/usr/bin/env python3
"""UZ-С6: the glues that lose their translation.  ``PYTHONPATH=. python scripts/uz_glue.py`` prints them; ``scripts/uz_check.py`` is red for a place that ``src/core/uz/glue_ok.json`` does not explain.

A phrase put together from parts (``f"{n} {word}"``, ``"…" + tail``) keeps its Uzbek pair only where the joint is safe (``runtime.joint_is_safe``: a separator, the end of a sentence, a bracket); every other joint is refused at
RUN time, the whole sentence goes out Russian and only the journal says so.  Here the source is read: a joint next to a part that is surely a text of the server (a Russian constant, a table of words, a function that returns
one) and that no value can make safe.  To close a place: write the sentence as ONE template, or give the function a twin, or explain it in ``glue_ok.json`` (a twin of the caller covers it, a file name, a key)."""
import ast
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.core.uz import runtime  # noqa: E402

CYR = re.compile("[\u0400-\u04ff]")
OK_FILE = ROOT / "src/core/uz/glue_ok.json"
TEXTS = (ast.Constant, ast.JoinedStr, ast.IfExp, ast.BoolOp, ast.BinOp, ast.Subscript, ast.Call, ast.Name)
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _name(node) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def _has_russian(node) -> bool:
    return any(isinstance(c, ast.Constant) and isinstance(c.value, str) and CYR.search(c.value) for c in ast.walk(node))


class Reader:
    """The modules of ``src`` with Russian texts: their tables of words and the functions that return such a text."""

    def __init__(self, src: pathlib.Path) -> None:
        self.trees = {}
        for path in sorted(src.rglob("*.py")):
            rel, source = str(path.relative_to(src)), path.read_text(encoding="utf-8")
            if not rel.startswith("core/uz/") and CYR.search(source):
                self.trees[rel] = ast.parse(source)
        self.tables = {t.id for tree in self.trees.values() for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None and _has_russian(n.value)
                       for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
        self.speakers = {"plural"}
        functions = [f for tree in self.trees.values() for f in tree.body if isinstance(f, FUNCTIONS) and _name(f.returns or f) != "bool"]
        for _ in range(4):                                       # a function that returns what another speaker returns is a speaker too
            self.speakers |= {f.name for f in functions if any(isinstance(r, ast.Return) and isinstance(r.value, TEXTS) and self.speaks(r.value) for r in ast.walk(f))}

    def speaks(self, node, local=frozenset()) -> bool:
        """The part is surely (also) a text of the server."""
        if _has_russian(node):
            return True
        for c in ast.walk(node):
            if isinstance(c, ast.Call) and _name(c.func) in self.speakers and (isinstance(c.func, ast.Name) or _name(c.func.value) not in ("", "self")):
                return True
            if isinstance(c, (ast.Name, ast.Attribute)) and ((_name(c) in self.tables and _name(c).isupper()) or _name(c) in local):
                return True
        return False


def _seam_is_safe(a, mid: str, b) -> bool:
    """``a`` / ``b``: the known text at the joint, or ``None`` (a value).  Safe when no value can make it unsafe - the rule of ``runtime.joint_is_safe`` over what the source shows."""
    if a == "" or b == "":
        return True
    if runtime._NEVER_SAFE_WORDS.match(re.sub(r"^[\W_]+", "", mid + (b or ""))):
        return False
    seam = (runtime._TAIL.search(a).group() if a else "") + mid + (runtime._HEAD.match(b).group() if b else "")
    return any(s in seam for s in runtime.SAFE_SEPARATORS) or bool(runtime._SENTENCE_BORDER.search(seam)) or (b or "").startswith(".") or seam.rstrip()[-1:] in tuple("(«")


def _edge(node, last: bool) -> set:
    """The texts that may stand at the end (``last``) or at the beginning of the part; ``None`` - a value, not known here."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.JoinedStr) and node.values:
        return _edge(node.values[-1 if last else 0], last)
    if isinstance(node, ast.IfExp):
        return _edge(node.body, last) | _edge(node.orelse, last)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _edge(node.right if last else node.left, last)
    return {None}


def _joints(node):
    """``(left part, text between, right part)`` of a glue; a template with words of its own is no glue."""
    if isinstance(node, ast.JoinedStr):
        pieces, values = [""], []
        for v in node.values:
            if isinstance(v, ast.Constant):
                pieces[-1] += v.value
            else:
                values.append(v.value)
                pieces.append("")
        if not any(CYR.search(p) for p in pieces):
            yield from zip(values, pieces[1:], values[1:])
    elif isinstance(node, (ast.BinOp, ast.AugAssign)) and isinstance(node.op, ast.Add):
        a, b = (node.left, node.right) if isinstance(node, ast.BinOp) else (node.target, node.value)
        if not any(isinstance(x, (ast.List, ast.ListComp, ast.Tuple)) or (isinstance(x, ast.Constant) and not isinstance(x.value, str)) for x in (a, b)):
            yield a, "", b
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join" and len(node.args) == 1:
        sep = node.func.value
        if isinstance(sep, ast.Constant) and isinstance(sep.value, str) and sep.value.strip():       # ``" / ".join(words)``: the same joint between any two of its items
            yield node.args[0], sep.value, node.args[0]


def risky(src: pathlib.Path = ROOT / "src") -> dict:
    """``{place: [line and text]}`` of the joints the runtime would refuse."""
    reader, out = Reader(src), {}

    def visit(rel, node, stack):
        for child in ast.iter_child_nodes(node):
            inner = stack + [child.name] if isinstance(child, FUNCTIONS + (ast.ClassDef,)) else stack
            if isinstance(child, FUNCTIONS) and not any(isinstance(p, FUNCTIONS) for p in path):
                look(f"{rel}:{'.'.join(inner)}", child)
            path.append(child)
            visit(rel, child, inner)
            path.pop()

    def look(place, function):
        local = {n.targets[0].id for n in ast.walk(function) if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                 and isinstance(n.value, (ast.JoinedStr, ast.IfExp, ast.BinOp, ast.Constant, ast.Call)) and reader.speaks(n.value)}
        for node in ast.walk(function):
            for a, mid, b in _joints(node):
                if (reader.speaks(a, local) or reader.speaks(b, local)) and not all(_seam_is_safe(x, mid, y) for x in _edge(a, True) for y in _edge(b, False)):
                    out.setdefault(place, set()).add(f"{node.lineno}: {ast.unparse(node)[:110]}")

    path = []
    for rel, tree in reader.trees.items():
        visit(rel, tree, [])
    return {place: sorted(lines) for place, lines in sorted(out.items())}


def load_ok(path=None) -> dict:
    return {k: v for k, v in json.loads(pathlib.Path(path or OK_FILE).read_text(encoding="utf-8")).items() if not k.startswith("_")}


if __name__ == "__main__":
    explained = load_ok() if OK_FILE.exists() else {}
    for where, found in risky().items():
        print(("ok   " if where in explained else "OPEN ") + where, *found, sep="\n       ")
