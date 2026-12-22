"""UZ-С1 п. 14: the shadow run.  ``ALGO_UZ_TEXTS=1 pytest -p tests.uz_shadow <files>``

Every request of the tests is an Uzbek one (``X-Lang: uz``), the translation is a fake (every Cyrillic letter of a phrase of the dictionary becomes ``¤``; the twins write their real Uzbek),
and THE ANSWER IS NOT CHANGED: the layer only collects.  At the end a JSON per process goes to ``$UZ_SHADOW_OUT`` (a folder); ``python tests/uz_shadow.py merge DIR OUT.md`` makes the report:
by field - found (a pair) / constant / marked «no translation» with the reason / not found / «found, but Cyrillic inside»; all glue sites with what came of them; the places where a part with
Cyrillic that nobody recorded and that is no constant of ours (a name of a person? or a cut of our phrase?) went in as it is; the counters of the skips.  Nothing here is imported by the product.
"""
import json
import os
import re
import sys
from collections import Counter, defaultdict

import pytest

CYR = re.compile("[\u0400-\u04ff]")
STATE = {"fields": defaultdict(Counter), "examples": defaultdict(list), "notes": defaultdict(Counter), "note_text": {}, "off": False,
         "data_known": defaultdict(Counter), "data_known_ex": {}}


def fake(text: str) -> str:
    return CYR.sub("\u00a4", text)


def pytest_configure(config):
    if os.environ.get("ALGO_UZ_TEXTS") != "1":
        raise pytest.UsageError("the shadow run needs ALGO_UZ_TEXTS=1")
    from src.core.uz import catalog, outgoing, registry, runtime

    outgoing.load_fields()
    runtime.STATS["on"] = True                                  # the shadow run reads the counters
    runtime.NO_WHY = {}
    put_real = runtime.put

    def put_noted(reg, ru, uz, site=None, why=""):          # the places and the reasons of every skip (with one example), for the report
        if uz is None or (uz == ru and CYR.search(ru)):
            where = site if isinstance(site, str) else (f"{site.place}:{site.line}" if site is not None else "?")
            STATE["notes"][(why or "no_entry", where)]["n"] += 1
            STATE["note_text"].setdefault((why or "no_entry", where), re.sub(r"\d+", "N", ru)[:110])
        elif reg.get(ru) is not None and reg.get(ru) != uz:
            where = site if isinstance(site, str) else (f"{site.place}:{site.line}" if site is not None else "?")
            STATE["notes"][("two_translations", where)]["n"] += 1
            STATE["note_text"].setdefault(("two_translations", where), re.sub(r"\d+", "N", ru)[:110] + "  =>  " + str(reg.get(ru))[:50] + " | " + str(uz)[:50])
        return put_real(reg, ru, uz, site, why)

    runtime.put = put_noted
    runtime.numbers_of = lambda text: sorted(re.findall(r"\d+", text))          # the fake has no months; the real numbers check is tested on its own

    def resolve(ru, place):
        return {"ru": ru, "uz": fake(ru), "places": [place], "same": True}, ""

    catalog.resolve = resolve
    catalog.sample_ok = lambda entry: True
    registry.catalog = catalog
    registry.rebind_all()
    real = outgoing.translate_json

    def observe(raw, reg, route_key=""):
        def one(route, key, kind, ru, outcome, uz):
            why = ""
            if outcome == "no":
                why = runtime.NO_WHY.get(ru, "?")
            elif outcome == "found" and CYR.search(uz):
                outcome = "found_with_cyrillic"
            elif outcome == "missing":
                STATE["examples"][(route, key)].append(re.sub(r"\d+", "N", ru)[:120]) if len(STATE["examples"][(route, key)]) < 3 else None
            elif outcome == "data":                                    # a field of the kind «data» that holds a string the mechanism KNOWS (a pair of this request or a constant): a phrase of the server in a data field?
                known = outgoing.translate_string(ru, reg)[1]
                if known in ("found", "constant"):
                    STATE["data_known"][(route, key)][known] += 1
                    STATE["data_known_ex"].setdefault((route, key), re.sub(r"\d+", "N", ru)[:110])
            STATE["fields"][(route, key, kind or "?")][outcome + (":" + why if why else "")] += 1

        outgoing.OBSERVER = one
        try:
            real(raw, reg, route_key)
        finally:
            outgoing.OBSERVER = None
        return None                                                              # the answer goes out as it was

    outgoing.translate_json = observe

    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    init = TestClient.__init__

    def client_init(self, *a, **k):
        init(self, *a, **k)
        self.headers["X-Lang"] = "uz"

    TestClient.__init__ = client_init
    from fastapi import FastAPI

    def patched(build):
        def build_stack(self):
            stack = build(self)
            if any(getattr(m, "cls", None) is outgoing.UzOutgoing for m in self.user_middleware):
                return stack
            return ShadowLayer(stack)

        return build_stack

    Starlette.build_middleware_stack = patched(Starlette.build_middleware_stack)
    if "build_middleware_stack" in FastAPI.__dict__:                  # FastAPI has a stack of its own
        FastAPI.build_middleware_stack = patched(FastAPI.__dict__["build_middleware_stack"])


