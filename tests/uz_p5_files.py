"""UZ-P5: the Russian files of the server as they were written BEFORE the Uzbek ones (golden files) and a small fake of the openings service.

``ru_template()`` / ``ru_openings(variant)`` build the files with a stopped clock; ``parts(data)`` = {zip part: bytes} without the moment of creation (docProps/core.xml);
the golden files live in ``tests/fixtures/uz_p5/`` and were taken on the head 97117923, before any change of the import / the openings file.
No database: the service the export reads is a fake with fixed ids (the export writes a row per membership and the ids are cells of the file).
"""
from __future__ import annotations

import io
import zipfile
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID

from src.auth import business_clock as bc

FIXTURES = __import__("pathlib").Path(__file__).resolve().parent / "fixtures" / "uz_p5"
DAY = date(2026, 12, 3)               # the stopped day of the file world: Thursday


def stop_clock(day: date = DAY):
    bc.set_clock(lambda: datetime(day.year, day.month, day.day, 12, 0, tzinfo=bc.BUSINESS_TIMEZONE))


def release_clock():
    bc.set_clock(None)


def parts(data: bytes) -> dict:
    """Every part of the xlsx (a zip) by name; the moment of creation (docProps/core.xml) is the only thing that differs between two runs."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist() if n != "docProps/core.xml"}


def _uuid(n: int) -> UUID:
    return UUID(int=n)


def _opening(paid=None, debt=None, debt_on=None):
    return SimpleNamespace(id=_uuid(900 + (hash((paid, debt)) % 1)), paid_until=paid, debt_amount=debt, debt_on=debt_on)


def _row(n, last, first, cls, group, *, opening=None, left=False, transfer=False, free=False, paused=False, money=False):
    return SimpleNamespace(
        m=SimpleNamespace(id=_uuid(1000 + n)), s=SimpleNamespace(id=_uuid(2000 + n), last_name=last, first_name=first, class_level=cls),
        g=SimpleNamespace(id=_uuid(3000 + abs(hash(group)) % 1), name=group), opening=opening, left=left, transfer=transfer, free=free, paused=paused,
        money=money, version="-", editable=not (transfer or free))


def world_rows():
    """Eight memberships: every kind of the grey note and every kind of an opening."""
    return [
        _row(1, "Усмонова", "Малика", 9, "Алгебра-9А", opening=_opening(date(2026, 12, 31))),
        _row(2, "Каримов", "Азиз", 9, "Алгебра-9А", opening=_opening(None, 450_000, date(2026, 11, 30))),
        _row(3, "Рашидова", "Дилноза", 8, "Алгебра-9А", opening=_opening(date(2026, 12, 31), 300_000, date(2026, 11, 30))),
        _row(4, "Ахмедов", "Тимур", 7, "Геометрия-7Б"),
        _row(5, "Султанов", "Бекзод", 7, "Геометрия-7Б", left=True, opening=_opening(None, 120_000, date(2026, 11, 30))),
        _row(6, "Юсупова", "Нигора", 10, "Геометрия-7Б", transfer=True),
        _row(7, "Эргашев", "Жасур", 11, "Геометрия-7Б", free=True),
        _row(8, "Мирзаева", "Зарина", 6, "Геометрия-7Б", paused=True, money=True),
    ]


class FakeSvc:
    """What ``build_export`` reads from ``OpeningsService``: ``rows`` (the table), ``db.get`` (the centre) and ``db.query`` (the name of a group of the filter)."""

    def __init__(self, rows, *, lessons=False, start=date(2026, 12, 1), today=DAY, group_name=None):
        from src.auth import payment_status as ps

        self._rows, self._lessons, self._start, self._today, self._group = rows, lessons, start, today, group_name
        self._ps = ps
        self.db = SimpleNamespace(get=lambda model, org_id: SimpleNamespace(name="Учебный центр «Альфа»"), query=self._query)

    def _query(self, *args):
        outer = self

        class Q:
            def filter(self, *a):
                return self

            def first(self):
                return (outer._group,) if outer._group else None

        return Q()

    def rows(self, org_id, **kw):
        rows = self._rows
        totals = SimpleNamespace(memberships=len(rows), with_opening=sum(1 for r in rows if r.opening is not None),
                                 missing=sum(1 for r in rows if r.opening is None), needs_review=1)
        settings = SimpleNamespace(accounting_start=self._start, current=SimpleNamespace(mode=self._ps.LESSONS if self._lessons else self._ps.CALENDAR))
        return settings, rows, totals, "pending", self._today


VARIANTS = {
    "month": dict(lessons=False),
    "lessons_filtered": dict(lessons=True, group_name="Алгебра-9А", _kw=dict(group_id=_uuid(7), missing_only=True, q="  Ус  ", include_left=True)),
    "empty": dict(lessons=False, _rows=[]),
}


def ru_template() -> bytes:
    from src.auth import import_service as imp

    stop_clock()
    try:
        return imp.build_template_xlsx()
    finally:
        release_clock()


def ru_openings(variant: str) -> bytes:
    from src.auth import openings_excel as ox

    spec = dict(VARIANTS[variant])
    kw = spec.pop("_kw", {})
    rows = spec.pop("_rows", None)
    svc = FakeSvc(world_rows() if rows is None else rows, **spec)
    stop_clock()
    try:
        data, _name = ox.build_export(svc, "org", **kw)
    finally:
        release_clock()
    return data
