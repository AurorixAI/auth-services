"""UZ-С2 п. 5 (part B): the guard is strict, the console of the team stays Russian, the texts that the cabinets share with the console are Uzbek, the fields of the answers have a kind.

The strict guard runs on a synthetic code (an extraction made by hand), the exit layer on a small app, the shared texts on the real app in a child process (the hook needs the variable).
"""
import importlib
import json
import pathlib
import re
import sys

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from src.core.uz import catalog, outgoing
from tests.test_uz_c1_core import child

pytestmark = pytest.mark.time_limit(240)
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
uz_check = importlib.import_module("uz_check")
uz_extract = importlib.import_module("uz_extract")


# ------------------------------------------------------------------------------------------------------------------------------ the strict guard

CODE = {"phrases": [{"ru": "Долг {0}", "places": ["auth/x.py:f"]}, {"ru": "Итого {0}", "places": ["auth/x.py:g", "auth/y.py:Svc.h"]},
                    {"ru": "Консоль {0}", "places": ["auth/platform_team_router.py:list_staff"]}],
        "constants": [{"ru": "Закрыто", "places": ["auth/x.py:<module>"]}], "glue": [{"place": "auth/z.py:k", "line": 1, "kind": "add"}]}


def test_a_phrase_without_an_entry_is_an_error_but_not_in_russian_only_nor_in_a_function_with_a_twin():
    missing = uz_check.missing_entries([], CODE)
    assert len(missing) == 5          # the templates and the whole constant
    only = {"auth/platform_team_router.py": "the console"}
    errors = uz_check.check_strict(missing, only, set())
    assert sorted(p for p, _ in errors) == ["auth/x.py:<module>", "auth/x.py:f", "auth/x.py:g", "auth/y.py:Svc.h"]
    assert all("no entry" in m and "russian_only.json" in m for _, m in errors)
    assert [p for p, _ in uz_check.check_strict(missing, only, {"x.f", "x.g"})] == ["auth/x.py:<module>", "auth/y.py:Svc.h"]          # a twin of module.function covers the phrase built inside it
    assert uz_check.check_strict(missing, {**only, "auth/x.py:f": "why", "auth/x.py:g": "why", "auth/y.py:Svc.h": "why"}, set(), {"Закрыто": ["auth/x.py:<module>"]}) == []       # a place with the function; Class.method counts as the method


def test_an_item_of_russian_only_whose_place_is_gone_or_has_no_reason_is_an_error():
    table = {"auth/platform_team_router.py": "the console", "auth/gone.py": "was a console", "auth/x.py:renamed": "the old name", "auth/y.py:h": "  "}
    errors = dict(uz_check.check_russian_only(table, CODE))
    assert "auth/gone.py" in errors and "no longer in the code" in errors["auth/gone.py"]
    assert "auth/x.py:renamed" in errors
    assert "write the reason" in errors["auth/y.py:h"]
    assert "auth/platform_team_router.py" not in errors


def test_the_real_russian_only_list_has_no_stale_item_and_names_the_places_of_the_spec():
    table = catalog.load_russian_only()
    assert uz_check.check_russian_only(table, uz_extract.extract()) == []
    for key in ("auth/demo_requests.py", "auth/demo_request_choices.py", "auth/money_reconcile.py", "auth/pay_tails_report.py", "core/startup_guard.py",
                "auth/business_clock.py", "auth/name_keys.py", "auth/student_identity.py", "mail/render.py:_prepare", "auth/platform_team_router.py"):
        assert key in table and table[key].strip()
    for key in ("auth/platform_blocks.py", "auth/platform_errors.py", "auth/platform_validation.py"):         # texts the cabinets show: never here
        assert key not in table


def test_the_phrases_of_the_files_that_the_cabinets_share_with_the_console_have_entries_in_the_new_file():
    new = json.loads((ROOT / "tests/fixtures/uz_c2_work_entries.json").read_text(encoding="utf-8"))          # the entries not yet in uz.json
    dictionary = json.loads(pathlib.Path(catalog.DICTIONARY_PATH).read_text(encoding="utf-8"))["entries"]
    base = {(e["ru"], p) for e in dictionary for p in e["places"]} | {(e["ru"], p) for e in new for p in e["places"]}
    shared = ("auth/platform_blocks.py", "auth/platform_errors.py", "auth/platform_validation.py", "auth/platform_common.py")
    extraction = uz_extract.extract()
    gaps = [(p["ru"], pl) for p in extraction["phrases"] for pl in p["places"] if pl.startswith(shared) and (p["ru"], pl) not in base]
    gaps += [(c["ru"], pl) for c in extraction["constants"] for pl in c["places"] if pl.startswith(shared) and (c["ru"], pl) not in base]
    assert gaps == []
    assert all(not any("\u0400" <= ch <= "\u04ff" for ch in e["uz"]) for e in new)


