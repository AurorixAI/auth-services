"""UZ-С2 fixes after the check of Opus (22.12): «no translation» wins in any order, a bad dictionary does not stop the server, the numbers of the constants, the fingerprint sees the helpers,
the whole application with the layer, named fields, a dictionary by a number, the limit of a whole answer.  Every test here fails without its fix (the brief ``uz-c1-fix5-brief.md``)."""
import asyncio
import json

import pytest

from src.core.uz import catalog, outgoing, runtime
from src.core.uz.registry import NO
from tests.test_uz_c1_core import entry, uz  # noqa: F401  (fixture)

pytestmark = pytest.mark.time_limit(240)

TWO_PLACES = 'def closes(a):\n    return f"К оплате {a}"\ndef remains(a):\n    return f"К оплате {a}"\n'


# ------------------------------------------------------------------------------------------------------------------------------ 1: «no translation» wins


@pytest.mark.parametrize("order", [("closes", "remains"), ("remains", "closes")])
def test_1_no_translation_wins_in_any_order_of_the_places(uz, order):
    m = uz.load("auth/x.py", TWO_PLACES, [entry("К оплате {0}", "{0} yopadi", ["auth/x.py:closes"])])      # `remains` has no entry
    with uz.request() as reg:
        for name in order:
            getattr(m, name)("100")
        assert reg == {"К оплате 100": NO}
        text, outcome = outgoing.translate_string("К оплате 100", reg)
        assert (text, outcome) == ("К оплате 100", "no")                                                    # the Russian text, whole


def test_1_adopt_gives_no_translation_over_a_translation_and_a_translation_never_over_it(uz):
    with uz.request() as reg:
        reg["Итого 5"] = "5 jami"
        runtime.adopt({"Итого 5": NO})
        assert reg["Итого 5"] is NO
        runtime.adopt({"Итого 5": "5 hammasi"})
        assert reg["Итого 5"] is NO


# ------------------------------------------------------------------------------------------------------------------------------ 2: a bad dictionary does not stop the server

import os  # noqa: E402
import pathlib  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import textwrap  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
UZ_DIR = ROOT / "src" / "core" / "uz"


BREAKAGES = {
    "dictionary_missing": ("uz.json", None),
    "dictionary_not_json": ("uz.json", "{ not json"),
    "dictionary_entry_not_an_object": ("uz.json", json.dumps({"entries": ["just a string"]})),
    "dictionary_without_entries": ("uz.json", json.dumps({"phrases": []})),
    "fields_missing": ("fields.json", None),
    "fields_not_json": ("fields.json", "[1, 2"),
    "fields_not_an_object": ("fields.json", json.dumps(["text", "data"])),
    "keep_not_json": ("keep.json", "{"),
    "russian_only_not_json": ("russian_only.json", "nope"),
}


@pytest.fixture
def broken_dir(tmp_path):
    def make(kind):
        folder = tmp_path / kind
        folder.mkdir()
        for f in ("uz.json", "fields.json", "keep.json", "russian_only.json"):
            shutil.copy(UZ_DIR / f, folder / f)
        name, content = BREAKAGES[kind]
        if content is None:
            (folder / name).unlink()
        else:
            (folder / name).write_text(content, encoding="utf-8")
        return folder

    return make


def _run(args, folder, extra_env=None, stdin=subprocess.DEVNULL, timeout=200):
    env = {k: v for k, v in os.environ.items() if k not in ("ALGO_UZ_DICTIONARY", "ALGO_UZ_DIR")}
    env.update(PYTHONPATH=str(ROOT), ALGO_UZ_TEXTS="1", ALGO_UZ_DIR=str(folder), **(extra_env or {}))
    return subprocess.run([sys.executable, "-W", "ignore", *args], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=timeout, stdin=stdin)


APP_PROBE = textwrap.dedent("""
    import json, os
    import src.api.main_v2 as m
    import src.auth.payments_texts as pt
    from src.core import uz_pairs
    from starlette.testclient import TestClient
    r = TestClient(m.app).get("/health/live", headers={"X-Lang": "uz"})
    print(json.dumps({"status": r.status_code, "layers": [x.cls.__name__ for x in m.app.user_middleware], "var": os.environ["ALGO_UZ_TEXTS"],
                      "money": pt.money(1350000), "pairs": uz_pairs.ENABLED, "helpers": hasattr(__import__("builtins"), "_uz_t_")}, ensure_ascii=False))
""")


