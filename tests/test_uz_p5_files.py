"""UZ-П5: ``uz_files.say`` - a phrase of the server in a file; the file of a Russian request and of a server without the variable is what it was."""
import pytest

from src.core import request_lang, uz_files
from src.core.uz import runtime


@pytest.fixture
def lang(monkeypatch):
    def put(value, on="1"):
        monkeypatch.setenv("ALGO_UZ_TEXTS", on)
        request_lang._LANG.set(value)
    yield put
    request_lang._LANG.set(request_lang.RU)


def test_a_phrase_of_the_request_and_a_constant_are_said_in_uzbek_and_an_unknown_one_stays(lang):
    lang("uz")
    token = runtime.REG.set({"Итого: 5А": "Jami: 5A", "без пары": runtime.NO})
    try:
        assert uz_files.uzbek_file() and uz_files.say("Итого: 5А") == "Jami: 5A"
        assert uz_files.say("без пары") == "без пары" and uz_files.say("Чужая фраза, которой нет") == "Чужая фраза, которой нет"
        assert [uz_files.say(x) for x in (None, "", 5, 1.5)] == [None, "", 5, 1.5]
    finally:
        runtime.REG.reset(token)


@pytest.mark.parametrize("value,on", [("ru", "1"), ("uz", "0"), ("uz", "")])
def test_a_russian_request_and_a_server_without_the_texts_write_russian_whatever_the_list_holds(lang, value, on):
    lang(value, on)
    token = runtime.REG.set({"Итого": "Jami"})
    try:
        assert not uz_files.uzbek_file() and uz_files.say("Итого") == "Итого"
    finally:
        runtime.REG.reset(token)
