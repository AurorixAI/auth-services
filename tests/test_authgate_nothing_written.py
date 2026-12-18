"""S-Y 56.5 / 68.2: the field ``nothing_written: true`` stands in the body of the refusal of the fuse ONLY - the request did not enter the route, so nothing was written.
A 503 that comes after the request began (no connection from the pool, a cancelled statement) never carries it: the action may have been saved."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from src.core import overload
from tests.test_authgate_fuse import Probe, call, fuse_of

pytestmark = pytest.mark.time_limit(60)

IMPORT_WRITE = "/api/v1/auth/org/import/commit"


def test_the_refusal_of_the_fuse_on_the_write_of_an_import_says_nothing_was_written():
    inner = Probe(delay=1.0)
    fuse = fuse_of(inner, 1, 0.2)

    async def go():
        return await asyncio.gather(call(fuse, path="/api/v1/x"), call(fuse, path=IMPORT_WRITE, body=b"{}"))

    held, refused = asyncio.run(go())
    assert held[0] == 200 and refused[0] == 503
    assert json.loads(refused[2])["nothing_written"] is True
    assert inner.entered == 1                                       # the refused write never entered the route: the field is true


def _request(method):
    return SimpleNamespace(method=method, url=SimpleNamespace(path=IMPORT_WRITE), state=SimpleNamespace(request_id="r"))


def test_a_503_after_the_request_began_never_carries_the_field():
    pool = asyncio.run(overload.pool_timeout_handler(_request("POST"), Exception("no connection")))
    assert pool.status_code == 503 and "nothing_written" not in json.loads(pool.body)

    cancelled = OperationalError("stmt", {}, SimpleNamespace(pgcode="57014"))
    limit = asyncio.run(overload.db_limit_handler(_request("POST"), cancelled))
    assert limit.status_code == 503 and "nothing_written" not in json.loads(limit.body)
