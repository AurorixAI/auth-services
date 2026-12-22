"""UZ-C3, part B on the real application and the disposable PostgreSQL: the language of the RECEIVER of a letter and the language a new person is created with.

The way of a person, through the doors of the product: a form of the site, the console, the cabinet of the owner, the link of a letter. The mechanism is on (``ALGO_UZ_TEXTS=1``,
read at the call) and a request is Uzbek when it carries ``X-Lang: uz``.  The sender and the receiver are in different languages on purpose: the letter follows the RECEIVER.
"""
import re
from uuid import uuid4

import pytest

from src.models.auth import Invitation, OrganizationMember, User
from src.models.platform import DemoRequest

from tests.console_helpers import API, PASSWORD, body_of, cw, letters_to, needs_pg, request_body  # noqa: F401  (cw is a fixture)
from tests.test_console_demo_request_pg import URL as DEMO_URL
from tests.test_console_requests_pg import approve_setup, lead  # noqa: F401
from tests.test_k2_1_pg import AUTH, HOST, accept, centre, invitation_code, invite, signed_in  # noqa: F401
from tests.test_k2_2_email_pg import CHANGE, confirm_token, new_address, start
from tests.test_k2_2_reset_pg import add_member, anonymous, forgot, link_token, member_of, set_by_link
from tests.test_k4a_support_pg import LONG, SUPPORT, card, make, reply_staff, support_staff

pytestmark = [needs_pg]

SUB_RECEIVED = ("Заявка получена — ALGO", "Ariza qabul qilindi — ALGO")
SUB_WELCOME = ("Добро пожаловать в ALGO — задайте пароль", "ALGO platformasiga xush kelibsiz — parol oʻrnating")
SUB_DECLINED = ("Ответ по вашей заявке — ALGO", "Arizangiz boʻyicha javob — ALGO")
SUB_RESET = ("Сброс пароля ALGO", "ALGO parolini tiklash")
SUB_CHANGED = ("Пароль ALGO изменён", "ALGO paroli oʻzgartirildi")
CYR = re.compile(r"[А-Яа-яЁё]")


@pytest.fixture(autouse=True)
def uz_texts_on(monkeypatch):
    monkeypatch.setenv("ALGO_UZ_TEXTS", "1")


def say(client, lang):
    """The same client, from now on in this language of the page (no header = the Russian page)."""
    if lang:
        client.headers["X-Lang"] = lang
    else:
        client.headers.pop("X-Lang", None)
    return client


def uzbek_user(cw, centre_, org_role="teacher"):
    user = add_member(cw, centre_, org_role)
    user.language = "uz"
    cw.db.commit()
    return user


def last_letter(cw, address):
    msgs = letters_to(cw.outbox, address)
    assert msgs, f"no letter to {address}"
    return msgs[-1]


def is_uzbek(msg, expected_subject):
    plain = body_of(msg)
    assert msg["Subject"] == expected_subject and "Hurmat bilan" in plain
    return plain


def is_russian(msg, expected_subject):
    plain = body_of(msg)
    assert msg["Subject"] == expected_subject and "С уважением" in plain and "Hurmat" not in plain
    return plain


# ====================================================================================================== the form of the site
@pytest.mark.parametrize("locale, uzbek", [("uz", True), ("ru", False), ("en", False), (None, False)])
def test_b3_the_applicant_gets_the_confirmation_in_the_language_of_his_form_and_the_team_letter_stays_russian(cw, locale, uzbek):
    body = request_body(**({"locale": locale} if locale else {}))
    r = cw.new_client("app.algolab.me").post(DEMO_URL, json=body, headers={"X-Real-IP": "203.0.113.10"})
    assert r.status_code == 201, r.text
    msg = last_letter(cw, body["email"])
    (is_uzbek if uzbek else is_russian)(msg, SUB_RECEIVED[int(uzbek)])
    team = last_letter(cw, "owner-notify@example.test")
    assert team["Subject"].startswith("[ALGO] Новая заявка: ") and "Hurmat" not in body_of(team)         # to the team: always Russian
    assert cw.db.query(DemoRequest).filter_by(email=body["email"]).one().locale == (locale or "ru")


