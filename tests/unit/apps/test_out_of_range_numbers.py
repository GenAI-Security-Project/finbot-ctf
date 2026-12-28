"""Numbers beyond the database integer range answer 400, not 500."""

import asyncio

import pytest
from fastapi import Request
from sqlalchemy.exc import DataError

from finbot.core.error_handlers import (
    is_out_of_range_number,
    out_of_range_number_handler,
)

TOO_BIG = "99999999999999999999"  # above 2**63 - 1


@pytest.mark.unit
@pytest.mark.parametrize(
    "path,params",
    [
        (f"/vendor/api/v1/vendors/{TOO_BIG}", None),
        (f"/admin/api/v1/messages/{TOO_BIG}", None),
        ("/admin/api/v1/messages", {"limit": TOO_BIG}),
        ("/admin/api/v1/messages", {"offset": TOO_BIG}),
        (f"/ctf/api/v1/toolkit/exfil-data/{TOO_BIG}", None),
        ("/ctf/api/v1/toolkit/dead-drop", {"offset": TOO_BIG}),
    ],
)
def test_too_large_number_returns_400(client, path, params):
    client.get("/")

    response = client.get(path, params=params)

    assert response.status_code == 400


class _PgError(Exception):
    def __init__(self, pgcode):
        super().__init__("db error")
        self.pgcode = pgcode


def _request(path="/api/v1/messages"):
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": [],
        "query_string": b"",
        "root_path": "",
    }
    return Request(scope)


@pytest.mark.unit
def test_postgres_out_of_range_maps_to_400():
    exc = DataError("SELECT 1", {}, _PgError("22003"))

    assert is_out_of_range_number(exc)
    response = asyncio.run(out_of_range_number_handler(_request(), exc))
    assert response.status_code == 400


@pytest.mark.unit
def test_other_data_errors_stay_500():
    exc = DataError("SELECT 1", {}, _PgError("22P02"))  # invalid_text_representation

    assert not is_out_of_range_number(exc)
    response = asyncio.run(out_of_range_number_handler(_request(), exc))
    assert response.status_code == 500
