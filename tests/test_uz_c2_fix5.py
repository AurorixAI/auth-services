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
    from src.core.uz import phrases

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
