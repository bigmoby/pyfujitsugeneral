"""FGLairApiClient: requests, login and token file."""

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from pyfujitsugeneral import client as client_module
from pyfujitsugeneral.client import FGLairApiClient, LoginThrottle, api_headers
from pyfujitsugeneral.exceptions import (
    FGLairAuthenticationException,
    FGLairGeneralException,
)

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
    ("answer", "exception"),
    [
        ({"error": "Invalid email or password"}, FGLairAuthenticationException),
        (["not", "a", "dict"], FGLairGeneralException),
        ({"refresh_token": "r"}, FGLairGeneralException),
    ],
)
async def test_authenticate_rejected(
    client: FGLairApiClient,
    cloud: FakeCloud,
    token_file: Path,
    answer: Any,
    exception: type[FGLairGeneralException],
) -> None:
    """A rejected or unexpected login answer raises and stores nothing."""
    cloud.answer_post(EU_SIGN_IN, payload=answer)

    with pytest.raises(exception) as raised:
        await client.async_authenticate()

    assert type(raised.value) is exception
    assert not token_file.exists()
    assert client._ACCESS_TOKEN_STR is None


async def test_authenticate_http_error(
    client: FGLairApiClient, cloud: FakeCloud
) -> None:
    """Wrong credentials (HTTP 401) raise FGLairAuthenticationException."""
    cloud.answer_post(EU_SIGN_IN, status=401)

    with pytest.raises(FGLairAuthenticationException):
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
    [None, "", "{not json", json.dumps({"refresh_token": "r"}), json.dumps([1])],
    ids=["missing", "empty", "invalid", "no-token", "not-an-object"],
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


