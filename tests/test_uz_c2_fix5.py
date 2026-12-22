"""UZ-С2 fixes after the check of Opus (22.12): «no translation» wins in any order, a bad dictionary does not stop the server, the numbers of the constants, the fingerprint sees the helpers,
the whole application with the layer, named fields, a dictionary by a number, the limit of a whole answer.  Every test here fails without its fix (the brief ``uz-c1-fix5-brief.md``)."""
import asyncio
import json

import pytest

from src.core.uz import catalog, outgoing, runtime
from src.core.uz.registry import NO
from tests.test_uz_c1_core import entry, uz  # noqa: F401  (fixture)

pytestmark = pytest.mark.time_limit(240)

TWO_PLACES = 'def closes(a):\n    return f"К оплате {a}"\ndef remains(a):\n    return f"К оплате {a}"\n'


# ------------------------------------------------------------------------------------------------------------------------------ 1: «no translation» wins


@pytest.mark.parametrize("order", [("closes", "remains"), ("remains", "closes")])
def test_1_no_translation_wins_in_any_order_of_the_places(uz, order):
    m = uz.load("auth/x.py", TWO_PLACES, [entry("К оплате {0}", "{0} yopadi", ["auth/x.py:closes"])])      # `remains` has no entry
    with uz.request() as reg:
        for name in order:
            getattr(m, name)("100")
        assert reg == {"К оплате 100": NO}
        text, outcome = outgoing.translate_string("К оплате 100", reg)
        assert (text, outcome) == ("К оплате 100", "no")                                                    # the Russian text, whole


def test_1_adopt_gives_no_translation_over_a_translation_and_a_translation_never_over_it(uz):
    with uz.request() as reg:
        reg["Итого 5"] = "5 jami"
        runtime.adopt({"Итого 5": NO})
        assert reg["Итого 5"] is NO
        runtime.adopt({"Итого 5": "5 hammasi"})
        assert reg["Итого 5"] is NO