# ------------------------------------------------------------------------------------------------------------------------------ the exit layer

FIELDS = {"detail": "Проверьте заполнение формы", "code": "validation_error", "fields": {"email": "Почта: обязательное поле"},
          "2026-11-23_lesson-mon": {"hint": "Закрыто", "note": "Закрыто"}, "centre_text": "Закрыто", "by_name": "Закрыто"}
ENTRIES = [{"ru": "Проверьте заполнение формы", "uz": "Formani toʻldirishni tekshiring", "places": ["auth/x.py:<module>"]},
           {"ru": "Почта: обязательное поле", "uz": "Pochta: majburiy maydon", "places": ["auth/x.py:<module>"]},
           {"ru": "Закрыто", "uz": "Yopilgan", "places": ["auth/x.py:<module>"]}, {"ru": "Математика", "uz": "Matematika", "places": ["auth/x.py:<module>"]}]


def exit_app(texts):
    app = FastAPI()

    @app.get("/api/v1/platform/users")
    def console():
        return JSONResponse(texts)

    @app.get("/api/v1/platform")
    def console_root():
        return JSONResponse(texts)

    @app.get("/api/v1/platformer")
    def other():
        return JSONResponse(texts)

    @app.get("/api/v1/auth/form")
    def cabinet():
        return JSONResponse(texts)

    app.add_middleware(outgoing.UzOutgoing)
    return app


@pytest.fixture
def layer(monkeypatch):
    outgoing.load_fields()
    saved = list(catalog.ENTRIES)
    catalog.set_entries(ENTRIES)
    from src.core.uz import runtime

    monkeypatch.setattr(runtime, "PERMANENT", {k: v for k, v in ((e["ru"], e["uz"]) for e in ENTRIES)})        # the phrases as if built by the code
    yield TestClient(exit_app(FIELDS))
    catalog.set_entries(saved)


def test_the_console_stays_russian_whatever_the_language_and_the_cabinet_does_not(layer):
    uz = {"X-Lang": "uz"}
    for path in ("/api/v1/platform/users", "/api/v1/platform"):
        assert layer.get(path, headers=uz).json() == FIELDS == layer.get(path).json()
    cabinet = layer.get("/api/v1/auth/form", headers=uz).json()
    assert cabinet["detail"] == "Formani toʻldirishni tekshiring"
    assert layer.get("/api/v1/platformer", headers=uz).json()["detail"] == "Formani toʻldirishni tekshiring"      # the prefix is a whole segment
    assert layer.get("/api/v1/auth/form").json() == FIELDS


def test_the_values_of_a_fields_map_are_phrases_and_a_date_key_is_ours_not_a_phrase(layer):
    body = layer.get("/api/v1/auth/form", headers={"X-Lang": "uz"}).json()
    assert body["fields"] == {"email": "Pochta: majburiy maydon"}
    assert body["2026-11-23_lesson-mon"] == {"hint": "Yopilgan", "note": "Закрыто"}          # the key is not a phrase, its children are looked up by their own names
    assert body["centre_text"] == "Yopilgan" and body["by_name"] == "Закрыто"          # centre_text is a sentence of the server, by_name a name of a person


def test_the_fields_of_the_answers_without_a_kind_of_the_c1_report_have_one():
    raw = catalog.load_fields()
    for name in "centre_text holiday_text held_text savedText money_text lineText zero_text cardText askText limitText notes lesson_type_label".split():
        assert name in raw["text"] and name not in raw["data"]
    for name in "by_name decided_by_name reason_by_name reviewed_by_name studentName teacherFirstName teacherLastName".split():
        assert name in raw["data"] and name not in raw["text"]
    assert outgoing.kind_of("2026-11-23_lesson-mon", "GET /x") == outgoing.kind_of("2030-01-02_lesson-l9", "GET /x") == "data"
    assert outgoing.kind_of("lesson-mon", "GET /x") is None


# ------------------------------------------------------------------------------------------------------------------------------ the real app: shared texts and the console

