"""The processing of the modules at load: what pytest does with ``assert``, here for the phrases of the server.

``install()`` puts a finder in front of the others; a module ``src.*`` (not ``src/core/uz`` and not ``config.py``) that has Cyrillic in it is parsed, its
f-strings, ``.format``, ``+``, ``+=`` on a name, ``join``, the methods of a string and ``cap_first`` are replaced by calls of ``runtime`` (the same Russian
string comes back), compiled WITHOUT a ``.pyc`` and run.  The line
numbers of the source are kept, so a traceback is the same.  A module that cannot be processed is loaded as it is and named in ``FALLBACKS``.
"""
from __future__ import annotations

import ast
import builtins
import importlib.abc
import importlib.machinery
import importlib.util
import logging
import os
import sys
from typing import Dict, List, Optional, Set

from src.core.uz import catalog, registry, runtime
from src.core.uz.registry import CYR, Site, add_const, add_site

LOGGER = logging.getLogger("algo.uz")
OFF: List[str] = []                   # why the layer switched itself off at start (a broken file of the dictionary): the service then works in Russian only
PROCESSED: List[str] = []             # the files processed, by the place name
FALLBACKS: Dict[str, str] = {}        # file -> why it was loaded as it is
_SKIP_FILES = ("/src/core/config.py",)
_LOG_NAMES = {"logger", "log", "_logger", "LOGGER", "LOG", "logging"}
_LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}
_RE_NAMES = {"re", "regex", "_re"}
_RE_FUNCS = {"compile", "sub", "subn", "match", "search", "fullmatch", "findall", "finditer", "split", "escape"}
_DESCRIPTION_KEYWORDS = {"description", "summary", "response_description"}       # the descriptions of the schemas and routes are not answers …
_DESCRIBED_CALLS = {"Field", "Query", "Path", "Body", "Form", "File", "Header", "Cookie", "APIRouter", "FastAPI", "get", "post", "put", "patch", "delete", "api_route"}      # … of these calls only: ``DayOffApplied(summary=…)`` is an answer


def is_skipped_call(node: ast.Call) -> bool:
    """The calls whose arguments are not phrases of an answer: the journal (``logger.info``) and the regular expressions (``re.compile``)."""
    f = node.func
    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
        if f.attr in _LOG_METHODS and f.value.id in _LOG_NAMES:
            return True
        if f.attr in _RE_FUNCS and f.value.id in _RE_NAMES:
            return True
    return False


def _live_keywords(node: ast.Call):
    name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""
    return [k for k in node.keywords if name not in _DESCRIBED_CALLS or k.arg not in _DESCRIPTION_KEYWORDS]


_STR_METHODS = {"strip", "lstrip", "rstrip", "capitalize", "lower", "upper", "removeprefix", "removesuffix", "replace"}
_NOT_TEXT_CALLS = {"len", "int", "float", "sum", "abs", "min", "max", "range", "list", "tuple", "set", "sorted", "round", "dict", "enumerate", "zip"}
_DATE_CALLS = {"timedelta", "relativedelta", "combine", "utcnow", "toordinal", "total_seconds", "monotonic"}      # by the last name: ``timedelta(…)``, ``datetime.timedelta(…)``
_NOT_TEXT_OPERATORS = (ast.Sub, ast.Div, ast.FloorDiv, ast.Pow)
_NOT_TEXT_NODES = (ast.List, ast.Tuple, ast.Set, ast.Dict, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
# The functions that only put a name of a person together (or a key of a sort from it): never a phrase of the server, and a list of a centre calls them for every row.
DATA_FUNCTIONS = {"auth/payments_files.py:person_name", "auth/payments_files.py:staff_name", "auth/payments_service.py:PaymentService._sort_keys",
                  # the keys names are compared by: nobody reads them
                  "auth/student_identity.py:_punctuation_to_space", "auth/name_keys.py:_combine", "auth/name_keys.py:_marked", "auth/name_keys.py:name_key_strict", "auth/payroll_engine.py:_sort_name"}
_MONEY, _DATE, _NUMBER = {"money", "_money"}, {"ddmm", "period_text", "range_text", "date_text", "month_text", "day_text"}, {"num", "len"}


def _call_name(node: ast.AST) -> str:
    f = getattr(node, "func", None)
    return f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")


def kind_of(expr: ast.AST) -> str:
    """What a substitution is, as far as the code shows: ``money`` | ``date`` | ``number`` | ``other`` (two of one kind need a sample and ``read_by``)."""
    name = _call_name(expr)
    if name in _MONEY:
        return "money"
    if name in _DATE or name == "strftime":
        return "date"
    if name in _NUMBER or (isinstance(expr, ast.Constant) and isinstance(expr.value, (int, float))):
        return "number"
    return "other"


def not_text(node: ast.AST) -> bool:
    """The code itself shows that the value is a number, a span of time, a list or a tuple (a ``+`` of it is no phrase: the ledger adds days and sums thousands of times)."""
    if isinstance(node, ast.Constant):
        return not isinstance(node.value, str)
    if isinstance(node, _NOT_TEXT_NODES):
        return True
    if isinstance(node, ast.UnaryOp):
        return not_text(node.operand)
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, _NOT_TEXT_OPERATORS) or (isinstance(node.op, ast.Add) and (not_text(node.left) or not_text(node.right)))
    if isinstance(node, ast.Call):
        return _call_name(node) in _DATE_CALLS or (isinstance(node.func, ast.Name) and node.func.id in _NOT_TEXT_CALLS)
    return False


