"""ALGO-96: a group is CREATED with the kind of lessons «индивидуально» (or «пара») only by whoever may change it later - the owner or an administrator with the money right (the kind sets the rate of the teacher).
Without the right: 403 MONEY_RIGHT_REQUIRED with the very words of the change (``update_group``), nothing written; an ordinary group is created as before; a teacher keeps his own refusal."""
import pytest

from src.models.auth import Group, GroupAudit
from tests.ops_helpers import grant_money_right
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, owner

pytestmark = [needs_pg, pytest.mark.time_limit(120)]
WORDS = "Тип занятий группы задаёт ставку преподавателя: его меняет владелец или администратор с доступом к деньгам"


def count(w, name):
    w.db.expire_all()
    return w.db.query(Group).filter(Group.org_id == w.org.id, Group.name == name).count(), w.db.query(GroupAudit).filter(GroupAudit.org_id == w.org.id, GroupAudit.action == "created").count()


@pytest.mark.parametrize("kind", ["individual", "pair"])
def test_an_administrator_without_the_right_cannot_create_a_group_of_a_rate_kind_and_nothing_is_written(world, kind):
    admin = make_client(world, user=world.admin)
    before = count(world, "Индивид")
    r = admin.post(f"{API}/org/groups", json={"name": "Индивид", "class_level": 9, "teacher_id": str(world.teacher.id), "lesson_type": kind})
    assert r.status_code == 403 and r.json()["detail"] == {"code": "MONEY_RIGHT_REQUIRED", "message": WORDS}, r.text
    assert count(world, "Индивид") == before
    update = admin.put(f"{API}/org/groups/{world.group.id}", json={"lesson_type": kind})
    assert update.status_code == 403 and update.json()["detail"]["message"] == WORDS                  # the same refusal as the change of the kind


def test_an_ordinary_group_is_created_by_that_administrator_as_before_and_with_the_right_or_by_the_owner_the_kind_is_taken(world):
    admin = make_client(world, user=world.admin)
    assert admin.post(f"{API}/org/groups", json={"name": "Обычная", "class_level": 9, "teacher_id": str(world.teacher.id)}).status_code == 201
    assert admin.post(f"{API}/org/groups", json={"name": "Обычная 2", "class_level": 9, "teacher_id": str(world.teacher.id), "lesson_type": "group"}).status_code == 201
    assert owner(world).post(f"{API}/org/groups", json={"name": "Парная", "class_level": 9, "teacher_id": str(world.teacher.id), "lesson_type": "pair"}).json()["lesson_type"] == "pair"
    grant_money_right(world)
    r = admin.post(f"{API}/org/groups", json={"name": "Одиночная", "class_level": 9, "teacher_id": str(world.teacher.id), "lesson_type": "individual"})
    assert r.status_code == 201 and r.json()["lesson_type"] == "individual"


def test_a_teacher_keeps_his_own_refusal(world):
    r = make_client(world, user=world.teacher).post(f"{API}/org/groups", json={"name": "Моя", "class_level": 9, "lesson_type": "individual"})
    assert r.status_code == 403 and "администратор" in r.json()["detail"] and "MONEY_RIGHT_REQUIRED" not in r.text
