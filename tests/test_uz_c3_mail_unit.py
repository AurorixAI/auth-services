"""UZ-C3, part B (the letters), no database: the Uzbek letters, the words around them, the language of a request.

* every letter to a person in Uzbek has no Cyrillic except the name, the centre and the reason of the team (who wrote them in Russian);
* the two templates of a letter (and the subject) take the same substitutions: a variable that only one of them knows is a blank or a crash;
* markup in a name is escaped in both languages;
* the Russian letters are the SAME bytes as at the head ab284dd5 (the fixture is the hash of the subject, the HTML and the text of 26 cases made on that head);
* ``request_language()``: the header ``X-Lang`` of every kind of request (JSON, a file, a GET), ``ru`` without it or with the mechanism off.
"""
import asyncio
import hashlib
import json
import logging
import re
import string
from datetime import datetime
from pathlib import Path

import jinja2
import pytest
from jinja2 import meta

from src.core import request_lang
from src.mail import letters, render

pytestmark = pytest.mark.time_limit(60)

CYRILLIC = re.compile(r"[А-Яа-яЁё]")
D, D2, D3 = datetime(2026, 10, 28, 9, 30), datetime(2026, 12, 3, 22, 15), datetime(2026, 1, 1, 0, 5)
# the words of people: they stay as the person wrote them (and are cut out before «no Cyrillic» is checked)
NAME, CENTRE, REASON, INITIATOR = "Иван <b>Иванов</b> & «Ко»", "Центр «Альфа»", "Не подходит «так»", "Олег Петров"
PERSON_LETTERS = (
    "application_received", "welcome", "application_declined", "password_reset", "staff_invite", "password_changed", "email_change_confirm",
    "email_change_notice", "email_changed", "support_reply",
)
SNAPSHOT = Path(__file__).parent / "fixtures" / "mail_ru_snapshot_ab284dd5.json"


@pytest.fixture(autouse=True)
def mail_env(monkeypatch):
    monkeypatch.setenv("ALGO_UZ_TEXTS", "1")     # the Uzbek letters live only while the Uzbek texts are on
    for key, value in {
        "FRONTEND_URL": "https://app.test", "CONSOLE_URL": "https://console.test", "SITE_URL": "https://algolab.me", "SUPPORT_EMAIL": "support@algolab.me",
        "ADMIN_NOTIFICATION_EMAIL": "o@example.test",
    }.items():
        monkeypatch.setenv(key, value)
    for key in ("MAIL_ALLOWLIST", "MAIL_STAGE_MODE", "APP_ENV"):
        monkeypatch.delenv(key, raising=False)


def cases(lang):
    """Every letter to a person, each kind of the letter that has kinds; the data is the same for both languages."""
    L = letters
    return {
        "application_received": L.render_application_received(contact_name=NAME, centre_name=CENTRE, lang=lang),
        "welcome": L.render_welcome(greeting=NAME, centre_name=CENTRE, token="tok", expires_at=D, email="a@b.test", lang=lang),
        "declined": L.render_application_declined(greeting=NAME, centre_name=CENTRE, reason=REASON, lang=lang),
        "declined_no_reason": L.render_application_declined(greeting=NAME, centre_name=CENTRE, lang=lang),
        "reset_console": L.render_password_reset(greeting=NAME, token="tk", email="a@b.test", kind="console", expires_at=D, lang=lang),
        "reset_self": L.render_password_reset(greeting=NAME, token="tk", email="a@b.test", kind="self", expires_at=D, requested_at=D2, lang=lang),
        "reset_staff_owner": L.render_password_reset(
            greeting=NAME, token="tk", email="a@b.test", kind="staff", expires_at=D, centre_name=CENTRE, initiator_name=INITIATOR, initiator_role="owner", lang=lang),
        "reset_staff_admin": L.render_password_reset(
            greeting=NAME, token="tk", kind="staff", expires_at=D, centre_name=CENTRE, initiator_name=INITIATOR, initiator_role="admin", lang=lang),
        "reset_staff_other": L.render_password_reset(
            greeting=NAME, token="tk", kind="staff", expires_at=D3, centre_name=CENTRE, initiator_name=INITIATOR, initiator_role="teacher", lang=lang),
        "password_changed": L.render_password_changed(greeting=NAME, changed_at=D2, lang=lang),
        "email_change_confirm": L.render_email_change_confirm(greeting=NAME, centre_name=CENTRE, token="tk", expires_at=D, lang=lang),
        "email_change_notice": L.render_email_change_notice(greeting=NAME, centre_name=CENTRE, new_email_masked="n***@b.test", lang=lang),
        "email_changed": L.render_email_changed(greeting=NAME, new_email="new@b.test", lang=lang),
        "staff_invite_teacher": L.render_staff_invite(centre_name=CENTRE, org_role="teacher", code="Zk3Q9", expires_at=D, lang=lang),
        "staff_invite_admin": L.render_staff_invite(centre_name=CENTRE, org_role="admin", code="Zk3Q9", expires_at=D2, lang=lang),
        "staff_invite_other": L.render_staff_invite(centre_name=CENTRE, org_role="owner", code="Zk3Q9", expires_at=D3, lang=lang),
        "support_reply": L.render_support_reply(greeting=NAME, number=42, org_role="teacher", lang=lang),
    }


