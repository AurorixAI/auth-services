"""UZ-С3 part A (A1, A2): the list of pairs on every writing request, ``uz_pairs`` next to a stored phrase, the lowest layer of an Uzbek reader.  No database: the pieces are called directly."""
import asyncio
import json
import os
import subprocess
import sys

import pytest

from src.core.uz import frozen, outgoing, runtime
from src.core.uz.registry import NO

pytestmark = pytest.mark.time_limit(60)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def reg():
    token = runtime.REG.set({})
    yield runtime.REG.get()
    runtime.REG.reset(token)


@pytest.fixture
def layer():
    token = runtime.STORED.set({})
    yield runtime.STORED.get()
    runtime.STORED.reset(token)


def test_attach_writes_only_the_strings_that_lie_in_the_json_and_have_a_pair(reg):
    reg.update({"Аванс на 01.01": "01.01 uchun oldindan toʻlov", "Нет перевода": NO, "Не лежит в записи": "Yoʻq", "Дата 12.12": "12.12 sana"})
    payload = {"text": "Аванс на 01.01", "rows": [{"what": "Нет перевода"}, {"what": "Дата 12.12"}], "amount": 5, "latin": "abc"}
    out = frozen.attach(payload)
    assert out["uz_pairs"] == {"Аванс на 01.01": "01.01 uchun oldindan toʻlov", "Дата 12.12": "12.12 sana"}      # «no translation» is not written, a pair of a string that is not there is not written
    assert {k: v for k, v in out.items() if k != "uz_pairs"} == payload and "uz_pairs" not in payload             # the Russian JSON is the same, the argument is not touched


def test_attach_with_nothing_to_add_returns_the_same_object(reg):
    payload = {"text": "Перевода нет", "n": 1}
    assert frozen.attach(payload) is payload
    reg["Перевода нет"] = NO
    assert frozen.attach(payload) is payload


def test_attach_in_a_request_without_a_list_does_nothing():
    payload = {"text": "Фраза"}
    assert runtime.REG.get() is None and frozen.attach(payload) is payload


def test_attach_over_the_limit_keeps_the_pair_of_the_main_text_first_and_logs_the_rest(reg, monkeypatch):
    notes = []
    monkeypatch.setattr(runtime, "note", lambda *a, **k: notes.append(a))
    rows = [{"what": f"Строка {i} " + "я" * 400} for i in range(120)]
    for r in rows:
        reg[r["what"]] = "Qator " + "y" * 400
    reg["Главная фраза"] = "Asosiy ibora"
    payload = {"rows": rows, "text": "Главная фраза"}          # the main text is the LAST in the document
    out = frozen.attach(payload)
    pairs = out["uz_pairs"]
    assert pairs["Главная фраза"] == "Asosiy ibora"
    assert len(json.dumps(pairs, ensure_ascii=False).encode()) <= frozen.LIMIT_BYTES and 1 < len(pairs) < 121
    assert any(n[1].startswith("over_limit:") for n in notes)


def test_attach_merges_with_the_pairs_already_there(reg):
    reg["Новая"] = "Yangi"
    out = frozen.attach({"a": "Новая", "b": "Старая", "uz_pairs": {"Старая": "Eski"}})
    assert out["uz_pairs"] == {"Старая": "Eski", "Новая": "Yangi"}


def test_attach_never_raises_a_failure_gives_the_same_payload(monkeypatch):
    class Broken(dict):
        def get(self, *a):
            raise RuntimeError("boom")

    token = runtime.REG.set(Broken({"Фраза": "Ibora"}))
    try:
        payload = {"text": "Фраза"}
        assert frozen.attach(payload) is payload
    finally:
        runtime.REG.reset(token)


def test_strip_takes_the_key_out_and_leaves_the_rest():
    assert frozen.strip({"text": "т", "uz_pairs": {"т": "t"}}) == {"text": "т"}
    same = {"text": "т"}
    assert frozen.strip(same) is same and frozen.strip(None) is None


