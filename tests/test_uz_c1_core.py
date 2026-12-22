"""UZ-С1 step 1: the processing of the modules, the list of a request, the dictionary with the places, the layer at the exit.

The processed source is made here by ``rewrite.process`` on small modules (no hook, no database), so the file runs in the ordinary suite and in the one with
``ALGO_UZ_TEXTS=1`` alike.  Tests 1 and 2 of the spec start whole processes: with and without the variable.
"""
import builtins
import contextlib
import json
import os
import subprocess
import sys
import textwrap
import threading
import traceback
import types
from types import SimpleNamespace

import pytest

from src.core.uz import catalog, outgoing, registry, rewrite, runtime

pytestmark = pytest.mark.time_limit(240)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NBSP = "\u00a0"


def entry(ru, uz, places, **more):
    return {"ru": ru, "uz": uz, "places": places, **more}


@pytest.fixture
def uz(monkeypatch):
    """The calls the processed code makes are reachable (as the hook makes them), the dictionary is the test's own, and it is put back after."""
    for name, fn in runtime.HELPERS.items():
        monkeypatch.setattr(builtins, name, fn, raising=False)
    saved = list(catalog.ENTRIES)
    consts, by_text, their_places = dict(registry.CONSTS), {k: list(v) for k, v in registry.BY_TEXT.items()}, {k: set(c.places) for k, c in registry.CONSTS.items()}      # the constants of the copies must not stay: the same word of a real module would get two translations
    monkeypatch.setitem(runtime.STATS, "on", True)                  # the counters are read here
    saved_pairs = dict(runtime.PERMANENT)             # the sentences the real modules built at their load: the tests after this one need them (UZ-С2 B2)
    runtime.COUNTS.clear()
    runtime.PERMANENT.clear()
    made = []

    def load(rel, source, entries=(), package=None):
        catalog.set_entries(list(entries))
        code = rewrite.process(textwrap.dedent(source), f"/app/src/{rel}")
        ns = {"__name__": "synthetic." + rel.replace("/", ".")}
        if package:                                   # the real file of the code, processed as a copy: its relative imports are those of the package
            ns.update(__name__=package + ".uzcopy_" + rel.rsplit("/", 1)[-1][:-3], __package__=package)
        module = types.ModuleType(ns["__name__"])          # a real module object: a dataclass looks its own module up in sys.modules
        module.__dict__.update(ns)
        sys.modules[module.__name__] = module
        made.append(module.__name__)
        token = runtime.REG.set(runtime.PERMANENT)
        try:
            exec(code, module.__dict__)
        finally:
            runtime.REG.reset(token)
        return module

    @contextlib.contextmanager
    def request():
        reg = {}
        token = runtime.REG.set(reg)
        try:
            yield reg
        finally:
            runtime.REG.reset(token)

    yield SimpleNamespace(load=load, request=request)
    for name in made:
        sys.modules.pop(name, None)
    catalog.set_entries(saved)
    runtime.PERMANENT.clear()
    runtime.PERMANENT.update(saved_pairs)
    registry.CONSTS.clear()
    registry.CONSTS.update(consts)
    registry.BY_TEXT.clear()
    registry.BY_TEXT.update(by_text)
    for k, c in registry.CONSTS.items():
        c.places.clear()
        c.places.update(their_places[k])
    registry.rebind_all()