def without_people_words(text: str) -> str:
    """The text with the words of people cut out (the html carries them escaped too)."""
    import html

    for word in (NAME, html.escape(NAME), html.escape(NAME, quote=False), CENTRE, REASON, INITIATOR, html.escape(INITIATOR), "Альфа"):
        text = text.replace(word, "")
    return text


@pytest.mark.parametrize("name", list(cases("uz")))
def test_b1_an_uzbek_letter_has_no_cyrillic_but_the_words_of_people(name):
    r = cases("uz")[name]
    for part, text in (("subject", r.subject), ("html", r.html), ("text", r.text)):
        left = CYRILLIC.findall(without_people_words(text))
        assert not left, f"{name}.{part}: Russian letters left: {''.join(left)[:40]}"
    assert '<html lang="uz"' in r.html and "Hurmat bilan" in r.text and "С уважением" not in r.text


@pytest.mark.parametrize("name", list(cases("ru")))
def test_b1_a_russian_letter_has_no_uzbek_words_and_no_lang_default(name):
    r = cases("ru")[name]
    assert '<html lang="ru"' in r.html and "Hurmat bilan" not in r.text and "lang_default" not in r.html + r.text


def test_b4_every_link_to_the_cabinet_of_an_uzbek_letter_carries_lang_default_and_a_russian_one_does_not():
    uz, ru = cases("uz"), cases("ru")
    for name in ("welcome", "reset_self", "reset_staff_owner", "staff_invite_teacher", "email_change_confirm", "support_reply"):
        links = re.findall(r"https://app\.test/[^\s\"<]+", uz[name].text)
        assert links and all(x.endswith("?lang_default=uz") for x in links), (name, links)
        assert all("lang_default" not in x for x in re.findall(r"https://app\.test/[^\s\"<]+", ru[name].text)), name
    assert re.search(r"https://app\.test/set-password/tok\?lang_default=uz", uz["welcome"].html)


def test_b1_the_dates_the_terms_the_roles_and_the_steps_come_in_uzbek():
    uz = cases("uz")
    assert "28-oktabr, 14:30" in uz["welcome"].text and "72 soat" in uz["welcome"].text and "Toshkent vaqti bilan" in uz["welcome"].text
    assert "4-dekabr, 03:15" in uz["reset_self"].text and "1 soat" in uz["reset_self"].text            # 22:15 UTC of 3 December is 03:15 of 4 December in Tashkent
    assert "1-yanvar, 05:05" in uz["reset_staff_other"].text and "Rahbar" in uz["reset_staff_other"].text    # the unknown role is «Rahbar», the owner is «Markaz egasi»
    assert "Markaz egasi" in uz["reset_staff_owner"].text and "Administrator" in uz["reset_staff_admin"].text
    assert "oʻqituvchi" in uz["staff_invite_teacher"].text and "administrator" in uz["staff_invite_admin"].text and "xodim" in uz["staff_invite_other"].text
    assert "7 kun" in uz["staff_invite_teacher"].text
    received = cases("uz")["application_received"].text
    assert "Tanishuv" in received and "Demo" in received and "Kirish" in received and "Знакомство" not in received