# ============================================================================================================== the console
@pytest.mark.parametrize("locale, uzbek", [("uz", True), ("ru", False), ("en", False)])
def test_b2_b3_the_owner_from_a_request_is_created_in_the_language_of_the_form_and_the_welcome_letter_follows(cw, locale, uzbek):
    row, console = approve_setup(cw, locale=locale)
    assert "X-Lang" not in console.headers                                      # the console is Russian: the sender and the receiver differ
    r = console.post(f"/api/v1/platform/demo-requests/{row.id}/approve", json={})
    assert r.status_code == 200, r.text
    owner = cw.db.query(User).filter_by(email=row.email).one()
    assert owner.language == ("uz" if uzbek else "ru")
    msg = last_letter(cw, row.email)
    plain = (is_uzbek if uzbek else is_russian)(msg, SUB_WELCOME[int(uzbek)])
    assert ("lang_default=uz" in plain) is uzbek
    assert re.search(r"https://app\.test/set-password/[A-Za-z0-9_%-]+(\?lang_default=uz)?\s", plain)


def test_b3_a_refusal_goes_in_the_language_of_the_form_and_the_words_of_the_team_stay_as_written(cw):
    row, console = approve_setup(cw, locale="uz")
    reason = "Пока работаем только с центрами от 50 учеников"
    r = console.post(f"/api/v1/platform/demo-requests/{row.id}/decline", json={"reason": reason, "send_email": True})
    assert r.status_code == 200, r.text
    plain = is_uzbek(last_letter(cw, row.email), SUB_DECLINED[1])
    assert reason in plain and CYR.findall(plain.replace(reason, "").replace(row.contact_name.split(" ", 1)[1], "").replace(row.centre_name, "")) == []


def test_b3_the_console_sends_the_link_again_and_the_reset_to_an_owner_in_his_language(cw):
    row, console = approve_setup(cw, locale="uz")
    console.post(f"/api/v1/platform/demo-requests/{row.id}/approve", json={})
    owner = cw.db.query(User).filter_by(email=row.email).one()
    users = cw.signed_in(cw.make_staff(["users.view", "users.manage"]))
    assert users.post(f"/api/v1/platform/users/{owner.id}/resend-invite").status_code == 200
    is_uzbek(last_letter(cw, row.email), SUB_WELCOME[1])
    assert users.post(f"/api/v1/platform/users/{owner.id}/send-reset").status_code == 200
    is_uzbek(last_letter(cw, row.email), SUB_RESET[1])


# ============================================================================================================== invitations
def test_b2_b3_an_invited_person_who_is_new_gets_the_letter_in_the_language_of_the_request_of_the_one_who_invites_and_resend_follows_the_new_request(cw, centre):
    owner = signed_in(cw, centre.owner)
    address = f"new-{uuid4().hex[:8]}@staff.test"
    assert say(owner, "uz").post(f"{AUTH}/org/invitations", json={"email": address, "org_role": "teacher"}).status_code in (200, 201)
    plain = is_uzbek(last_letter(cw, address), f"ALGO platformasiga taklif — {centre.org.name}")
    assert re.search(r"/invite/[A-Za-z0-9_%-]+\?lang_default=uz", plain) and "oʻqituvchi" in plain
    # «Отправить ещё раз» from a Russian page is a new request in Russian
    row = cw.db.query(Invitation).filter(Invitation.email == address).order_by(Invitation.created_at.desc()).first()
    assert say(owner, None).post(f"{AUTH}/org/invitations/{row.id}/resend").status_code in (200, 201)
    plain = is_russian(last_letter(cw, address), f"Приглашение в ALGO — {centre.org.name}")
    assert "lang_default" not in plain