def test_remember_is_a_layer_below_the_list_the_permanent_pairs_and_the_constants(layer, reg, monkeypatch):
    monkeypatch.setitem(runtime.PERMANENT, "Постоянная", "Doimiy")
    reg["Живая"] = "Jonli"
    frozen.remember({"uz_pairs": {"Живая": "Eski jonli", "Постоянная": "Eski doimiy", "Замёрзшая": "Muzlagan", "Без пары": None, "Те же": "Те же"}})
    assert runtime.lookup("Живая", reg) == "Jonli" and runtime.lookup("Постоянная", reg) == "Doimiy"          # the list and the permanent pairs win
    assert runtime.lookup("Замёрзшая", reg) == "Muzlagan"
    assert runtime.lookup("Без пары", reg) is runtime.DATA and runtime.lookup("Те же", reg) is runtime.DATA          # no «no translation» is made, a pair equal to the Russian is nothing
    frozen.remember({"uz_pairs": {"Замёрзшая": "Boshqa"}})
    assert layer["Замёрзшая"] == "Muzlagan"                                  # the first one wins


def test_remember_in_a_russian_request_reads_nothing():
    assert runtime.STORED.get() is None
    frozen.remember({"uz_pairs": {"Фраза": "Ibora"}})
    assert runtime.STORED.get() is None


def run_asgi(app, method="GET", headers=()):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": method, "path": "/org/x", "headers": list(headers)}
    asyncio.run(outgoing.UzOutgoing(app)(scope, receive, send))
    return sent


def make_app(seen, body):
    async def app(scope, receive, send):
        seen.append((runtime.REG.get() is not None, runtime.STORED.get() is not None))
        if runtime.REG.get() is not None:
            runtime.REG.get()["Фраза сервера"] = "Server iborasi"
        raw = json.dumps(body, ensure_ascii=False).encode()
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())]})
        await send({"type": "http.response.body", "body": raw})

    return app


@pytest.fixture(autouse=True)
def fields(monkeypatch):
    monkeypatch.setitem(outgoing._FIELDS, "text", frozenset({"text"}))
    monkeypatch.setitem(outgoing._FIELDS, "data", frozenset())


@pytest.mark.parametrize("method,lang,expect", [
    ("POST", b"ru", (True, False)), ("PUT", b"", (True, False)), ("PATCH", b"ru", (True, False)), ("DELETE", b"ru", (True, False)),
    ("GET", b"ru", (False, False)), ("GET", b"uz", (True, True)), ("POST", b"uz", (True, True)),
])
def test_the_list_of_pairs_is_kept_on_every_writing_request_whatever_the_language(method, lang, expect):
    seen = []
    headers = [(b"x-lang", lang)] if lang else []
    run_asgi(make_app(seen, {"text": "Фраза сервера"}), method, headers)
    assert seen == [expect]


def test_a_russian_writing_request_gets_the_very_same_bytes_and_an_uzbek_one_gets_uzbek():
    body = {"text": "Фраза сервера"}
    raw = json.dumps(body, ensure_ascii=False).encode()
    ru = run_asgi(make_app([], body), "POST", [])
    assert ru[1]["body"] == raw and dict(ru[0]["headers"])[b"content-length"] == str(len(raw)).encode()
    uz = run_asgi(make_app([], body), "POST", [(b"x-lang", b"uz")])
    assert json.loads(uz[1]["body"]) == {"text": "Server iborasi"}


def test_an_uzbek_reader_translates_a_phrase_from_the_frozen_layer_and_a_russian_one_does_not():
    async def app(scope, receive, send):
        frozen.remember({"uz_pairs": {"Старая фраза": "Eski ibora"}})
        raw = json.dumps({"text": "Старая фраза"}, ensure_ascii=False).encode()
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": raw})

    assert json.loads(run_asgi(app, "GET", [(b"x-lang", b"uz")])[1]["body"]) == {"text": "Eski ibora"}
    assert json.loads(run_asgi(app, "GET", [])[1]["body"]) == {"text": "Старая фраза"}


def test_without_the_variable_nothing_of_the_layer_is_loaded_and_the_calls_do_nothing():
    code = ("import sys; from src.core import uz_pairs as u; "
            "p={'text':'Т','uz_pairs':{'Т':'T'}}; "
            "assert u.attach({'text':'Т'}) == {'text':'Т'} and u.strip(p) == {'text':'Т'} and u.read(p) == {'text':'Т'} and u.remember(p) is None and u.phrase('Т') == 'Т'; "
            "assert not any(m.startswith('src.core.uz.') or m == 'src.core.uz' for m in sys.modules), [m for m in sys.modules if 'core.uz' in m]; print('ok')")
    env = {k: v for k, v in os.environ.items() if k != "ALGO_UZ_TEXTS"}
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=50)
    assert done.returncode == 0 and done.stdout.strip() == "ok", done.stderr[-400:]