def _is_docstring(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)


class _Places(ast.NodeVisitor):
    """«file:function» of every Cyrillic constant that stands by itself (not a piece of an f-string, not a docstring, not a template of ``.format``)."""

    def __init__(self, rel: str) -> None:
        self.rel, self.stack, self.found = rel, [], {}

    def place(self) -> str:
        return place_of(self.rel, self.stack)

    def _scope(self, node, kind: str) -> None:
        body = getattr(node, "body", [])
        skip = body[0] if body and _is_docstring(body[0]) else None
        self.stack.append((kind, node.name))
        for child in ast.iter_child_nodes(node):
            if child is not skip:
                self.visit(child)
        self.stack.pop()

    def visit_FunctionDef(self, node):
        self._scope(node, "def")

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        self._scope(node, "class")

    def visit_Module(self, node):
        body = node.body
        for child in body[1:] if body and _is_docstring(body[0]) else body:
            self.visit(child)

    def visit_JoinedStr(self, node):
        for v in node.values:
            if isinstance(v, ast.FormattedValue):
                self.visit(v.value)

    def visit_Call(self, node):
        f = node.func
        if is_skipped_call(node):
            return
        if isinstance(f, ast.Attribute) and f.attr == "format" and isinstance(f.value, ast.Constant):
            for a in node.args:
                self.visit(a)
            for k in _live_keywords(node):
                self.visit(k.value)
            return
        self.visit(f)
        for a in node.args:
            self.visit(a)
        for k in _live_keywords(node):
            self.visit(k.value)

    def visit_Constant(self, node):
        if isinstance(node.value, str) and CYR.search(node.value):
            self.found.setdefault(node.value, set()).add(self.place())


def place_of(rel: str, stack) -> str:
    """The outermost function with its classes: ``auth/payments_texts.py:receipt_state_text``, ``auth/x.py:Class.method``, ``auth/x.py:<module>``."""
    names = []
    for kind, name in stack:
        names.append(name)
        if kind == "def":
            break
    return f"{rel}:{'.'.join(names) if names else '<module>'}"


def _one_text(sep: ast.AST, arg: ast.AST):
    """``x`` of ``" ".join(x.split())``, otherwise ``None``."""
    one = isinstance(sep, ast.Constant) and sep.value == " " and isinstance(arg, ast.Call) and not arg.args and not arg.keywords
    return arg.func.value if one and isinstance(arg.func, ast.Attribute) and arg.func.attr == "split" else None


