#!/usr/bin/env python3
"""UZ-С1: the guard of the Uzbek texts of the server.  Red (exit 1) on an ERROR; a WARNING only prints its number.

    PYTHONPATH=. python scripts/uz_check.py [--dictionary FILE] [--no-openapi] [-v]

Errors: an entry whose place is not in the code · a phrase built in two or more functions with an entry that says neither ``ctx`` nor ``same`` · a template with two or more
substitutions without ``sample`` {args, ru, uz} (different args, and ``ru`` / ``uz`` really are the templates with the args) and ``read_by`` (two or more different names) ·
different ``{n}`` in ``ru`` and ``uz`` · Cyrillic in ``uz`` · a string field of the answers without a kind in ``fields.json`` · a twin whose Russian function changed.
Warnings: a place of the code without an entry (in С2 an error) · ``%`` / ``*`` on a Russian literal and the cuts of a text (``x[:-1]``): nobody replaces them.
Every message names the file (the place), the line when it is known, and what to do.
"""
import argparse
import json
import pathlib
import string
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from src.core.uz import catalog  # noqa: E402
from src.core.uz.registry import CYR  # noqa: E402

import uz_extract  # noqa: E402


def fields_of(template: str) -> list:
    return sorted(name for _lit, name, _spec, _conv in string.Formatter().parse(template) if name is not None)


def fill(template: str, args) -> str:
    """The template with the sample args, by position (``{0}``) or, for named fields (``{day}``), in the order the names first appear."""
    names = []
    for name in (n for _l, n, _s, _c in string.Formatter().parse(template) if n is not None):
        if name not in names:
            names.append(name)
    if all(n == "" or n.isdigit() for n in names):
        return template.format(*args)
    return template.format(**dict(zip(names, args)))


def check_entries(entries, extraction) -> list:
    """The errors of the dictionary against what the code has: ``[(place, message)]``."""
    errors = []
    code = {}
    for p in extraction["phrases"]:
        code[p["ru"]] = set(p["places"])
    for c in extraction["constants"]:
        code.setdefault(c["ru"], set()).update(c["places"])
    for e in entries:
        ru, where = e.get("ru", "?"), (e.get("places") or ["?"])[0]
        where = f"{where} «{ru[:50]}»"
        if CYR.search(e.get("uz", "")):
            errors.append((where, "the Uzbek text has Cyrillic: write it in the Latin script (a person's name is never in the dictionary)"))
        if fields_of(ru) != fields_of(e.get("uz", "")):
            errors.append((where, f"the substitutions of ru {fields_of(ru)} and uz {fields_of(e.get('uz', ''))} differ: the same {{n}} on both sides"))
        known = code.get(ru, set())
        for place in e.get("places", []):
            if place not in known:
                errors.append((place, f"the entry «{ru[:50]}» names this place but the code has no such phrase there: fix the place or remove the entry"))
        if len(known) >= 2 and not (e.get("same") is True or e.get("ctx")):
            errors.append((where, f"the phrase is built in {len(known)} functions ({', '.join(sorted(known))}): write ctx = the place (one entry per place) or same: true"))
        if not catalog.sample_ok(e):
            errors.append((where, "two or more substitutions: add sample {args (different), ru, uz} and read_by (two or more different names)"))
        else:
            s = e.get("sample")
            if s:
                try:
                    if fill(ru, s["args"]) != s["ru"] or fill(e["uz"], s["args"]) != s["uz"]:
                        errors.append((where, "sample.ru / sample.uz are not the templates filled with sample.args: fix the sample"))
                except (IndexError, KeyError, ValueError, AttributeError):
                    errors.append((where, "the sample cannot be put into the templates: fix sample.args"))
    return errors


def missing_entries(entries, extraction) -> list:
    have = {(e["ru"], p) for e in entries for p in e.get("places", [])}
    return [(p["ru"], pl) for p in extraction["phrases"] for pl in p["places"] if (p["ru"], pl) not in have]


def check_fields(names) -> list:
    raw = catalog.load_fields()
    known = set(raw.get("text", ())) | set(raw.get("data", ()))
    return [("fields.json", f"the string field «{n}» of the answers has no kind: add it to text (a sentence of the server) or data (a name, a title, a code)") for n in sorted(set(names) - known)]


def openapi_string_names() -> set:
    import src.api.main_v2 as m

    schemas = m.app.openapi()["components"]["schemas"]

    def is_str(v):
        if v.get("type") == "string" and "format" not in v:
            return True
        if v.get("type") == "array":
            return is_str(v.get("items", {}))
        return any(is_str(x) for u in ("anyOf", "oneOf", "allOf") for x in v.get(u, []))

    return {f for s in schemas.values() for f, v in s.get("properties", {}).items() if is_str(v)}


def check_twins() -> list:
    try:
        from src.core.uz import phrases, phrases_money, phrases_work      # noqa: F401  (every twin registers itself)
    except ImportError:
        return []
    return [(name, msg) for name, msg in phrases.verify_fingerprints()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dictionary")
    ap.add_argument("--no-openapi", action="store_true")
    ap.add_argument("-v", action="store_true")
    args = ap.parse_args(argv)
    catalog.load(args.dictionary)
    extraction = uz_extract.extract()
    errors = [("uz.json", p) for p in catalog.PROBLEMS] + check_entries(catalog.ENTRIES, extraction) + check_twins()
    if not args.no_openapi:
        errors += check_fields(openapi_string_names())
    missing = missing_entries(catalog.ENTRIES, extraction)
    for place, message in errors:
        print(f"ERROR {place}: {message}")
    if args.v:
        for ru, place in missing:
            print(f"warning {place}: no entry for «{ru[:70]}»")
        for u in extraction["untouched"]:
            print(f"warning src/{u['file']}:{u['line']}: {u['what']} (nobody replaces it)")
    print(f"errors {len(errors)}  phrases without an entry {len(missing)} (a warning in С1, an error in С2)  untouched {len(extraction['untouched'])}  entries {len(catalog.ENTRIES)}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
