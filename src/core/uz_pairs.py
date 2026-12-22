"""The door the payment code uses to hand the Uzbek pairs of a shared calculation along (UZ-С1 п. 9) and to freeze / read the pair of a stored phrase (UZ-С3 А2).

Without ``ALGO_UZ_TEXTS=1`` this file imports nothing of ``src.core.uz`` and every call does nothing (``collecting`` yields ``None``, ``adopt`` returns at once, ``attach`` and ``remember`` return at once, no
listener is installed).  ``strip`` works always: a journal written while the texts were on must never show its key after they are switched off.
"""
import contextlib
import os

ENABLED = os.environ.get("ALGO_UZ_TEXTS") == "1"
KEY = "uz_pairs"

if ENABLED:
    from src.core.uz.frozen import attach, remember, strip  # noqa: F401
    from src.core.uz.stored import read as _read
    from src.core.uz.runtime import adopt, collecting, pairs_size  # noqa: F401
else:
    @contextlib.contextmanager
    def collecting():
        yield None

    def adopt(pairs):
        return None

    def pairs_size(pairs):
        return 0

    def attach(payload):
        return payload

    def remember(payload):
        return None

    def strip(payload):
        if type(payload) is dict and KEY in payload:
            return {k: v for k, v in payload.items() if k != KEY}
        return payload


def phrase(text, kind=""):
    """The stored phrase ``text`` is about to be glued into another phrase (UZ-С3 А3): returned as it is; an Uzbek request learns its pair first."""
    return _read(kind, text) if ENABLED else text


def read(payload):
    """What an answer does with a stored JSON it hands over: the frozen pairs are taken into the Uzbek request, the key never goes out."""
    remember(payload)
    return strip(payload)


def install_listeners() -> None:
    """UZ-С3 А2: the ONE place where a stored JSON gets its pairs: every row of ``org_money_audit`` (all the writers, today and tomorrow) and the snapshot of a receipt are completed just before they are written.
    The listener never raises (``attach`` is whole in ``try/except``); without ``ALGO_UZ_TEXTS=1`` nothing is installed."""
    if not ENABLED or _INSTALLED:
        return
    _INSTALLED.append(True)
    from sqlalchemy import event, inspect

    from src.models.auth import OrgMoneyAudit, PaymentReceiptSnapshot

    def audit(mapper, connection, target) -> None:
        target.details = attach(target.details)

    def snapshot_new(mapper, connection, target) -> None:
        target.snapshot = attach(target.snapshot)

    def snapshot_changed(mapper, connection, target) -> None:
        if inspect(target).attrs.snapshot.history.has_changes():
            target.snapshot = attach(target.snapshot)

    for fn, model, name in ((audit, OrgMoneyAudit, "before_insert"), (snapshot_new, PaymentReceiptSnapshot, "before_insert"), (snapshot_changed, PaymentReceiptSnapshot, "before_update")):
        event.listen(model, name, fn)


_INSTALLED: list = []
if ENABLED:
    install_listeners()
