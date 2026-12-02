"""Money-1 V8: «Моя зарплата» of a teacher - ``GET /auth/org/me/payroll?month=YYYY-MM`` and ``GET /auth/org/me/payroll/months``.  Only the teacher, only his own data (no id in the request:
the teacher is the one of the token)."""
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session
from uuid import UUID

from src.core.database import get_db

from .dependencies import require_org_member
from .lesson_remarks import LessonRemarkCreateBody, LessonRemarks, LessonRemarkTeacherOut
from .my_payroll import MyPayroll
from .my_payroll_profile import MyPayrollProfile, ProfileOut
from .payroll_service import PayrollError

router = APIRouter(prefix="/auth", tags=["Payroll"])


class MyMonth(BaseModel):
    month: str
    month_label: str
    pay_basis: str                          # B1: what THIS month is paid for (``paid`` | ``held``) and its words - the screen shows «оплачено N из M» only for ``paid``
    pay_basis_words: str
    state: str  # going | ended_unsaved | saved | before_accounting (TEACHER-PAYROLL С2: one vocabulary with the profile)
    preliminary: bool
    lessons_held: int                       # the lessons the teacher HELD (the number of the owner's list)
    lessons_in_pay: Optional[int] = None    # the lessons with a sum (None: nothing is calculated for the month)
    total: Optional[int] = None
    no_total_reason: Optional[str] = None   # no_rate | not_saved - why there is no sum
    paid: int
    balance: Optional[int] = None  # > 0 left to pay, < 0 paid forward; never given without a total
    carry_in: int
    text: str
    updated_at: Optional[str] = None


class MyMonths(BaseModel):
    items: List[MyMonth]


def _teacher(user: dict) -> UUID:
    if user.get("org_role") != "teacher":
        raise HTTPException(403, "Эта страница — для преподавателя")
    return UUID(str(user["user_id"]))


@router.get("/org/me/payroll", response_model=MyMonth)
def my_payroll(month: str = Query(..., max_length=7), user: dict = Depends(require_org_member), db: Session = Depends(get_db)):
    """Зарплата преподавателя за месяц: засчитано уроков, сумма, выплачено, остаток. Закрытый месяц — по сохранённой ведомости; текущий — «предварительно». Без цен и данных учеников."""
    teacher = _teacher(user)
    try:
        return MyPayroll(db).month(user["org_id"], teacher, month)
    except PayrollError as exc:
        raise HTTPException(exc.status_code, exc.detail)


@router.get("/org/me/payroll/profile", response_model=ProfileOut)
def my_payroll_profile(month: str = Query(..., max_length=7), user: dict = Depends(require_org_member), db: Session = Depends(get_db)):
    """Профиль месяца преподавателя: сумма, группы, каждый урок с суммой и числом учеников в расчёте, уроки, не вошедшие в зарплату (с причиной), выплаты.  Только свои данные; поля — по белому списку,
    без имён и цен учеников и без чужих процентов."""
    teacher = _teacher(user)
    try:
        return MyPayrollProfile(db).build(user["org_id"], teacher, month)
    except PayrollError as exc:
        raise HTTPException(exc.status_code, exc.detail)


@router.get("/org/me/payroll/months", response_model=MyMonths)
def my_payroll_months(user: dict = Depends(require_org_member), db: Session = Depends(get_db)):
    """Месяцы преподавателя (текущий и последние 12 с ведомостью или проведёнными уроками), новые сверху."""
    teacher = _teacher(user)
    try:
        return {"items": MyPayroll(db).months(user["org_id"], teacher)}
    except PayrollError as exc:
        raise HTTPException(exc.status_code, exc.detail)


@router.post("/org/me/payroll/remarks", response_model=LessonRemarkTeacherOut, status_code=201)
def create_lesson_remark(
    body: LessonRemarkCreateBody,
    response: Response,
    idempotency_key: Optional[UUID] = Header(None, alias="Idempotency-Key"),
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """«Сообщить о неточности»: замечание преподавателя к уроку своего месяца (или «Урока нет в списке»).  201 — создано; 200 — повтор того же запроса с тем же ключом (то же замечание).  Отказ — код и готовая фраза."""
    teacher = _teacher(user)
    remark, created = LessonRemarks(db).create(user["org_id"], teacher, body, idempotency_key)
    if not created:
        response.status_code = 200
    return remark