def child(code, with_variable):
    env = {k: v for k, v in os.environ.items() if k != "ALGO_UZ_TEXTS"}
    env.update(PYTHONPATH=ROOT)
    if with_variable:
        env["ALGO_UZ_TEXTS"] = "1"
    done = subprocess.run([sys.executable, "-W", "ignore", "-c", textwrap.dedent(code)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=200)
    assert done.returncode == 0, done.stderr[-1500:]
    return json.loads(done.stdout.strip().splitlines()[-1])


# ------------------------------------------------------------------------------------------------------------------------------ test 1 and 2

PROBE = """
    import builtins, json, sys, traceback
    from datetime import date
    import src.api.main_v2 as m
    import src.auth.payments_texts as pt
    res = {}
    res["money"] = pt.money(1350000)
    res["receipt"] = pt.receipt_state_text(100000, 0, cover="Оплачено до 14.11")
    res["stale"] = [pt.stale_text(k, 100000, 70000) for k in ("debt", "refundable", "advance", "pay_unpaid", "pay_advance")]
    res["period"] = [pt.period_text(date(2026, 9, 15), date(2026, 10, 14)), pt.range_text(date(2026, 11, 24), date(2027, 1, 3), 2026)]
    res["refund"] = [pt.refund_backdated_refusal(date(2026, 11, 3), 50000, None), pt.refund_backdated_refusal(date(2026, 11, 3), 0, date(2026, 11, 9))]
    res["opening"] = pt.opening_over_payments_text(600000, date(2027, 1, 20))
    try:
        pt.refund_backdated_refusal("not a date", 1, None)
    except Exception as e:
        res["exc"] = [type(e).__name__, str(e), [(f.name, f.lineno) for f in traceback.extract_tb(e.__traceback__)][-1:]]
    uzmods = sorted(k for k in sys.modules if k == "src.core.uz" or k.startswith("src.core.uz."))
    rw = sys.modules.get("src.core.uz.rewrite")
    res["__meta"] = {"uz_modules": uzmods[:1], "helpers": hasattr(builtins, "_uz_t_"), "loader": type(pt.__spec__.loader).__name__,
                     "layers": [x.cls.__name__ for x in m.app.user_middleware], "processed": len(rw.PROCESSED) if rw else 0, "fallbacks": dict(rw.FALLBACKS) if rw else {}}
    print(json.dumps(res, ensure_ascii=False))
"""


def test_1_without_the_variable_nothing_is_processed():
    meta = child(PROBE, with_variable=False)["__meta"]
    assert meta["uz_modules"] == [] and meta["helpers"] is False
    assert meta["loader"] == "SourceFileLoader" and "UzOutgoing" not in meta["layers"] and meta["processed"] == 0


def test_2_russian_answers_and_errors_are_byte_for_byte_the_same_with_the_variable():
    plain, processed = child(PROBE, False), child(PROBE, True)
    assert processed["__meta"]["processed"] > 100 and processed["__meta"]["fallbacks"] == {}, "the variable processed nothing: the test would prove nothing"
    assert processed["__meta"]["helpers"] is True
    layers = processed["__meta"]["layers"]
    ours = ["ConcurrencyFuse", "UploadSizeLimitMiddleware", "OriginGuardMiddleware", "RequestIDMiddleware", "CORSMiddleware", "PlatformResponseHeaders"]
    assert all(layers.index("UzOutgoing") < layers.index(name) for name in ours), layers      # outside every layer of ours (the 503, 413, 403 pass through it)
    plain.pop("__meta"), processed.pop("__meta")
    assert json.dumps(plain, ensure_ascii=False) == json.dumps(processed, ensure_ascii=False)
    assert plain["exc"][0] == "AttributeError" and plain["receipt"] == "не оплачено 100\u00a0000\u00a0сум, Оплачено до 14.11"


def test_2_exceptions_and_line_numbers_of_a_processed_module_are_the_ones_of_the_source(uz):
    source = '''
        def a(x):
            return f"""Первая
            строка {x}
            и {1 / x} деление"""
        def b(k):
            return "Ключ {name} и {0}".format(k, name=1)
        def c(t):
            return "Доля {0:>{1}}".format(t)
    '''
    text = textwrap.dedent(source)
    plain_ns = {}
    exec(compile(text, "/app/src/x.py", "exec", dont_inherit=True), plain_ns)
    processed = uz.load("x.py", source)

    def trace(fn, *args):
        try:
            fn(*args)
        except Exception as e:                                  # noqa: BLE001
            return type(e).__name__, str(e), [(f.name, f.lineno) for f in traceback.extract_tb(e.__traceback__) if f.filename == "/app/src/x.py"]      # the helper adds a frame of its own; the frames of the source are the same
        return "no exception"

    for name, args in (("a", (0,)), ("b", (1,)), ("c", ("z",))):
        assert trace(getattr(processed, name), *args) == trace(plain_ns[name], *args), name
    assert processed.a(2) == plain_ns["a"](2)


# ------------------------------------------------------------------------------------------------------------------------------ the dictionary


def test_a_phrase_is_looked_up_by_its_place_and_the_russian_string_does_not_change(uz):
    m = uz.load("auth/x.py", 'def debt(a, b):\n    return f"Долг {a} сум за {b}"\n', [entry("Долг {0} сум за {1}", "{1} uchun {0} soʻm qarz", ["auth/x.py:debt"], sample={"args": ["5", "a"], "ru": "Долг 5 сум за a", "uz": "a uchun 5 soʻm qarz"}, read_by=["sum", "month"])])
    assert m.debt("100", "сентябрь") == "Долг 100 сум за сентябрь"
    with uz.request() as reg:
        assert m.debt("100", "сентябрь") == "Долг 100 сум за сентябрь"
        assert reg == {"Долг 100 сум за сентябрь": "сентябрь uchun 100 soʻm qarz"}      # «сентябрь» is not recorded: a person's text goes in as it is
    assert runtime.COUNTS["translated"] == 1


def test_a_russian_request_writes_nothing(uz):
    m = uz.load("auth/x.py", 'def debt(a):\n    return f"Долг {a} сум"\n', [entry("Долг {0} сум", "{0} soʻm qarz", ["auth/x.py:debt"])])
    assert runtime.REG.get() is None
    assert m.debt("5") == "Долг 5 сум" and runtime.COUNTS["translated"] == 0


def test_a_phrase_without_an_entry_is_marked_no_translation(uz):
    m = uz.load("auth/x.py", 'def f(a):\n    return f"Нет записи {a}"\n')
    with uz.request() as reg:
        assert m.f("1") == "Нет записи 1"
        assert reg == {"Нет записи 1": None}
    assert runtime.COUNTS["no_entry"] == 1


def test_a_broken_template_of_the_dictionary_never_reaches_the_caller(uz):
    m = uz.load("auth/x.py", 'def f(a):\n    return f"Принято {a} сум"\n', [entry("Принято {0} сум", "{nomi} qabul qilindi", ["auth/x.py:f"])])
    with uz.request() as reg:
        assert m.f("5") == "Принято 5 сум"
        assert reg == {"Принято 5 сум": None}
    assert runtime.COUNTS["failure"] == 1


def test_a_phrase_built_in_two_functions_acts_only_by_ctx_or_same(uz):
    src = 'def one(a):\n    return f"К оплате {a}"\ndef two(a):\n    return f"К оплате {a}"\n'
    both = ["auth/x.py:one", "auth/x.py:two"]
    m = uz.load("auth/x.py", src, [entry("К оплате {0}", "{0} toʻlanadi", both)])
    with uz.request() as reg:
        m.one("1"), m.two("1")
        assert reg == {"К оплате 1": None}
    assert runtime.COUNTS["several_places"] == 2
    m = uz.load("auth/x.py", src, [entry("К оплате {0}", "{0} toʻlanadi", both, same=True)])
    with uz.request() as reg:
        m.one("2")
        assert reg == {"К оплате 2": "2 toʻlanadi"}
    m = uz.load("auth/x.py", src, [entry("К оплате {0}", "{0} yopadi", ["auth/x.py:one"], ctx="auth/x.py:one"),
                                   entry("К оплате {0}", "{0} qoldi", ["auth/x.py:two"], ctx="auth/x.py:two")])
    with uz.request() as reg:
        m.one("3")
        assert reg == {"К оплате 3": "3 yopadi"}
    with uz.request() as reg:
        m.two("3")
        assert reg == {"К оплате 3": "3 qoldi"}


def test_two_translations_of_one_russian_string_make_it_russian(uz):
    src = 'def one(a):\n    return f"Итого {a}"\ndef two(a):\n    return f"Итого {a}"\n'
    m = uz.load("auth/x.py", src, [entry("Итого {0}", "{0} jami", ["auth/x.py:one"], ctx="auth/x.py:one"), entry("Итого {0}", "{0} hammasi", ["auth/x.py:two"], ctx="auth/x.py:two")])
    with uz.request() as reg:
        m.one("7"), m.two("7")
        assert reg == {"Итого 7": None}
    assert runtime.COUNTS["two_translations"] == 1


def test_the_same_pair_again_is_nothing_and_a_translation_equal_to_the_russian_is_no_translation(uz):
    m = uz.load("auth/x.py", 'def f(a):\n    return f"Пара {a}"\ndef g(a):\n    return f"Тут {a}"\n',
                [entry("Пара {0}", "{0} juft", ["auth/x.py:f"]), entry("Тут {0}", "Тут {0}", ["auth/x.py:g"])])
    with uz.request() as reg:
        m.f("1"), m.f("1")
        assert reg == {"Пара 1": "1 juft"} and runtime.COUNTS["translated"] == 1
        m.g("1")
        assert reg["Тут 1"] is None


def test_the_numbers_of_the_two_texts_must_be_the_same(uz):
    m = uz.load("auth/x.py", 'def f(a):\n    return f"Долг {a} за 30 дней"\n', [entry("Долг {0} за 30 дней", "{0} qarz 31 kun uchun", ["auth/x.py:f"])])
    with uz.request() as reg:
        assert m.f("5") == "Долг 5 за 30 дней"
        assert reg == {"Долг 5 за 30 дней": None}
    assert runtime.COUNTS["numbers"] == 1


def test_a_part_marked_no_translation_makes_the_whole_phrase_russian(uz):
    src = 'def inner(a):\n    return f"Остаток {a}"\ndef outer(a):\n    return f"Итог: {inner(a)}"\n'
    m = uz.load("auth/x.py", src, [entry("Итог: {0}", "Natija: {0}", ["auth/x.py:outer"])])
    with uz.request() as reg:
        assert m.outer("4") == "Итог: Остаток 4"
        assert reg == {"Остаток 4": None, "Итог: Остаток 4": None}
    assert runtime.COUNTS["infected"] == 1


def test_a_template_with_two_substitutions_of_one_kind_needs_a_sample_and_read_by(uz):
    src = ('def money(x):\n    return f"{x} сум"\n'
           'def refund(a, b):\n    return f"Возвращено {money(a)} из {money(b)}"\n')
    base = [entry("{0} сум", "{0} soʻm", ["auth/x.py:money"])]
    ru = "Возвращено {0} из {1}"
    place = ["auth/x.py:refund"]
    sample = {"args": ["300 сум", "450 сум"], "ru": "Возвращено 300 сум из 450 сум", "uz": "450 soʻmdan 300 soʻm qaytarildi"}
    for more, ok in (({}, False), ({"sample": sample}, False), ({"sample": sample, "read_by": ["returned"]}, False),
                     ({"sample": dict(sample, args=["1 сум", "1 сум"]), "read_by": ["returned", "total"]}, False),
                     ({"sample": sample, "read_by": ["returned", "total"]}, True)):
        m = uz.load("auth/x.py", src, base + [entry(ru, "{1}dan {0} qaytarildi", place, **more)])
        with uz.request() as reg:
            assert m.refund(300, 450) == "Возвращено 300 сум из 450 сум"
            assert (reg["Возвращено 300 сум из 450 сум"] is not None) is ok, more


def test_the_two_sums_are_not_swapped_on_the_way(uz):
    src = ('def money(x):\n    return f"{x} сум"\n'
           'def refund(a, b):\n    return f"Возвращено {money(a)} из {money(b)}"\n')
    sample = {"args": ["300 сум", "450 сум"], "ru": "Возвращено 300 сум из 450 сум", "uz": "450 soʻmdan 300 soʻm qaytarildi"}
    m = uz.load("auth/x.py", src, [entry("{0} сум", "{0} soʻm", ["auth/x.py:money"]),
                                   entry("Возвращено {0} из {1}", "{1}dan {0} qaytarildi", ["auth/x.py:refund"], sample=sample, read_by=["returned", "total"])])
    with uz.request() as reg:
        m.refund(300000, 450000)
        assert reg["Возвращено 300000 сум из 450000 сум"] == "450000 soʻmdan 300000 soʻm qaytarildi"


def test_format_by_a_literal_and_by_a_constant_of_the_code(uz):
    src = ('TPL = "Всего: {0} из {1}"\n'
           'def lit(a):\n    return "Остаток {n} дн.".format(n=a)\n'
           'def const(a, b):\n    return TPL.format(a, b)\n')
    m = uz.load("auth/x.py", src, [entry("Остаток {n} дн.", "{n} kun qoldi", ["auth/x.py:lit"]), entry("Всего: {0} из {1}", "{1} dan {0}", ["auth/x.py:<module>"], sample={"args": ["1", "2"], "ru": "Всего: 1 из 2", "uz": "2 dan 1"}, read_by=["part", "whole"])])
    with uz.request() as reg:
        assert m.lit(4) == "Остаток 4 дн." and m.const(1, 2) == "Всего: 1 из 2"
        assert reg == {"Остаток 4 дн.": "4 kun qoldi", "Всего: 1 из 2": "2 dan 1"}


def test_6_a_name_from_the_database_is_not_the_constant_of_the_code_with_the_same_letters(uz):
    src = 'GROUP = "Математика"\ndef label(g):\n    return f"Группа «{g}» закрыта"\n'
    m = uz.load("auth/x.py", src, [entry("Группа «{0}» закрыта", "«{0}» guruhi yopildi", ["auth/x.py:label"]), entry("Математика", "Matematika", ["auth/x.py:<module>"])])
    from_database = "".join(["Мате", "матика"])
    assert from_database == m.GROUP and from_database is not m.GROUP
    with uz.request() as reg:
        m.label(m.GROUP)
        assert reg == {"Группа «Математика» закрыта": "«Matematika» guruhi yopildi"}      # the constant of the code is ours: translated
    with uz.request() as reg:
        m.label(from_database)
        assert reg == {"Группа «Математика» закрыта": "«Математика» guruhi yopildi"}      # the same letters from the database: a person's name, as it is
    with uz.request() as reg:
        m.label(m.GROUP), m.label(from_database)                                           # both in ONE request: one Russian string, two translations: Russian
        assert reg == {"Группа «Математика» закрыта": None}


def test_a_constant_with_two_places_and_two_translations_is_not_translated(uz):
    src = 'WORD = "Закрыто"\ndef one():\n    return WORD\ndef two():\n    return f"Статус: {WORD}"\n'
    m = uz.load("auth/x.py", src, [entry("Закрыто", "Yopildi", ["auth/x.py:<module>"]), entry("Статус: {0}", "Holat: {0}", ["auth/x.py:two"])])
    assert registry.const_uz(registry.CONSTS[id(m.WORD)])[0] == "Yopildi"
    with uz.request() as reg:
        m.two()
        assert reg == {"Статус: Закрыто": "Holat: Yopildi"}


def test_logging_calls_and_docstrings_are_not_phrases(uz):
    src = 'import logging\nlogger = logging.getLogger("x")\ndef f(a):\n    """Документ {a}"""\n    logger.info(f"Журнал {a}")\n    return 1\n'
    before = len(registry.SITES)
    m = uz.load("auth/x.py", src)
    assert len(registry.SITES) == before and m.f(1) == 1


# ------------------------------------------------------------------------------------------------------------------------------ the exit


def mini_app(m, with_layer=True):
    from fastapi import FastAPI, HTTPException
    from fastapi.responses import JSONResponse, PlainTextResponse
    from src.core import algo_message

    app = FastAPI()
    barrier = threading.Barrier(2, timeout=20)

    @app.get("/phrase")
    def phrase():
        return {"text": m.debt("100"), "name": m.GROUP, "title": m.debt("100"), "mystery": m.GROUP}

    @app.get("/wait")
    def wait():                                      # a sync endpoint runs in a thread of the pool: the pair is written there
        text = m.debt("200")
        barrier.wait()                               # both requests are in flight now
        return {"text": text}

    @app.get("/err/{status}")
    def err(status: int):
        body = {"detail": m.REFUSAL, "kind": "refusal", "outcomeCode": "MONTH_CLOSED", "ours": True}
        return JSONResponse(body, status_code=status, headers=algo_message.with_mark({"Retry-After": "5"} if status == 503 else {}, m.REFUSAL))

    @app.get("/http/{status}")
    def http(status: int):
        raise HTTPException(status, detail=m.REFUSAL)

    @app.get("/plain")
    def plain():
        return PlainTextResponse(m.REFUSAL)

    @app.get("/empty")
    def empty():
        return JSONResponse({"text": "no cyrillic here"})

    if with_layer:
        app.add_middleware(outgoing.UzOutgoing)
    return app


SYNTH = ('REFUSAL = "Месяц закрыт, оплату изменить нельзя"\nGROUP = "Математика"\n'
         'def debt(a):\n    return f"Долг {a} сум"\n')
ENTRIES = [entry("Месяц закрыт, оплату изменить нельзя", "Oy yopilgan, toʻlovni oʻzgartirib boʻlmaydi", ["auth/x.py:<module>"]),
           entry("Долг {0} сум", "{0} soʻm qarz", ["auth/x.py:debt"]), entry("Математика", "Matematika", ["auth/x.py:<module>"])]


@pytest.fixture
def exit_app(uz):
    outgoing.load_fields()
    return mini_app(uz.load("auth/x.py", SYNTH, ENTRIES))


def test_the_fields_are_told_by_the_name_of_the_key(exit_app):
    from fastapi.testclient import TestClient

    c = TestClient(exit_app)
    ru = c.get("/phrase").json()
    assert ru == {"text": "Долг 100 сум", "name": "Математика", "title": "Долг 100 сум", "mystery": "Математика"}
    uzb = c.get("/phrase", headers={"X-Lang": "uz"}).json()
    assert uzb["text"] == "100 soʻm qarz"                              # text: looked up
    assert uzb["name"] == "Математика" and uzb["title"] == "Долг 100 сум"  # data: never, even when the string is a constant or a phrase of the request
    assert uzb["mystery"] == "Математика"                             # a name of a key nobody classified: as it is, and counted
    assert ("GET /phrase", "mystery") in outgoing.UNKNOWN_FIELDS


def test_the_list_of_unknown_fields_has_an_end(monkeypatch):
    import json

    monkeypatch.setitem(runtime.STATS, "on", True)
    monkeypatch.setattr(outgoing, "UNKNOWN_FIELDS", type(outgoing.UNKNOWN_FIELDS)())
    monkeypatch.setattr(outgoing, "MAX_UNKNOWN_FIELDS", 3)
    for _ in range(2):                                                # an answer whose keys are ids of people: a new «field» for every person
        outgoing.translate_json(json.dumps({f"id{i}": "Имя" for i in range(10)}, ensure_ascii=False).encode("utf-8"), {}, "GET /x")
    assert dict(outgoing.UNKNOWN_FIELDS) == {("GET /x", f"id{i}"): 2 for i in range(3)}


@pytest.mark.parametrize("status", [403, 404, 409, 413, 422, 503])
def test_11_a_refusal_keeps_its_status_headers_and_marks(exit_app, status):
    from fastapi.testclient import TestClient

    c = TestClient(exit_app)
    for path in (f"/err/{status}", f"/http/{status}"):
        ru, uzb = c.get(path), c.get(path, headers={"X-Lang": "uz"})
        assert uzb.status_code == ru.status_code == status
        drop = {"content-length"}
        assert {k: v for k, v in uzb.headers.items() if k not in drop} == {k: v for k, v in ru.headers.items() if k not in drop}
        assert int(uzb.headers["content-length"]) == len(uzb.content)
        if path.startswith("/err"):
            assert uzb.headers["x-algo-message"] == "1"
            body = uzb.json()
            assert body["detail"] == "Oy yopilgan, toʻlovni oʻzgartirib boʻlmaydi"
            assert {k: body[k] for k in ("kind", "outcomeCode", "ours")} == {"kind": "refusal", "outcomeCode": "MONTH_CLOSED", "ours": True}
        else:
            assert uzb.json() == {"detail": "Oy yopilgan, toʻlovni oʻzgartirib boʻlmaydi"}
        assert ru.json()["detail"] == "Месяц закрыт, оплату изменить нельзя"


def test_the_layer_leaves_alone_what_is_not_json_or_has_no_cyrillic_or_no_language(exit_app):
    from fastapi.testclient import TestClient

    c = TestClient(exit_app)
    plain = c.get("/plain", headers={"X-Lang": "uz"})
    assert plain.text == "Месяц закрыт, оплату изменить нельзя" and plain.headers["content-type"].startswith("text/plain")
    untouched = c.get("/empty").content
    assert c.get("/empty", headers={"X-Lang": "uz"}).content == untouched
    assert c.get("/err/409", headers={"X-Lang": "ru"}).json()["detail"] == "Месяц закрыт, оплату изменить нельзя"
    assert c.get("/err/409", headers={"X-Lang": "UZ "}).json()["detail"].startswith("Oy yopilgan")


def test_a_failure_of_the_layer_gives_the_original_answer(exit_app, monkeypatch):
    from fastapi.testclient import TestClient

    def broken(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(outgoing, "translate_string", broken)
    r = TestClient(exit_app).get("/err/409", headers={"X-Lang": "uz"})
    assert r.status_code == 409 and r.json()["detail"] == "Месяц закрыт, оплату изменить нельзя"


def test_10_a_pair_written_in_a_thread_of_the_request_is_seen_and_two_languages_do_not_mix(exit_app):
    from fastapi.testclient import TestClient

    answers = {}

    def ask(lang):
        headers = {"X-Lang": lang} if lang else {}
        answers[lang] = TestClient(exit_app).get("/wait", headers=headers).json()

    threads = [threading.Thread(target=ask, args=(lang,), daemon=True) for lang in ("uz", "")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
        assert not t.is_alive()
    assert answers["uz"] == {"text": "200 soʻm qarz"} and answers[""] == {"text": "Долг 200 сум"}


def test_a_500_is_translated_by_its_own_handler():
    from fastapi.responses import JSONResponse
    from starlette.requests import Request

    outgoing.load_fields()
    scope = {"type": "http", "method": "GET", "path": "/x", "headers": [(b"x-lang", b"uz")], "query_string": b"", "state": {}}
    resp = JSONResponse({"detail": "Внутренняя ошибка сервера", "request_id": "r1"}, status_code=500, headers={"X-Request-ID": "r1"})
    own = [e for e in [entry("Внутренняя ошибка сервера", "Ichki server xatosi", ["api/main_v2.py:<module>"])]]
    saved = list(catalog.ENTRIES)
    try:
        src = 'INTERNAL_ERROR_TEXT = "Внутренняя ошибка сервера"\n'
        catalog.set_entries(own)
        code = rewrite.process(src, "/app/src/api/main_v2.py")
        exec(code, {})
        out = outgoing.translate_response(Request(scope), resp)
    finally:
        catalog.set_entries(saved)
        registry.rebind_all()
    assert out.status_code == 500 and json.loads(out.body) == {"detail": "Ichki server xatosi", "request_id": "r1"}
    assert out.headers["content-length"] == str(len(out.body)) and out.headers["x-request-id"] == "r1"


# ------------------------------------------------------------------------------------------------------------------------------ fixes after the first read


@pytest.mark.parametrize("text, months", [
    ("Markaz egasi", []), ("Yangi oʻquvchi", []), ("Yana bir bor", []), ("3 marta", []), ("Mayda gap", ["m5"]), ("Марина Иванова", []), ("декларация", []),
    ("15-dekabr", ["m12"]), ("15 декабря", ["m12"]), ("dekabrdan", ["m12"]), ("1-mart", ["m3"]), ("5 мая", ["m5"]), ("май", ["m5"]),
    ("30 янв", ["m1"]), ("sentabr uchun", ["m9"]), ("за сентябрь", ["m9"]), ("15.12", []),
])
def test_a_month_is_a_name_of_a_month_not_the_beginning_of_a_word(text, months):
    got = runtime.numbers_of(text)
    assert sorted(x for x in got if x.startswith("m")) == sorted(months), (text, got)


def test_a_phrase_with_a_word_that_only_looks_like_a_month_is_not_rejected(uz):
    m = uz.load("auth/x.py", 'def f(a):\n    return f"Markaz {a}"\n'.replace("Markaz", "Центр марта"), [entry("Центр марта {0}", "Markaz {0}", ["auth/x.py:f"])])
    with uz.request() as reg:
        m.f("1")
        assert reg == {"Центр марта 1": None} and runtime.COUNTS["numbers"] == 1       # «марта» IS a month on the Russian side, the Uzbek side has none: rejected, never a false match
    m = uz.load("auth/x.py", 'def f(a):\n    return f"Новый центр {a}"\n', [entry("Новый центр {0}", "Yangi markaz {0}", ["auth/x.py:f"])])
    with uz.request() as reg:
        m.f("1")
        assert reg == {"Новый центр 1": "Yangi markaz 1"}


def test_the_texts_of_people_are_not_kept_by_the_lookup_of_constants():
    registry._TEXT_MEMO.clear()
    for i in range(50):
        assert registry.text_uz(f"Имя человека {i}")[0] is registry.MISSING
    assert registry._TEXT_MEMO == {}


@pytest.mark.parametrize("src, ru, uzt, args", [
    ('def f(a, b):\n    return f"Было {a}, стало {b}"\n', "Было {0}, стало {1}", "{0} edi, {1} boʻldi", ["1", "2"]),
    ('def f(a, b):\n    return "Было {}, стало {}".format(a, b)\n', "Было {}, стало {}", "{} edi, {} boʻldi", ["1", "2"]),
])
def test_every_template_with_two_substitutions_needs_a_sample_and_two_readers(uz, src, ru, uzt, args):
    sample = {"args": args, "ru": ru.format(*args), "uz": uzt.format(*args)}
    for more, ok in (({}, False), ({"sample": sample}, False), ({"sample": sample, "read_by": ["was"]}, False), ({"sample": sample, "read_by": ["was", "was"]}, False),
                     ({"sample": dict(sample, args=["1", "1"]), "read_by": ["was", "became"]}, False), ({"sample": sample, "read_by": ["was", "became"]}, True)):
        m = uz.load("auth/x.py", src, [entry(ru, uzt, ["auth/x.py:f"], **more)])
        with uz.request() as reg:
            r = m.f("7", "8")
            assert (reg[r] is not None) is ok, more


def test_the_journal_names_the_route_not_the_address(uz, caplog):
    route = SimpleNamespace(path="/org/invites/{code}")
    token = runtime.PATH.set({"path": "/org/invites/SECRET-CODE-123", "route": route})
    runtime._NOTED.clear()
    try:
        with caplog.at_level("INFO", logger="algo.uz"):
            runtime.note("auth/x.py:f:1", "no_entry")
    finally:
        runtime.PATH.reset(token)
    line = caplog.text
    assert "route=/org/invites/{code}" in line and "SECRET-CODE-123" not in line
    assert runtime.route_of(None) == "-" and runtime.route_of({"path": "/x"}) == "-"


@pytest.mark.parametrize("env, log_text, expected", [("staging", None, False), ("production", None, False), ("preview", None, False), ("stage", None, False),
                                                      ("staging", "1", True), ("testing", None, True), ("development", None, True)])
def test_the_text_of_a_phrase_reaches_the_journal_only_where_it_is_allowed(monkeypatch, env, log_text, expected):
    monkeypatch.setenv("APP_ENV", env)
    monkeypatch.delenv("ALGO_UZ_LOG_TEXT", raising=False)
    if log_text:
        monkeypatch.setenv("ALGO_UZ_LOG_TEXT", log_text)
    assert runtime.stage_texts() is expected


def test_a_template_built_at_load_and_formatted_later_is_translated_by_its_pair(uz):
    src = ('LIMIT = 5000\n'
           'TEMPLATE = f"В листе «{{sheet}}» больше {LIMIT} строк"\n'
           'def refusal(name):\n    return TEMPLATE.format(sheet=name)\n')
    m = uz.load("auth/x.py", src, [entry("В листе «{{sheet}}» больше {0} строк", "«{{sheet}}» varaqda {0} dan ortiq qator bor", ["auth/x.py:<module>"])])
    assert m.TEMPLATE == "В листе «{sheet}» больше 5000 строк"
    assert runtime.PERMANENT[m.TEMPLATE] == "«{sheet}» varaqda 5000 dan ortiq qator bor"      # written while the module loaded
    with uz.request() as reg:
        assert m.refusal("Ученики") == "В листе «Ученики» больше 5000 строк"
        assert reg == {"В листе «Ученики» больше 5000 строк": "«Ученики» varaqda 5000 dan ortiq qator bor"}      # the name of the sheet is data
    with uz.request() as reg:
        runtime.PERMANENT.clear()
        m2 = uz.load("auth/x.py", src)                  # no entry: the template has the mark «no translation», so has the phrase
        assert m2.refusal("Б") == "В листе «Б» больше 5000 строк" and reg["В листе «Б» больше 5000 строк"] is None
