"""UZ-П5-Б: the small pieces of the files that need no centre: a mark of the date columns and the word of an empty name are said in the language of the file, the Latin copy of a name keeps every letter.  ``ALGO_UZ_TEXTS=1``."""
import pytest

from src.auth import xlsx_style as xs
from src.core import request_lang, uz_files
from src.core.uz import runtime
from tests.uz_e2e import needs_uz, uz_dictionary  # noqa: F401
from tests.uz_p5b_worlds import uz_words  # noqa: F401

pytestmark = [needs_uz, pytest.mark.time_limit(60)]


@pytest.fixture
def uzbek_request():
    request_lang._LANG.set("uz")
    token = runtime.REG.set({})
    yield
    runtime.REG.reset(token)
    request_lang._LANG.set(request_lang.RU)


def test_the_marks_of_a_lesson_day_and_the_tick_are_the_words_of_the_server_in_uzbek(uz_words, uzbek_request):
    """Hand (row 97 and the dictionary): «Ув.?» - «Uzr?», «ждёт решения» - «qaror kutmoqda», «не включён» - «qoʻshilmagan», """
    assert [uz_files.say(x) for x in ("Ув.?", "ждёт решения", "не включён")] == ["Uzr?", "qaror kutmoqda", "qoʻshilmagan"]          # the tick «да» is told by the code's own word: the test of the column of the sheet


def test_a_file_that_has_no_words_in_its_name_is_called_fayl(uz_words, uzbek_request):
    """Hand (row 126): «Файл.xlsx» - «Fayl.xlsx»."""
    assert xs.file_name(None, "") == "Fayl.xlsx"


def test_the_russian_request_gives_the_russian_word(uz_words):
    assert xs.file_name(None, "") == "Файл.xlsx" and uz_files.say("Ув.?") == "Ув.?"


@pytest.mark.parametrize("name,latin", [
    ("Koʻchirma_Aliyev_Anvar_2026-oktabr.xlsx", "Kochirma_Aliyev_Anvar_2026-oktabr.xlsx"),
    ("Toʻlovlar_jurnali_2026-oktabr.xlsx", "Tolovlar_jurnali_2026-oktabr.xlsx"),
    ("Oylik_Ivan_Ivanov_2026-noyabr.xlsx", "Oylik_Ivan_Ivanov_2026-noyabr.xlsx"),
    ("Oʻqituvchi_Gʻulom_Maʼrufov.xlsx", "Oqituvchi_Gulom_Marufov.xlsx"),                      # the turned comma and the apostrophe of a letter fall out, the letters stay
    ("Koʻchirma_Каримов_Али_2026-oktabr.xlsx", "Kochirma_Karimov_Ali_2026-oktabr.xlsx"),        # a Russian name of a person is spelled by the Latin letters as before
])
def test_the_latin_copy_of_an_uzbek_name_keeps_every_letter(name, latin):
    assert xs.ascii_fallback(name) == latin
    header = xs.content_disposition(name)
    assert f'filename="{latin}"' in header and "filename*=UTF-8''" in header