def test_b2_the_subjects_are_uzbek_with_the_same_substitutions():
    assert render.SUBJECTS_UZ.keys() == {k for k in render.SUBJECTS if k not in render.TEAM_LETTERS}
    for name, ru in ((k, render.SUBJECTS[k]) for k in render.SUBJECTS_UZ):
        fields = lambda s: sorted(f for _, f, _, _ in string.Formatter().parse(s) if f)  # noqa: E731
        assert fields(render.SUBJECTS_UZ[name]) == fields(ru), name
    assert cases("uz")["staff_invite_teacher"].subject == "ALGO platformasiga taklif — Центр «Альфа»"
    assert cases("uz")["support_reply"].subject == "Murojaat №42 boʻyicha javob bor — ALGO"
    assert cases("ru")["support_reply"].subject == "Есть ответ на обращение №42 — ALGO"


def variables(name: str) -> set:
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(render.TEMPLATES)))
    return meta.find_undeclared_variables(env.parse(env.loader.get_source(env, name)[0])) | {
        v for parent in meta.find_referenced_templates(env.parse(env.loader.get_source(env, name)[0])) if parent
        for v in meta.find_undeclared_variables(env.parse(env.loader.get_source(env, parent)[0]))
    }


@pytest.mark.parametrize("letter", PERSON_LETTERS)
def test_b5_the_two_templates_of_a_letter_take_the_same_substitutions(letter):
    for kind in ("html", "txt"):
        assert variables(f"{letter}.uz.{kind}.j2") == variables(f"{letter}.{kind}.j2"), (letter, kind)
    assert variables("_layout.uz.html.j2") == variables("_layout.html.j2") and variables("_layout.uz.txt.j2") == variables("_layout.txt.j2")


def test_b5_the_words_of_the_code_have_the_same_keys_in_both_languages():
    assert set(render._UZ["ROLE_TEXT"]) == set(render.ROLE_TEXT) and set(render._UZ["INITIATOR_TEXT"]) == set(render.INITIATOR_TEXT)
    assert set(render._UZ["ROLE_WORDS"]) == set(render.ROLE_WORDS)
    assert set(render._UZ["EXPIRES_PHRASE"]) == {"72 часа", "7 дней", "1 час"} and len(render._UZ["MONTHS"]) == len(render.MONTHS) == 12
    assert [s[0] for s in render.STEPS_UZ] == [s[0] for s in render.STEPS] and len(render.STEPS_UZ) == len(render.STEPS)


@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_b5_markup_in_a_name_is_escaped_in_html_and_kept_in_text(lang):
    r = letters.render_welcome(greeting='<img src=x onerror=alert(1)> & "q"', centre_name="<script>x</script>", token="t", expires_at=D, lang=lang)
    assert "<img" not in r.html and "<script>" not in r.html and "&lt;img" in r.html and "&lt;script&gt;" in r.html
    assert "<img src=x" in r.text


@pytest.mark.parametrize("lang", ["en", "", None, "UZ-LATN", "uzbek", "kk", 5])
def test_b1_an_unknown_empty_or_english_language_is_a_russian_letter(lang):
    ru = cases("ru")["welcome"]
    r = letters.render_welcome(greeting=NAME, centre_name=CENTRE, token="tok", expires_at=D, email="a@b.test", lang=lang)
    assert (r.subject, r.html, r.text) == (ru.subject, ru.html, ru.text)
    assert render.mail_language("UZ") == "uz" and render.mail_language(" uz ") == "uz"


@pytest.mark.parametrize("value", [None, "0"])
def test_b1_one_switch_turns_the_letters_russian_too(monkeypatch, value):
    """A person whose profile says «uz» on a server where the Uzbek texts are off is written to in Russian, byte for byte."""
    monkeypatch.delenv("ALGO_UZ_TEXTS") if value is None else monkeypatch.setenv("ALGO_UZ_TEXTS", value)
    uz, ru = cases("uz"), cases("ru")
    assert uz.keys() == ru.keys() and uz
    for name in uz:
        assert (uz[name].subject, uz[name].html, uz[name].text) == (ru[name].subject, ru[name].html, ru[name].text), name


def test_b1_the_language_of_a_letter_is_required():
    with pytest.raises(TypeError):
        letters.render_welcome(greeting="A", centre_name="B", token="t", expires_at=D)
    with pytest.raises(TypeError):
        render.render("welcome", {})


def test_b1_the_letters_to_the_team_are_russian_whatever_the_language(monkeypatch):
    for lang in ("ru", "uz"):
        r = render.render("support_new", {"number": 5, "centre_name": "Алго", "author_role": "owner", "text": "x", "console_link": "https://c.test"}, lang)
        assert r.subject == "[ALGO] Обращение №5: Алго" and "Новое обращение" in r.text
    assert render.TEAM_LETTERS == {"new_application", "support_new", "support_author_reply", "money_reconcile", "money_reconcile_failed"}


