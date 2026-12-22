"""UZ-C3 fix B, no database: the Uzbek words of the letters are read at the first Uzbek letter (a broken file is a Russian letter, not a server that does not start);
the preview script takes ``--lang``; the damaged value of the language of a centre is «not chosen»."""
import importlib
import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest

from src.core.request_lang import centre_language

pytestmark = pytest.mark.time_limit(60)
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def uz_on(monkeypatch):
    monkeypatch.setenv("ALGO_UZ_TEXTS", "1")


def test_the_module_imports_when_the_file_of_the_words_is_broken_or_gone(tmp_path):
    """Without the change the import of ``src.mail.render`` died with a ``JSONDecodeError`` (and with it the whole auth server)."""
    code = (
        "import src.mail.render as r, pathlib\n"
        f"r.TEMPLATES = pathlib.Path({str(tmp_path)!r})\n"             # the folder has no words.uz.json
        "print('imported', r.mail_language('uz'))"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=50, env={**__import__("os").environ, "ALGO_UZ_TEXTS": "1"})
    assert done.returncode == 0 and "imported uz" in done.stdout, done.stderr[-500:]


@pytest.mark.parametrize("damage", ["{broken", ""])
def test_a_broken_words_file_gives_the_russian_letter_and_a_line_in_the_journal(tmp_path, monkeypatch, caplog, damage):
    from src.mail import render

    (tmp_path / "words.uz.json").write_text(damage, encoding="utf-8")
    for name in ("application_received.html.j2", "application_received.txt.j2"):
        (tmp_path / name).write_text((render.TEMPLATES / name).read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(render, "_UZ_CACHE", {})
    real = render.TEMPLATES
    monkeypatch.setattr(render, "TEMPLATES", tmp_path)
    with caplog.at_level(logging.ERROR, logger=render.logger.name):
        out = render.render("application_received", {"greeting": "Иван", "centre_name": "Альфа"}, "uz")
    monkeypatch.setattr(render, "TEMPLATES", real)
    assert out.subject == render.SUBJECTS["application_received"] and "С уважением" in out.text and "Hurmat" not in out.text
    assert any("the Uzbek template failed" in r.getMessage() for r in caplog.records)


def test_the_good_file_is_read_once_and_the_old_names_still_answer(monkeypatch):
    from src.mail import render

    monkeypatch.setattr(render, "_UZ_CACHE", {})
    assert render.SUBJECTS_UZ["welcome"] and len(render.MONTHS_UZ) == 12 and len(render.STEPS_UZ) == 3 and "ROLE_TEXT" in render._UZ
    with pytest.raises(AttributeError):
        render.NO_SUCH_NAME  # noqa: B018


def test_the_preview_script_has_a_language_and_the_default_is_russian(tmp_path, monkeypatch, capsys):
    from scripts import send_mail_previews as script

    ru, uz = script.samples(), script.samples("uz")
    assert [r.letter for r in ru] == [r.letter for r in uz] and len(ru) == 5
    assert ru[0].subject == "Заявка получена — ALGO" and uz[0].subject != ru[0].subject and "Hurmat" in uz[0].text
    assert [r.subject for r in script.samples("ru")] == [r.subject for r in ru]
    assert uz[3].subject.startswith("[ALGO] Новая заявка")                       # the letter to the team stays Russian
    for lang, folder in (("uz", tmp_path / "uz"), (None, tmp_path / "ru")):
        monkeypatch.setattr(sys, "argv", ["send_mail_previews", "--save", str(folder)] + (["--lang", lang] if lang else []))
        assert script.main() == 0
    assert "Hurmat" in (tmp_path / "uz" / "welcome.txt").read_text(encoding="utf-8") and "Hurmat" not in (tmp_path / "ru" / "welcome.txt").read_text(encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["send_mail_previews", "--save", str(tmp_path), "--lang", "en"])
    with pytest.raises(SystemExit):
        script.main()


@pytest.mark.parametrize("settings, expected", [
    ({"default_language": "uz"}, "uz"), ({"default_language": "ru"}, "ru"), ({}, None), (None, None),
    ({"default_language": "en"}, None), ({"default_language": 5}, None), ({"default_language": ["uz"]}, None), ("uz", None),
])
def test_the_language_of_a_centre_is_one_of_two_words_or_not_chosen(settings, expected):
    assert centre_language(settings) == expected