PROBE = """
    import json
    from fastapi.testclient import TestClient
    import src.api.main_v2 as m
    from src.core.uz import catalog, registry
    catalog.load()
    registry.rebind_all()
    out = {}
    cab = TestClient(m.app)
    con = TestClient(m.app, base_url="https://console.algolab.me")
    for lang in (None, "uz"):
        h = {"X-Lang": lang} if lang else {}
        r = con.post("/api/v1/platform/auth/login", json={}, headers=h)
        out["console_" + str(lang)] = [r.status_code, r.json()]
        r = cab.post("/api/v1/public/demo-requests", json={}, headers=h)          # the 422 of the new routes with a map of fields: the same handler as the invites and the password reset
        out["form_" + str(lang)] = [r.status_code, r.json()]
    print(json.dumps(out, ensure_ascii=False))
"""


def test_a_real_422_with_a_map_of_fields_is_uzbek_and_the_console_answer_is_russian_byte_for_byte():
    res = child(PROBE, True)
    assert res["console_uz"] == res["console_None"]          # a console request is Russian with X-Lang: uz
    assert res["console_None"] == [422, {"detail": "Проверьте заполнение формы", "code": "validation_error",
                                          "fields": {"email": "Почта: обязательное поле", "password": "Укажите пароль"}}]
    assert res["form_None"][0] == res["form_uz"][0] == 422 and res["form_None"][1]["detail"] == "Проверьте заполнение формы"
    assert res["form_uz"][1]["detail"] == "Formani toʻldirishni tekshiring"
    assert res["form_uz"][1]["fields"]["email"] == "Elektron pochta: majburiy maydon" and res["form_uz"][1]["fields"]["phone"] == "Telefon: majburiy maydon"
    assert res["form_uz"][1]["code"] == "validation_error"


def test_a_whole_constant_without_an_entry_is_red_and_an_entry_a_keep_or_russian_only_makes_it_green(tmp_path, capsys, monkeypatch):
    """The exit code of the guard on the real tree: every phrase and constant is covered by a russian_only file, except one constant that stays bare."""
    monkeypatch.setattr(uz_check, "check_glue", lambda *a: [])          # the glues have their own test (test_uz_c7) and their own list of the real russian_only places
    extraction = uz_extract.extract()
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"entries": []}), encoding="utf-8")
    every = {pl.split(":")[0]: "test" for p in extraction["phrases"] for pl in p["places"]}
    keep = {}
    for c in extraction["constants"]:
        for pl in c["places"]:
            if pl.split(":")[0] not in every:
                keep.setdefault(c["ru"], []).append(pl)
    bare_ru, bare_places = next((ru, pls) for ru, pls in sorted(keep.items()) if len(pls) == 1 and not ru.isspace())
    only, keep_f = tmp_path / "only.json", tmp_path / "keep.json"
    only.write_text(json.dumps(every), encoding="utf-8")
    args = ["--dictionary", str(good), "--no-openapi", "--russian-only", str(only), "--keep", str(keep_f)]
    keep_f.write_text(json.dumps({k: v for k, v in keep.items() if k != bare_ru}), encoding="utf-8")
    saved = list(catalog.ENTRIES)
    try:
        assert uz_check.main(args) == 1                                                                           # one constant has nothing: red
        assert f"ERROR {bare_places[0]}: no entry for" in capsys.readouterr().out
        keep_f.write_text(json.dumps(keep), encoding="utf-8")
        assert uz_check.main(args) == 0                                                                           # kept on purpose: green
        keep_f.write_text(json.dumps({k: v for k, v in keep.items() if k != bare_ru}), encoding="utf-8")
        good.write_text(json.dumps({"entries": [{"ru": bare_ru, "uz": "x", "places": bare_places, "numbers_ok": "a stand-in text of this test"}]}), encoding="utf-8")
        assert uz_check.main(args) == 0                                                                           # an entry of the dictionary: green
        keep_f.write_text(json.dumps({**keep, "Нет такого": ["auth/gone.py:f"]}), encoding="utf-8")
        assert uz_check.main(args) == 1 and "keep.json" in capsys.readouterr().out                                # a pair of the keep whose place is gone: red
        every[bare_places[0].split(":")[0]] = "test"                                                              # russian_only covers the whole file: green
        only.write_text(json.dumps(every), encoding="utf-8")
        keep_f.write_text(json.dumps({k: v for k, v in keep.items() if k != bare_ru}), encoding="utf-8")
        good.write_text(json.dumps({"entries": []}), encoding="utf-8")
        assert uz_check.main(args) == 0
    finally:
        catalog.set_entries(saved)