class ShadowLayer:
    """Collects the answer and hands it over unchanged; the observation is ``outgoing.translate_json`` (replaced above)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        from src.core.uz import outgoing, runtime

        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        reg, chunks, ct = {}, [], {"json": False}
        token, ptoken = runtime.REG.set(reg), runtime.PATH.set(scope)

        async def out(message):
            if message["type"] == "http.response.start":
                ct["json"] = b"application/json" in dict((k.lower(), v) for k, v in message.get("headers", ())).get(b"content-type", b"").lower()
            elif message["type"] == "http.response.body" and ct["json"]:
                chunks.append(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, receive, out)
        finally:
            runtime.REG.reset(token)
            runtime.PATH.reset(ptoken)
            if ct["json"] and chunks and sum(map(len, chunks)) < 8_000_000:
                try:
                    outgoing.translate_json(b"".join(chunks), reg, outgoing._route_key(scope))
                except Exception:                                               # noqa: BLE001
                    STATE["fields"][("?", "?", "?")]["observer_error"] += 1


def pytest_unconfigure(config):
    out = os.environ.get("UZ_SHADOW_OUT")
    if not out:
        return
    from src.core.uz import outgoing, rewrite, runtime

    os.makedirs(out, exist_ok=True)
    data = {
        "fields": [[*k, dict(v)] for k, v in STATE["fields"].items()],
        "examples": [[*k, v] for k, v in STATE["examples"].items()],
        "glue": [[*k, dict(v)] for k, v in runtime.GLUE.items()],
        "data_places": [[*k, dict(v)] for k, v in runtime.DATA_PLACES.items()],
        "data_known": [[*k, dict(v), STATE["data_known_ex"].get(k, "")] for k, v in STATE["data_known"].items()],
        "counts": dict(runtime.COUNTS), "unknown_fields": [[*k, n] for k, n in outgoing.UNKNOWN_FIELDS.items()],
        "fallbacks": dict(rewrite.FALLBACKS), "processed": len(rewrite.PROCESSED),
        "notes": [[why, where, dict(c), STATE["note_text"].get((why, where), "")] for (why, where), c in STATE["notes"].items()],
    }
    with open(os.path.join(out, f"shadow.{os.getpid()}.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)


# ------------------------------------------------------------------------------------------------------------------------------ the report


def merge(folder: str, out_path: str) -> None:
    fields, glue, data_places, counts, unknown, examples = defaultdict(Counter), defaultdict(Counter), defaultdict(int), Counter(), Counter(), defaultdict(set)
    fallbacks, processed = {}, 0
    notes, note_text = defaultdict(int), {}
    data_known, data_known_ex = defaultdict(Counter), {}
    for name in sorted(os.listdir(folder)):
        if not (name.startswith("shadow.") and name.endswith(".json")):
            continue
        d = json.load(open(os.path.join(folder, name), encoding="utf-8"))
        for r, k, kind, c in d["fields"]:
            fields[(r, k, kind)].update(c)
        for r, k, ex in d["examples"]:
            examples[(r, k)].update(ex)
        for p, line, kind, c in d["glue"]:
            glue[(p, line, kind)].update(c)
        for p, line, kind, c in d["data_places"]:
            data_places[(p, line, kind)] += c.get("data", 0)
        for why, where, c, text in d.get("notes", []):
            notes[(why, where)] += c.get("n", 0)
            note_text.setdefault((why, where), text)
        for r, k, c, ex in d.get("data_known", []):
            data_known[(r, k)].update(c)
            data_known_ex.setdefault((r, k), ex)
        counts.update(d["counts"])
        for r, k, n in d["unknown_fields"]:
            unknown[(r, k)] += n
        fallbacks.update(d["fallbacks"])
        processed = max(processed, d["processed"])
    total = Counter()
    by_key = defaultdict(Counter)
    for (r, k, kind), c in fields.items():
        for o, n in c.items():
            base = o.split(":")[0]
            total[base] += n
            by_key[(k, kind)][o] += n
    lines = ["# Shadow run of С1: what the server recognised", "", f"Modules processed {processed}; fallbacks {fallbacks or 'none'}.", "",
             "## Strings of the answers with Cyrillic, by outcome", "", "| outcome | strings |", "|---|---|"]
    lines += [f"| {o} | {n} |" for o, n in total.most_common()]
    lines += ["", "## By field name (kind text = looked up, data = never)", "", "| field | kind | outcomes |", "|---|---|---|"]
    for (k, kind), c in sorted(by_key.items(), key=lambda kv: -sum(kv[1].values()))[:150]:
        lines.append(f"| {k} | {kind} | " + ", ".join(f"{o}: {n}" for o, n in c.most_common(6)) + " |")
    lines += ["", "## Not found in a text field (examples with the digits masked)", ""]
    for (r, k), ex in sorted(examples.items()):
        if (k, "text") in by_key:
            lines.append(f"- `{k}` ({r}): " + " | ".join(sorted(ex)[:3]))
    lines += ["", "## Counters of the skips", "", ", ".join(f"{k} {v}" for k, v in counts.most_common()), "", "## Unknown field names (no kind in fields.json)", ""]
    lines += [f"- {k} on {r}: {n}" for (r, k), n in unknown.most_common(40)] or ["- none"]
    if notes:
        lines += ["", "## Skips by reason and place (one example, the digits masked)", "", "| times | reason | place | example |", "|---|---|---|---|"]
        lines += [f"| {n} | {why} | {where} | {note_text.get((why, where), '')} |" for (why, where), n in sorted(notes.items(), key=lambda kv: -kv[1])[:60]]
    lines += ["", "## A field of the kind «data» that holds a string the mechanism knows (a phrase of the server in a data field? or a person's text equal to a constant)", "",
              "| route | field | found / constant | example (digits masked) |", "|---|---|---|---|"]
    lines += [f"| {r} | {k} | {c.get('found', 0)} / {c.get('constant', 0)} | {data_known_ex.get((r, k), '')} |" for (r, k), c in sorted(data_known.items(), key=lambda kv: -sum(kv[1].values()))]
    lines += ["", "## Every glue site and what came of it", "", "| place:line | kind | outcomes |", "|---|---|---|"]
    for (p, line, kind), c in sorted(glue.items(), key=lambda kv: -sum(kv[1].values())):
        lines.append(f"| {p}:{line} | {kind} | " + ", ".join(f"{o}: {n}" for o, n in c.most_common()) + " |")
    lines += ["", "## Places where a part with Cyrillic nobody recorded went in as data (names of people and groups? or a cut of our phrase?)", "", "| place:line | kind | times |", "|---|---|---|"]
    lines += [f"| {p}:{line} | {kind} | {n} |" for (p, line, kind), n in sorted(data_places.items(), key=lambda kv: -kv[1])]
    open(out_path, "w", encoding="utf-8").write("\n".join(lines) + "\n")


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "merge":
    merge(sys.argv[2], sys.argv[3])