def test_b3_a_person_the_system_knows_is_written_to_in_his_own_language_whoever_invites(cw, centre):
    owner = signed_in(cw, centre.owner)
    known_uz = cw.make_user(email=f"k1-{uuid4().hex[:6]}@staff.test")
    known_uz.language = "uz"
    known_ru = cw.make_user(email=f"k2-{uuid4().hex[:6]}@staff.test")
    cw.db.commit()
    say(owner, None)
    assert invite(owner, known_uz.email).status_code in (200, 201)                   # the owner works in Russian, the invited one in Uzbek
    is_uzbek(last_letter(cw, known_uz.email), f"ALGO platformasiga taklif — {centre.org.name}")
    say(owner, "uz")
    assert invite(owner, known_ru.email).status_code in (200, 201)                   # the owner works in Uzbek, the invited one in Russian
    is_russian(last_letter(cw, known_ru.email), f"Приглашение в ALGO — {centre.org.name}")


@pytest.mark.parametrize("header, mechanism, expected", [("uz", True, "uz"), (None, True, "ru"), ("ru", True, "ru"), ("en", True, "ru"), ("uz", False, "ru")])
def test_b2_a_new_employee_is_created_in_the_language_of_the_request_that_accepted_the_invitation(cw, centre, monkeypatch, header, mechanism, expected):
    owner = signed_in(cw, centre.owner)
    address = f"emp-{uuid4().hex[:8]}@staff.test"
    assert say(owner, None) and invite(owner, address).status_code in (200, 201)
    code = invitation_code(cw, address)
    if not mechanism:
        monkeypatch.delenv("ALGO_UZ_TEXTS")
    newcomer = say(cw.new_client(host=HOST), header)
    r = accept(newcomer, code, email=address)
    assert r.status_code == 201, r.text
    cw.db.expire_all()
    assert cw.db.query(User).filter_by(email=address).one().language == expected
    assert r.json()["user"]["language"] == expected and newcomer.get(f"{AUTH}/me").json()["language"] == expected    # the profile that the screen reads after the sign-in


def test_b2_an_employee_who_accepted_in_uzbek_keeps_uzbek_in_the_profile_and_his_letters_are_uzbek(cw, centre):
    owner = signed_in(cw, centre.owner)
    address = f"emp-{uuid4().hex[:8]}@staff.test"
    invite(say(owner, "uz"), address)
    newcomer = say(cw.new_client(host=HOST), "uz")
    assert accept(newcomer, invitation_code(cw, address), email=address).status_code == 201
    # later, from a RUSSIAN page of the owner, the letters to him are still Uzbek (users.language)
    say(owner, None)
    me = cw.db.query(User).filter_by(email=address).one()
    assert owner.post(f"{AUTH}/org/members/{member_of(cw, me).id}/password-link").status_code == 200
    is_uzbek(last_letter(cw, address), SUB_RESET[1])


def test_b2_a_person_who_exists_is_not_changed_by_an_invitation_in_another_language(cw, centre):
    ghost = add_member(cw, centre, "teacher")                                          # was in the centre, was removed, comes back
    ghost.language = "ru"
    ghost.is_active = False
    member_of(cw, ghost).is_active = False
    cw.db.commit()
    owner = say(signed_in(cw, centre.owner), "uz")
    assert invite(owner, ghost.email).status_code in (200, 201)
    is_russian(last_letter(cw, ghost.email), f"Приглашение в ALGO — {centre.org.name}")       # the letter in HIS language even though the owner is Uzbek
    r = accept(say(cw.new_client(host=HOST), "uz"), invitation_code(cw, ghost.email), email=ghost.email)
    assert r.status_code == 201, r.text
    cw.db.expire_all()
    assert cw.db.get(User, ghost.id).language == "ru"                                  # the same user, his language is not rewritten


