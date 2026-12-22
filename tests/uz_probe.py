"""UZ-С2 probe: ``ALGO_UZ_TEXTS=1 UZ_PROBE_OUT=<folder> pytest -p tests.uz_probe <files>``  — every request of the tests is an Uzbek one with the REAL dictionary and the REAL twins; the answer is not changed
(the layer only observes).  For every string of a field of kind ``text`` the probe writes what the layer made of it: ``found`` (with the Uzbek text), ``constant``, ``missing`` / ``no`` (stays Russian).
``python tests/uz_probe.py merge DIR OUT.tsv`` joins the files (one row per Russian text with the digits kept: example, outcome, field, route, the test)."""
import json
import os
import re
import sys

import pytest

CYR = re.compile("[\u0400-\u04ff]")
ROWS: dict = {}
PLACE: dict = {}


def pytest_configure(config):
    if os.environ.get("ALGO_UZ_TEXTS") != "1":
        raise pytest.UsageError("the probe needs ALGO_UZ_TEXTS=1")
    from src.core.uz import outgoing, runtime

    outgoing.load_fields()
    runtime.NO_WHY = {}
    real_note = runtime.note

    def note(site, why, text=None, field=""):          # the place of every skip, by the Russian text
        if text:
            PLACE.setdefault(text, (site if isinstance(site, str) else (f"{site.place}:{site.line}" if site is not None else "?")))
        return real_note(site, why, text, field)

    runtime.note = note

    def one(route, key, kind, ru, outcome, uz):
        if kind != "text" or not CYR.search(ru):
            return
        why = runtime.NO_WHY.get(ru, "") if outcome in ("no", "missing") else ""
        if outcome == "found" and CYR.search(uz):
            outcome = "found_with_cyrillic"
        k = (re.sub(r"\d+", "N", ru), outcome)
        row = ROWS.setdefault(k, {"n": 0, "ru": ru, "uz": uz, "field": key, "route": route, "why": why, "place": PLACE.get(ru, ""), "test": os.environ.get("PYTEST_CURRENT_TEST", "")[:120]})
        row["n"] += 1

    outgoing.OBSERVER = one
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    from fastapi import FastAPI
    from tests.uz_shadow import ShadowLayer

    init = TestClient.__init__

    def client_init(self, *a, **k):
        init(self, *a, **k)
        self.headers["X-Lang"] = "uz"

    TestClient.__init__ = client_init

    def patched(build):
        def build_stack(self):
            stack = build(self)
            if any(getattr(m, "cls", None) is outgoing.UzOutgoing for m in self.user_middleware):
                return stack
            return ShadowLayer(stack)

        return build_stack

    Starlette.build_middleware_stack = patched(Starlette.build_middleware_stack)
    if "build_middleware_stack" in FastAPI.__dict__:
        FastAPI.build_middleware_stack = patched(FastAPI.__dict__["build_middleware_stack"])


def pytest_unconfigure(config):
    out = os.environ.get("UZ_PROBE_OUT")
    if not out:
        return
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, f"probe.{os.getpid()}.json"), "w", encoding="utf-8") as fh:
        json.dump([[*k, v] for k, v in ROWS.items()], fh, ensure_ascii=False)


def merge(folder, out_path):
    rows = {}
    for name in sorted(os.listdir(folder)):
        if name.startswith("probe.") and name.endswith(".json"):
            for mask, outcome, v in json.load(open(os.path.join(folder, name), encoding="utf-8")):
                cur = rows.setdefault((mask, outcome), v)
                if cur is not v:
                    cur["n"] += v["n"]
    with open(out_path, "w", encoding="utf-8") as fh:
        for (mask, outcome), v in sorted(rows.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            fh.write("\t".join([outcome, str(v["n"]), v["field"], v["route"], v["why"], v.get("place", ""), v["ru"].replace("\t", " ").replace("\n", " ⏎ "), v["uz"].replace("\t", " ").replace("\n", " ⏎ "), v["test"]]) + "\n")


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "merge":
    merge(sys.argv[2], sys.argv[3])