async def test_read_token_file_that_cannot_be_read(
    client: FGLairApiClient,
    cloud: FakeCloud,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A token file that cannot be read or written is reported.

    The client logs in and keeps the new token in memory.
    """
    client._ACCESS_TOKEN_FILE = str(tmp_path)  # a directory
    cloud.answer_post(EU_SIGN_IN, payload={"access_token": TOKEN})

    assert await client._async_read_token() == TOKEN
    assert "Unable to read cached FGLair access token" in caplog.text
    assert "Unable to store the FGLair access token" in caplog.text
    assert await client._async_read_token() == TOKEN
    assert len(cloud.requests("POST", EU_SIGN_IN)) == 1


async def test_token_file_is_read_once(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """The token file is read once; then the token is kept in memory."""
    _store_token(token_file, "first")
    cloud.answer_get(EU_PROPERTIES, payload=[])
    await client.async_get_device_properties(DSN)

    _store_token(token_file, "second")
    cloud.answer_get(EU_PROPERTIES, payload=[])
    await client.async_get_device_properties(DSN)

    first, second = cloud.requests("GET", EU_PROPERTIES)
    assert first.headers["Authorization"] == "auth_token first"
    assert second.headers["Authorization"] == "auth_token first"


async def test_login_during_the_file_read_wins(
    client: FGLairApiClient, token_file: Path
) -> None:
    """A login that ends while the file is read gives the newer token.

    The (older) token of the file must not replace it.
    """
    _store_token(token_file, "from-file")
    read_file = client._async_read_token_file

    async def read_while_another_request_logs_in(
        access_token_file: str,
    ) -> str | None:
        token = await read_file(access_token_file)
        client._ACCESS_TOKEN_STR = "from-login"
        return token

    client._async_read_token_file = read_while_another_request_logs_in

    assert await client._async_read_token() == "from-login"
    assert client._ACCESS_TOKEN_STR == "from-login"


async def test_another_token_file_is_not_kept(
    client: FGLairApiClient, tmp_path: Path, token_file: Path
) -> None:
    """A token read from another file does not replace the token in use."""
    other = tmp_path / "other.txt"
    _store_token(other, "other-token")
    _store_token(token_file, "own-token")

    assert await client._async_read_token(str(other)) == "other-token"
    assert await client._async_read_token() == "own-token"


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


def _request_of_kind(client: FGLairApiClient, kind: str) -> tuple[Any, ...]:
    """Return method, URL, call and answer of a kind of request."""
    return {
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
    }[kind]


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("request_kind", ["properties", "history", "set", "devices"])
async def test_refused_token_logs_in_and_retries_once(
    client: FGLairApiClient,
    cloud: FakeCloud,
    token_file: Path,
    status: int,
    request_kind: str,
) -> None:
    """When the cloud refuses the token, the client logs in and retries once."""
    _store_token(token_file)
    method, url, call, answer = _request_of_kind(client, request_kind)
    register = cloud.answer_get if method == "GET" else cloud.answer_post
    register(url, status=status)
    register(url, payload=answer)
    cloud.answer_post(EU_SIGN_IN, payload={"access_token": TOKEN})

    assert await call() == answer

    first, retry = cloud.requests(method, url)
    assert first.headers["Authorization"] == "auth_token stored-token"
    assert retry.headers["Authorization"] == f"auth_token {TOKEN}"
    assert len(cloud.requests("POST", EU_SIGN_IN)) == 1


@pytest.mark.parametrize(
    "failure",
    [{"status": 500}, {"status": 404}, {"exception": TimeoutError()}],
    ids=["server-error", "not-found", "timeout"],
)
@pytest.mark.parametrize("request_kind", ["properties", "history", "set", "devices"])
async def test_other_failures_do_not_log_in(
    client: FGLairApiClient,
    cloud: FakeCloud,
    token_file: Path,
    failure: dict[str, Any],
    request_kind: str,
) -> None:
    """Any other failure is raised at once: no login, no retry."""
    _store_token(token_file)
    method, url, call, _ = _request_of_kind(client, request_kind)
    register = cloud.answer_get if method == "GET" else cloud.answer_post
    register(url, **failure)

    with pytest.raises(FGLairGeneralException) as raised:
        await call()

    assert not isinstance(raised.value, FGLairAuthenticationException)
    assert len(cloud.requests(method, url)) == 1
    assert not cloud.requests("POST", EU_SIGN_IN)


async def test_token_refused_again_after_login_raises(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """If the new token is refused too, the error is raised: one login only."""
    _store_token(token_file)
    cloud.answer_get(EU_PROPERTIES, status=401)
    cloud.answer_get(EU_PROPERTIES, status=401)
    cloud.answer_post(EU_SIGN_IN, payload={"access_token": TOKEN})

    with pytest.raises(FGLairAuthenticationException):
        await client.async_get_device_properties(DSN)
    assert len(cloud.requests("POST", EU_SIGN_IN)) == 1


async def test_failed_login_after_a_refused_token_raises(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """If the login fails too, the request is not retried."""
    _store_token(token_file)
    cloud.answer_get(EU_PROPERTIES, status=401)
    cloud.answer_post(EU_SIGN_IN, status=401)

    with pytest.raises(FGLairAuthenticationException):
        await client.async_get_device_properties(DSN)
    assert len(cloud.requests("GET", EU_PROPERTIES)) == 1


async def test_concurrent_refused_requests_share_one_login(
    client: FGLairApiClient, cloud: FakeCloud
) -> None:
    """Requests refused together wait for one login and use its token."""
    client._ACCESS_TOKEN_STR = "stored-token"
    cloud.respond_get(
        EU_PROPERTIES,
        lambda request: (
            {"payload": []}
            if request.headers["Authorization"] == f"auth_token {TOKEN}"
            else {"status": 401}
        ),
    )
    cloud.answer_post(EU_SIGN_IN, payload={"access_token": TOKEN})

    results = await asyncio.gather(
        *(client.async_get_device_properties(DSN) for _ in range(3))
    )

    assert results == [[], [], []]
    assert len(cloud.requests("POST", EU_SIGN_IN)) == 1
    tokens = [r.headers["Authorization"] for r in cloud.requests("GET", EU_PROPERTIES)]
    assert tokens.count("auth_token stored-token") == 3
    assert tokens.count(f"auth_token {TOKEN}") == 3


# --- login backoff ----------------------------------------------------------


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Control time.monotonic of the client: set clock[0] to move it."""
    now = [1000.0]
    monkeypatch.setattr(client_module.time, "monotonic", lambda: now[0])
    return now


async def test_failed_login_waits_before_the_next(
    client: FGLairApiClient,
    cloud: FakeCloud,
    clock: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """After a failed login no login for 2 minutes, then 4, 8 ... up to 30."""
    caplog.set_level(logging.INFO)
    cloud.answer_post(EU_SIGN_IN, status=401)
    with pytest.raises(FGLairAuthenticationException):
        await client.async_get_device_properties(DSN)
    assert "no new login for 120 seconds" in caplog.text

    # Within the wait: no login at all
    clock[0] += 119
    with pytest.raises(FGLairAuthenticationException, match="Login skipped"):
        await client.async_get_device_properties(DSN)
    assert len(cloud.requests("POST", EU_SIGN_IN)) == 1

    # After the wait: a new login, failing again, doubles the wait
    clock[0] += 2
    cloud.answer_post(EU_SIGN_IN, status=401)
    with pytest.raises(FGLairAuthenticationException):
        await client.async_get_device_properties(DSN)
    assert len(cloud.requests("POST", EU_SIGN_IN)) == 2
    assert client._login_throttle.backoff == 240

    # A successful login ends the waits
    clock[0] += 241
    cloud.answer_post(EU_SIGN_IN, payload={"access_token": TOKEN})
    cloud.answer_get(EU_PROPERTIES, payload=[])
    assert await client.async_get_device_properties(DSN) == []
    assert client._login_throttle.backoff == 0
    assert client._login_throttle.blocked_until == 0
    assert "FGLair login successful again" in caplog.text


def test_login_wait_doubles_up_to_30_minutes(clock: list[float]) -> None:
    """2, 4, 8, 16 minutes, then never more than 30."""
    throttle = LoginThrottle()
    waits = []
    for _ in range(7):
        throttle.failed()
        waits.append(throttle.backoff)

    assert waits == [120, 240, 480, 960, 1800, 1800, 1800]
    assert throttle.blocked_until == clock[0] + 1800


def test_success_without_a_wait_logs_nothing(
    clock: list[float], caplog: pytest.LogCaptureFixture
) -> None:
    """A login that succeeds as usual is not reported."""
    LoginThrottle().succeeded()

    assert not caplog.records


async def test_shared_throttle_survives_a_new_client(
    cloud: FakeCloud, token_file: Path, clock: list[float]
) -> None:
    """A new client with the same throttle does not log in during the wait.

    For example the client created at every retry of a setup.
    """
    throttle = LoginThrottle()
    session = cast(aiohttp.ClientSession, cloud)
    first = FGLairApiClient(
        "u", "p", "eu", str(token_file), session, login_throttle=throttle
    )
    cloud.answer_post(EU_SIGN_IN, status=401)
    with pytest.raises(FGLairAuthenticationException):
        await first.async_get_device_properties(DSN)

    clock[0] += 30
    second = FGLairApiClient(
        "u", "p", "eu", str(token_file), session, login_throttle=throttle
    )
    with pytest.raises(FGLairAuthenticationException, match="Login skipped"):
        await second.async_get_device_properties(DSN)
    assert len(cloud.requests("POST", EU_SIGN_IN)) == 1

    # A client with its own throttle is not affected
    other = FGLairApiClient("u", "p", "eu", str(token_file), session)
    cloud.answer_post(EU_SIGN_IN, payload={"access_token": TOKEN})
    cloud.answer_get(EU_PROPERTIES, payload=[])
    assert await other.async_get_device_properties(DSN) == []


async def test_shared_throttle_one_login_at_a_time(
    cloud: FakeCloud, token_file: Path
) -> None:
    """Clients sharing a throttle never log in at the same time."""
    throttle = LoginThrottle()
    session = cast(aiohttp.ClientSession, cloud)
    clients = [
        FGLairApiClient(
            "u", "p", "eu", str(token_file) + str(i), session, login_throttle=throttle
        )
        for i in range(2)
    ]
    running = 0
    overlapped = False

    def login_of(client: FGLairApiClient) -> AsyncMock:
        async def login() -> str:
            nonlocal running, overlapped
            running += 1
            overlapped |= running > 1
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            running -= 1
            client._ACCESS_TOKEN_STR = TOKEN
            return TOKEN

        return AsyncMock(side_effect=login)

    logins = [login_of(c) for c in clients]
    for c, login in zip(clients, logins, strict=True):
        c.async_authenticate = login

    await asyncio.gather(*(c._async_read_token() for c in clients))

    for login in logins:
        login.assert_awaited_once()
    assert not overlapped


async def test_token_refused_right_after_a_login(
    client: FGLairApiClient, cloud: FakeCloud, clock: list[float]
) -> None:
    """A token refused less than a minute after its login: no second login.

    The cloud is refusing logins anyway. After a minute a login is tried again.
    """
    cloud.answer_post(EU_SIGN_IN, payload={"access_token": TOKEN})
    cloud.answer_get(EU_PROPERTIES, status=401)
    with pytest.raises(FGLairAuthenticationException, match="less than a minute"):
        await client.async_get_device_properties(DSN)
    assert len(cloud.requests("POST", EU_SIGN_IN)) == 1

    clock[0] += 61
    cloud.answer_get(EU_PROPERTIES, status=401)
    cloud.answer_post(EU_SIGN_IN, payload={"access_token": "newer"})
    cloud.answer_get(EU_PROPERTIES, payload=[])
    assert await client.async_get_device_properties(DSN) == []
    assert len(cloud.requests("POST", EU_SIGN_IN)) == 2


async def test_stored_token_refused_at_start_logs_in(
    client: FGLairApiClient, cloud: FakeCloud, token_file: Path
) -> None:
    """A token read from the file was not given by a login of this client.

    When it is refused the client logs in, whatever time.monotonic() says
    (it can be under a minute right after the machine starts).
    """
    _store_token(token_file)
    with patch.object(client_module.time, "monotonic", return_value=5.0):
        cloud.answer_get(EU_PROPERTIES, status=401)
        cloud.answer_post(EU_SIGN_IN, payload={"access_token": TOKEN})
        cloud.answer_get(EU_PROPERTIES, payload=[])
        assert await client.async_get_device_properties(DSN) == []
    assert len(cloud.requests("POST", EU_SIGN_IN)) == 1


async def test_authenticate_is_not_throttled(
    client: FGLairApiClient, cloud: FakeCloud, clock: list[float]
) -> None:
    """async_authenticate always logs in, also during a wait (to check credentials)."""
    cloud.answer_post(EU_SIGN_IN, status=401)
    with pytest.raises(FGLairAuthenticationException):
        await client.async_get_device_properties(DSN)

    cloud.answer_post(EU_SIGN_IN, payload={"access_token": TOKEN})
    assert await client.async_authenticate() == TOKEN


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
    ("failure", "message"),
    [
        ({"exception": TimeoutError()}, "Timeout fetching"),
        ({"exception": aiohttp.ClientConnectionError()}, "Error fetching information"),
        ({"content_type": "text/html"}, "Error decoding JSON"),
        ({"status": 503}, "HTTP 503 from"),
    ],
    ids=["timeout", "connection", "not-json", "http-error"],
)
async def test_api_wrapper_failures(
    client: FGLairApiClient,
    cloud: FakeCloud,
    failure: dict[str, Any],
    message: str,
) -> None:
    """Every failure becomes an FGLairGeneralException that tells why."""
    cloud.answer_get(EU_DEVICES, **failure)

    with pytest.raises(FGLairGeneralException) as raised:
        await client.api_wrapper("get", EU_DEVICES)
    assert not isinstance(raised.value, FGLairAuthenticationException)
    assert message in str(raised.value)
    assert EU_DEVICES in str(raised.value)


@pytest.mark.parametrize("status", [401, 403])
async def test_api_wrapper_refused_token(
    client: FGLairApiClient, cloud: FakeCloud, status: int
) -> None:
    """A refused token raises FGLairAuthenticationException."""
    cloud.answer_get(EU_DEVICES, status=status)

    with pytest.raises(FGLairAuthenticationException, match=f"HTTP {status}"):
        await client.api_wrapper("get", EU_DEVICES)


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (KeyError("x"), "Error parsing information"),
        (TypeError("x"), "Error parsing information"),
        (RuntimeError("x"), "Unexpected error fetching"),
    ],
)
async def test_api_wrapper_unexpected_errors(error: Exception, message: str) -> None:
    """Unexpected errors become an FGLairGeneralException too."""
    session = MagicMock()
    session.get = MagicMock(side_effect=error)
    client = FGLairApiClient("u", "p", "eu", "t", session)

    with pytest.raises(FGLairGeneralException, match=message):
        await client.api_wrapper("get", EU_DEVICES)


async def test_failures_are_not_logged(
    client: FGLairApiClient,
    cloud: FakeCloud,
    token_file: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The library does not log failures: the caller decides how to report them."""
    _store_token(token_file)
    cloud.answer_get(EU_PROPERTIES, exception=TimeoutError())
    cloud.answer_get(EU_DEVICES, payload={"error": "Oops"})

    with pytest.raises(FGLairGeneralException):
        await client.async_get_device_properties(DSN)
    with pytest.raises(FGLairGeneralException, match="Oops"):
        await client.async_get_devices_dsn()
    assert not caplog.records


async def test_read_token_uses_authenticate(
    client: FGLairApiClient, token_file: Path
) -> None:
    """The login goes through async_authenticate, which callers may wrap."""
    client.async_authenticate = AsyncMock(return_value="wrapped")

    assert await client._async_read_token() == "wrapped"
    client.async_authenticate.assert_awaited_once()
