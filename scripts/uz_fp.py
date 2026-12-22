#!/usr/bin/env python3
"""UZ-С2: recompute the fingerprints of the twins and write them into ``src/core/uz/phrases*.py`` (``fp="…"``).

    PYTHONPATH=. python scripts/uz_fp.py            # print the twins whose ``fp`` is not the fingerprint of the Russian function (exit 1 when there are any)
    PYTHONPATH=. python scripts/uz_fp.py --write    # write the right ``fp`` into the files

The fingerprint covers the Russian function, the functions of ``src`` it calls (transitively) and the literal tables it reads.  Run ``--write`` ONLY after you have looked at every twin
it names: the fingerprint says «the Russian text may have changed», not «the twin is right».
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.core.uz import phrases, phrases_files, phrases_money, phrases_work  # noqa: E402,F401
from src.core.uz.registry import TWINS  # noqa: E402

FILES = [ROOT / "src/core/uz" / f"{n}.py" for n in ("phrases", "phrases_files", "phrases_money", "phrases_work")]
DECORATOR = re.compile(r'(@uz_twin\("(?P<name>[^"]+)"[^)]*?\bfp=")(?P<fp>[0-9a-f]*)(")')


def main(argv=None) -> int:
    write = "--write" in (argv if argv is not None else sys.argv[1:])
    stale = {name: phrases.fingerprint_of(name) for name in sorted(TWINS) if TWINS[name].fp != phrases.fingerprint_of(name)}
    for name, fp in stale.items():
        print(f"{name}: fp {TWINS[name].fp} -> {fp}")
    if write:
        for path in FILES:
            raw = path.read_bytes().decode("utf-8")
            new = DECORATOR.sub(lambda m: m.group(1) + (stale.get(m.group("name")) or m.group("fp")) + m.group(4), raw)
            if new != raw:
                path.write_bytes(new.encode("utf-8"))                      # bytes as they are: the line endings of the file stay
    print(f"twins {len(TWINS)}  stale {len(stale)}" + ("  written" if write else ""))
    return 0 if write or not stale else 1


if __name__ == "__main__":
    sys.exit(main())
