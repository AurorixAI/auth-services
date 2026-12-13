"""READY-1 Б 4.1 (no database): the hook of the generations of the ledger is complete and lives where every Session meets it.

* the GUARD: the set of models the ledger READS is built by SCANNING the sources (``query(Model)`` / ``select(Model)`` / ``join`` ... in the modules of the calculation and in
  ``_preload_schedule_data``) and must be inside the list of the hook - a model that the calculation starts to read and the hook does not know is a stale summary (the day off of 12.12);
* every model of the hook: a write marks the right centre (the model has ``org_id``; ``Organization`` is its own centre) or the general counter (no ``org_id``);
* a fresh interpreter that only imports ``src.core.database`` has the listeners (``scripts/sweep_exam_releases.py`` never imports ``payments_service``);
* no direct ``invalidate_summary(...)`` call is left in the services: the hook is the only place."""
from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

pytestmark = pytest.mark.time_limit(120)
ROOT = Path(__file__).resolve().parents[1]
READ_CALLS = {"query", "select", "join", "outerjoin", "add_columns", "with_entities", "exists"}
SCANNED = ("ledger_service", "billing_ledger", "pricing", "recalc_issued", "membership_periods", "payments_files", "payments_views", "payments_index")      # READY1-FIX-B 12.4: + the views of the rows
SCANNED_FUNCTIONS = (("payments_service", "_counted_lesson_dates"), ("openings_service", "_table"))      # READY1-FIX-B 12.4: the counted lessons and the table of the openings read the journal too


def _model_names():
    return set(re.findall(r"^class (\w+)\(", (ROOT / "src/models/auth.py").read_text(encoding="utf-8"), re.M))


def _read_by(tree, models):
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", None)) in READ_CALLS:
            for arg in node.args:
                found |= {n.id for n in ast.walk(arg) if isinstance(n, ast.Name) and n.id in models}
    return found


def read_models():
    models = _model_names()
    found = set()
    for name in SCANNED:
        found |= _read_by(ast.parse((ROOT / f"src/auth/{name}.py").read_text(encoding="utf-8")), models)
    tree = ast.parse((ROOT / "src/auth/service.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_preload_schedule_data":
            found |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and n.id in models}
    for module, function in SCANNED_FUNCTIONS:
        scanned = [n for n in ast.walk(ast.parse((ROOT / f"src/auth/{module}.py").read_text(encoding="utf-8"))) if isinstance(n, ast.FunctionDef) and n.name == function]
        assert scanned, f"{module}.{function} is not found: the scan of the guard must follow the code"
        for node in scanned:
            found |= _read_by(node, models)
    return found


def test_the_scan_sees_the_known_readers():
    found = read_models()
    assert {"StudentPayment", "OrgDayOff", "GroupScheduleOverride", "StudentPaymentFile", "OrgMoneyAudit", "LessonSubstitutionRequest"} <= found, sorted(found)
    assert {"GroupAttendance"} <= found                            # read by ``_counted_lesson_dates`` (12.4)


def test_the_scan_follows_the_added_readers_of_12_4():
    import ast

    for module, function in SCANNED_FUNCTIONS:
        tree = ast.parse((ROOT / f"src/auth/{module}.py").read_text(encoding="utf-8"))
        assert any(isinstance(n, ast.FunctionDef) and n.name == function for n in ast.walk(tree)), (module, function)
    assert "payments_views" in SCANNED


def test_every_model_the_ledger_reads_is_in_the_hook():
    from src.core import ledger_hook

    known = {m.__name__ for m in ledger_hook.ledger_models()}
    missing = sorted(read_models() - known)
    assert not missing, f"the calculation reads {missing}, the hook of the generations does not know them: add them to src/core/ledger_hook.py"


def _transient(model):
    from src.models.auth import Organization

    org = uuid4()
    obj = model(id=org) if model is Organization else model(org_id=org) if hasattr(model, "org_id") else model()
    return obj, org


def test_every_model_of_the_hook_marks_its_centre_or_the_general_counter():
    from src.core import ledger_hook
    from src.models.auth import Organization

    models = ledger_hook.ledger_models()
    assert len(models) >= 27
    for model in models:
        obj, org = _transient(model)
        with Session() as session:
            session.add(obj)
            orgs, general = ledger_hook.writes_of(session)
        if model is Organization or hasattr(model, "org_id"):
            assert orgs == {str(org)} and not general, (model.__name__, orgs, general)
        else:
            assert not orgs and general, (model.__name__, orgs, general)


def test_a_model_the_hook_does_not_know_marks_nothing():
    from src.core import ledger_hook
    from src.models.auth import PayrollSheet

    with Session() as session:
        session.add(PayrollSheet())
        assert ledger_hook.writes_of(session) == (set(), False)


def test_a_fresh_interpreter_with_only_the_database_module_has_the_listeners():
    code = (
        "import src.core.database\n"
        "from sqlalchemy import event\nfrom sqlalchemy.orm import Session\n"
        "from src.core import ledger_hook as h\n"
        "assert event.contains(Session, 'after_flush', h.on_after_flush)\n"
        "assert event.contains(Session, 'after_commit', h.on_after_commit)\n"
        "assert event.contains(Session, 'do_orm_execute', h.on_orm_execute)\n"
        "print('LISTENERS-OK')\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=90,
                         env=dict(os.environ))
    assert "LISTENERS-OK" in out.stdout, out.stdout[-400:] + out.stderr[-800:]


def test_the_hook_is_registered_by_the_database_module_not_by_the_services():
    text = (ROOT / "src/core/database.py").read_text(encoding="utf-8")
    assert re.search(r"^from src\.core import ledger_hook", text, re.M) or "import ledger_hook" in text


def test_no_service_calls_invalidate_summary_directly():
    offenders = []
    for path in (ROOT / "src").rglob("*.py"):
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\binvalidate_summary\(", line) and not line.lstrip().startswith(("def ", "#", '"""')):
                offenders.append(f"{path.relative_to(ROOT)}:{no}")
    assert offenders == [], offenders