@pytest.mark.parametrize("kind", sorted(BREAKAGES))
def test_2_the_application_starts_in_russian_with_one_error_line_whatever_file_is_broken(broken_dir, kind):
    done = _run(["-c", APP_PROBE], broken_dir(kind))
    assert done.returncode == 0, done.stderr[-1500:]
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out["status"] == 200 and "UzOutgoing" not in out["layers"] and out["var"] == "0" and out["pairs"] is False and out["helpers"] is False
    assert out["money"] == "1\u00a0350\u00a0000\u00a0сум"
    lines = [line for line in done.stderr.splitlines() if "uz_off why=" in line]
    assert len(lines) == 1, done.stderr[-1500:]


@pytest.mark.parametrize("kind", sorted(BREAKAGES))
def test_2_the_bootstrap_script_starts_in_russian_with_one_error_line(broken_dir, kind):
    done = _run(["-m", "scripts.create_platform_owner"], broken_dir(kind))      # the input is closed: the script loads the application, then stops at the first question
    assert done.returncode == 1 and "Отменено" in done.stderr, done.stderr[-1500:]
    assert len([line for line in done.stderr.splitlines() if "uz_off why=" in line]) == 1, done.stderr[-1500:]


def test_2_a_good_dictionary_still_switches_the_layer_on(broken_dir):
    folder = broken_dir("keep_not_json")
    shutil.copy(UZ_DIR / "keep.json", folder / "keep.json")
    done = _run(["-c", APP_PROBE], folder)
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out["var"] == "1" and "UzOutgoing" in out["layers"] and out["helpers"] is True and "uz_off" not in done.stderr


@pytest.mark.parametrize("kind", sorted(BREAKAGES))
def test_2_the_guard_of_ci_stays_red_on_the_same_breakage(broken_dir, kind):
    done = _run(["scripts/uz_check.py", "--no-openapi"], broken_dir(kind))
    assert done.returncode == 1 and "ERROR src/core/uz" in done.stdout, (done.stdout + done.stderr)[-800:]


def test_2_a_module_the_processing_cannot_handle_runs_as_its_source_with_one_error_line(tmp_path, monkeypatch, caplog):
    from src.core.uz import rewrite

    path = tmp_path / "src" / "auth" / "plain.py"
    path.parent.mkdir(parents=True)
    path.write_text('def f(a):\n    return f"Долг {a} сум"\n', encoding="utf-8")

    def boom(source, path):
        raise RuntimeError("the handler of the module is broken")

    monkeypatch.setattr(rewrite, "process", boom)
    loader = rewrite._Loader("plain", str(path))
    with caplog.at_level("ERROR", logger="algo.uz"):
        code = loader.get_code("plain")
    ns = {}
    exec(code, ns)
    assert ns["f"](5) == "Долг 5 сум"
    off = [r.getMessage() for r in caplog.records if "uz_off why=" in r.getMessage()]
    assert len(off) == 1 and "auth/plain.py" in off[0] and "handler of the module is broken" in off[0]
    rewrite.FALLBACKS.pop("auth/plain.py", None)


# ------------------------------------------------------------------------------------------------------------------------------ 3: the numbers of the constants and the templates are checked by the guard

import importlib  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
uz_check = importlib.import_module("uz_check")
EXTRACTION = {"phrases": [], "constants": [{"ru": "за 60 минут", "places": ["auth/x.py:f"]}, {"ru": "Долг {0} за 30 дней", "places": ["auth/x.py:g"]}], "glue": [], "untouched": []}


def _errors(entry_):
    return [m for _p, m in uz_check.check_entries([entry_], EXTRACTION) if "numbers" in m]


def test_3_the_guard_is_red_when_the_numbers_of_a_constant_differ():
    assert _errors(entry("за 60 минут", "90 daqiqa uchun", ["auth/x.py:f"]))
    assert not _errors(entry("за 60 минут", "60 daqiqa uchun", ["auth/x.py:f"]))


def test_3_the_guard_is_red_when_the_numbers_of_a_template_differ():
    assert _errors(entry("Долг {0} за 30 дней", "{0} qarz 31 kun uchun", ["auth/x.py:g"]))
    assert not _errors(entry("Долг {0} за 30 дней", "30 kun uchun {0} qarz", ["auth/x.py:g"]))


def test_3_the_months_count_as_numbers_and_the_same_day_written_two_ways_is_the_same():
    assert not _errors(entry("за 18 ноября", "18-noyabr uchun", ["auth/x.py:f"]))
    assert _errors(entry("за 18 ноября", "18-dekabr uchun", ["auth/x.py:f"]))


def test_3_numbers_ok_with_a_reason_lets_a_right_difference_pass_and_without_a_reason_it_does_not():
    assert not _errors(entry("за 60 минут", "bir soat uchun", ["auth/x.py:f"], numbers_ok="an hour is said by a word in Uzbek"))
    assert [m for _p, m in uz_check.check_entries([entry("за 60 минут", "bir soat uchun", ["auth/x.py:f"], numbers_ok="")], EXTRACTION) if "numbers_ok" in m]


