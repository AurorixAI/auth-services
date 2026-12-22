"""UZ-С1 п. 11-12: the extraction is the processing, the guard is red on every kind of fault it names, the fields of the answers all have a kind."""
import importlib
import json
import pathlib
import sys

import pytest

from src.core.uz import catalog, registry, rewrite

pytestmark = pytest.mark.time_limit(300)
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
uz_extract = importlib.import_module("uz_extract")
uz_check = importlib.import_module("uz_check")


@pytest.fixture(scope="module")
def extraction():
    return uz_extract.extract()


def test_12_the_extraction_is_the_processing_every_module_is_processed_and_the_sets_of_places_are_the_same(extraction):
    """What the translator gets is exactly what is replaced: the sites made by ``process`` of every module of ``src`` (compiled, as at load) equal the extracted ones; none falls back."""
    before = len(registry.SITES)
    made = {}
    for path in sorted((ROOT / "src").rglob("*.py")):
        rel = rewrite.relname(str(path))
        text = path.read_text(encoding="utf-8")
        if rel.startswith("core/uz/") or rel == "core/config.py" or not registry.CYR.search(text):
            continue
        n = len(registry.SITES)
        rewrite.process(text, str(path))                    # raises when a module cannot be processed (at load it would fall back to the source)
        for s in registry.SITES[n:]:
            if s.kind in ("fstring", "format") and s.key is not None:
                made.setdefault(s.key, set()).add(s.place)
    extracted = {p["ru"]: set(p["places"]) for p in extraction["phrases"]}
    assert made == extracted and len(made) > 500
    assert len(registry.SITES) > before


def test_the_extraction_does_not_take_descriptions_the_journal_or_regular_expressions(tmp_path):
    src = tmp_path / "src" / "auth"
    src.mkdir(parents=True)
    (src / "x.py").write_text(
        'import logging, re\nfrom pydantic import Field\nlogger = logging.getLogger("x")\nPATTERN = re.compile("Долг {0}")\n'
        'class M:\n    a: str = Field(description="Описание поля")\n'
        'def f(a):\n    logger.info(f"Журнал {a}")\n    return f"Нужное {a}"\n', encoding="utf-8")
    data = uz_extract.extract(tmp_path / "src")
    assert [p["ru"] for p in data["phrases"]] == ["Нужное {0}"] and [c["ru"] for c in data["constants"]] == []


def E(**more):
    return {"ru": "Долг {0}", "uz": "{0} qarz", "places": ["auth/x.py:f"], **more}


CODE = {"phrases": [{"ru": "Долг {0}", "places": ["auth/x.py:f"]}, {"ru": "Итого {0}", "places": ["auth/x.py:f", "auth/x.py:g"]},
                    {"ru": "Было {0}, стало {1}", "places": ["auth/x.py:f"]}], "constants": [{"ru": "Закрыто", "places": ["auth/x.py:<module>"]}]}
SAMPLE = {"args": ["1", "2"], "ru": "Было 1, стало 2", "uz": "1 edi, 2 boʻldi"}


@pytest.mark.parametrize("entry, word", [
    (E(places=["auth/x.py:nowhere"]), "no such phrase"),
    ({"ru": "Итого {0}", "uz": "{0} jami", "places": ["auth/x.py:f", "auth/x.py:g"]}, "ctx"),
    ({"ru": "Было {0}, стало {1}", "uz": "{0} edi, {1} boʻldi", "places": ["auth/x.py:f"]}, "sample"),
    ({"ru": "Было {0}, стало {1}", "uz": "{0} edi, {1} boʻldi", "places": ["auth/x.py:f"], "sample": dict(SAMPLE, uz="2 edi, 1 boʻldi"), "read_by": ["was", "became"]}, "sample.ru"),
    (E(uz="{nomi} qarz"), "differ"),
    (E(uz="{0} долг"), "Cyrillic"),
])
def test_the_guard_is_red_on_each_fault_it_names(entry, word):
    errors = uz_check.check_entries([entry], CODE)
    assert errors and any(word in message for _place, message in errors), errors


def test_the_guard_is_green_on_good_entries_and_names_a_place_and_what_to_do():
    good = [E(), {"ru": "Итого {0}", "uz": "{0} jami", "places": ["auth/x.py:f", "auth/x.py:g"], "same": True},
            {"ru": "Было {0}, стало {1}", "uz": "{0} edi, {1} boʻldi", "places": ["auth/x.py:f"], "sample": SAMPLE, "read_by": ["was", "became"]},
            {"ru": "Закрыто", "uz": "Yopilgan", "places": ["auth/x.py:<module>"]}]
    assert uz_check.check_entries(good, CODE) == []
    errors = uz_check.check_entries([E(places=["auth/x.py:nowhere"])], CODE)
    assert errors[0][0] == "auth/x.py:nowhere" and "fix the place" in errors[0][1]


def test_a_string_field_of_the_answers_without_a_kind_is_an_error_and_every_field_of_the_answers_has_one():
    assert uz_check.check_fields({"brand_new_text"})[0][0] == "fields.json"
    assert uz_check.check_fields(uz_check.openapi_string_names()) == []


def test_the_guard_exits_red_on_a_broken_dictionary_and_green_when_every_place_is_covered(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"entries": [{"ru": "Долг {0}", "uz": "{nomi}", "places": ["auth/nowhere.py:f"]}]}), encoding="utf-8")
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"entries": []}), encoding="utf-8")
    saved = list(catalog.ENTRIES)
    try:
        assert uz_check.main(["--dictionary", str(bad), "--no-openapi"]) == 1
        assert "ERROR auth/nowhere.py:f" in capsys.readouterr().out
        assert uz_check.main(["--dictionary", str(good), "--no-openapi"]) == 1                 # С2: strict - an empty dictionary leaves every phrase without an entry
        assert "ERROR " in capsys.readouterr().out
        ext = uz_extract.extract()
        every = {p.split(":")[0]: "test" for e in ext["phrases"] + ext["constants"] for p in e["places"]}
        only = tmp_path / "only.json"
        only.write_text(json.dumps(every), encoding="utf-8")
        assert uz_check.main(["--dictionary", str(good), "--no-openapi", "--russian-only", str(only)]) == 0       # ... unless the places are named as Russian on purpose
    finally:
        catalog.set_entries(saved)
        registry.rebind_all()


def test_the_places_nobody_replaces_are_listed(extraction):
    assert extraction["untouched"] and all({"file", "line", "what"} <= set(u) for u in extraction["untouched"])
