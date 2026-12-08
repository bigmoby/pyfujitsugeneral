"""Shared fixtures: an FGLair cloud answering with recorded-like payloads."""

import asyncio
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
import json
from pathlib import Path
from types import TracebackType
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from pyfujitsugeneral.client import FGLairApiClient

DSN = "AC000W000000001"
TOKEN = "token-from-cloud"

EU_SIGN_IN = "https://user-field-eu.aylanetworks.com/users/sign_in.json"
EU_API = "https://ads-field-eu.aylanetworks.com/apiv1/"
EU_DEVICES = EU_API + "devices.json"
EU_PROPERTIES = EU_API + f"dsns/{DSN}/properties.json"


def eu_datapoints(key: int) -> str:
    """Return the URL to read the history of, or write, a property."""
    return EU_API + f"properties/{key}/datapoints.json"


# name -> (key, value) of the properties of a unit with both louvers
PROPERTIES: dict[str, tuple[int, Any]] = {
    "device_name": (1, "Living Room"),
    "device_capabilities": (2, (1 << 0) | (1 << 3) | (1 << 10)),
    "af_vertical_swing": (3, 0),
    "af_vertical_direction": (4, 2),
    "af_vertical_num_dir": (5, 4),
    "af_horizontal_swing": (6, 0),
    "af_horizontal_direction": (7, 3),
    "af_horizontal_num_dir": (8, 5),
    "economy_mode": (9, 0),
    "fan_speed": (10, 2),
    "powerful_mode": (11, 0),
    "min_heat": (12, 0),
    "outdoor_low_noise": (13, 0),
    "refresh": (14, 0),
    "operation_mode": (15, 6),
    "adjust_temperature": (16, 220),
    "display_temperature": (17, 7150),
    "outdoor_temperature": (18, 5850),
    "op_status": (19, 0),
}

REFRESH_UPDATED_AT = "2026-12-08T10:00:00Z"


def properties_payload(**overrides: Any) -> list[dict[str, Any]]:
    """Return a properties answer of the cloud; None leaves a property out."""
    values = {name: value for name, (_, value) in PROPERTIES.items()}
    values.update(overrides)
    payload = []
    for name, value in values.items():
        if value is None:
            continue
        prop: dict[str, Any] = {
            "name": name,
            "key": PROPERTIES[name][0] if name in PROPERTIES else 100,
            "value": value,
        }
        if name == "refresh":
            prop["data_updated_at"] = REFRESH_UPDATED_AT
        payload.append({"property": prop})
    return payload


def datapoints(*values: Any) -> list[dict[str, Any]]:
    """Return the history of a property, oldest first."""
    return [{"datapoint": {"value": value}} for value in values]


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    """Return the path of the token file, not created yet."""
    return tmp_path / "token.txt"


@dataclass
class SentRequest:
    """A request the client sent."""

    method: str
    url: str
    headers: dict[str, str]
    data: str | None

    def body(self) -> Any:
        """Return the JSON body of a POST request."""
        assert self.data is not None
        return json.loads(self.data)


@dataclass
class _Answer:
    status: int = 200
    payload: Any = None
    exception: BaseException | None = None
    content_type: str = "application/json"


class _Response:
    """The part of aiohttp.ClientResponse the client uses."""

    def __init__(self, answer: _Answer) -> None:
        self._answer = answer

    async def __aenter__(self) -> _Response:
        await asyncio.sleep(0)  # like a network request, let other tasks run
        if self._answer.exception is not None:
            raise self._answer.exception
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    def raise_for_status(self) -> None:
        if self._answer.status >= 400:
            raise aiohttp.ClientResponseError(
                MagicMock(), (), status=self._answer.status
            )

    async def json(self) -> Any:
        if self._answer.content_type != "application/json":
            raise aiohttp.ContentTypeError(MagicMock(), ())
        return self._answer.payload


@dataclass
class FakeCloud:
    """An aiohttp session that answers with prepared responses, in order."""

    answers: dict[tuple[str, str], deque[_Answer]] = field(
        default_factory=lambda: defaultdict(deque)
    )
    sent: list[SentRequest] = field(default_factory=list)
    # Answers decided by a function of the request, used before the queues
    responders: dict[tuple[str, str], Callable[[SentRequest], dict[str, Any]]] = field(
        default_factory=dict
    )

    def respond_get(
        self, url: str, responder: Callable[[SentRequest], dict[str, Any]]
    ) -> None:
        """Answer every GET request to a URL with responder(request)."""
        self.responders["GET", url] = responder

    def answer_get(self, url: str, **answer: Any) -> None:
        """Prepare the next answer to a GET request."""
        self.answers["GET", url].append(_Answer(**answer))

    def answer_post(self, url: str, **answer: Any) -> None:
        """Prepare the next answer to a POST request."""
        self.answers["POST", url].append(_Answer(**answer))

    def requests(self, method: str, url: str) -> list[SentRequest]:
        """Return the requests sent to a URL."""
        return [r for r in self.sent if r.method == method and r.url == url]

    def _request(
        self, method: str, url: str, headers: dict[str, str], data: str | None
    ) -> _Response:
        request = SentRequest(method, url, headers, data)
        self.sent.append(request)
        if responder := self.responders.get((method, url)):
            return _Response(_Answer(**responder(request)))
        queue = self.answers[method, url]
        assert queue, f"unexpected request {method} {url}"
        return _Response(queue.popleft())

    def get(self, url: str, headers: dict[str, str]) -> _Response:
        return self._request("GET", url, headers, None)

    def post(self, url: str, headers: dict[str, str], data: str) -> _Response:
        return self._request("POST", url, headers, data)


@pytest.fixture
def cloud() -> FakeCloud:
    """Return the fake FGLair cloud."""
    return FakeCloud()


@pytest.fixture
def client(token_file: Path, cloud: FakeCloud) -> FGLairApiClient:
    """Return a client of the EU cloud, talking to the fake cloud."""
    return FGLairApiClient(
        "user@example.com",
        "secret",
        "eu",
        str(token_file),
        cast(aiohttp.ClientSession, cloud),
    )


@pytest.fixture
def fake_client() -> MagicMock:
    """Return a client whose requests are recorded, for SplitAC."""
    fake = MagicMock(spec=FGLairApiClient)
    fake.async_get_device_properties = AsyncMock(return_value=properties_payload())
    fake.async_set_device_property = AsyncMock(return_value=None)
    fake.async_get_device_property = AsyncMock(return_value=[])
    return fake
