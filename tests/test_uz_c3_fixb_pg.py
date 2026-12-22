"""UZ-C3 fix B (finding 2, 9) on the real application and the disposable PostgreSQL: the LANGUAGE OF THE CENTRE (``organizations.settings.default_language``).

The way of a person: the owner (a Russian screen) saves «Oʻzbekcha» -> reads it back -> invites a new person (a letter in Uzbek) and a person who exists (a letter in his own language);
a centre that applied in Uzbek is born with it; a Russian centre is as before; an unknown word is a refusal.  Every test fails without the change.
"""
import threading
from uuid import uuid4

import pytest
from sqlalchemy import event

from src.models.auth import Invitation, Organization

from tests.console_helpers import cw, letters_to, needs_pg  # noqa: F401  (cw is a fixture)
from tests.test_k2_1_pg import AUTH, centre, invite, signed_in  # noqa: F401
from tests.test_console_requests_pg import approve_setup  # noqa: F401
from tests.test_uz_c3_mail_pg import is_russian, is_uzbek, last_letter, say, uz_texts_on  # noqa: F401  (the switch is on for the whole file)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]


def saved(cw, org):
    cw.db.expire_all()
    return dict(cw.db.query(Organization).filter(Organization.id == org.id).one().settings or {})


def test_the_owner_with_a_russian_screen_sets_uzbek_and_it_is_kept_and_read_back_and_the_neighbours_are_whole(cw, centre):
    org = cw.db.query(Organization).filter(Organization.id == centre.org.id).one()
    org.settings = {"payments": {"period_mode": "calendar"}, "policy": {"x": 1}}
    cw.db.commit()
    owner = signed_in(cw, centre.owner)                                                # no X-Lang: the screen of the owner is Russian
    assert owner.get(f"{AUTH}/org").json()["default_language"] is None                 # not chosen yet: null
    r = owner.put(f"{AUTH}/org", json={"default_language": "uz"})
    assert r.status_code == 200 and r.json()["default_language"] == "uz", r.text
    assert owner.get(f"{AUTH}/org").json()["default_language"] == "uz"
    assert saved(cw, centre.org) == {"payments": {"period_mode": "calendar"}, "policy": {"x": 1}, "default_language": "uz"}
    # a change of the name alone does not touch the language, and the language alone does not touch the name
    assert owner.put(f"{AUTH}/org", json={"name": "Новое имя"}).json()["default_language"] == "uz"
    assert owner.put(f"{AUTH}/org", json={"default_language": "ru"}).json()["name"] == "Новое имя"
    assert saved(cw, centre.org)["default_language"] == "ru"
    # the person who is not the owner sees the language (the screen reads it for the links) and cannot write it
    teacher = signed_in(cw, centre.teacher)
    assert teacher.get(f"{AUTH}/org").json()["default_language"] == "ru"
    assert teacher.put(f"{AUTH}/org", json={"default_language": "uz"}).status_code in (401, 403)
    assert saved(cw, centre.org)["default_language"] == "ru"


@pytest.mark.parametrize("bad", ["en", "UZ", "", "uzbek", 5, ["uz"]])
def test_an_unknown_language_is_refused_and_nothing_is_written(cw, centre, bad):
    owner = signed_in(cw, centre.owner)
    assert owner.put(f"{AUTH}/org", json={"default_language": bad}).status_code == 422
    assert "default_language" not in saved(cw, centre.org)


def test_the_row_of_the_centre_is_locked_while_the_language_is_written(cw, centre):
    owner = signed_in(cw, centre.owner)
    seen = []

    def watch(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "FROM organizations" in statement and "FOR UPDATE" in statement.upper():
            seen.append(statement)

    event.listen(cw.engine, "before_cursor_execute", watch)
    try:
        assert owner.put(f"{AUTH}/org", json={"default_language": "uz"}).status_code == 200
    finally:
        event.remove(cw.engine, "before_cursor_execute", watch)
    assert seen, "the save of the language did not lock the row of the centre"


def test_two_saves_at_once_do_not_overwrite_each_others_keys(cw, centre):
    """The service of two requests, each in a session of its own (the test app has one shared session, so the race is run below the route)."""
    from sqlalchemy.orm import Session

    from src.auth.service import AuthService

    errors = []
    for round_ in range(8):
        language = "uz" if round_ % 2 == 0 else "ru"
        name = f"Центр {round_}"
        start = threading.Barrier(2, timeout=30)

        def save(changes):
            try:
                with Session(cw.engine) as own:
                    start.wait()
                    AuthService(own).update_organization(str(centre.org.id), **changes)
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))

        pair = [threading.Thread(target=save, args=({"default_language": language},), daemon=True),
                threading.Thread(target=save, args=({"name": name, "city": f"Город {round_}"},), daemon=True)]
        [t.start() for t in pair]
        [t.join(60) for t in pair]
        assert not any(t.is_alive() for t in pair) and not errors, errors
        cw.db.expire_all()
        row = cw.db.query(Organization).filter(Organization.id == centre.org.id).one()
        assert (row.settings or {}).get("default_language") == language and row.name == name and row.city == f"Город {round_}"


