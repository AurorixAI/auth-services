"""Small text helpers of the server shared by many modules."""


def cap_first(text: str) -> str:
    """The first letter of a phrase capital, the rest as it is (``text[:1].upper() + text[1:]``; the empty text stays empty)."""
    return text[:1].upper() + text[1:]


def low_first(text: str) -> str:
    """The first letter of a phrase small, the rest as it is (``text[:1].lower() + text[1:]``; the empty text stays empty)."""
    return text[:1].lower() + text[1:]