def test_3_numbers_ok_also_lets_the_running_request_keep_the_pair(uz):
    m = uz.load("auth/x.py", 'def f(a):\n    return f"За {a} сум за 60 минут"\n', [entry("За {0} сум за 60 минут", "{0} soʻm bir soat uchun", ["auth/x.py:f"], numbers_ok="a word")])
    with uz.request() as reg:
        m.f("5")
        assert reg == {"За 5 сум за 60 минут": "5 soʻm bir soat uchun"}


# ------------------------------------------------------------------------------------------------------------------------------ 4: the real application, the real layers, ALGO_UZ_TEXTS=1

REAL_APP_PROBE = 'import json\nimport src.api.main_v2 as m\nfrom fastapi import HTTPException\nfrom pydantic import BaseModel\nfrom starlette.testclient import TestClient\n\nORIGIN = "Запрос должен приходить с сайта ALGO"\n\nclass Body(BaseModel):\n    n: int\n\n@m.app.get("/uz-fix5/missing")\ndef missing():\n    raise HTTPException(404, ORIGIN)\n\n@m.app.get("/uz-fix5/boom")\ndef boom():\n    raise RuntimeError("boom")\n\n@m.app.get("/uz-fix5/ok")\ndef ok():\n    return {"message": ORIGIN, "name": "Математика"}\n\n@m.app.post("/api/v1/auth/support/uz-fix5")\ndef new(body: Body):\n    return {}\n\nc = TestClient(m.app, raise_server_exceptions=False)\nout = {}\nfor lang in ("ru", "uz"):\n    h = {"X-Lang": lang}\n    for name, r in {\n        "401": c.get("/api/v1/auth/me", headers=h),\n        "403": c.post("/api/v1/auth/login", json={"email": "a@b.c", "password": "x"}, headers={**h, "Origin": "https://evil.example"}),\n        "404": c.get("/uz-fix5/missing", headers=h),\n        "413": c.post("/api/v1/org/import/preview", content=b"x" * (6 * 1024 * 1024), headers=h),\n        "422": c.post("/api/v1/auth/support/uz-fix5", json={}, headers=h),\n        "500": c.get("/uz-fix5/boom", headers=h),\n        "200": c.get("/uz-fix5/ok", headers=h),\n    }.items():\n        out[lang + " " + name] = [r.status_code, r.text[:300], r.headers.get("x-algo-message")]\nprint("RESULT" + json.dumps(out, ensure_ascii=False))\n'

ORIGIN = "Запрос должен приходить с сайта ALGO"
ORIGIN_UZ = "Soʻrov ALGO saytidan kelishi kerak"
EXPECTED = {
    "401": (401, {"detail": "Требуется аутентификация"}, {"detail": "Davom etish uchun tizimga qayta kiring"}),
    "403": (403, {"detail": ORIGIN, "code": "bad_origin"}, {"detail": ORIGIN_UZ, "code": "bad_origin"}),
    "404": (404, {"detail": ORIGIN}, {"detail": ORIGIN_UZ}),
    "413": (413, {"detail": "Файл слишком большой (макс. 5 МБ)."}, {"detail": "Fayl juda katta (eng koʻpi 5 MB)."}),
    "422": (422, {"detail": "Проверьте заполнение формы", "code": "validation_error", "fields": {"n": "Обязательное поле"}},
            {"detail": "Formani toʻldirishni tekshiring", "code": "validation_error", "fields": {"n": "Majburiy maydon"}}),
    "500": (500, {"detail": "Внутренняя ошибка сервера"}, {"detail": "Serverda ichki xatolik yuz berdi"}),
    "200": (200, {"message": ORIGIN, "name": "Математика"}, {"message": ORIGIN_UZ, "name": "Математика"}),      # a name stays as it is
}


def test_4_the_real_application_answers_401_403_404_413_422_500_and_an_ordinary_answer_in_both_languages():
    done = _run(["-c", REAL_APP_PROBE], UZ_DIR, extra_env={"APP_ENV": "testing"}, timeout=300)
    assert done.returncode == 0, done.stderr[-1500:]
    got = json.loads(next(line for line in done.stdout.splitlines() if line.startswith("RESULT"))[6:])
    for code, (status, ru, uzb) in EXPECTED.items():
        for lang, want in (("ru", ru), ("uz", uzb)):
            status_got, body, mark = got[f"{lang} {code}"]
            body = json.loads(body)
            body.pop("request_id", None)
            assert (status_got, body) == (status, want), (lang, code, body)
            assert (mark == "1") == (code != "200"), (lang, code, mark)          # the mark of our own text is on every refusal and not on the ordinary answer


