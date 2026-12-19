"""One file of an import is ONE file: the same rows give the same bytes.  An .xlsx holds the second it was made, so a test that built its file twice (once for the preview, once for the write) sent two different files
when the second changed between them, and the server rightly answered «Данные в центре изменились» (1 run of 8; 19.12)."""
from functools import wraps


def same_file(build):
    made = {}

    @wraps(build)
    def book(*args, **kwargs):
        key = repr((args, sorted(kwargs.items())))
        if key not in made:
            made[key] = build(*args, **kwargs)
        return made[key]

    return book
