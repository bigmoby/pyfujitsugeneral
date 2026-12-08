"""FGLairApiClient: requests, login and token file, as they work today.

These tests describe the current behaviour, including the parts that are
meant to change (a login after any failed request, the token file read
before every request); they are the reference for those changes.
"""

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from pyfujitsugeneral.client import FGLairApiClient, api_headers
from pyfujitsugeneral.exceptions import FGLairGeneralException

from .conftest import (
    DSN,
    EU_DEVICES,
    EU_PROPERTIES,
    EU_SIGN_IN,
    TOKEN,
    FakeCloud,
    eu_datapoints,
)


def _store_token(token_file: Path, token: str = "stored-token") -> None:
    token_file.write_text(json.dumps({"access_token": token}), encoding="utf-8")


# --- construction -----------------------------------------------------------


@pytest.mark.parametrize(
    ("region", "sign_in", "api"),
    [
        (
            "eu",
            "https://user-field-eu.aylanetworks.com/users/sign_in.json",
            "https://ads-field-eu.aylanetworks.com/apiv1/",
        ),
        (
            "cn",
            "https://user-field.ayla.com.cn/users/sign_in.json",
            "https://ads-field.ayla.com.cn/apiv1/",
        ),
        (
            "us",
            "https://user-field.aylanetworks.com/users/sign_in.json",
            "https://ads-field.aylanetworks.com/apiv1/",
        ),
    ],
)
def test_region_urls(region: str, sign_in: str, api: str) -> None:
    """Every region has its own login and API servers."""
    client = FGLairApiClient("u", "p", region, "token.txt", MagicMock())
    assert sign_in == client._API_GET_ACCESS_TOKEN_URL
    assert api + "devices.json" == client._API_GET_DEVICES_URL
    assert api + "dsns/{DSN}/properties.json" == client._API_GET_PROPERTIES_URL
    assert (
        api + "properties/{property}/datapoints.json" == client._API_SET_PROPERTIES_URL
    )


def test_sign_in_body() -> None:
    """The login sends the account and the app credentials of the region."""
    client = FGLairApiClient("user@example.com", "secret", "eu", "t", MagicMock())
    user = json.loads(client._SIGNIN_BODY)["user"]
    assert user["email"] == "user@example.com"
    assert user["password"] == "secret"
    assert user["application"]["app_id"] == "FGLair-eu-id"


def test_api_headers() -> None:
    """The token goes in the Authorization header, when there is one."""
    assert api_headers() == {"Content-Type": "application/json"}
    assert api_headers("abc") == {
        "Content-Type": "application/json",
        "Authorization": "auth_token abc",
    }


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ([], None),
        ({}, None),
        ({"error": None}, None),
        ({"error": {"code": 401, "message": "Unauthorized"}}, "401 - Unauthorized"),
        ({"error": {"message": "Unauthorized"}}, "Unauthorized"),
        ({"error": {"code": 401}}, "401"),
        ({"error": {}}, None),
        ({"error": {"other": 1}}, "{'other': 1}"),
        ({"error": "Bad token"}, "Bad token"),
    ],
)
def test_api_error_message(response: Any, expected: str | None) -> None:
    """Errors of the cloud come in several shapes."""
    assert FGLairApiClient._api_error_message(response) == expected


# --- login and token file ---------------------------------------------------


