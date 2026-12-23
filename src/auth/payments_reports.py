"""
ALGO - PAY-2: the statement of a student, the receipts of the centre, the balances (design §4.5, §4.6).

Reads only: the numbers come from ``billing_ledger.run_ledger`` of every membership (one batch load of the whole centre).
Money is never recomputed here - sums of what the ledger distributed.
"""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.orm import Session

from src.models.auth import Group, StudentPayment, StudentRefund, StudentWriteoff, User

from . import billing_ledger as bl
from . import business_clock as bc
from . import ledger_service as ls
from . import payment_status as ps
from . import payments_statement_texts as st_tx
from . import pay_from_edit
from . import payments_texts as tx
from .export_safety import csv_safe_row
from . import recalc_issued as ri
from . import payments_views as pv
from .payments_files import person_name, staff_name
from src.core.uz_files import say
from .payments_statement_xlsx import build_statement_xlsx, statement_file_name
from .payments_schemas import (
    BalanceRow,
    BalancesPage,
    ReceiptItem,
    ReceiptItems,
    ReceiptsByMethod,
    ReceiptsGroupRow,
    ReceiptsPosition,
    ReceiptsReport,
    ReceiptsSeriesPoint,
    ReceiptsTeacherRow,
    ReceiptsTotals,
    Reconciliation,
    ReconciliationCheck,
    StatementDetails,
    StatementMembership,
    StatementOut,
    StatementRow,
    StatementForecast,
    StatementReference,
    StatementSummary,
)
from .payments_service import InvalidPeriod, PaymentService, RangeTooLong, PaymentInvalid

MAX_RANGE_DAYS = 366
MAX_DAY_SERIES_DAYS = 92
BUCKET_COLUMN = {bl.PAST_DEBT: "to_past_debt", bl.CURRENT: "to_current", bl.ADVANCE: "to_advance"}


def validate_range(date_from: date, date_to: date, group_by: Optional[str] = None) -> None:
    """The one check of a period for every payments report (receipts, income, journal): order, length, and ``group_by=day`` ≤ 92 days (MN-11)."""
    if date_to < date_from:
        raise InvalidPeriod("Конец периода раньше начала")
    days = (date_to - date_from).days + 1
    if days > MAX_RANGE_DAYS:
        raise RangeTooLong(f"Период не длиннее {MAX_RANGE_DAYS} дней")
    if group_by == "day" and days > MAX_DAY_SERIES_DAYS:
        raise RangeTooLong(f"Разбивка по дням — не длиннее {MAX_DAY_SERIES_DAYS} дней")


def _person(user: Optional[User]) -> Optional[str]:
    return staff_name(user.first_name, user.last_name) if user else None


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def method_clause(column, method: str):
    """``method=unknown`` means «not stated»: the value ``unknown`` AND a missing (NULL) method - the same in the receipts report, the income overview, the journal and its file."""
    if method == "unknown":
        return or_(column == "unknown", column.is_(None))
    return column == method


def reference_text(lead: str, day: date, what: str, group_name: Optional[str], debt: int) -> str:
    """«Долг после исправления 10.12: урок 05.12, причина отмены изменена (группа «Б») — 50 000 сум»: the line of the statement about a debt that a confirmed change left."""
    where = f" (группа «{group_name}»)" if group_name else ""
    return f"{lead} {day.strftime('%d.%m')}: {what}{where} — {tx.money(debt)}"