# ====================================================================================================== passwords, mail, support
def test_b3_forgot_password_in_the_language_of_the_person_not_of_the_page(cw, centre):
    teacher = uzbek_user(cw, centre)
    assert forgot(say(anonymous(cw), None), teacher.email).status_code == 200            # a Russian page, an Uzbek person
    plain = is_uzbek(last_letter(cw, teacher.email), SUB_RESET[1])
    assert "lang_default=uz" in plain and link_token(cw, teacher.email)
    russian = add_member(cw, centre, "teacher")
    assert forgot(say(anonymous(cw), "uz"), russian.email).status_code == 200            # an Uzbek page, a Russian person
    is_russian(last_letter(cw, russian.email), SUB_RESET[0])


def test_b3_the_owner_sends_a_link_to_an_uzbek_employee_and_the_set_password_and_change_password_letters_follow_his_language(cw, centre):
    teacher = uzbek_user(cw, centre)
    owner = say(signed_in(cw, centre.owner), None)
    assert owner.post(f"{AUTH}/org/members/{member_of(cw, teacher).id}/password-link").status_code == 200
    plain = is_uzbek(last_letter(cw, teacher.email), SUB_RESET[1])
    assert "Markaz egasi" in plain and centre.org.name in plain
    token = link_token(cw, teacher.email)
    assert set_by_link(say(anonymous(cw), None), token).status_code == 200              # the link of the letter sets the password -> «пароль изменён»
    is_uzbek(last_letter(cw, teacher.email), SUB_CHANGED[1])
    client = say(cw.new_client(host=HOST), None)
    assert client.post(f"{AUTH}/login", json={"email": teacher.email, "password": "brand-new-pa55"}).status_code == 200
    n = len(letters_to(cw.outbox, teacher.email))
    assert client.post(f"{AUTH}/change-password", json={"old_password": "brand-new-pa55", "new_password": "another-new-pa55"}).status_code == 200
    assert len(letters_to(cw.outbox, teacher.email)) == n + 1
    is_uzbek(last_letter(cw, teacher.email), SUB_CHANGED[1])


def test_b3_the_three_letters_of_a_change_of_mail_are_in_the_language_of_the_employee_and_the_language_is_kept_for_the_last_one(cw, centre):
    teacher = uzbek_user(cw, centre)
    owner = say(signed_in(cw, centre.owner), None)                                       # the owner clicks in Russian
    old, new = teacher.email, new_address()
    assert start(owner, cw, teacher, new).status_code == 200
    plain = is_uzbek(last_letter(cw, new), "Yangi pochta manzilini tasdiqlang — ALGO")
    assert "lang_default=uz" in plain and centre.org.name in plain
    is_uzbek(last_letter(cw, old), "ALGO pochtangiz oʻzgartirilmoqda")
    token = confirm_token(cw, new)
    assert say(anonymous(cw), None).post(f"{CHANGE}/{token}").status_code == 200       # the employee clicks the link from a Russian page
    is_uzbek(last_letter(cw, new), "ALGO pochtasi oʻzgartirildi")
    # a Russian employee under an Uzbek owner: all Russian
    russian = add_member(cw, centre, "admin")
    other = new_address()
    assert start(say(owner, "uz"), cw, russian, other).status_code == 200
    is_russian(last_letter(cw, other), "Подтвердите новый адрес почты — ALGO")
    is_russian(last_letter(cw, russian.email), "Вашу почту в ALGO меняют")


def test_b3_the_answer_of_the_support_is_announced_in_the_language_of_the_author(cw, centre):
    teacher = uzbek_user(cw, centre)
    author = say(signed_in(cw, teacher), "uz")
    t = make(author)
    console = support_staff(cw)                                                           # the team answers in Russian
    assert reply_staff(console, t["id"]).status_code == 201
    msg = last_letter(cw, teacher.email)
    plain = is_uzbek(msg, f"Murojaat №{t['number']} boʻyicha javob bor — ALGO")
    assert re.search(r"https://app\.test/teacher/support\?lang_default=uz", plain)
    assert CYR.findall(plain.replace(teacher.first_name, "").replace(teacher.patronymic or "", "")) == []
