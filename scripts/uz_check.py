#!/usr/bin/env python3
"""UZ-С1: the guard of the Uzbek texts of the server.  Red (exit 1) on an ERROR; a WARNING only prints its number.

    PYTHONPATH=. python scripts/uz_check.py [--dictionary FILE] [--no-openapi] [-v]

Errors: an entry whose place is not in the code · a phrase built in two or more functions with an entry that says neither ``ctx`` nor ``same`` · a template with two or more
substitutions without ``sample`` {args, ru, uz} (different args, and ``ru`` / ``uz`` really are the templates with the args) and ``read_by`` (two or more different names) ·
different ``{n}`` in ``ru`` and ``uz`` · different numbers (digits, months) in ``ru`` and ``uz`` unless the entry has ``numbers_ok: "reason"`` · Cyrillic in ``uz`` · a string field of the answers without a kind in ``fields.json`` · a twin whose Russian function changed.
· a phrase or a whole constant of the code without an entry (С2: strict) that is neither in ``russian_only.json`` nor built by a function that has a twin · an item of ``russian_only.json`` or a pair of ``keep.json`` whose place is no longer in the code (or an item without a reason).
Warnings: ``%`` / ``*`` on a Russian literal and the cuts of a text (``x[:-1]``): nobody replaces them.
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
from src.core.uz.runtime import numbers_of  # noqa: E402

import uz_extract  # noqa: E402
import uz_glue  # noqa: E402


def fields_of(template: str) -> list:
    return sorted(name for _lit, name, _spec, _conv in string.Formatter().parse(template) if name is not None)


def named_order(template: str) -> list:
    """The names of the fields of a template in the order they first appear."""
    names = []
    for name in (n for _l, n, _s, _c in string.Formatter().parse(template) if n is not None):
        if name not in names:
            names.append(name)
    return names


def fill(template: str, args, order=None) -> str:
    """The template with the sample args: ``{0}`` by position; named fields (``{day}``) BY NAME, the names taken in the order of the RUSSIAN template (``order``), so the Uzbek one may put them in any order."""
    names = named_order(template)
    if all(n == "" or n.isdigit() for n in names):
        return template.format(*args)
    return template.format(**dict(zip(order or names, args)))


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
        if not e.get("numbers_ok") and numbers_of(ru) != numbers_of(e.get("uz", "")):
            errors.append((where, f"the numbers of ru {numbers_of(ru)} and uz {numbers_of(e.get('uz', ''))} differ: fix the text, or, if the difference is right, write numbers_ok: «the reason» in the entry"))
        elif "numbers_ok" in e and not (isinstance(e["numbers_ok"], str) and e["numbers_ok"].strip()):
            errors.append((where, "numbers_ok must be the reason, a sentence"))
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
                    if fill(ru, s["args"]) != s["ru"] or fill(e["uz"], s["args"], named_order(ru)) != s["uz"]:
                        errors.append((where, "sample.ru / sample.uz are not the templates filled with sample.args: fix the sample"))
                except (IndexError, KeyError, ValueError, AttributeError):
                    errors.append((where, "the sample cannot be put into the templates: fix sample.args"))
    return errors


def missing_entries(entries, extraction) -> list:
    """The templates AND the whole constants of the code that no entry names (``(ru, place)``)."""
    have = {(e["ru"], p) for e in entries for p in e.get("places", [])}
    found = [(p["ru"], pl) for p in extraction["phrases"] for pl in p["places"]] + [(c["ru"], pl) for c in extraction["constants"] for pl in c["places"]]
    return sorted({pair for pair in found if pair not in have})


def twin_covered(place: str, twin_names) -> bool:
    """A phrase built inside a function that has a twin: the twin writes the pair, an entry of the inner phrase is not needed."""
    file, _, func = place.partition(":")
    key = file.rsplit("/", 1)[-1][:-3] + "." + func.split(".")[-1]
    return key in twin_names


def check_strict(missing, russian_only, twin_names, keep=None) -> list:
    """С2: a phrase or a constant without an entry is an error, except the places of ``russian_only.json``, the pairs «text + place» of ``keep.json`` and the functions with a twin."""
    keep = keep or {}
    return [(pl, f"no entry for «{ru[:70]}»: add it to the dictionary (or build it by a twin), or, if it must stay Russian, put the place in src/core/uz/russian_only.json, or the pair text + place in src/core/uz/keep.json")
            for ru, pl in missing if not catalog.is_russian_only(pl, russian_only) and not twin_covered(pl, twin_names) and pl not in keep.get(ru, ())]


# Words with two translations on purpose: each stands only INSIDE a phrase, or is a template with a substitution (then the place chooses the pair).  A text that reaches the answer alone is found by its words, and with two translations it goes out Russian.
PARTS_WITH_TWO = {"Оплачено до", "больше", "меньше", "возвращено", "групп", "группах", "группе", "группы", "к оплате {0}", "позже", "прощено {0}", "с {0}", "строка", "строки", "урок", "ученика", "учеников"}


def check_two_translations(entries, whole=True) -> list:
    """``whole``: the dictionary of the service (a test hands over a small one, where the words of the list are simply absent)."""
    pairs = {}
    for e in entries:
        pairs.setdefault(e.get("ru"), set()).add(e.get("uz"))
    return ([("uz.json", f"«{ru[:60]}» has two translations ({' / '.join(sorted(uz))}): alone in an answer it would go out Russian: write one, or, if it stands only inside a phrase, add it to PARTS_WITH_TWO")
             for ru, uz in sorted(pairs.items()) if len(uz) > 1 and ru not in PARTS_WITH_TWO]
            + [("uz.json", f"PARTS_WITH_TWO names «{ru}», which has one translation now: remove it") for ru in sorted(PARTS_WITH_TWO) if whole and len(pairs.get(ru, ())) < 2])


def check_keep(keep, extraction) -> list:
    """A pair of ``keep.json`` whose place is no longer in the code is an error (the same as an item of ``russian_only.json``)."""
    places = {pl for p in extraction["phrases"] for pl in p["places"]} | {pl for c in extraction["constants"] for pl in c["places"]} | {g["place"] for g in extraction["glue"]}
    return [(place, f"keep.json: «{ru[:40]}» is kept Russian at a place that is no longer in the code: remove the pair") for ru, where in sorted(keep.items()) for place in where if place not in places]


def check_russian_only(table, extraction) -> list:
    """An item whose place is gone from the code, or without a reason, is an error."""
    places = {pl for p in extraction["phrases"] for pl in p["places"]} | {pl for c in extraction["constants"] for pl in c["places"]} | {g["place"] for g in extraction["glue"]}
    errors = []
    for key, why in sorted(table.items()):
        if not (isinstance(why, str) and why.strip()):
            errors.append((key, "russian_only.json: write the reason why this stays Russian"))
        if not any(catalog.is_russian_only(pl, {key: why}) for pl in places):
            errors.append((key, "russian_only.json: this place is no longer in the code (renamed, moved, or without Russian text): remove the item"))
    return errors


def check_glue(found, explained, russian_only, twin_names) -> list:
    """UZ-С7: a joint the runtime refuses (``scripts/uz_glue.py``) is an error until the place has a twin, is russian only, or is explained in ``glue_ok.json``; an explanation of a place that is gone is an error too."""
    return ([(place, f"the sentence is glued from parts and would go out Russian ({'; '.join(lines)[:160]}): write it as one template or give it a twin (scripts/uz_glue.py)")
             for place, lines in found.items() if place not in explained and not catalog.is_russian_only(place, russian_only) and not twin_covered(place, twin_names)]
            + [(place, "glue_ok.json explains a place that has no such glue: remove the item") for place in explained if place not in found])


def check_fields(names) -> list:
    raw = catalog.load_fields()
    known = set(raw.get("text", ())) | set(raw.get("data", ())) | set(raw.get("pair", ()))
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
        from src.core.uz import phrases, phrases_files, phrases_money, phrases_work      # noqa: F401  (every twin registers itself)
    except ImportError:
        return []
    return [(name, msg) for name, msg in phrases.verify_fingerprints()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dictionary")
    ap.add_argument("--no-openapi", action="store_true")
    ap.add_argument("--russian-only")
    ap.add_argument("--keep")
    ap.add_argument("-v", action="store_true")
    args = ap.parse_args(argv)
    try:                                                  # a broken file is an error of the guard (the service itself starts in Russian: uz_off)
        catalog.load(args.dictionary)
        catalog.load_fields()
        russian_only = catalog.load_russian_only(args.russian_only)
        keep = catalog.load_keep(args.keep)
    except Exception as exc:                              # noqa: BLE001
        print(f"ERROR src/core/uz: {type(exc).__name__}: {exc}: fix the file")
        return 1
    extraction = uz_extract.extract()
    errors = [("uz.json", p) for p in catalog.PROBLEMS] + check_entries(catalog.ENTRIES, extraction) + check_two_translations(catalog.ENTRIES, whole=args.dictionary is None) + check_twins()
    if not args.no_openapi:
        errors += check_fields(openapi_string_names())
    missing = missing_entries(catalog.ENTRIES, extraction)
    from src.core.uz.registry import TWINS
    errors += check_strict(missing, russian_only, set(TWINS), keep) + check_russian_only(russian_only, extraction) + check_keep(keep, extraction)
    errors += check_glue(uz_glue.risky(), uz_glue.load_ok(), russian_only, set(TWINS))
    for place, message in errors:
        print(f"ERROR {place}: {message}")
    if args.v:
        for e in catalog.ENTRIES:
            for pl in e.get("places", []):
                if catalog.is_russian_only(pl, russian_only):
                    print(f"warning {pl}: the dictionary has «{e['ru'][:50]}» for a place that russian_only.json keeps Russian (the entry still acts on a text found by its text)")
        for ru, place in missing:
            print(f"warning {place}: no entry for «{ru[:70]}»")
        for u in extraction["untouched"]:
            print(f"warning src/{u['file']}:{u['line']}: {u['what']} (nobody replaces it)")
    print(f"errors {len(errors)}  phrases without an entry {len(missing)} (of them an error: {sum(1 for e in errors if 'no entry for' in e[1])})  russian_only {len(russian_only)}  keep {sum(len(v) for v in keep.values())}  untouched {len(extraction['untouched'])}  entries {len(catalog.ENTRIES)}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