class Rewriter(ast.NodeTransformer):
    """The f-string (with its own Cyrillic: a template of the dictionary; without: a glue), ``.format``, ``+``, ``+=`` on a name, ``join``, the methods of a string."""

    def __init__(self, rel: str) -> None:
        self.rel, self.stack, self.count = rel, [], 0

    def place(self) -> str:
        return place_of(self.rel, self.stack)

    def _scope(self, node, kind: str):
        self.stack.append((kind, node.name))
        if self.place() not in DATA_FUNCTIONS:
            self.generic_visit(node)
        self.stack.pop()
        return node

    def visit_FunctionDef(self, node):
        if not self.stack:                           # a function of the module that has a twin is handed to the twin AT its definition: ``from x import f`` gets the same
            twin = f"{self.rel.rsplit('/', 1)[-1][:-3]}.{node.name}"
            if twin in registry.TWINS:
                node.decorator_list.append(ast.fix_missing_locations(ast.copy_location(ast.Call(ast.Name("_uz_twin_", ast.Load()), [ast.Constant(twin)], []), node)))
        return self._scope(node, "def")

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        return self._scope(node, "class")

    def _call(self, name: str, args, node, keywords=()):
        new = ast.Call(ast.Name(name, ast.Load()), list(args), list(keywords))
        return ast.fix_missing_locations(ast.copy_location(new, node))

    def visit_FormattedValue(self, node):
        node.value = self.visit(node.value)      # the format_spec is left as it is
        return node

    def visit_JoinedStr(self, node):
        self.generic_visit(node)
        pieces, vals, kinds = [""], [], []
        for v in node.values:
            if isinstance(v, ast.Constant):
                pieces[-1] += v.value
            else:
                vals.append(ast.copy_location(ast.JoinedStr([v]), node))
                kinds.append(kind_of(v.value))
                pieces.append("")
        if not vals:
            return node
        esc = [p.replace("{", "{{").replace("}", "}}") for p in pieces]
        rufmt = "".join(e + "{%d}" % i for i, e in enumerate(esc[:-1])) + esc[-1]
        if not any(CYR.search(p) for p in pieces):
            if len(vals) == 1 and pieces == ["", ""]:
                return node                          # f"{x}" is x
            sid = add_site(Site(self.place(), node.lineno, "glue-fstring", rufmt=rufmt, subkinds=kinds, pieces=pieces))
            self.count += 1
            return self._call("_uz_fg_", [ast.Constant(sid)] + vals, node)
        sid = add_site(Site(self.place(), node.lineno, "fstring", key=rufmt, rufmt=rufmt, subkinds=kinds))
        self.count += 1
        return self._call("_uz_t_", [ast.Constant(sid)] + vals, node)

    def visit_BinOp(self, node):
        self.generic_visit(node)
        if not isinstance(node.op, ast.Add) or not_text(node.left) or not_text(node.right):
            return node
        sid = add_site(Site(self.place(), node.lineno, "add"))
        self.count += 1
        return self._call("_uz_add_", [ast.Constant(sid), node.left, node.right], node)

    def visit_AugAssign(self, node):
        self.generic_visit(node)
        if not isinstance(node.op, ast.Add) or not isinstance(node.target, ast.Name) or not_text(node.value):
            return node                              # an attribute or an item as the target: the target would be worked out twice
        sid = add_site(Site(self.place(), node.lineno, "iadd"))
        self.count += 1
        value = self._call("_uz_iadd_", [ast.Constant(sid), ast.Name(node.target.id, ast.Load()), node.value], node)
        return ast.fix_missing_locations(ast.copy_location(ast.Assign([ast.Name(node.target.id, ast.Store())], value), node))

    def visit_Call(self, node):
        f = node.func
        if is_skipped_call(node):
            return node                          # the journal of the server and the regular expressions are not answers
        node.func = self.visit(f)
        node.args = [self.visit(a) for a in node.args]
        for k in _live_keywords(node):           # a description of a schema or of a route stays as it is
            k.value = self.visit(k.value)
        if isinstance(f, ast.Attribute) and f.attr == "format":
            literal = isinstance(f.value, ast.Constant) and isinstance(f.value.value, str)
            if literal and not CYR.search(f.value.value):
                return node
            if isinstance(f.value, ast.Constant) and not literal:
                return node
            key = f.value.value if literal else None
            sid = add_site(Site(self.place(), node.lineno, "format", key=key, subkinds=[], literal=literal))
            self.count += 1
            return self._call("_uz_fmt_", [ast.Constant(sid), f.value] + node.args, node, node.keywords)
        if isinstance(f, ast.Attribute) and f.attr == "join" and len(node.args) == 1 and not node.keywords and not isinstance(node.args[0], ast.Starred):
            sid = add_site(Site(self.place(), node.lineno, "join"))
            self.count += 1
            text = _one_text(f.value, node.args[0])
            if text is not None:                     # the spaces of ONE text are put in order: the pair of that text, not a glue of its words
                return self._call("_uz_spaces_", [ast.Constant(sid), text], node)
            return self._call("_uz_join_", [ast.Constant(sid), f.value, node.args[0]], node)
        if isinstance(f, ast.Attribute) and f.attr in _STR_METHODS and not node.keywords:      # a keyword (``day.replace(tzinfo=None)``) is never a method of a string: the ledger calls it thousands of times
            sid = add_site(Site(self.place(), node.lineno, "method"))
            self.count += 1
            return self._call("_uz_m_", [ast.Constant(sid), ast.Constant(f.attr), f.value] + node.args, node, node.keywords)
        if isinstance(f, ast.Name) and f.id in ("cap_first", "low_first") and len(node.args) == 1 and not node.keywords and not isinstance(node.args[0], ast.Starred):
            sid = add_site(Site(self.place(), node.lineno, "cap"))
            self.count += 1
            return self._call("_uz_cap_", [ast.Constant(sid), ast.Constant(f.id), node.args[0]], node)
        return node