def test_b4_a_failure_of_the_uzbek_template_gives_the_russian_letter_and_a_line_in_the_journal(monkeypatch, caplog):
    real = render._html.get_template

    def broken(name, *a, **k):
        if ".uz." in name:
            raise jinja2.TemplateSyntaxError("boom", 1)
        return real(name, *a, **k)

    monkeypatch.setattr(render._html, "get_template", broken)
    with caplog.at_level(logging.ERROR, logger="src.mail.render"):
        r = letters.render_welcome(greeting=NAME, centre_name=CENTRE, token="tok", expires_at=D, email="a@b.test", lang="uz")
    ru = cases("ru")["welcome"]
    assert (r.subject, r.html, r.text) == (ru.subject, ru.html, ru.text)
    assert any("welcome" in rec.getMessage() and "Uzbek" in rec.getMessage() for rec in caplog.records)
    assert NAME not in "\n".join(rec.getMessage() for rec in caplog.records)             # the journal has the letter and the class of the error, never a person's words


def snapshot_cases():
    """The 26 cases of the snapshot of the head ab284dd5 (the same data as when the snapshot was taken)."""
    L, N = letters, "Иван <b>Иванов</b> & «Ко»"
    return {
        "application_received": lambda: L.render_application_received(contact_name=N, centre_name="Центр «Альфа» <i>x</i> https://x.com", lang="ru"),
        "application_received_plain": lambda: L.render_application_received(contact_name="Азиза", centre_name="Алго", lang="ru"),
        "welcome": lambda: L.render_welcome(greeting=N, centre_name="Центр «Альфа»", token="tok123", expires_at=D, email="a@b.test", lang="ru"),
        "welcome_noemail": lambda: L.render_welcome(greeting="Азиза", centre_name="Алго", token="t", expires_at=D2, lang="ru"),
        "declined_reason": lambda: L.render_application_declined(greeting=N, centre_name="Алго", reason="Не <b>подходит</b> «так»", lang="ru"),
        "declined_noreason": lambda: L.render_application_declined(greeting="Азиза", centre_name="Алго", lang="ru"),
        "reset_console": lambda: L.render_password_reset(greeting=N, token="tk", email="a@b.test", kind="console", expires_at=D, lang="ru"),
        "reset_self": lambda: L.render_password_reset(greeting="Азиза", token="tk", email="a@b.test", kind="self", expires_at=D, requested_at=D2, lang="ru"),
        "reset_staff_owner": lambda: L.render_password_reset(greeting="Азиза", token="tk", email="a@b.test", kind="staff", expires_at=D, centre_name="Центр «Альфа»", initiator_name=N, initiator_role="owner", lang="ru"),
        "reset_staff_admin": lambda: L.render_password_reset(greeting="", token="tk", kind="staff", expires_at=D, centre_name="Алго", initiator_name="Мария", initiator_role="admin", lang="ru"),
        "reset_staff_other": lambda: L.render_password_reset(greeting="Азиза", token="tk", kind="staff", expires_at=D3, centre_name="Алго", initiator_name="Мария", initiator_role="teacher", lang="ru"),
        "password_changed": lambda: L.render_password_changed(greeting=N, changed_at=D2, lang="ru"),
        "password_changed_nogreet": lambda: L.render_password_changed(greeting="", changed_at=D3, lang="ru"),
        "email_change_confirm": lambda: L.render_email_change_confirm(greeting=N, centre_name="Центр «Альфа»", token="tk", expires_at=D, lang="ru"),
        "email_change_notice": lambda: L.render_email_change_notice(greeting=N, centre_name="Центр «Альфа»", new_email_masked="n***@b.test", lang="ru"),
        "email_changed": lambda: L.render_email_changed(greeting=N, new_email="new@b.test", lang="ru"),
        "staff_invite_teacher": lambda: L.render_staff_invite(centre_name="Центр «Альфа»", org_role="teacher", code="Zk3Q9dR2mT7vB5nX8aLw", expires_at=D, lang="ru"),
        "staff_invite_admin": lambda: L.render_staff_invite(centre_name="Центр <b>x</b>", org_role="admin", code="abc", expires_at=D2, lang="ru"),
        "staff_invite_other": lambda: L.render_staff_invite(centre_name="Алго", org_role="owner", code="abc", expires_at=D3, lang="ru"),
        "support_reply_teacher": lambda: L.render_support_reply(greeting=N, number=42, org_role="teacher", lang="ru"),
        "support_reply_owner": lambda: L.render_support_reply(greeting="", number=7, org_role="owner", lang="ru"),
        "support_new": lambda: L.render_support_new(ticket_id="t1", number=5, centre_name="Алго", author_role="owner", text="Не работает <b>x</b> https://x.com"),
        "support_author_reply": lambda: L.render_support_author_reply(ticket_id="t1", number=5, centre_name="Алго", author_role="teacher", text="Ответ"),
        "money_reconcile": lambda: L.render_money_reconcile(total=3, new=1, rows=[("I-6", "центр Алго")], run_id="r1"),
        "money_reconcile_failed": lambda: L.render_money_reconcile_failed(failed=2, centres=["a", "b"], run_id="r1"),
        "new_application": lambda: L.render_new_application({
            "id": "i1", "contact_name": N, "position": "owner", "centre_name": "Алго", "org_type": "center", "city": "Ташкент", "address": "ул. 1", "phone": "+998901112233",
            "email": "a@b.test", "preferred_contact_time": "вечер", "students_count": 50, "branches_count": 0, "needs": ["attendance"], "current_tool": "excel",
            "heard_from": "друг", "locale": "uz", "comment": "хм", "source": {"utm_source": "x", "referrer": "https://y.com"}, "consent_at": D, "created_at": D2, "is_repeat": True}),
    }