class PaymentsReports:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.service = PaymentService(db)

    # ============================================================== statement

    def statement(
        self, org_id: str, membership_id: UUID, *, date_from: Optional[date] = None, date_to: Optional[date] = None,
        include_voided: bool = False,
    ) -> StatementOut:
        self.service._membership(org_id, membership_id)
        today = ps.business_today()
        loader = ls.LedgerLoader(self.db, str(org_id), today)
        (entry,) = loader.run([membership_id])
        ledger = entry.ledger
        users = self.service._users(
            x for coll in (entry.payments, entry.writeoffs, entry.refunds) for r in coll for x in (r.created_by,))
        payments = {str(p.id): p for p in entry.payments}
        was, becomes = self._correction_chain(org_id, entry.payments)
        writeoffs = {str(w.id): w for w in entry.writeoffs}
        refunds = {str(r.id): r for r in entry.refunds}
        transfers = {f"tr:{t.id}": t for t in entry.transfers_in + entry.transfers_out}
        segments = {s.id: s for s in ledger.segments}
        recalcs = {line.id: line for line in ledger.recalcs}

        def group_name(mid: UUID) -> str:
            found = loader.members.get(mid)
            return found[2].name if found else ""

        recalc_adv = pv.recalc_advance(ledger, segments)
        rows: List[StatementRow] = []
        for seq, e in enumerate(ledger.statement, 1):
            balance = e.balance_after
            common = dict(seq=seq, date=e.day, debit=e.debit, credit=e.credit, outflow=e.outflow, balance_after=balance,
                          balance_text=tx.balance_text(balance))
            common.update(pv.open_of_row(e.kind, e.ref_id, ledger, entry.due, segments, today, recalc_adv))
            if e.kind == "charge":
                seg = segments[e.ref_id]
                title = tx.SERIES_TITLE if seg.kind == "series" else f"Стоимость {tx.period_text(seg.period_start, seg.period_end)}" if seg.kind == "period" else (
                    f"Стоимость: пакет №{seg.package_no} ({tx.period_text(seg.period_start, seg.period_end)})")
                cut = tx.cut_period_sub(lessons_in_part=seg.lessons_in_part, lessons_in_period=seg.lessons_in_period, days_in_part=len(seg.days), days_in_period=seg.nominal_days, price=seg.price.amount if seg.price else None) if seg.until is not None else None      # А8: the words of the server, once (no «с 11.11 … до 02.12» twice)
                cut = tx.series_row_text(seg.days, seg.price.amount) if seg.kind == "series" else cut           # LEDGER-FREEZE В: «Новые уроки» - the dates and the price of a lesson
                rows.append(StatementRow(type="charge", title=title, sub=cut, details=StatementDetails(segment=pv.segment_out(seg, entry.due)), **common))
            elif e.kind == "opening_debt":
                seg = segments[e.ref_id]
                rows.append(StatementRow(type="opening_debt", title=f"Долг на начало учёта на {seg.period_start.strftime('%d.%m.%Y')}",
                                         details=StatementDetails(segment=pv.segment_out(seg, entry.due)), **common))
            elif e.kind == "opening_paid_until":
                until = ledger.opening.paid_until if ledger.opening and ledger.opening.paid_until else None
                own = loader._own_paid_until(membership_id)
                if until is not None and until == loader.settings.accounting_start - timedelta(days=1):
                    title = f"На начало учёта долга нет (оплачено до {until.strftime('%d.%m')})"        # a reviewed «nothing owed» row
                elif until is not None and until != own:
                    title = f"Оплаченные дни перешли вместе с учеником: оплачено до {until.strftime('%d.%m')}"        # Money-1 B6: no opening of this membership - the days came with a transfer
                else:
                    title = f"Остаток на начало: оплачено до {until.strftime('%d.%m')}" if until else "Остаток на начало"
                rows.append(StatementRow(type="opening_paid_until", title=title, **common))
            elif e.kind == "pause" and e.ref_id.startswith("gap:"):
                _tag, first_s, last_s, days_s = e.ref_id.split(":")
                n = int(days_s)
                rows.append(StatementRow(type="pause", title=f"Период продлён на {n} {tx.days_word(n)}: ученик возвращался в группу ({tx.period_text(date.fromisoformat(first_s), date.fromisoformat(last_s))})", **common))
            elif e.kind == "pause":
                first, last = (date.fromisoformat(x) for x in e.ref_id.split(":")[1:3])
                rows.append(StatementRow(type="pause", title=f"Пауза {tx.period_text(first, last)} — стоимость не считается", **common))
            elif e.kind == bl.PAYMENT:
                p = payments[e.ref_id]
                rows.append(StatementRow(
                    type="payment", title=f"Оплата № {p.receipt_no}" if p.receipt_no else "Оплата",
                    details=StatementDetails(
                        payment_id=str(p.id), receipt_no=p.receipt_no, method=p.method or "unknown",
                        created_by_name=_person(users.get(p.created_by)), note=p.note,
                        allocations=st_tx.with_advance_text(pv.allocations_of(ledger, e.ref_id), closed=not entry.membership.is_active, segments=segments),
                        replaces_receipt_no=was.get(p.id, (None, None))[0], replaces_amount=was.get(p.id, (None, None))[1],
                        replaced_by_receipt_no=becomes.get(p.id)), **common))
            elif e.kind == bl.WRITEOFF:
                w = writeoffs[e.ref_id]
                used = ledger.forgiven_used_by.get(e.ref_id, 0)
                said = tx.forgiven_used_text(used, int(w.amount))
                rows.append(StatementRow(type="writeoff", title=tx.forgiven_title(w.reason, int(w.amount)), text=said, details=StatementDetails(
                    amount=int(w.amount), used=used, text=said,
                    writeoff_id=str(w.id), reason=w.reason, created_by_name=_person(users.get(w.created_by)), recorded_on=ps.business_date(w.created_at)), **common))
            elif e.kind == bl.RECALC:      # PAY-F: derived from the cancelled lesson, nothing is stored
                line = recalcs[e.ref_id]
                rows.append(StatementRow(type="recalc", title=tx.recalc_title(line.day), details=StatementDetails(recalc=pv.recalc_out(line)), **common))
            elif e.kind == bl.REFUND:
                r = refunds[e.ref_id]
                rows.append(StatementRow(type="refund", title="Возврат аванса", details=StatementDetails(
                    refund_id=str(r.id), method=r.method, reason=r.reason, note=r.note,
                    created_by_name=_person(users.get(r.created_by)), recorded_on=ps.business_date(r.created_at)), **common))
            elif e.kind == bl.TRANSFER_IN:
                t = transfers[e.ref_id]
                name = group_name(t.from_membership_id)
                found = loader.explain_transfer(t)
                explained = pv.transfer_explained(found) if found else None
                rows.append(StatementRow(type="transfer_in", title=f"Деньги ученика перешли из группы «{name}»", sub=tx.transfer_in_sub(found) if found else None, details=StatementDetails(
                    from_group_name=name, from_membership_id=str(t.from_membership_id), transfer=explained,
                    allocations=st_tx.with_advance_text(pv.allocations_of(ledger, e.ref_id), closed=not entry.membership.is_active, segments=segments)), **common))
            elif e.kind == bl.TRANSFER_OUT:
                t = transfers[e.ref_id]
                name = group_name(t.to_membership_id)
                found = loader.explain_transfer(t)
                rows.append(StatementRow(type="transfer_out", title=f"Деньги ученика перешли в группу «{name}»", details=StatementDetails(
                    to_group_name=name, to_membership_id=str(t.to_membership_id), transfer=pv.transfer_explained(found) if found else None), **common))
        if date_from or date_to:
            rows = [r for r in rows if (not date_from or r.date >= date_from) and (not date_to or r.date <= date_to)]
        voided: List[StatementRow] = []
        if include_voided:
            voided = self._voided_rows(org_id, membership_id)
        info = pv.starts_info(entry)               # PAY-TAILS Б6.8: the forecast of a charge that has not begun is read ONCE for the summary, its words and the grey row
        summary = StatementSummary(
            charged=ledger.charged, paid=ledger.paid, transferred_in=ledger.transferred_in, written_off=ledger.written_off,
            recalculated=ledger.recalculated, refunded=ledger.refunded, transferred_out=ledger.transferred_out, unpaid=ledger.debt, advance=ledger.advance,
            paid_until=ledger.status.paid_until, status=pv.unpaid_status(entry), reconciles=ledger.reconciles,
            **self._summary_words(entry, today, info))
        return StatementOut(
            membership=StatementMembership(
                membership_id=str(entry.membership.id), student_id=str(entry.student.id),
                student_name=person_name(entry.student.last_name, entry.student.first_name) or "",
                display_id=entry.student.display_id, group_id=str(entry.group.id), group_name=entry.group.name,
                teacher_name=_person(entry.teacher), is_active=bool(entry.membership.is_active)),
            as_of=today, mode=ledger.mode, accounting_start=loader.settings.accounting_start, summary=summary, rows=rows,
            voided=voided, upcoming=[pv.segment_out(s, entry.due) for s in ledger.segments if not s.begun and (s.money or s.forgiven or s.recalculated)],
            forecast=self._forecast_of(info), references=self._references(org_id, entry, ledger) if not (date_from or date_to) else [])          # СФ9: the reference lines are only in the whole statement (the screen and the Excel say it the same)

    def _references(self, org_id: str, entry, ledger) -> List[StatementReference]:
        """DAYOFF-2А Р2-5: the lines of the journal of money «перерасчёт снят с долгом» that name THIS membership and still ACT (``recalc_issued.standing`` - the one rule the night uses too): where the debt of the family
        came from (the deduction left the statement, the debt stays).  A debt that is gone (the refund cancelled, the kind back, a payment came) has no line.  A debt that fell on the account the money was TRANSFERRED to
        names the group of the lesson."""
        membership_id = entry.membership.id
        lines = ri.confirmed_lines(self.db, org_id, membership_id=membership_id).get(str(membership_id), [])
        per_entry: Dict[str, List[Any]] = {}
        for line, part in ri.standing(self.db, lines, entry.inp, int(ledger.debt), ledger):
            if part > 0:
                per_entry.setdefault(line.entry_id, []).append((line, part))
        out = []
        for parts in per_entry.values():
            first = parts[0][0]
            debt = sum(part for _line, part in parts)
            day = bc.utc_to_business_date(first.occurred_at)
            name = None
            if first.where and first.where != str(entry.membership.group_id):          # Д-2а 2.1: the group of the LESSON (``lessonGroupId``); an old line has only the group of the debt
                name = self.db.query(Group.name).filter(Group.id == first.where).scalar()
            out.append(StatementReference(date=day, amount=debt, text=reference_text(first.lead, day, first.what, name, debt)))
        return out + pay_from_edit.statement_lines(self.db, org_id, membership_id)

    @staticmethod
    def _summary_words(entry, today: date, info) -> dict:
        """The words of the state in the summary of a statement; a charge that has not begun says its TERM on the right («платить до 28.11»), not the forecast sum (the grey row says that)."""
        fields = pv.unpaid_fields(entry, today, info)
        if fields["state"] == pv.STATE_STARTS:
            up, _wait = info
            if up is not None:
                fields["state_sub"] = up.sub or None
        return fields

    @staticmethod
    def _forecast_of(info) -> Optional[StatementForecast]:
        """PAY-TAILS Б1.4: the grey row of a charge that has not begun (the same reading as the list: ``pv.starts_info``); never in ``rows``, never in a total."""
        up, _wait = info
        return StatementForecast(date=up.begin, title=up.row_title, sub=up.row_sub) if up is not None else None

    def _correction_chain(self, org_id: str, payments) -> Tuple[Dict[Any, tuple], Dict[Any, Optional[int]]]:
        """For a set of payments: ``was[id] = (receipt_no, amount)`` of the payment it corrects and ``becomes[id]`` = the receipt
        number of the payment that corrected it (two queries at most, whatever the number of payments)."""
        ids = [p.id for p in payments]
        replaced_ids = [p.replaces_payment_id for p in payments if p.replaces_payment_id]
        was: Dict[Any, tuple] = {}
        if replaced_ids:
            old = {o.id: o for o in self.db.query(StudentPayment).filter(
                StudentPayment.org_id == org_id, StudentPayment.id.in_(replaced_ids))}
            for p in payments:
                o = old.get(p.replaces_payment_id)
                if o is not None:
                    was[p.id] = (o.receipt_no, int(o.amount))
        becomes: Dict[Any, Optional[int]] = {}
        if ids:
            for new in self.db.query(StudentPayment).filter(
                    StudentPayment.org_id == org_id, StudentPayment.replaces_payment_id.in_(ids),
                    StudentPayment.voided_at.is_(None)):
                becomes[new.replaces_payment_id] = new.receipt_no
        return was, becomes

    def _voided_rows(self, org_id: str, membership_id: UUID) -> List[StatementRow]:
        pay = self.db.query(StudentPayment).filter(
            StudentPayment.org_id == org_id, StudentPayment.membership_id == membership_id,
            StudentPayment.voided_at.isnot(None), StudentPayment.kind == "payment").all()
        wo = self.db.query(StudentWriteoff).filter(
            StudentWriteoff.org_id == org_id, StudentWriteoff.membership_id == membership_id,
            StudentWriteoff.voided_at.isnot(None)).all()
        rf = self.db.query(StudentRefund).filter(
            StudentRefund.org_id == org_id, StudentRefund.membership_id == membership_id,
            StudentRefund.voided_at.isnot(None)).all()
        users = self.service._users(x for r in (*pay, *wo, *rf) for x in (r.created_by, r.voided_by))
        was, becomes = self._correction_chain(org_id, pay)
        out: List[tuple] = []
        for p in pay:
            out.append((p.paid_on, p.voided_at, StatementRow(
                seq=0, date=p.paid_on, type="payment", title=f"Оплата № {p.receipt_no}" if p.receipt_no else "Оплата",
                credit=int(p.amount), voided_at=_iso(p.voided_at), void_reason=p.void_reason,
                voided_by_name=_person(users.get(p.voided_by)),
                details=StatementDetails(payment_id=str(p.id), receipt_no=p.receipt_no, method=p.method or "unknown",
                                         created_by_name=_person(users.get(p.created_by)), note=p.note,
                                         replaces_receipt_no=was.get(p.id, (None, None))[0],
                                         replaces_amount=was.get(p.id, (None, None))[1],
                                         replaced_by_receipt_no=becomes.get(p.id)))))
        for w in wo:
            out.append((w.effective_on, w.voided_at, StatementRow(
                seq=0, date=w.effective_on, type="writeoff", title=tx.forgiven_title(w.reason, int(w.amount)), credit=int(w.amount),
                voided_at=_iso(w.voided_at), void_reason=w.void_reason, voided_by_name=_person(users.get(w.voided_by)),
                details=StatementDetails(writeoff_id=str(w.id), reason=w.reason,
                                         created_by_name=_person(users.get(w.created_by)), recorded_on=ps.business_date(w.created_at)))))
        for r in rf:
            out.append((r.effective_on, r.voided_at, StatementRow(
                seq=0, date=r.effective_on, type="refund", title="Возврат аванса", outflow=int(r.amount),
                voided_at=_iso(r.voided_at), void_reason=r.void_reason, voided_by_name=_person(users.get(r.voided_by)),
                details=StatementDetails(refund_id=str(r.id), method=r.method, reason=r.reason, note=r.note,
                                         created_by_name=_person(users.get(r.created_by)), recorded_on=ps.business_date(r.created_at)))))
        out.sort(key=lambda x: (x[0], x[1]))
        rows = []
        for i, (_, _, row) in enumerate(out, 1):
            row.seq = i
            rows.append(row)
        return rows

    def statement_file(
        self, org_id: str, membership_id: UUID, *, fmt: str, date_from: Optional[date] = None,
        date_to: Optional[date] = None, include_voided: bool = False,
    ) -> Tuple[bytes, str, str]:
        """``(bytes, content type, filename)`` of the statement as xlsx / csv.

        xlsx: the page's statement (``payments_statement_xlsx``): it takes the WHOLE ledger and applies the range itself (the carry
        line of a month needs the balance before it).  csv keeps its flat shape: rows already cut by the range."""
        if fmt != "csv":
            st = self.statement(org_id, membership_id, include_voided=include_voided)
            data = build_statement_xlsx(st, date_from=date_from, date_to=date_to, include_voided=include_voided)
            return (data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    statement_file_name(st, date_from, date_to))
        st = self.statement(org_id, membership_id, date_from=date_from, date_to=date_to, include_voided=include_voided)
        header = [say(h) for h in ("№", "Дата", "Операция", "Стоимость", "Оплачено / прощено", "Возвращено / деньги в другие группы", "Остаток", "Подробности")]

        def detail(r: StatementRow) -> str:
            d = r.details
            parts: List[str] = []
            if r.type == "payment" and d.method:
                parts.append(say(f"способ: {tx.method_label(d.method)}"))
            if d.allocations:
                parts.append("; ".join(say(f"{a.label}: {tx.num(a.amount)}") for a in d.allocations))
            if d.reason:
                parts.append(say(f"причина: {d.reason}"))
            if r.type == "writeoff" and d.text:                                 # PAY-TAILS А7.6: the server's words about the part that covered a charge
                parts.append(say(d.text))
            if r.voided_at:
                parts.append(say(f"ОТМЕНЕНО: {r.void_reason}"))
            return " | ".join(parts)

        top = [
            [say("Выписка"), f"{st.membership.student_name} · {st.membership.group_name}", say(f"на {st.as_of.strftime('%d.%m.%Y')}")],
            [say("Стоимость обучения"), st.summary.charged, say("Оплачено"), st.summary.paid + st.summary.transferred_in],
            [say("Прощено"), st.summary.written_off, say("Возвращено / деньги в другие группы"), st.summary.refunded + st.summary.transferred_out],
            [say("Остаток"), say(st_tx.balance_summary(st.summary))],
        ]
        body = [[r.seq, r.date.strftime("%d.%m.%Y"), say(r.title), r.debit or "", r.credit or "", r.outflow or "",
                 say(st_tx.open_cell(r.open_text, r.open_sub)), detail(r)] for r in [*st.rows, *st.voided]]
        who = st.membership.display_id or str(membership_id)[:8]
        base = f"statement-{who}-{st.as_of.isoformat()}"
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=";")

        for line in top:
            writer.writerow(csv_safe_row(line))
        writer.writerow([])
        writer.writerow(header)
        for line in body:
            writer.writerow(csv_safe_row(line))
        return ("\ufeff" + buf.getvalue()).encode("utf-8"), "text/csv; charset=utf-8", base + ".csv"

    # ============================================================== the centre

    def _everything(self, org_id: str) -> Tuple[ls.LedgerLoader, Dict[UUID, ls.MembershipLedger]]:
        loader = ls.LedgerLoader(self.db, str(org_id), ps.business_today())
        entries = loader.load(scope="all")
        return loader, {e.membership.id: e for e in entries}

    def _records(self, org_id: str, date_from: date, date_to: date, method: Optional[str],
                 group_id: Optional[UUID], teacher_id: Optional[UUID]):
        """Live payments / write-offs / refunds of the range with the filters (group / teacher of the membership)."""
        def scoped(model, query):
            query = query.join(Group, Group.id == model.group_id).filter(model.org_id == org_id, model.voided_at.is_(None))
            if group_id:
                query = query.filter(model.group_id == group_id)
            if teacher_id:
                query = query.filter(Group.teacher_id == teacher_id)
            return query

        payments = scoped(StudentPayment, self.db.query(StudentPayment, Group)).filter(
            StudentPayment.kind == "payment", StudentPayment.paid_on >= date_from, StudentPayment.paid_on <= date_to)
        if method:
            payments = payments.filter(method_clause(StudentPayment.method, method))
        writeoffs = scoped(StudentWriteoff, self.db.query(StudentWriteoff, Group)).filter(
            StudentWriteoff.effective_on >= date_from, StudentWriteoff.effective_on <= date_to)
        refunds = scoped(StudentRefund, self.db.query(StudentRefund, Group)).filter(
            StudentRefund.effective_on >= date_from, StudentRefund.effective_on <= date_to)
        if method:
            refunds = refunds.filter(method_clause(StudentRefund.method, method))
        return payments.all(), writeoffs.all(), refunds.all()

    @staticmethod
    def _bucket_key(day: date, group_by: str) -> str:
        return day.isoformat() if group_by == "day" else day.strftime("%Y-%m")

    @staticmethod
    def _split(ledger: bl.Ledger, payment_id: str) -> Dict[str, int]:
        out = {bl.PAST_DEBT: 0, bl.CURRENT: 0, bl.ADVANCE: 0}
        for a in ledger.allocations:
            if a.credit_id == payment_id:
                out[a.bucket] += a.amount
        return out

    def receipts_report(
        self, org_id: str, date_from: date, date_to: date, *, group_by: str = "day", method: Optional[str] = None,
        group_id: Optional[UUID] = None, teacher_id: Optional[UUID] = None,
    ) -> ReceiptsReport:
        validate_range(date_from, date_to, group_by)
        loader, entries = self._everything(org_id)
        payments, writeoffs, refunds = self._records(org_id, date_from, date_to, method, group_id, teacher_id)
        totals: Dict[str, int] = defaultdict(int)
        by_method: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
        by_group: Dict[UUID, Dict[str, Any]] = {}
        by_teacher: Dict[Optional[UUID], Dict[str, Any]] = {}
        series: Dict[str, Dict[str, Any]] = {}

        def bucket_of(day: date) -> Dict[str, Any]:
            return series.setdefault(self._bucket_key(day, group_by), {
                "received": 0, "by_method": defaultdict(int), "to_past_debt": 0, "to_current": 0, "to_advance": 0,
                "written_off": 0, "refunded": 0, "count": 0})

        def group_row(group: Group) -> Dict[str, Any]:
            return by_group.setdefault(group.id, {
                "group": group, "received": 0, "to_past_debt": 0, "to_current": 0, "to_advance": 0, "written_off": 0,
                "refunded": 0, "count": 0})

        def teacher_row(group: Group) -> Dict[str, Any]:
            return by_teacher.setdefault(group.teacher_id, {
                "received": 0, "to_past_debt": 0, "to_current": 0, "to_advance": 0, "written_off": 0, "refunded": 0,
                "count": 0})

        def add(group: Group, day: date, **fields: int) -> None:
            for target in (group_row(group), teacher_row(group), bucket_of(day)):
                for k, v in fields.items():
                    target[k] += v

        allocated = refunded_from = transferred_from = 0
        for p, group in payments:
            entry = entries.get(p.membership_id)
            split = self._split(entry.ledger, str(p.id)) if entry else {bl.PAST_DEBT: 0, bl.CURRENT: 0, bl.ADVANCE: 0}
            cut = entry.ledger.refunded_from.get(str(p.id), 0) if entry else 0
            moved = entry.ledger.transferred_from.get(str(p.id), 0) if entry else 0
            amount = int(p.amount)
            totals["received"] += amount
            totals["payments_count"] += 1
            for bucket, column in BUCKET_COLUMN.items():
                totals[column] += split[bucket]
            allocated += sum(split.values())
            refunded_from += cut
            transferred_from += moved
            by_method[p.method or "unknown"][0] += amount
            by_method[p.method or "unknown"][1] += 1
            add(group, p.paid_on, received=amount, count=1, to_past_debt=split[bl.PAST_DEBT], to_current=split[bl.CURRENT],
                to_advance=split[bl.ADVANCE])
            bucket_of(p.paid_on)["by_method"][p.method or "unknown"] += amount
        for w, group in writeoffs:
            used = self._used(entries, w)                  # PAY-TAILS Р5: the table counts the forgiveness that was USED
            totals["written_off"] += used
            add(group, w.effective_on, written_off=used)
        for r, group in refunds:
            totals["refunded"] += int(r.amount)
            add(group, r.effective_on, refunded=int(r.amount))
        totals["refunded_from_received"] = refunded_from
        totals["transferred_from_received"] = transferred_from
        totals["net_received"] = totals["received"] - totals["refunded"]

        ledgers = [e.ledger for e in entries.values()]          # the books of the whole centre (integrity checks below)
        # the position follows the filters of the report: the group / the teacher of the membership
        shown = [e for e in entries.values()
                 if (not group_id or e.group.id == group_id) and (not teacher_id or e.group.teacher_id == teacher_id)]
        position = ReceiptsPosition(
            debt_total=sum(e.due.debt_amount for e in shown), due_total=sum(e.due.due_amount for e in shown),
            debtors=len({e.student.id for e in shown if e.due.debt_amount > 0}), due_students=len({e.student.id for e in shown if e.due.due_amount > 0}),
            advance_total=sum(e.ledger.advance for e in shown), memberships_with_debt=sum(1 for e in shown if e.due.debt_amount > 0),
            memberships_with_advance=sum(1 for e in shown if e.ledger.advance > 0),
            debt_text=tx.debt_text(sum(e.due.debt_amount for e in shown)) if any(e.due.debt_amount > 0 for e in shown) else None,
            due_text=tx.due_text(sum(e.due.due_amount for e in shown)) if any(e.due.due_amount > 0 for e in shown) else None)
        checks = [
            ReconciliationCheck(code="received_eq_allocated_plus_refunded", left=totals["received"],
                                right=allocated + refunded_from + transferred_from,
                                diff=totals["received"] - allocated - refunded_from - transferred_from),
            ReconciliationCheck(
                code="charged_minus_paid_eq_debt_minus_advance",
                left=sum(l.charged - l.paid - l.transferred_in - l.written_off - l.recalculated + l.refunded + l.transferred_out for l in ledgers),
                right=sum(l.debt - l.advance for l in ledgers),
                diff=sum(l.charged - l.paid - l.transferred_in - l.written_off - l.recalculated + l.refunded + l.transferred_out for l in ledgers)
                - sum(l.debt - l.advance for l in ledgers)),
            ReconciliationCheck(code="transfers_net_zero", left=sum(l.transferred_out for l in ledgers),
                                right=sum(l.transferred_in for l in ledgers),
                                diff=sum(l.transferred_out for l in ledgers) - sum(l.transferred_in for l in ledgers)),
        ]
        teachers = {t.id: t for t in self.db.query(User).filter(User.id.in_([k for k in by_teacher if k] or [None]))}

        def group_out(item: Dict[str, Any]) -> ReceiptsGroupRow:
            g: Group = item["group"]
            t = teachers.get(g.teacher_id)
            return ReceiptsGroupRow(
                group_id=str(g.id), group_name=g.name, teacher_id=str(g.teacher_id) if g.teacher_id else None,
                teacher_name=_person(t), **{k: v for k, v in item.items() if k != "group"})

        return ReceiptsReport(
            as_of=loader.today, from_=date_from, to=date_to, group_by=group_by,
            totals=ReceiptsTotals(**{k: totals.get(k, 0) for k in ReceiptsTotals.model_fields}),
            by_method=[ReceiptsByMethod(method=m, amount=v[0], count=v[1])
                       for m, v in sorted(by_method.items(), key=lambda kv: (-kv[1][0], kv[0]))],
            by_group=sorted((group_out(i) for i in by_group.values()), key=lambda r: (-r.received, r.group_name)),
            by_teacher=sorted((ReceiptsTeacherRow(
                teacher_id=str(tid) if tid else None, teacher_name=_person(teachers.get(tid)), **v)
                for tid, v in by_teacher.items()), key=lambda r: (-r.received, r.teacher_name or "")),
            series=[ReceiptsSeriesPoint(bucket=k, **{**v, "by_method": dict(v["by_method"])}) for k, v in sorted(series.items())],
            position=position,
            reconciliation=Reconciliation(ok=all(c.diff == 0 for c in checks), checks=checks))

    def receipts_items(
        self, org_id: str, date_from: date, date_to: date, *, column: str = "received", bucket: Optional[str] = None,
        method: Optional[str] = None, group_id: Optional[UUID] = None, teacher_id: Optional[UUID] = None, limit: int = 50,
        offset: int = 0,
    ) -> ReceiptItems:
        validate_range(date_from, date_to)
        payments, writeoffs, refunds = self._records(org_id, date_from, date_to, method, group_id, teacher_id)
        # wave C MN-16: only the memberships of THESE records are run (a ledger of a membership does not depend on the other memberships of the centre;
        # the chains of transfers the loader follows itself) - not the whole centre for a page of 50 lines
        loader = ls.LedgerLoader(self.db, str(org_id), ps.business_today())
        entries = {e.membership.id: e for e in loader.run(list({x.membership_id for x, _ in (*payments, *writeoffs, *refunds)}))}

        def in_bucket(day: date) -> bool:
            if not bucket:
                return True
            return day.isoformat() == bucket if len(bucket) == 10 else day.strftime("%Y-%m") == bucket

        names = {}
        member_ids = {x.membership_id for x, _ in (*payments, *writeoffs, *refunds)}
        for mid in member_ids:
            found = loader.members.get(mid)
            if found:
                names[mid] = found
        items: List[Tuple[date, str, ReceiptItem]] = []

        def make(kind: str, rec, group: Group, day: date, amount: int, column_amount: int, **extra) -> None:
            _m, student, grp, teacher = names.get(rec.membership_id, (None, None, group, None))
            items.append((day, str(rec.id), ReceiptItem(
                type=kind, id=str(rec.id), date=day, amount=amount, column_amount=column_amount,
                student_id=str(rec.student_id), student_name=person_name(student.last_name, student.first_name) if student else "",
                membership_id=str(rec.membership_id), group_name=group.name, teacher_name=_person(teacher), **extra)))

        if column in ("received", "to_past_debt", "to_current", "to_advance"):
            for p, group in payments:
                if not in_bucket(p.paid_on):
                    continue
                entry = entries.get(p.membership_id)
                split = self._split(entry.ledger, str(p.id)) if entry else {bl.PAST_DEBT: 0, bl.CURRENT: 0, bl.ADVANCE: 0}
                value = int(p.amount) if column == "received" else split[next(b for b, c in BUCKET_COLUMN.items() if c == column)]
                if value <= 0:
                    continue
                make("payment", p, group, p.paid_on, int(p.amount), value, method=p.method or "unknown", receipt_no=p.receipt_no,
                     allocations=pv.allocations_of(entry.ledger, str(p.id)) if entry else [])
        elif column == "written_off":
            for w, group in writeoffs:
                if in_bucket(w.effective_on):
                    make("writeoff", w, group, w.effective_on, int(w.amount), self._used(entries, w))
        elif column == "refunded":
            for r, group in refunds:
                if in_bucket(r.effective_on):
                    make("refund", r, group, r.effective_on, int(r.amount), int(r.amount), method=r.method)
        items.sort(key=lambda x: (x[0], x[1]), reverse=True)
        page = [i[2] for i in items[offset : offset + limit]]
        return ReceiptItems(items=page, total=len(items), limit=limit, offset=offset)

    @staticmethod
    def _used(entries, w) -> int:
        """The part of a live forgiveness that covered a charge (the whole sum when its account is not in the load)."""
        entry = entries.get(w.membership_id)
        return int(entry.ledger.forgiven_used_by.get(str(w.id), 0)) if entry else int(w.amount)

    def balances(
        self, org_id: str, *, kind: str = "debtors", group_id: Optional[UUID] = None, teacher_id: Optional[UUID] = None,
        search: Optional[str] = None, limit: int = 50, offset: int = 0,
    ) -> BalancesPage:
        """«Долги / Авансы» of the centre (the memberships of students who left included).  ``kind``: ``debtors`` (a debt part is owed), ``to_pay`` (a part within its term is owed), ``advance``; ``debt`` is the
        old name of ``debtors``.  The sums are those of the PART the kind lists (``debt_total`` = Σ ``debt_amount`` / ``due_total`` = Σ ``due_amount`` of the rows)."""
        loader = ls.LedgerLoader(self.db, str(org_id), ps.business_today())
        entries = loader.load(group_id=group_id, teacher_id=teacher_id, search=search, scope="all")
        kind = pv.BUCKET_DEBTORS if kind == pv.BUCKET_DEBT_ALIAS else kind
        if kind == "advance":
            picked = [e for e in entries if pv.in_tab(e, pv.BUCKET_ADVANCE)]       # PAY-TAILS Б5.5: the one function of the tab «Аванс» (the old route is not widened)
            picked.sort(key=lambda e: (-e.ledger.advance, (person_name(e.student.last_name, e.student.first_name) or "").lower(), str(e.membership.id)))
        else:
            picked = [e for e in entries if pv.in_tab(e, kind)]
            if kind == pv.BUCKET_TO_PAY:
                picked.sort(key=lambda e: (e.due.due_until or date.max, (person_name(e.student.last_name, e.student.first_name) or "").lower(), str(e.membership.id)))
            else:
                picked.sort(key=lambda e: (-e.due.debt_amount, -e.due.overdue_days, (person_name(e.student.last_name, e.student.first_name) or "").lower(), str(e.membership.id)))
        today = loader.today
        rows = []
        for e in picked[offset : offset + limit]:
            l = e.ledger
            rows.append(BalanceRow(
                membership_id=str(e.membership.id), student_id=str(e.student.id),
                student_name=person_name(e.student.last_name, e.student.first_name) or "", display_id=e.student.display_id,
                group_id=str(e.group.id), group_name=e.group.name, teacher_id=str(e.group.teacher_id) if e.group.teacher_id else None,
                teacher_name=_person(e.teacher), is_active=bool(e.membership.is_active),
                student_archived=e.student.status == "archived", status=pv.unpaid_status(e), paid_until=l.status.paid_until,
                unpaid=l.debt, advance=l.advance, refundable=l.refundable, **pv.unpaid_fields(e, today)))
        return BalancesPage(items=rows, total=len(picked), limit=limit, offset=offset,
                            debt_total=sum(e.due.debt_amount for e in picked) if kind == pv.BUCKET_DEBTORS else 0,
                            due_total=sum(e.due.due_amount for e in picked) if kind == pv.BUCKET_TO_PAY else 0)