def _register_consts(code, found: Dict[str, Set[str]]) -> None:
    """The Cyrillic constants of the compiled code, by the OBJECT (the code object holds the objects that run)."""
    stack = [code]
    while stack:
        c = stack.pop()
        todo = list(c.co_consts)
        while todo:
            k = todo.pop()
            if isinstance(k, str):
                if k in found:
                    add_const(k, found[k])
            elif isinstance(k, (tuple, frozenset)):
                todo.extend(k)
            elif hasattr(k, "co_consts"):
                stack.append(k)


def relname(path: str) -> str:
    return path.replace("\\", "/").split("/src/")[-1]


def analyse(source: str, path: str):
    """What the processing finds in a module, without compiling it: ``(sites made, constants {text: {places}})``.  ``scripts/uz_extract.py`` reads THIS, so what is extracted is what is replaced."""
    rel = relname(path)
    tree = ast.parse(source, path)
    places = _Places(rel)
    places.visit(tree)
    before = len(registry.SITES)
    Rewriter(rel).visit(tree)
    return registry.SITES[before:], places.found


def process(source: str, path: str):
    """The code of a module with the phrases of the server replaced; raises when it cannot (the loader then loads the module as it is)."""
    rel = relname(path)
    tree = ast.parse(source, path)
    places = _Places(rel)
    places.visit(tree)
    rw = Rewriter(rel)
    tree = rw.visit(tree)
    ast.fix_missing_locations(tree)
    code = compile(tree, path, "exec", dont_inherit=True)
    _register_consts(code, places.found)
    PROCESSED.append(rel)
    return code


class _Loader(importlib.machinery.SourceFileLoader):
    def get_code(self, fullname):
        path = self.get_filename(fullname)
        try:
            source = importlib.util.decode_source(self.get_data(path))
        except Exception:                            # noqa: BLE001 - the standard loader says what is wrong
            return super().get_code(fullname)
        if not CYR.search(source):
            return super().get_code(fullname)       # nothing to build a Russian phrase from: the cached bytecode as always
        try:
            return process(source, path)
        except Exception as exc:                    # noqa: BLE001
            FALLBACKS[relname(path)] = f"{type(exc).__name__}: {exc}"[:200]
            LOGGER.error("uz_off why=the module %s is loaded as it is (%s)", relname(path), FALLBACKS[relname(path)].replace("\n", " "))
            return super().get_code(fullname)

    def exec_module(self, module):
        token = runtime.REG.set(runtime.PERMANENT)  # a phrase built while the module loads lives as long as the process
        try:
            super().exec_module(module)
        finally:
            runtime.REG.reset(token)


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name != "src" and not name.startswith("src."):
            return None
        if name == "src.core.uz" or name.startswith("src.core.uz."):
            return None
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        if spec is not None and isinstance(spec.loader, importlib.machinery.SourceFileLoader) and spec.origin and not spec.origin.replace("\\", "/").endswith(_SKIP_FILES):
            spec.loader = _Loader(spec.loader.name, spec.loader.path)
        return spec


_INSTALLED: List[object] = []


def switch_off(exc: BaseException) -> bool:
    """A file of the layer is broken: ONE line ERROR, the variable goes to ``0`` (every place that asks it, ``main_v2`` and ``uz_pairs`` too, is Russian), the service starts as it was."""
    why = f"{type(exc).__name__}: {exc}".replace("\n", " ")[:300]
    OFF.append(why)
    os.environ["ALGO_UZ_TEXTS"] = "0"
    LOGGER.error("uz_off why=%s", why)
    return False


def install() -> bool:
    """Put the finder in front of the others.  Everything the layer reads is read and checked FIRST; a broken file switches the layer off (the guard of CI stays red on the same file)."""
    if _INSTALLED:
        return True
    try:
        catalog.load()
        from src.core.uz import phrases, phrases_files, phrases_money, phrases_work      # noqa: F401  (the twins register themselves: before any module is processed)
        catalog.load_fields()                       # only checked here; the layer at the exit loads it (main_v2)
        catalog.load_keep()
        catalog.load_russian_only()
    except Exception as exc:                        # noqa: BLE001 - Uzbek is the decoration: payments are accepted whatever is wrong with it
        return switch_off(exc)
    for name, fn in runtime.HELPERS.items():
        setattr(builtins, name, fn)
    finder = _Finder()
    sys.meta_path.insert(0, finder)
    _INSTALLED.append(finder)
    return True


def load_all() -> None:
    """Every module of ``src.auth`` is loaded at the start.  Some are imported inside a function (``openings_excel``): their constants came into the table at the first request that needed them, and a word
    looked up by its text had one translation before and two after (UZ-С3, Opus №7)."""
    import importlib
    import pkgutil

    import src.auth as package

    for module in pkgutil.walk_packages(package.__path__, "src.auth."):
        importlib.import_module(module.name)