async def test_authenticate_stores_the_token(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """A login writes the whole answer to the token file."""
    answer = {"access_token": TOKEN, "refresh_token": "r", "expires_in": 86400}
    cloud.answer_post(EU_SIGN_IN, payload=answer)

    assert await client.async_authenticate() == TOKEN

    assert json.loads(token_file.read_text(encoding="utf-8")) == answer
    assert client._ACCESS_TOKEN_STR == TOKEN
    [call] = cloud.requests("POST", EU_SIGN_IN)
    assert call.body()["user"]["email"] == "user@example.com"
    assert "Authorization" not in call.headers


@pytest.mark.parametrize(
    "answer",
    [
        {"error": "Invalid email or password"},
        ["not", "a", "dict"],
        {"refresh_token": "r"},
    ],
)
async def test_authenticate_rejected(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path, answer: Any
) -> None:
    """A rejected or unexpected login answer raises and stores nothing."""
    cloud.answer_post(EU_SIGN_IN, payload=answer)

    with pytest.raises(FGLairGeneralException):
        await client.async_authenticate()

    assert not token_file.exists()


async def test_authenticate_http_error(
    client: FGLairApiClient, cloud: FakeCloud
) -> None:
    """An HTTP error of the login raises."""
    cloud.answer_post(EU_SIGN_IN, status=401)

    with pytest.raises(FGLairGeneralException):
        await client.async_authenticate()


async def test_read_token_from_file(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """A stored token is used without a login."""
    _store_token(token_file)

    assert await client._async_read_token() == "stored-token"
    assert not cloud.sent


async def test_read_token_from_another_file(
    client: FGLairApiClient, tmp_path: Path
) -> None:
    """The token file can be given explicitly."""
    other = tmp_path / "other.txt"
    _store_token(other, "other-token")

    assert await client._async_read_token(str(other)) == "other-token"


@pytest.mark.parametrize(
    "content",
    [None, "", "{not json", json.dumps({"refresh_token": "r"})],
    ids=["missing", "empty", "invalid", "no-token"],
)
async def test_read_token_logs_in_without_a_usable_file(
    client: FGLairApiClient,
    cloud: FakeCloud,
    token_file: Path,
    content: str | None,
) -> None:
    """Without a usable token file the client logs in."""
    if content is not None:
        token_file.write_text(content, encoding="utf-8")
    cloud.answer_post(EU_SIGN_IN, payload={"access_token": TOKEN})

    assert await client._async_read_token() == TOKEN
    assert len(cloud.requests("POST", EU_SIGN_IN)) == 1


async def test_read_token_file_that_is_not_an_object(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """Bug, kept as it is for now: valid JSON that is not an object escapes.

    The client should log in as for any unusable file; it raises instead.
    """
    token_file.write_text(json.dumps([1]), encoding="utf-8")

    with pytest.raises(AttributeError):
        await client._async_read_token()
    assert not cloud.sent


async def test_every_request_reads_the_token_file(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """The token file is read before every request, not kept in memory."""
    _store_token(token_file, "first")
    cloud.answer_get(EU_PROPERTIES, payload=[])
    await client.async_get_device_properties(DSN)

    _store_token(token_file, "second")
    cloud.answer_get(EU_PROPERTIES, payload=[])
    await client.async_get_device_properties(DSN)

    first, second = cloud.requests("GET", EU_PROPERTIES)
    assert first.headers["Authorization"] == "auth_token first"
    assert second.headers["Authorization"] == "auth_token second"


# --- requests ---------------------------------------------------------------


async def test_get_device_properties(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """The properties of a unit are read with the stored token."""
    _store_token(token_file)
    cloud.answer_get(EU_PROPERTIES, payload=[{"property": {"name": "x"}}])

    assert await client.async_get_device_properties(DSN) == [
        {"property": {"name": "x"}}
    ]
    [call] = cloud.requests("GET", EU_PROPERTIES)
    assert call.headers["Authorization"] == "auth_token stored-token"


async def test_get_device_property_history(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """The history of a property is read from its datapoints."""
    _store_token(token_file)
    cloud.answer_get(eu_datapoints(15), payload=[{"datapoint": {"value": 6}}])

    assert await client.async_get_device_property(15) == [{"datapoint": {"value": 6}}]


async def test_set_device_property(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """A value is written as a datapoint, always as a string."""
    _store_token(token_file)
    cloud.answer_post(eu_datapoints(15), payload={"datapoint": {"value": 3}})

    assert await client.async_set_device_property(15, 3) == {"datapoint": {"value": 3}}
    [call] = cloud.requests("POST", eu_datapoints(15))
    assert call.body() == {"datapoint": {"value": "3"}}


@pytest.mark.parametrize(
    "failure",
    [{"status": 401}, {"status": 500}, {"exception": TimeoutError()}],
    ids=["unauthorized", "server-error", "timeout"],
)
@pytest.mark.parametrize("request_kind", ["properties", "history", "set", "devices"])
async def test_any_failure_logs_in_and_retries_once(
    client: FGLairApiClient,
    cloud: FakeCloud,
    token_file: Path,
    failure: dict[str, Any],
    request_kind: str,
) -> None:
    """Today any failed request, not only an expired token, causes a login."""
    _store_token(token_file)
    method, url, call, answer = {
        "properties": (
            "GET",
            EU_PROPERTIES,
            lambda: client.async_get_device_properties(DSN),
            [],
        ),
        "history": (
            "GET",
            eu_datapoints(15),
            lambda: client.async_get_device_property(15),
            [],
        ),
        "set": (
            "POST",
            eu_datapoints(15),
            lambda: client.async_set_device_property(15, 1),
            {},
        ),
        "devices": ("GET", EU_DEVICES, client._async_get_devices, []),
    }[request_kind]
    register = cloud.answer_get if method == "GET" else cloud.answer_post
    register(url, **failure)
    register(url, payload=answer)
    cloud.answer_post(EU_SIGN_IN, payload={"access_token": TOKEN})

    assert await call() == answer

    first, retry = cloud.requests(method, url)
    assert first.headers["Authorization"] == "auth_token stored-token"
    assert retry.headers["Authorization"] == f"auth_token {TOKEN}"
    assert len(cloud.requests("POST", EU_SIGN_IN)) == 1


async def test_failed_retry_raises(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """If the request fails again after the login, the error is raised."""
    _store_token(token_file)
    cloud.answer_get(EU_PROPERTIES, status=500)
    cloud.answer_get(EU_PROPERTIES, status=500)
    cloud.answer_post(EU_SIGN_IN, payload={"access_token": TOKEN})

    with pytest.raises(FGLairGeneralException):
        await client.async_get_device_properties(DSN)


async def test_failed_login_after_a_failure_raises(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """If the login after a failed request fails too, nothing is retried."""
    _store_token(token_file)
    cloud.answer_get(EU_PROPERTIES, status=500)
    cloud.answer_post(EU_SIGN_IN, status=500)

    with pytest.raises(FGLairGeneralException):
        await client.async_get_device_properties(DSN)
    assert len(cloud.requests("GET", EU_PROPERTIES)) == 1


# --- devices ----------------------------------------------------------------


async def test_get_devices_dsn(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """The serial numbers of the units of the account."""
    _store_token(token_file)
    cloud.answer_get(
        EU_DEVICES,
        payload=[{"device": {"dsn": DSN}}, {"device": {"dsn": 12345}}],
    )

    assert await client.async_get_devices_dsn() == [DSN, "12345"]


async def test_get_devices_with_a_given_token(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """A given token is used instead of the token file."""
    cloud.answer_get(EU_DEVICES, payload=[])

    assert await client._async_get_devices("given") == []
    [call] = cloud.requests("GET", EU_DEVICES)
    assert call.headers["Authorization"] == "auth_token given"
    assert not token_file.exists()


@pytest.mark.parametrize(
    "answer",
    [
        {"error": {"code": 500, "message": "Oops"}},
        {"devices": []},
    ],
)
async def test_get_devices_unexpected_answer(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path, answer: Any
) -> None:
    """An error or an answer that is not a list raises."""
    _store_token(token_file)
    cloud.answer_get(EU_DEVICES, payload=answer)

    with pytest.raises(FGLairGeneralException):
        await client.async_get_devices_dsn()


@pytest.mark.parametrize(
    "device",
    [{"device": {}}, {"other": 1}, "text", {"device": {"dsn": ""}}],
)
async def test_get_devices_dsn_malformed_device(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path, device: Any
) -> None:
    """A device without a serial number raises."""
    _store_token(token_file)
    cloud.answer_get(EU_DEVICES, payload=[device])

    with pytest.raises(FGLairGeneralException):
        await client.async_get_devices_dsn()


@pytest.mark.parametrize(
    ("answer", "status", "expected"),
    [
        ([], 200, True),
        ({"error": "Unauthorized"}, 200, False),
        ({"devices": []}, 200, False),
        ([], 401, False),
    ],
)
async def test_check_token_validity(
    client: FGLairApiClient,
    cloud: FakeCloud,
    answer: Any,
    status: int,
    expected: bool,
) -> None:
    """A token is valid if the list of devices can be read with it."""
    cloud.answer_get(EU_DEVICES, payload=answer, status=status)

    assert await client._async_check_token_validity("abc") is expected


async def test_check_token_validity_without_a_token(client: FGLairApiClient) -> None:
    """No token, not valid."""
    assert await client._async_check_token_validity(None) is False


# --- api_wrapper ------------------------------------------------------------


async def test_api_wrapper_custom_headers(
    client: FGLairApiClient, cloud: FakeCloud
) -> None:
    """Given headers replace the default ones."""
    cloud.answer_get(EU_DEVICES, payload=[])

    await client.api_wrapper("get", EU_DEVICES, headers={"X-Test": "1"})

    [call] = cloud.requests("GET", EU_DEVICES)
    assert call.headers == {"X-Test": "1"}


async def test_api_wrapper_unknown_method(client: FGLairApiClient) -> None:
    """Only get and post are supported."""
    with pytest.raises(FGLairGeneralException):
        await client.api_wrapper("put", EU_DEVICES)


@pytest.mark.parametrize(
    "failure",
    [
        {"exception": TimeoutError()},
        {"exception": aiohttp.ClientConnectionError()},
        {"content_type": "text/html"},
        {"status": 503},
    ],
    ids=["timeout", "connection", "not-json", "http-error"],
)
async def test_api_wrapper_failures(
    client: FGLairApiClient, cloud: FakeCloud, failure: dict[str, Any]
) -> None:
    """Every failure becomes an FGLairGeneralException."""
    cloud.answer_get(EU_DEVICES, **failure)

    with pytest.raises(FGLairGeneralException):
        await client.api_wrapper("get", EU_DEVICES)


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (KeyError("x"), "Error parsing information"),
        (TypeError("x"), "Error parsing information"),
        (RuntimeError("x"), "Something really wrong happened"),
    ],
)
async def test_api_wrapper_unexpected_errors(
    caplog: pytest.LogCaptureFixture, error: Exception, message: str
) -> None:
    """Unexpected errors become an FGLairGeneralException too, logged as errors."""
    session = MagicMock()
    session.get = MagicMock(side_effect=error)
    client = FGLairApiClient("u", "p", "eu", "t", session)

    with pytest.raises(FGLairGeneralException):
        await client.api_wrapper("get", EU_DEVICES)
    assert message in caplog.text


async def test_failures_are_logged_as_errors(
    client: FGLairApiClient,
    cloud: FakeCloud,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Today a temporary failure is logged as an error by the library itself."""
    cloud.answer_get(EU_DEVICES, exception=TimeoutError())

    with pytest.raises(FGLairGeneralException):
        await client.api_wrapper("get", EU_DEVICES)
    assert [record.levelname for record in caplog.records] == ["ERROR"]


async def test_read_token_uses_authenticate(
    client: FGLairApiClient, token_file: Path
) -> None:
    """The login goes through async_authenticate, which callers may wrap."""
    client.async_authenticate = AsyncMock(return_value="wrapped")

    assert await client._async_read_token() == "wrapped"
    client.async_authenticate.assert_awaited_once()
