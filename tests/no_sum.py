"""«The sum is not in the answer»: the digits are looked for in what a person reads, not in the random ids and the clock of the answer (19.12: «125» stood inside the id of a lesson - 1 run of 30 failed on GitHub)."""
import json
import re

_ID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}|\b[0-9a-fA-F]{32}\b")
_MOMENT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?")


def without_ids(value) -> str:
    """The answer as text with every id and every moment cut out."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return _MOMENT.sub("<moment>", _ID.sub("<id>", text))
