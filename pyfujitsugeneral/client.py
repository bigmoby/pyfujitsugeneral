"""Fujitsu General API Client."""

import asyncio
import json
import logging
import socket
import time
from typing import Any

import aiofiles
import aiohttp

from pyfujitsugeneral.exceptions import (
    FGLairAuthenticationException,
    FGLairGeneralException,
)
from pyfujitsugeneral.utils import isBlank

TIMEOUT = 10
HEADER_CONTENT_TYPE = "Content-Type"
HEADER_VALUE_CONTENT_TYPE = "application/json"
HEADER_AUTHORIZATION = "Authorization"

# HTTP statuses that mean the access token is no longer accepted
AUTHENTICATION_STATUSES = (401, 403)

# After a failed login no new login is tried for this long (seconds); the wait
# doubles after every failed login up to the maximum. The FGLair cloud answers
# many logins in a row with 401 and then stays locked for minutes.
LOGIN_BACKOFF_MIN = 120
LOGIN_BACKOFF_MAX = 1800

# A token refused within this time (seconds) after the login that gave it is
# not followed by another login: the cloud is refusing logins anyway.
LOGIN_REUSE = 60

_LOGGER: logging.Logger = logging.getLogger(__package__)


def api_headers(access_token: str | None = None) -> dict[str, str]:
    headers = {HEADER_CONTENT_TYPE: HEADER_VALUE_CONTENT_TYPE}
    if access_token:
        headers[HEADER_AUTHORIZATION] = "auth_token " + access_token
    return headers


class LoginThrottle:
    """The logins of one FGLair account: one at a time, a growing wait after failures.

    Every client has its own throttle unless one is given. Give the clients of
    the same account the same throttle (for example the client created at
    every retry of a setup) so that a new client does not log in again while
    the account has to wait.
    """

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self._backoff = 0.0
        self._blocked_until = 0.0

    @property
    def backoff(self) -> float:
        """Seconds to wait after the last failed login, 0 after a success."""
        return self._backoff

    @property
    def blocked_until(self) -> float:
        """time.monotonic() before which no login is tried, 0 if none."""
        return self._blocked_until

    def check(self) -> None:
        """Raise if no login may be tried now."""
        if time.monotonic() < self._blocked_until:
            raise FGLairAuthenticationException(
                "Login skipped: the last login failed, waiting before the next one"
            )

    def failed(self) -> None:
        """Wait before the next login: 2 minutes, then twice as long, up to 30."""
        self._backoff = min(
            LOGIN_BACKOFF_MAX, max(LOGIN_BACKOFF_MIN, self._backoff * 2)
        )
        self._blocked_until = time.monotonic() + self._backoff
        _LOGGER.warning(
            "FGLair login failed, no new login for %d seconds", self._backoff
        )

    def succeeded(self) -> None:
        """Logins are allowed again at once."""
        if self._backoff:
            _LOGGER.info("FGLair login successful again")
        self._backoff = 0.0
        self._blocked_until = 0.0


