"""Tests for the TeslaFi API client."""

import logging
import traceback

import httpx
import pytest

from custom_components.teslafi.client import TeslaFiClient
from custom_components.teslafi.errors import TeslaFiApiError

FAKE_TOKEN = "fake-token-for-tests"


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(200, json={"response": {"result": "unauthorized"}}), PermissionError),
        (httpx.Response(200, json={"error": "unauthorized"}), TeslaFiApiError),
        (httpx.Response(200, text="Unauthorized"), ValueError),
        (httpx.Response(401, text="Unauthorized"), AssertionError),
    ],
    ids=["result", "error", "not-json", "http-401"],
)
async def test_rejected_token_is_not_exposed(caplog, response, error):
    """A rejected token must not end up in the error or in the logs."""
    caplog.set_level(logging.DEBUG)
    requests = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        with pytest.raises(error) as exc_info:
            await TeslaFiClient(FAKE_TOKEN, http).current_data()

    # The token was really sent, but only in the header
    assert requests[0].headers["Authorization"] == f"Bearer {FAKE_TOKEN}"
    assert FAKE_TOKEN not in str(requests[0].url)
    assert FAKE_TOKEN not in "".join(traceback.format_exception(exc_info.value))
    assert FAKE_TOKEN not in caplog.text
