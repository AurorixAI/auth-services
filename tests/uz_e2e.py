"""Helpers of the end-to-end Uzbek tests of part B (needs ``ALGO_UZ_TEXTS=1``): an Uzbek client, the dictionary of the lead plus the entries of ``new_c2_work.json`` that are not in it yet, and a spy on the exit layer
that says which strings of the answers stayed Russian (a person's own text excepted: the names the test gives)."""
import contextlib
import json
import os
import pathlib
import re

import pytest

CYR = re.compile("[\u0400-\u04ff]")
ROOT = pathlib.Path(__file__).resolve().parent.parent
ENABLED = os.environ.get("ALGO_UZ_TEXTS") == "1"
needs_uz = pytest.mark.skipif(not ENABLED, reason="the processed modules exist only with ALGO_UZ_TEXTS=1")


def extra_entries():
    return json.loads((ROOT / "tests/fixtures/uz_c2_work_entries.json").read_text(encoding="utf-8"))


@pytest.fixture
def uz_dictionary():
    """The dictionary of the lead + the entries not yet in it (``tests/fixtures/uz_c2_work_entries.json`` = ``new_c2_work.json``), put back after."""
    from src.core.uz import catalog, registry

    saved = list(catalog.ENTRIES)
    have = {(e["ru"], tuple(e["places"])) for e in saved}
    catalog.set_entries(saved + [e for e in extra_entries() if (e["ru"], tuple(e["places"])) not in have])
    registry.rebind_all()
    yield
    catalog.set_entries(saved)
    registry.rebind_all()


def uz_client(c):
    from src.core.uz.outgoing import UzOutgoing, load_fields

    load_fields()
    c.app.add_middleware(UzOutgoing)
    c.headers["X-Lang"] = "uz"
    return c


class Spy:
    """``with Spy() as spy: ...`` collects ``(route, field, kind, ru, outcome, uz)`` of every string the exit layer saw in an answer."""

    def __init__(self):
        self.seen = []

    def __enter__(self):
        from src.core.uz import outgoing

        outgoing.OBSERVER = lambda route, key, kind, ru, outcome, uz: self.seen.append((route, key, kind, ru, outcome, uz))
        return self

    def __exit__(self, *exc):
        from src.core.uz import outgoing

        outgoing.OBSERVER = None

    def russian(self, names=()):
        """The strings (of ANY kind of field: a field without a kind hides a phrase) that came out with Cyrillic once the names (people, groups, their own words) the test put in are taken away."""
        bad = []
        for route, key, kind, ru, outcome, uz in self.seen:
            if not CYR.search(ru):
                continue
            rest = uz
            for name in sorted(names, key=len, reverse=True):
                rest = re.sub(r"(?<!\w)" + re.escape(name) + r"(?!\w)", "", rest)
            if CYR.search(rest):
                bad.append((route, key, kind, ru))
        return bad

    def uz_of(self, ru_text):
        """The Uzbek text the layer made of a Russian string of an answer (``None``: it was not met)."""
        for route, key, kind, ru, outcome, uz in self.seen:
            if ru == ru_text:
                return uz
        return None

    def assert_clean(self, names=()):
        """No Cyrillic left but the names; the failure lists every field with its text (one line each)."""
        left = sorted({(r[0], r[1], r[2], r[3][:90]) for r in self.russian(names)})
        assert not left, "\n" + "\n".join(f"{a} | {b} | {c} | {d}" for a, b, c, d in left)
