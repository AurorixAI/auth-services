"""UZ-С2 part B, second half: the lessons through the doors of the product in Uzbek (X-Lang: uz, the real dictionary + the entries of ``new_c2_work.json``): the cancellation of a lesson and the decision
about its kind (the dry run of the window and the decision), the substitution, the day off of the centre (the check, the apply, the cancel), the start of the lessons.  A person goes the way a person
goes; nothing is written into the database by the test; no Cyrillic stays but the names and the texts the test typed."""
import pytest

from tests.lesson_rules_helpers import MON, PAST_MON, give_rate, set_kind, teacher_cancels, world as lr_world, clock, pg_session, needs_pg, client, API  # noqa: F401
from tests.uz_e2e import Spy, needs_uz, uz_client, uz_dictionary  # noqa: F401

pytestmark = [needs_pg, needs_uz, pytest.mark.time_limit(300)]
NAMES = ("Иван", "Иван Иванов", "Иванов", "Улугбек", "Усманов", "Улугбек Усманов", "Пётр", "Пётр Teacher", "Группа", "Г", "Тест", "Owner", "Teacher", "Урока не было", "Праздник", "Хайит", "Ремонт здания", "Иванов И.", "9-А", "Болезнь у основного преподавателя", "Каримова Н.", "Рахимов Т.")


def test_the_cancellation_of_a_lesson_and_the_decision_about_its_kind_in_uzbek(pg_session, clock, uz_dictionary):
    w, g, people, members = lr_world(pg_session, clock)
    give_rate(w)
    teacher_cancels(w, g)
    owner = uz_client(client(w, "owner"))
    names = NAMES + tuple(p.last_name for p in people) + tuple(p.first_name for p in people)
    with Spy() as spy:
        for kind in ("holiday", "centre"):
            dry = owner.put(f"{API}/org/groups/{g.id}/attendance/cancellation-kind", params={"dry_run": "true"},
                            json={"lessonDate": PAST_MON, "lessonId": MON, "cancellationKind": kind, "expectedKind": "unconfirmed", "reason": "Ремонт здания" if kind == "centre" else None})
            assert dry.status_code == 200, dry.text
        done = owner.put(f"{API}/org/groups/{g.id}/attendance/cancellation-kind",
                         json={"lessonDate": PAST_MON, "lessonId": MON, "cancellationKind": "holiday", "expectedKind": "unconfirmed"})
        assert done.status_code == 200, done.text
        again = owner.put(f"{API}/org/groups/{g.id}/attendance/cancellation-kind",
                          json={"lessonDate": PAST_MON, "lessonId": MON, "cancellationKind": "centre", "expectedKind": "unconfirmed", "reason": "Ремонт здания"})
        assert again.status_code == 409, again.text
    # what stays Russian: the sentence of the money of the students (``money_effects.credited_text``, the file of part A: its twin is in the branch of part A)
    left = {r[3][:11] for r in spy.russian(names)}
    assert left <= {"Перерасчёт "}, left


def test_the_day_off_of_the_centre_and_the_substitution_in_uzbek(pg_session, clock, uz_dictionary, monkeypatch):
    from tests.b2_helpers import build_d2
    from tests.test_ops_b2_decide_pg import Sync
    from tests.test_w1_days_off_pg import DAYS

    Sync(monkeypatch)

    clock.set("2026-10-21 14:00")
    w = build_d2(pg_session)
    owner = uz_client(client(w, "owner"))
    with Spy() as spy:
        plan = owner.post(f"{DAYS}/preview", json={"dateFrom": "2026-10-28", "dateTo": "2026-10-28", "reason": "Хайит"})
        assert plan.status_code == 200, plan.text
        assert plan.json()["title"].replace("\u00a0", " ") == "1 ta guruhda 1 ta dars bekor qilinadi", plan.json()["title"]
        made = owner.post(DAYS, json={"dateFrom": "2026-10-28", "dateTo": "2026-10-28", "reason": "Хайит"})
        assert made.status_code == 201, made.text
        assert owner.get(DAYS).status_code == 200
        voided = owner.post(f"{DAYS}/{made.json()['dayOff']['id'] if 'dayOff' in made.json() else made.json()['id']}/void", json={"reason": "Ошибка"})
        assert voided.status_code == 200, voided.text
        put = uz_client(client(w, "admin")).put(f"{API}/org/groups/{w.G1.id}/lesson-teacher", json={"lessonDate": "2026-10-26", "lessonId": "lesson-l1", "teacherId": str(w.D.id), "reason": "Болезнь у основного преподавателя"})
        assert put.status_code == 200, put.text
        listed = owner.get(f"{API}/org/substitutions", params={"status": "decided", "dateFrom": "2026-09-01", "dateTo": "2026-12-31"})
        assert listed.status_code == 200
        assert owner.get(f"{API}/org/substitutions/summary").status_code == 200
    spy.assert_clean(NAMES + ("Ошибка", "Хайит"))