def _routes(routes):
    """Every route object of the application, those of the included routers too (FastAPI includes lazily; the object is the one the layer meets in ``scope["route"]``)."""
    for route in routes:
        if hasattr(route, "original_router"):
            yield from _routes(route.original_router.routes)
        else:
            yield route


def _inner_fields(spec, defs):
    """The names of the fields of every model a field of an answer holds."""
    return {key for ref in re.findall(r'"#/\$defs/([^"]+)"', json.dumps(spec)) for key in defs[ref].get("properties") or {}}


def _route_answers():
    """``{"METHOD /path" as the layer builds it: {name of a field: names of the fields of what it holds}}`` of the real application; ``None`` for a route that declares no model of its answer."""
    from src.api import main_v2

    found = {}
    for route in _routes(main_v2.app.routes):
        model, fields = getattr(route, "response_model", None), None
        if model is not None:
            schema, fields = TypeAdapter(model).json_schema(mode="serialization"), {}
            defs = schema.get("$defs", {})
            for node in (schema, *defs.values()):
                for name, spec in (node.get("properties") or {}).items():
                    fields.setdefault(name, set()).update(_inner_fields(spec, defs))
        for method in getattr(route, "methods", None) or ():
            found[outgoing._route_key({"method": method, "route": route})] = fields
    return found


def test_every_rule_of_a_route_names_a_real_route_and_a_real_field_of_its_answer():
    """LESSONS 348: a rule under a key nobody builds (``GET /auth/org/...``) changes nothing and says nothing.  A field of a free dictionary (the money of a void) is in no model: its name is then a key the code of the server writes."""
    routes, bad = _route_answers(), []
    code = "".join(f.read_text(encoding="utf-8") for f in (pathlib.Path(outgoing.__file__).parents[2] / "auth").glob("*.py"))
    rules = json.loads((pathlib.Path(outgoing.__file__).parent / "fields.json").read_text(encoding="utf-8"))["routes"]
    for rule in rules:
        route, _, field = rule.partition("|")
        parent, _, key = field.rpartition(".")
        if route not in routes:
            bad.append(f"no route: {rule}")
        elif routes[route] is None:
            continue
        elif parent and key not in routes[route].get(parent, ()):
            bad.append(f"no such field inside {parent}: {rule}")
        elif not parent and key not in routes[route] and f'"{key}":' not in code:
            bad.append(f"no field: {rule}")
    assert rules and bad == []


@pytest.mark.parametrize("route, parent, kind", [
    ("POST /org/days-off/preview", "blocked", "text"), ("POST /org/days-off", "keptWaiting", "text"), ("POST /org/days-off/{day_off_id}/apply", "blocked", "text"),
    ("POST /org/days-off/{day_off_id}/void", "kept", "text"), ("POST /org/attendance/excuses/review-bulk", "skipped", "text"),
    ("POST /org/days-off", "dayOff", "pair"), ("POST /org/days-off", "", "pair"), ("GET /org/memberships/{membership_id}/statement", "details", "pair"),
])
def test_the_reason_a_person_wrote_is_data_and_the_reason_of_the_server_beside_a_lesson_is_text(route, parent, kind):
    """A person's reason is never looked up among the constants: ``pair`` (С3) is found only by an exact pair of the request; the reason of the server beside a lesson is text."""
    outgoing.load_fields()
    assert outgoing.kind_of("reason", route, parent) == kind


@pytest.mark.parametrize("route, parent, key", [
    ("GET /org/payroll/sheets/{sheet_id}/diff", "", "reasons"), ("GET /org/attendance/open-actions/by-month", "months", "title"), ("GET /org/one-off-decisions", "items", "title"),
    ("GET /org/one-off-decisions/decided", "items", "title"), ("PUT /org/settings/payments", "", "replaces_today"),
])
def test_the_words_of_the_server_the_screen_puts_beside_translated_ones_are_text(route, parent, key):
    """Opus С2 №1, 2, 4, 8: the reasons of a difference come in two fields and the screen drops the repeats by equal text: one of them in Russian is the same reason twice."""
    outgoing.load_fields()
    assert outgoing.kind_of(key, route, parent) == "text"
