"""UZ-P5: the dictionary of the tests = the real ``uz.json`` / ``keep.json`` + the new entries of this work (``tests/fixtures/uz_p5/new_p5_io.json``, the same file the lead merges).

The real files are not edited by the executor: ``build(folder)`` writes a copy with the new entries added, the entries they REPLACE removed (``replaces``), and the pairs of ``keep.json`` of the names
that the table of ``excel_names`` now translates removed. It works the same before and after the merge (an entry the real file already has is not added twice)."""
from __future__ import annotations

import json
import pathlib
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent
REAL = ROOT / "src" / "core" / "uz"
NEW = ROOT / "tests" / "fixtures" / "uz_p5" / "new_p5_io.json"
OLD_KEEP_PLACES = ("auth/import_service.py:<module>", "auth/import_service.py:build_template_xlsx", "auth/openings_excel.py:<module>")


def names() -> set:
    from src.auth import excel_names as en

    out = set()
    for key in en.TABLE:
        for text in en.texts(key):
            out |= {text, en.norm_header(text)}
    return out | {"да"}


def build(folder: pathlib.Path) -> pathlib.Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("fields.json", "russian_only.json"):
        shutil.copy(REAL / name, folder / name)
    new = json.loads(NEW.read_text(encoding="utf-8"))
    doc = json.loads((REAL / "uz.json").read_text(encoding="utf-8"))
    entries = doc["entries"]
    drop = {(e["ru"], e.get("ctx")) for e in new if e.get("replaces")}
    entries = [e for e in entries if (e["ru"], e.get("ctx")) not in drop]
    gone = [(e["ru"], set(e["places"])) for e in new if e.get("remove")]
    entries = [e for e in entries if not any(e["ru"] == ru and set(e["places"]) <= places for ru, places in gone)]
    stale = names()
    for e in entries:
        if e["ru"] in stale and any(p in OLD_KEEP_PLACES for p in e["places"]):
            e["places"] = [p for p in e["places"] if p not in OLD_KEEP_PLACES]
    entries = [e for e in entries if e["places"]]
    have = {(e["ru"], tuple(e["places"])) for e in entries}
    for e in new:
        if e.get("keep") or e.get("remove") or (e["ru"], tuple(e["places"])) in have:
            continue
        entries.append({k: v for k, v in e.items() if k not in ("why", "replaces")})
    doc["entries"] = entries
    (folder / "uz.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    keep = json.loads((REAL / "keep.json").read_text(encoding="utf-8"))
    for text in list(keep):
        if text in stale:
            keep[text] = [p for p in keep[text] if p not in OLD_KEEP_PLACES]
            if not keep[text]:
                del keep[text]
    for e in new:
        if e.get("keep"):
            keep.setdefault(e["ru"], [])
            keep[e["ru"]] = sorted(set(keep[e["ru"]]) | set(e["places"]))
    (folder / "keep.json").write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")
    return folder