# ------------------------------------------------------------------------------------------------------------------------------ 5: the fingerprint of a twin sees the helpers and the tables of its Russian function

def test_5_a_change_of_a_helper_or_of_a_word_table_makes_the_guard_red_and_names_the_twin(monkeypatch):
    from src.core.uz import phrases, phrases_money, phrases_work  # noqa: F401  (every twin registers itself)

    assert phrases.verify_fingerprints() == []
    path = ROOT / "src" / "auth" / "payments_texts.py"
    text = path.read_text(encoding="utf-8")
    old = '{"forgiven": "Прощено до", "recalc": "Оплата не нужна до"}.get(kind or "", "Оплачено до")'
    assert old in text

    def red(new):
        monkeypatch.setattr(phrases, "_read", lambda p: new if p == path else p.read_text(encoding="utf-8"))
        return [name for name, _msg in phrases.verify_fingerprints()]

    assert red(text.replace(old, old.replace("Оплачено до", "Оплачено по"))) == [          # a word in the table of a helper (``cover_words``): every twin whose Russian function reads it
        "money_whatif.sentence", "payments_texts.after_text", "payments_texts.cover_text", "payments_texts.debt_sub", "payments_texts.summary_text", "payments_views._cover_phrase_text"]
    assert red(text.replace("{head} · {lessons}", "{head} / {lessons}")) == [                      # the code of a helper (``_with_lessons``)
        "payments_texts.debt_also_text", "payments_texts.debt_text", "payments_texts.due_also_text", "payments_texts.due_text"]
    assert red(text.replace('"""PAY-DUE 9.2: the label of a debt', '"""another words of the description of a debt')) == []         # a description is no change


@pytest.mark.parametrize("module, old, new, twins", [
    ("cancellation_kind", 'UNCONFIRMED: "ждёт подтверждения"}', 'UNCONFIRMED: "ждёт"}', {"cancellation_kind.already_decided_text", "lesson_substitutions.kind_change_text"}),      # a table with a name for a key
    ("my_payroll_profile", '"Отменён", "Оплата урока ждёт', '"Отменен", "Оплата урока ждёт', {"my_payroll_profile.cancel_kind_text", "my_payroll_profile.cancel_pending_text"}),       # several names in one assignment
    ("closed_period", '"январь"', '"Январь"', {"payments_texts.accounting_start_saved_text"}),                                                              # an import inside the function
])
def test_5_the_three_shapes_of_a_word_table_opus_found_unseen_make_the_guard_red(monkeypatch, module, old, new, twins):
    from src.core.uz import phrases, phrases_money, phrases_work  # noqa: F401

    path = next(p for p in (ROOT / "src").rglob(module + ".py"))
    text = path.read_text(encoding="utf-8")
    assert old in text, module
    monkeypatch.setattr(phrases, "_read", lambda p: text.replace(old, new, 1) if p == path else p.read_text(encoding="utf-8"))
    assert twins <= {name for name, _msg in phrases.verify_fingerprints()}


# ------------------------------------------------------------------------------------------------------------------------------ 6, 7: a named sample by name, the sign and the percent in the numbers

NAMED = {"ru": "Оплачено {day} на {amount}", "places": ["auth/x.py:f"]}
NAMED_EXTRACTION = {"phrases": [{"ru": NAMED["ru"], "places": ["auth/x.py:f"]}], "constants": [], "glue": [], "untouched": []}


def _sample_errors(uz_text, sample_uz):
    e = {**NAMED, "uz": uz_text, "sample": {"args": ["14.11", "100 000"], "ru": "Оплачено 14.11 на 100 000", "uz": sample_uz}, "read_by": ["a", "b"]}
    return [m for _p, m in uz_check.check_entries([e], NAMED_EXTRACTION) if "sample" in m]


def test_6_a_named_sample_is_put_in_by_name_whatever_the_order_of_the_words_in_uzbek():
    assert not _sample_errors("{amount} soʻm {day} da toʻlandi", "100 000 soʻm 14.11 da toʻlandi")        # the right example of another order: green
    assert _sample_errors("{amount} soʻm {day} da toʻlandi", "14.11 soʻm 100 000 da toʻlandi")            # the example with the numbers swapped: red


def test_7_the_minus_and_the_percent_are_part_of_the_number():
    assert runtime.numbers_of("минус -5 000") != runtime.numbers_of("минус 5 000")
    assert runtime.numbers_of("на 5 % меньше") != runtime.numbers_of("на 5 kun kam")
    assert runtime.numbers_of("на 5 % меньше") == runtime.numbers_of("5% kam")
    assert runtime.numbers_of("-5 000") == runtime.numbers_of("−5 000")                                   # the typographic minus is the same sign
    assert runtime.numbers_of("5 дней - 3 дня") == runtime.numbers_of("5 kun - 3 kun") != runtime.numbers_of("5 kun -3 kun")      # a dash between words is no sign