class FGLairApiClient:
    def __init__(
        self,
        username: str,
        password: str,
        region: str,
        tokenpath: str,
        session: aiohttp.ClientSession,
        *,
        login_throttle: LoginThrottle | None = None,
    ) -> None:
        """FGLairApiClient API Client.

        login_throttle: share it between the clients of the same account;
        without it the client has its own.
        """
        self._username = username
        self._password = password
        self._region = region
        self._tokenpath = tokenpath
        self._session = session

        if region == "eu":
            app_id = "FGLair-eu-id"
            app_secret = "FGLair-eu-gpFbVBRoiJ8E3QWJ-QRULLL3j3U"
            self._API_GET_ACCESS_TOKEN_URL = (
                "https://user-field-eu.aylanetworks.com/users/sign_in.json"
            )
            API_BASE_URL = "https://ads-field-eu.aylanetworks.com/apiv1/"
        elif region == "cn":
            app_id = "FGLairField-cn-id"
            app_secret = "FGLairField-cn-zezg7Y60YpAvy3HPwxvWLnd4Oh4"
            self._API_GET_ACCESS_TOKEN_URL = (
                "https://user-field.ayla.com.cn/users/sign_in.json"
            )
            API_BASE_URL = "https://ads-field.ayla.com.cn/apiv1/"
        else:
            app_id = "CJIOSP-id"
            app_secret = "CJIOSP-Vb8MQL_lFiYQ7DKjN0eCFXznKZE"
            self._API_GET_ACCESS_TOKEN_URL = (
                "https://user-field.aylanetworks.com/users/sign_in.json"
            )
            API_BASE_URL = "https://ads-field.aylanetworks.com/apiv1/"

        self._SIGNIN_BODY = json.dumps(
            {
                "user": {
                    "email": self._username,
                    "password": self._password,
                    "application": {
                        "app_id": app_id,
                        "app_secret": app_secret,
                    },
                }
            }
        )
        self._API_GET_PROPERTIES_URL = API_BASE_URL + "dsns/{DSN}/properties.json"
        self._API_SET_PROPERTIES_URL = (
            API_BASE_URL + "properties/{property}/datapoints.json"
        )
        self._API_GET_DEVICES_URL = API_BASE_URL + "devices.json"
        self._ACCESS_TOKEN_FILE = tokenpath
        # The access token in use: read from the token file once, then kept here
        self._ACCESS_TOKEN_STR: str | None = None
        self._login_throttle = login_throttle or LoginThrottle()
        # time.monotonic() of the last login of this client, None if none
        self._login_at: float | None = None

    @staticmethod
    def _api_error_message(response: Any) -> str | None:
        if not isinstance(response, dict):
            return None

        error = response.get("error")
        if not error:
            return None

        if isinstance(error, dict):
            code = error.get("code")
            message = error.get("message")
            if code and message:
                return f"{code} - {message}"
            if message:
                return str(message)
            if code:
                return str(code)

        return str(error)

    async def _async_read_token_file(self, access_token_file: str) -> str | None:
        """Return the access token stored in a token file, None if there is none."""
        try:
            async with aiofiles.open(access_token_file, encoding="utf-8") as f:
                content = json.loads(await f.read())
        except FileNotFoundError:
            return None
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exception:
            _LOGGER.warning(
                "Unable to read cached FGLair access token from %s - %s",
                access_token_file,
                exception,
            )
            return None

        if not isinstance(content, dict):
            return None
        access_token = content.get("access_token")
        return str(access_token) if access_token else None

    async def _async_read_token(self, access_token_file: str = "") -> str:
        """Return the access token: from memory, else the token file, else a login."""
        if isBlank(access_token_file):
            if self._ACCESS_TOKEN_STR:
                return self._ACCESS_TOKEN_STR
            access_token_file = self._ACCESS_TOKEN_FILE

        access_token = await self._async_read_token_file(access_token_file)
        if access_token_file != self._ACCESS_TOKEN_FILE:
            return access_token or await self._async_login()

        # Another request may have logged in while the file was being read:
        # its token is newer than the one in the file
        if self._ACCESS_TOKEN_STR:
            return self._ACCESS_TOKEN_STR
        if access_token:
            self._ACCESS_TOKEN_STR = access_token
            return access_token
        return await self._async_login()

    async def _async_login(self, rejected_token: str | None = None) -> str:
        """Log in, one login at a time, with a growing wait after failures.

        rejected_token is the token the cloud has just refused: if another
        request has already replaced it, the new token is used without a login.
        """
        throttle = self._login_throttle
        async with throttle.lock:
            current = self._ACCESS_TOKEN_STR
            if current and current != rejected_token:
                return current

            if (
                current
                and self._login_at is not None
                and time.monotonic() - self._login_at < LOGIN_REUSE
            ):
                raise FGLairAuthenticationException(
                    "Login skipped: the token of a login less than a minute old"
                    " was refused"
                )

            throttle.check()
            try:
                access_token = await self.async_authenticate()
            except FGLairGeneralException:
                throttle.failed()
                raise

            throttle.succeeded()
            return access_token

    async def _async_request(
        self,
        method: str,
        url: str,
        json_data: str = "",
        access_token: str | None = None,
    ) -> Any:
        """Send a request; log in again and retry once only if the token is refused."""
        if not access_token:
            access_token = await self._async_read_token()
        try:
            return await self.api_wrapper(
                method, url, json_data=json_data, access_token=access_token
            )
        except FGLairAuthenticationException:
            access_token = await self._async_login(rejected_token=access_token)
            return await self.api_wrapper(
                method, url, json_data=json_data, access_token=access_token
            )

    async def _async_get_devices(self, access_token: str | None = None) -> Any:
        response_json = await self._async_request(
            "get", self._API_GET_DEVICES_URL, access_token=access_token
        )

        if api_error := self._api_error_message(response_json):
            raise FGLairGeneralException(
                f"FGLair API returned an error while fetching devices: {api_error}"
            )

        if not isinstance(response_json, list):
            raise FGLairGeneralException(
                "Unexpected FGLair devices response type: "
                f"{type(response_json).__name__}"
            )

        return response_json

    async def async_get_devices_dsn(self) -> list[str]:
        devices = await self._async_get_devices()
        devices_dsn: list[str] = []

        for device in devices:
            try:
                dsn = device["device"]["dsn"]
            except (KeyError, TypeError) as exception:
                raise FGLairGeneralException(
                    f"Unexpected FGLair device entry while parsing DSN: {device}"
                ) from exception

            if not dsn:
                raise FGLairGeneralException(
                    f"FGLair device entry does not contain a DSN: {device}"
                )

            devices_dsn.append(str(dsn))

        return devices_dsn

    async def async_get_device_property(self, property_code: int) -> Any:
        return await self._async_request(
            "get", self._API_SET_PROPERTIES_URL.format(property=property_code)
        )

    async def async_get_device_properties(self, dsn: str) -> Any:
        return await self._async_request(
            "get", self._API_GET_PROPERTIES_URL.format(DSN=dsn)
        )

    async def async_set_device_property(self, property_code: int, value: Any) -> Any:
        return await self._async_request(
            "post",
            self._API_SET_PROPERTIES_URL.format(property=property_code),
            json_data=json.dumps({"datapoint": {"value": str(value)}}),
        )

    async def _async_check_token_validity(
        self, access_token: str | None = None
    ) -> bool:
        if not access_token:
            return False

        try:
            response = await self.api_wrapper(
                method="get",
                url=self._API_GET_DEVICES_URL,
                access_token=access_token,
            )
            if self._api_error_message(response):
                return False
            return isinstance(response, list)
        except FGLairGeneralException:
            return False

    async def async_authenticate(self) -> str:
        """Log in with the account and store the access token (memory and file).

        This always logs in: use it to check credentials. Requests log in by
        themselves when the cloud refuses the token, one login at a time.
        """
        response = await self.api_wrapper(
            "post",
            url=self._API_GET_ACCESS_TOKEN_URL,
            json_data=self._SIGNIN_BODY,
        )

        if api_error := self._api_error_message(response):
            raise FGLairAuthenticationException(
                f"FGLair authentication failed: {api_error}"
            )

        if not isinstance(response, dict):
            raise FGLairGeneralException(
                "Unexpected FGLair authentication response type: "
                f"{type(response).__name__}"
            )

        access_token = response.get("access_token")
        if not access_token:
            raise FGLairGeneralException(
                "FGLair authentication response did not include access_token"
            )

        self._ACCESS_TOKEN_STR = str(access_token)
        self._login_at = time.monotonic()
        try:
            async with aiofiles.open(
                self._ACCESS_TOKEN_FILE, mode="w", encoding="utf-8"
            ) as f:
                await f.write(json.dumps(response))
        except OSError as exception:
            # The token works from memory; only the next start needs a new login
            _LOGGER.warning(
                "Unable to store the FGLair access token in %s - %s",
                self._ACCESS_TOKEN_FILE,
                exception,
            )
        return str(access_token)

    async def api_wrapper(
        self,
        method: str,
        url: str,
        json_data: str = "",
        access_token: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        """Send one request and return its JSON answer.

        Every failure raises FGLairGeneralException with the reason; a refused
        token (HTTP 401 or 403) raises FGLairAuthenticationException. Failures
        are not logged here: the caller decides how to report them.
        """
        if not headers:
            headers = api_headers(access_token=access_token)

        try:
            async with asyncio.timeout(TIMEOUT):
                if method == "get":
                    request = self._session.get(url, headers=headers)
                elif method == "post":
                    request = self._session.post(url, headers=headers, data=json_data)
                else:
                    raise FGLairGeneralException(f"Unsupported method {method}")

                async with request as response:
                    response.raise_for_status()
                    return await response.json()

        except FGLairGeneralException:
            raise
        except TimeoutError as exception:
            raise FGLairGeneralException(f"Timeout fetching {url}") from exception
        except aiohttp.ContentTypeError as exception:
            raise FGLairGeneralException(
                f"Error decoding JSON from {url} - {exception}"
            ) from exception
        except aiohttp.ClientResponseError as exception:
            message = f"HTTP {exception.status} from {url}"
            if exception.status in AUTHENTICATION_STATUSES:
                raise FGLairAuthenticationException(message) from exception
            raise FGLairGeneralException(message) from exception
        except (KeyError, TypeError) as exception:
            raise FGLairGeneralException(
                f"Error parsing information from {url} - {exception}"
            ) from exception
        except (aiohttp.ClientError, socket.gaierror) as exception:
            raise FGLairGeneralException(
                f"Error fetching information from {url} - {exception}"
            ) from exception
        except Exception as exception:  # pylint: disable=broad-except
            raise FGLairGeneralException(
                f"Unexpected error fetching {url} - {exception}"
            ) from exception
