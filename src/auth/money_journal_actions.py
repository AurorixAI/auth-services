"""The lines of the journal of money that the services WRITE and the reconciliation (``money_reconcile_rows``) READS.  A neutral module: the product imports the names from here and never the check."""
from __future__ import annotations

PAYOUT_CREATED = "payroll_payout_created"
PAYOUT_VOIDED = "payroll_payout_voided"
ACCEPTED = "money_reconcile_accept"
REBASELINED = "money_reconcile_rebaseline"
POLICY_CHANGED = "policy_changed"                 # LESSON-RULES С0: a rule of the centre (``centre_policy``) changed - the page of the lessons shows it, not the page of the payments
RECALC_REMOVED = "recalc_removed_with_debt"      # DAYOFF-2А: a deduction for a cancelled lesson was taken away while money had been handed out against it: who, which lesson, which students, which debts (the sheet of the family reads it)
DEBT_CONFIRMED = "debt_confirmed_after_correction"      # LEDGER-FREEZE Б1: a correction of the past (a pause, a price, a payment, ...) left a family with a debt over money already handed out; the owner (or an administrator with the right) confirmed the list - one line per membership
DEBT_AFTER_MARK = "debt_after_attendance_mark"          # LEDGER-FREEZE Б1: a mark of attendance (any role that may mark) left a debt over money already handed out: written as a fact, nobody is asked - one line per membership
DEBT_CONFIRMED_UNDONE = "debt_confirmed_undone"         # LEDGER-FREEZE Б1: the correction that had left the debt was taken back (the pause is back, the price step is cancelled): the OPPOSITE line for the same sum
SERIES_DECIDED = "series_decided"                      # LEDGER-FREEZE В: the centre decided about a new weekly series (the students: free / paid; the teacher: include / none) - one line per decision, no student in it (the series is of the group)
DEBT_AFTER_SCHEDULE = "debt_after_schedule_change"       # ALGO-102 p.2: a new weekly day or the stop of one left a debt over money already handed out: written as a fact, no window - one line per membership (the day / the stop is in ``what``)
LESSONS_START_CHANGED = "lessons_start_changed"        # ALGO-95: the owner moved the start of the lessons of a group (who, from which date to which): the sums of the students of the group moved with it - one line per move, no student in it (the group is in ``groupId``)
PAY_FROM_CHANGED = "pay_from_changed"                  # ALGO-101: the «Оплата с» of a student in a group was corrected (who, from which day to which, what the month sums became): one line per correction, the participation is in ``membershipId``
DEBT_LINES = (RECALC_REMOVED, DEBT_CONFIRMED, DEBT_AFTER_MARK, DEBT_AFTER_SCHEDULE)       # the lines that say «this debt was confirmed / recorded on this day»
TRACE_ACTIONS = (PAYOUT_CREATED, PAYOUT_VOIDED, ACCEPTED, REBASELINED, POLICY_CHANGED, RECALC_REMOVED, DEBT_CONFIRMED, DEBT_AFTER_MARK, DEBT_CONFIRMED_UNDONE, SERIES_DECIDED, LESSONS_START_CHANGED, DEBT_AFTER_SCHEDULE, PAY_FROM_CHANGED)        # lines of ``org_money_audit`` that are not about the settings of the centre (the settings page does not show them)