# ------------------------------------------------------------------------------------------------------------------------------ 9: the shadow run reports a data field that holds a phrase the mechanism knows

SHADOW_CASE = '''
from fastapi import FastAPI
from starlette.testclient import TestClient
from src.auth import payments_texts as pt

app = FastAPI()


@app.get("/x")
def x():
    return {"name": pt.money(5000), "title": "Математика", "message": pt.money(7000)}


def test_it():
    assert TestClient(app).get("/x").status_code == 200
'''


def test_9_the_shadow_report_names_the_data_field_that_holds_a_phrase_of_the_server(tmp_path):
    case = tmp_path / "case" / "test_shadow_case.py"
    case.parent.mkdir()
    case.write_text(SHADOW_CASE, encoding="utf-8")
    out = tmp_path / "out"
    env = {**os.environ, "ALGO_UZ_TEXTS": "1", "UZ_SHADOW_OUT": str(out), "PYTHONPATH": str(ROOT)}
    env.pop("ALGO_UZ_DIR", None)
    done = subprocess.run([sys.executable, "-W", "ignore", "-m", "pytest", "-p", "tests.uz_shadow", "-p", "no:cacheprovider", "-q", str(case)], cwd=str(ROOT), env=env,
                          capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-500:]
    report = tmp_path / "report.md"
    done = subprocess.run([sys.executable, str(ROOT / "tests" / "uz_shadow.py"), "merge", str(out), str(report)], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-800:]
    text = report.read_text(encoding="utf-8")
    section = text.split("## A field of the kind «data» that holds a string the mechanism knows", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("| GET /x |")]
    assert len(rows) == 1 and rows[0].startswith("| GET /x | name | 1 / 0 |") and "сум" in rows[0], section      # `name` is data and holds the sum; `title` (a name of a group) is unknown; `message` is text


# ------------------------------------------------------------------------------------------------------------------------------ 11: the limit of 16 MB holds for an answer in one piece too


def _asgi(app, headers=(), path="/x"):
    """Call an ASGI app by hand: ``(messages sent)``."""
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "GET", "path": path, "headers": list(headers), "query_string": b""}
    asyncio.run(app(scope, receive, send))
    return sent


def _json_app(chunks):
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
        for i, chunk in enumerate(chunks):
            await send({"type": "http.response.body", "body": chunk, "more_body": i < len(chunks) - 1})

    return app


