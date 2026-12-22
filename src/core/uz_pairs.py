"""The door the payment code uses to hand the Uzbek pairs of a shared calculation along (UZ-С1 п. 9).

Without ``ALGO_UZ_TEXTS=1`` this file imports nothing of ``src.core.uz`` and every call does nothing (``collecting`` yields ``None``, ``adopt`` returns at once).
"""
import contextlib
import os

ENABLED = os.environ.get("ALGO_UZ_TEXTS") == "1"

if ENABLED:
    from src.core.uz.runtime import adopt, collecting, pairs_size  # noqa: F401
else:
    @contextlib.contextmanager
    def collecting():
        yield None

    def adopt(pairs):
        return None

    def pairs_size(pairs):
        return 0