def test_a_new_person_is_invited_in_the_language_of_the_centre_and_one_who_exists_in_his_own(cw, centre):
    owner = signed_in(cw, centre.owner)                                                # a Russian screen, an Uzbek centre
    assert owner.put(f"{AUTH}/org", json={"default_language": "uz"}).status_code == 200
    address = f"new-{uuid4().hex[:8]}@staff.test"
    assert say(owner, None).post(f"{AUTH}/org/invitations", json={"email": address, "org_role": "teacher"}).status_code == 200
    plain = is_uzbek(last_letter(cw, address), f"ALGO platformasiga taklif — {centre.org.name}")
    assert "lang_default=uz" in plain
    # «Отправить ещё раз» — the same rule, from a Russian page
    row = cw.db.query(Invitation).filter(Invitation.email == address).order_by(Invitation.created_at.desc()).first()
    assert owner.post(f"{AUTH}/org/invitations/{row.id}/resend").status_code == 200
    is_uzbek(last_letter(cw, address), f"ALGO platformasiga taklif — {centre.org.name}")
    # a person who exists and works in Russian: Russian, though the centre is Uzbek
    known = cw.make_user(email=f"k-{uuid4().hex[:6]}@staff.test")
    cw.db.commit()
    assert invite(owner, known.email).status_code == 200
    is_russian(last_letter(cw, known.email), f"Приглашение в ALGO — {centre.org.name}")
    # and a Russian centre invited from an Uzbek page keeps the language of the request (no value for the centre)
    owner.put(f"{AUTH}/org", json={"default_language": "ru"})
    other = f"new-{uuid4().hex[:8]}@staff.test"
    assert say(owner, "uz").post(f"{AUTH}/org/invitations", json={"email": other, "org_role": "teacher"}).status_code == 200
    is_russian(last_letter(cw, other), f"Приглашение в ALGO — {centre.org.name}")


def test_a_centre_without_a_language_follows_the_language_of_the_request_as_before(cw, centre):
    owner = signed_in(cw, centre.owner)
    address = f"new-{uuid4().hex[:8]}@staff.test"
    assert say(owner, "uz").post(f"{AUTH}/org/invitations", json={"email": address, "org_role": "teacher"}).status_code == 200
    is_uzbek(last_letter(cw, address), f"ALGO platformasiga taklif — {centre.org.name}")
    assert "default_language" not in saved(cw, centre.org)


def test_the_switch_off_keeps_the_letter_russian_whatever_the_centre_says(cw, centre, monkeypatch):
    owner = signed_in(cw, centre.owner)
    owner.put(f"{AUTH}/org", json={"default_language": "uz"})
    monkeypatch.delenv("ALGO_UZ_TEXTS")
    address = f"new-{uuid4().hex[:8]}@staff.test"
    assert invite(owner, address).status_code == 200
    is_russian(last_letter(cw, address), f"Приглашение в ALGO — {centre.org.name}")


@pytest.mark.parametrize("locale, expected", [("uz", "uz"), ("ru", None), ("en", None)])
def test_a_centre_born_from_a_request_takes_the_language_of_the_form_only_when_it_is_uzbek(cw, locale, expected):
    row, console = approve_setup(cw, locale=locale)
    assert console.post(f"/api/v1/platform/demo-requests/{row.id}/approve", json={}).status_code == 200
    cw.db.refresh(row)
    org = cw.db.query(Organization).filter(Organization.id == row.org_id).one()
    assert (org.settings or {}).get("default_language") == expected
    assert (org.settings or {}).get("payments", {}).get("period_mode") == "calendar"        # the money settings of a new centre are as before


@pytest.mark.parametrize("header, body_language, expected", [("uz", "ru", "uz"), (None, "uz", "ru"), ("ru", "uz", "ru")])
def test_the_reopened_self_registration_takes_the_language_of_the_request_not_of_the_body(cw, monkeypatch, header, body_language, expected):
    from src.core.config import get_settings
    from src.models.auth import User

    monkeypatch.setattr(get_settings(), "self_registration_closed", False)
    email = f"apply-{uuid4().hex[:8]}@staff.test"
    client = cw.new_client("app.algolab.me")
    if header:
        client.headers["X-Lang"] = header
    body = {"org_name": "Центр Заявки", "email": email, "password": "pa55word-ok-long", "first_name": "Иван", "last_name": "Иванов", "language": body_language}
    r = client.post(f"{AUTH}/apply", json=body, headers={"X-Real-IP": "203.0.113.77"})
    assert r.status_code == 201, r.text
    assert cw.db.query(User).filter(User.email == email).one().language == expected


def test_every_role_gets_the_language_of_the_centre_with_the_session_and_with_me(cw, centre):
    owner = signed_in(cw, centre.owner)
    assert owner.put(f"{AUTH}/org", json={"default_language": "uz"}).status_code == 200
    for who in (centre.owner, centre.admin, centre.teacher):
        client = cw.new_client("app.algolab.me")
        r = client.post(f"{AUTH}/login", json={"email": who.email, "password": "correct-horse-battery-staple"})
        assert r.status_code == 200 and r.json()["org"]["default_language"] == "uz" and r.json()["user"]["org_default_language"] == "uz", r.text
        assert client.get(f"{AUTH}/me").json()["org_default_language"] == "uz"
    other = cw.make_centre()
    assert signed_in(cw, other.teacher).get(f"{AUTH}/me").json()["org_default_language"] is None      # a centre that has not chosen: null, and the other centre's choice does not leak