def test_11_a_big_answer_in_one_piece_is_not_parsed_and_goes_out_as_it_was(monkeypatch):
    parsed = []
    monkeypatch.setattr(outgoing, "translate_json", lambda raw, reg, route_key="": parsed.append(len(raw)))          # the layer swallows an exception: a record shows the call
    big = b'{"detail":"' + "Я".encode("utf-8") * (outgoing.MAX_COLLECTED_BYTES // 2 + 10) + b'"}'
    assert len(big) > outgoing.MAX_COLLECTED_BYTES
    sent = _asgi(outgoing.UzOutgoing(_json_app([big])), headers=[(b"x-lang", b"uz")])
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    assert sent[1]["body"] == big and sent[1].get("more_body") is False and parsed == []
    chunks = [big[: len(big) // 2], big[len(big) // 2:]]                                                   # in two pieces: the same
    sent = _asgi(outgoing.UzOutgoing(_json_app(chunks)), headers=[(b"x-lang", b"uz")])
    assert b"".join(m["body"] for m in sent[1:]) == big and sent[-1].get("more_body") is False and parsed == []


def test_11_an_answer_under_the_limit_is_still_handed_to_the_translation(monkeypatch):
    calls = []
    monkeypatch.setattr(outgoing, "translate_json", lambda raw, reg, route_key="": calls.append(raw) or b'{"detail":"x"}')
    sent = _asgi(outgoing.UzOutgoing(_json_app([b'{"detail":"\xd0\xaf"}'])), headers=[(b"x-lang", b"uz")])
    assert calls == [b'{"detail":"\xd0\xaf"}'] and sent[1]["body"] == b'{"detail":"x"}'


# ------------------------------------------------------------------------------------------------------------------------------ 8, 10: the words of a person are not translated; a dictionary by a number takes the kind of its parent

from types import SimpleNamespace  # noqa: E402


def _translate(body, route_key, reg):
    outgoing.load_fields()
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
    out = outgoing.translate_json(raw, reg, route_key)
    return json.loads(out) if out is not None else body


def test_8_the_text_of_a_remark_of_a_teacher_stays_as_he_wrote_it_and_the_phrase_of_the_server_next_to_it_is_translated():
    reg = {"Перерасчёт": "Qayta hisob", "Долг": "Qarz"}
    body = {"text": "Перерасчёт", "remarks": [{"text": "Перерасчёт", "reply": "Долг", "group_name": "Долг"}]}
    got = _translate(body, "GET /org/me/payroll/profile", reg)
    assert got["text"] == "Qayta hisob"                                    # the line of the server of the month
    assert got["remarks"][0]["text"] == "Перерасчёт"                       # the words of the teacher: as they are, even when they equal a phrase of ours
    assert got["remarks"][0]["reply"] == "Долг" and got["remarks"][0]["group_name"] == "Долг"
    owner = {"items": [{"text": "Долг", "now_in_pay": {"in_pay": True, "text": "Долг"}}]}
    got = _translate(owner, "GET /org/payroll/remarks", reg)
    assert got["items"][0]["text"] == "Долг" and got["items"][0]["now_in_pay"]["text"] == "Qarz"
    resolved = _translate({"text": "Долг", "now_in_pay": {"text": "Долг"}}, "POST /org/payroll/remarks/{remark_id}/resolve", reg)
    assert resolved == {"text": "Долг", "now_in_pay": {"text": "Qarz"}}
    assert _translate({"text": "Долг"}, "POST /org/me/payroll/remarks", reg) == {"text": "Долг"}


def test_8_a_ticket_of_support_and_its_messages_are_the_words_of_people():
    reg = {"Долг": "Qarz"}
    body = {"text": "Долг", "status": "Долг", "messages": [{"text": "Долг", "from": "me"}, {"text": "Долг", "from": "team"}]}
    for route in ("GET /support/tickets/{ticket_id}", "POST /support/tickets/{ticket_id}/messages"):
        got = _translate(body, route, reg)
        assert got["text"] == "Долг" and [m["text"] for m in got["messages"]] == ["Долг", "Долг"], route


def test_8_a_phrase_of_the_server_in_a_data_field_becomes_text_by_the_rule_of_the_route():
    reg = {"Новых отмен не будет": "Yangi bekor qilish yoʻq", "Ноябрь 2026": "2026-yil noyabr"}
    assert _translate({"title": "Новых отмен не будет"}, "POST /org/days-off/preview", reg) == {"title": "Yangi bekor qilish yoʻq"}
    assert _translate({"title": "Новых отмен не будет"}, "GET /x", reg) == {"title": "Новых отмен не будет"}            # another route: `title` is still data
    assert _translate({"title": "Ноябрь 2026", "note": "Ноябрь 2026"}, "GET /org/me/payroll/profile", reg) == {"title": "2026-yil noyabr", "note": "2026-yil noyabr"}
    assert _translate({"kindChange": "Ноябрь 2026"}, "GET /anything", reg) == {"kindChange": "2026-yil noyabr"}


def test_8_the_route_key_has_no_api_prefix_and_no_auth_prefix():
    key = lambda path: outgoing._route_key({"method": "GET", "route": SimpleNamespace(path=path)})          # noqa: E731
    assert key("/api/v1/auth/org/me/payroll/profile") == key("/org/me/payroll/profile") == key("/auth/org/me/payroll/profile") == "GET /org/me/payroll/profile"
    assert key("/api/v1/platform/x") == "GET /platform/x" and outgoing._route_key({"method": "GET"}) == ""


def test_8_every_rule_of_a_route_names_a_route_of_the_real_application():
    from src.api import main_v2

    real = set()
    for path, methods in main_v2.app.openapi()["paths"].items():
        for method in methods:
            real.add(outgoing._route_key({"method": method.upper(), "route": SimpleNamespace(path=path)}))
    raw = catalog.load_fields()
    missing = sorted({k.split("|")[0] for k in raw["routes"]} - real)
    assert missing == [], missing
    assert all(v in ("text", "data") for v in raw["routes"].values())


def test_10_a_key_with_no_kind_of_its_own_takes_the_kind_of_the_dictionary_it_stands_in(monkeypatch):
    reg = {"Перерасчёт": "Qayta hisob"}
    outgoing.load_fields()
    monkeypatch.setitem(runtime.STATS, "on", True)
    monkeypatch.setattr(outgoing, "UNKNOWN_FIELDS", type(outgoing.UNKNOWN_FIELDS)())
    assert "cancellationReasons" in catalog.load_fields()["pair"]          # С3: a person's reason or a stored sentence: looked up only by the pair of the request
    body = {"cancellationReasons": {"12": "Перерасчёт", "13": "Своя причина", "2026-11-23_lesson-mon": "Перерасчёт"}}
    assert _translate(body, "GET /x", reg) == {"cancellationReasons": {"12": "Qayta hisob", "13": "Своя причина", "2026-11-23_lesson-mon": "Qayta hisob"}}      # the ids inside take the kind of the dictionary (Opus С3 №3: the real ids begin with a date); no «unknown field» is counted
    assert not outgoing.UNKNOWN_FIELDS
    monkeypatch.setitem(outgoing._FIELDS, "text", outgoing._FIELDS["text"] | {"labelsByNumber"})

    def run(body):
        return json.loads(outgoing.translate_json(json.dumps(body, ensure_ascii=False).encode("utf-8"), reg, "GET /x") or json.dumps(body, ensure_ascii=False))

    assert run({"labelsByNumber": {"12": "Перерасчёт"}}) == {"labelsByNumber": {"12": "Qayta hisob"}}              # a dictionary of sentences: the same
    assert run({"mystery": {"12": "Перерасчёт"}}) == {"mystery": {"12": "Перерасчёт"}} and ("GET /x", "12") in outgoing.UNKNOWN_FIELDS      # a parent with no kind: still unknown, still counted


# ------------------------------------------------------------------------------------------------------------------------------ 14: the breakages the first checks did not notice (each fails when its breakage is put into the code)

import gzip  # noqa: E402

from src.core.uz import rewrite  # noqa: E402
from src.core.uz.registry import SITES  # noqa: E402


def test_14_the_functions_that_only_put_a_name_together_are_not_processed(uz):
    """Breakage: ``DATA_FUNCTIONS`` empty: the list of a centre would call the glue for every name of every row."""
    assert rewrite.DATA_FUNCTIONS >= {"auth/payments_files.py:person_name", "auth/payments_files.py:staff_name", "auth/payments_service.py:PaymentService._sort_keys"}
    for rel in ("auth/payments_files.py", "auth/payments_service.py"):
        before = len(SITES)
        rewrite.process((ROOT / "src" / rel).read_text(encoding="utf-8"), str(ROOT / "src" / rel))
        assert not [s for s in SITES[before:] if s.place in rewrite.DATA_FUNCTIONS], rel


def test_14_a_phrase_built_while_a_module_loads_is_kept_for_the_life_of_the_process(uz, tmp_path):
    """Breakage: the loader does not put the list of the process in place while a module runs."""
    import importlib.util

    path = tmp_path / "src" / "auth" / "permx.py"
    path.parent.mkdir(parents=True)
    path.write_text('PHRASE = f"Долг {5} сум"\n', encoding="utf-8")
    catalog.set_entries([entry("Долг {0} сум", "{0} soʻm qarz", ["auth/permx.py:<module>"])])
    spec = importlib.util.spec_from_file_location("uz_permx", path, loader=rewrite._Loader("uz_permx", str(path)))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.PHRASE == "Долг 5 сум" and runtime.PERMANENT.get("Долг 5 сум") == "5 soʻm qarz"


HEADERS = [(b"x-lang", b"uz")]


def _answer(body, headers=None, status=200, more=None):
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": status, "headers": headers or [(b"content-type", b"application/json")]})
        parts = more or [body]
        for i, part in enumerate(parts):
            await send({"type": "http.response.body", "body": part, "more_body": i < len(parts) - 1})

    return app


@pytest.fixture
def translating(monkeypatch):
    """Every Cyrillic string of a text field is «translated» to ``Qarz``: any change of a body shows."""
    outgoing.load_fields()
    monkeypatch.setattr(outgoing, "translate_string", lambda s, reg: ("Qarz", "found"))


def test_14_an_answer_that_says_it_is_encoded_is_never_opened(translating):
    """The body here is plain JSON with a name of an encoding on it: whatever its bytes are, an encoded answer is not touched."""
    body = '{"detail":"Долг"}'.encode("utf-8")
    sent = _asgi(outgoing.UzOutgoing(_answer(body, headers=[(b"content-type", b"application/json"), (b"content-encoding", b"gzip")])), headers=HEADERS)
    assert sent[1]["body"] == body and (b"content-encoding", b"gzip") in sent[0]["headers"]
    packed = gzip.compress(body)
    sent = _asgi(outgoing.UzOutgoing(_answer(packed, headers=[(b"content-type", b"application/json"), (b"content-encoding", b"gzip")])), headers=HEADERS)
    assert sent[1]["body"] == packed


@pytest.mark.parametrize("status", [204, 304])
def test_14_an_answer_without_a_body_goes_out_as_it_is(translating, status):
    body = '{"detail":"Долг"}'.encode("utf-8")                # a body that a 204 / 304 must not have: it is not read, not changed, no length is written
    sent = _asgi(outgoing.UzOutgoing(_answer(body, status=status)), headers=HEADERS)
    assert sent[0] == {"type": "http.response.start", "status": status, "headers": [(b"content-type", b"application/json")]} and sent[1]["body"] == body


def test_14_a_stream_over_the_limit_is_handed_on_whole_and_in_order(translating, monkeypatch):
    monkeypatch.setattr(outgoing, "MAX_COLLECTED_BYTES", 10)
    parts = [b'{"detail":', b'"\xd0\x94\xd0\xbe\xd0\xbb\xd0\xb3', b'","more":"', b'xxxxxxxxxxxxxxxx', b'"}']
    sent = _asgi(outgoing.UzOutgoing(_answer(b"", more=parts)), headers=HEADERS)
    assert sent[0]["type"] == "http.response.start" and [m["body"] for m in sent[1:]] == parts and sent[-1].get("more_body") is False
    assert [m.get("more_body") for m in sent[1:-1]] == [True] * (len(parts) - 1)


def test_14_a_body_that_is_not_json_for_the_python_after_the_change_goes_out_as_it_was(translating):
    """``NaN`` is read by ``json.loads`` but cannot be written back (``allow_nan=False``): the layer gives the original."""
    body = '{"detail":"Долг","x":NaN}'.encode("utf-8")
    sent = _asgi(outgoing.UzOutgoing(_answer(body)), headers=HEADERS)
    assert sent[1]["body"] == body and not any(k == b"content-length" for k, _v in sent[0]["headers"])


def test_14_the_words_of_people_are_data_by_name_and_a_comment_is_never_a_phrase(translating):
    raw = catalog.load_fields()
    for name in ("name", "group_name", "student", "room", "topic", "title"):
        assert name in raw["data"] and name not in raw["text"], name
    assert "comment" in raw["pair"] and "comment" not in raw["text"] and "comment" not in raw["data"]          # С3: found only by an exact pair of the request, never among the constants
    out = outgoing.translate_json('{"comment":"Долг","name":"Долг","group_name":"Долг","detail":"Долг"}'.encode("utf-8"), {}, "GET /x")
    assert json.loads(out) == {"comment": "Долг", "name": "Долг", "group_name": "Долг", "detail": "Qarz"}


def test_14_the_list_of_a_request_is_given_back_when_the_request_ends_even_with_an_error():
    """In ONE task (what a server does for a request): a list left in the context would be the list of the next request."""
    async def failing(scope, receive, send):
        assert runtime.REG.get() is not None and runtime.PATH.get() is scope          # inside: the list and the scope of the request
        raise RuntimeError("the application broke")

    async def main():
        scope = {"type": "http", "method": "GET", "path": "/x", "headers": HEADERS}

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            pass

        assert runtime.REG.get() is None and runtime.PATH.get() is None
        with pytest.raises(RuntimeError):
            await outgoing.UzOutgoing(failing)(scope, receive, send)
        assert runtime.REG.get() is None and runtime.PATH.get() is None
        await outgoing.UzOutgoing(_answer(b"{}"))(scope, receive, send)
        assert runtime.REG.get() is None and runtime.PATH.get() is None

    asyncio.run(main())


def test_14_a_russian_request_never_gets_a_list(translating):
    seen = []

    async def app(scope, receive, send):
        seen.append(runtime.REG.get())
        await _answer(b'{"detail":"\xd0\x94\xd0\xbe\xd0\xbb\xd0\xb3"}')(scope, receive, send)

    sent = _asgi(outgoing.UzOutgoing(app), headers=[(b"x-lang", b"ru")])
    assert seen == [None] and sent[1]["body"] == b'{"detail":"\xd0\x94\xd0\xbe\xd0\xbb\xd0\xb3"}'


def test_9_the_phrases_of_the_server_the_shadow_run_found_in_data_fields_are_text_by_route():
    reg = {"Появится долг 5 сум": "5 soʻm qarz paydo boʻladi", "засчитано": "hisoblandi"}
    got = _translate({"title": "Появится долг 5 сум", "kindText": "засчитано", "reasonText": "засчитано", "debtGroupName": "засчитано"}, "POST /org/payments/{payment_id}/void", reg)
    assert got == {"title": "5 soʻm qarz paydo boʻladi", "kindText": "hisoblandi", "reasonText": "hisoblandi", "debtGroupName": "засчитано"}      # the name of a group stays
    assert _translate({"changes": ["засчитано"]}, "GET /org/payroll/sheets/{sheet_id}/diff", reg) == {"changes": ["hisoblandi"]}