def test_b5_every_russian_letter_is_the_same_bytes_as_at_the_head_ab284dd5():
    before = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    made = snapshot_cases()
    assert set(made) == set(before) and len(before) == 26
    diff = []
    for name, make in made.items():
        r = make()
        if hashlib.sha256((r.subject + "\0" + r.html + "\0" + r.text).encode()).hexdigest() != before[name]:
            diff.append(name)
    assert not diff, f"the Russian letters changed: {diff}"


# ------------------------------------------------------------------------------------------------------- request_language()
def run_layer(headers, method="GET", scope_type="http"):
    """The ASGI layer in front of a tiny application; returns what ``request_language()`` said INSIDE the request."""
    seen = []

    async def app(scope, receive, send):
        seen.append(request_lang.request_language())

    async def go():
        await request_lang.RequestLanguage(app)({"type": scope_type, "method": method, "headers": headers}, None, None)

    asyncio.run(go())
    return seen[0], request_lang.request_language()


@pytest.fixture
def mechanism_on(monkeypatch):
    monkeypatch.setenv("ALGO_UZ_TEXTS", "1")


@pytest.mark.parametrize(
    "method, headers",
    [
        ("GET", [(b"x-lang", b"uz")]), ("POST", [(b"x-lang", b"uz"), (b"content-type", b"application/json")]),
        ("POST", [(b"content-type", b"multipart/form-data; boundary=x"), (b"x-lang", b"UZ ")]),     # a file upload goes through the same layer
        ("PUT", [(b"x-lang", b"uz"), (b"content-type", b"application/octet-stream")]),
    ],
)
def test_b2_every_kind_of_request_with_the_header_is_uzbek_inside_and_russian_after(mechanism_on, method, headers):
    assert run_layer(headers, method) == ("uz", "ru")


@pytest.mark.parametrize("headers", [[], [(b"x-lang", b"ru")], [(b"x-lang", b"en")], [(b"x-lang", b"")], [(b"x-lang", b"uzbek")]])
def test_b2_no_header_or_another_one_is_russian(mechanism_on, headers):
    assert run_layer(headers) == ("ru", "ru")


def test_b2_with_the_mechanism_off_the_header_changes_nothing(monkeypatch):
    monkeypatch.delenv("ALGO_UZ_TEXTS", raising=False)
    assert run_layer([(b"x-lang", b"uz")]) == ("ru", "ru")
    monkeypatch.setenv("ALGO_UZ_TEXTS", "0")
    assert run_layer([(b"x-lang", b"uz")]) == ("ru", "ru")


def test_b2_the_layer_stands_in_the_application_and_does_not_touch_other_kinds_of_connection(mechanism_on):
    from src.api import main_v2

    assert any(m.cls is request_lang.RequestLanguage for m in main_v2.app.user_middleware)
    assert run_layer([(b"x-lang", b"uz")], scope_type="lifespan") == ("ru", "ru")
