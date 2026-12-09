"""Talks to Tailscale's API, to make the auth key a touchscreen joins the admin's tailnet with (routes/devices.py).

Endpoints, checked against Tailscale's OAuth clients page (kb/1215) and its OpenAPI schema:
- POST https://api.tailscale.com/api/v2/oauth/token, a form with client_id and client_secret
  -> 200 {"access_token", "token_type": "Bearer", "expires_in": 3600, "scope"}. The token lasts an hour; one is asked
  for per key, since a key is made a few times a year.
- POST https://api.tailscale.com/api/v2/tailnet/-/keys (`-` is the tailnet the token belongs to), as Bearer, with
  {"capabilities": {"devices": {"create": {"reusable", "ephemeral", "preauthorized", "tags"}}}, "expirySeconds",
  "description"} -> 200 {"id", "key", ...}. The key is only ever in this answer. A description is at most 50 letters,
  digits, hyphens and spaces.

The OAuth client needs the scope `auth_keys` and owns the tag: a key made by an OAuth client must carry tags, and only
ones the client has. A tagged device's own key doesn't expire, so the touchscreen stays on the tailnet. A key that is
not `preauthorized` leaves its device waiting for the admin's approval where the tailnet asks for one (device
approval), which is the gate: until then it sends and receives nothing there.

The client secret, the access token and the key are secrets: the first two are only ever sent to Tailscale, the key
only to the touchscreen it was made for, and none is logged or put in an error message.
"""

import re
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

import requests

if TYPE_CHECKING:
    from collections.abc import Mapping

API = "https://api.tailscale.com/api/v2"
TIMEOUT = (3.05, 10)  # connect, read: a touchscreen's service waits on these
# How long a key can be used for. The touchscreen uses it at once, so this is short.
KEY_TTL_SECONDS = 600
# Tailscale's own limit on a key's description, and what it may not hold.
MAX_DESCRIPTION = 50
NOT_IN_A_DESCRIPTION = re.compile(r"[^0-9A-Za-z -]")


class TailscaleError(Exception):
    """Tailscale couldn't be reached, or answered something unexpected. The text is safe to log."""


class TailscaleNotConfiguredError(TailscaleError):
    """TAILSCALE_OAUTH_CLIENT_ID, TAILSCALE_OAUTH_CLIENT_SECRET or TAILSCALE_KIOSK_TAG isn't set."""


def description_for(device_id: str) -> str:
    """Return the description of a device's key, which names it in Tailscale's list of keys."""
    return NOT_IN_A_DESCRIPTION.sub("-", f"kiosk {device_id}")[:MAX_DESCRIPTION]


class TailscaleClient:
    """The two calls a key takes."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        tag: str,
        *,
        preauthorized: bool = False,
        session: requests.Session | None = None,
    ) -> None:
        """Make keys with an OAuth client, for devices tagged `tag` that are approved beforehand or not."""
        if not (client_id and client_secret and tag):
            msg = "Tailscale isn't configured"
            raise TailscaleNotConfiguredError(msg)
        self._client_id = client_id
        self._client_secret = client_secret
        self._tag = tag
        self._preauthorized = preauthorized
        self._session = session or requests.Session()

    def create_key(self, device_id: str) -> str:
        """Make a key that works once, for KEY_TTL_SECONDS, and return it."""
        token = self._field(
            "token",
            self._request(
                "POST", "/oauth/token", data={"client_id": self._client_id, "client_secret": self._client_secret}
            ),
            "access_token",
        )
        body = {
            "capabilities": {
                "devices": {
                    "create": {
                        "reusable": False,
                        "ephemeral": False,
                        "preauthorized": self._preauthorized,
                        "tags": [self._tag],
                    }
                }
            },
            "expirySeconds": KEY_TTL_SECONDS,
            "description": description_for(device_id),
        }
        return self._field("create key", self._request("POST", "/tailnet/-/keys", json=body, token=token), "key")

    def _request(
        self,
        method: str,
        path: str,
        *,
        data: Mapping[str, str] | None = None,
        json: Mapping[str, Any] | None = None,
        token: str | None = None,
    ) -> requests.Response:
        headers = {"Accept": "application/json"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        try:
            return self._session.request(
                method, API + path, data=data, json=json, headers=headers, timeout=TIMEOUT, allow_redirects=False
            )
        except requests.RequestException as error:
            # The type only: the text of a request error can quote the request, and nothing here needs more.
            msg = f"Tailscale {method} {path}: {type(error).__name__}"
            raise TailscaleError(msg) from None

    @staticmethod
    def _field(what: str, response: requests.Response, name: str) -> str:
        """Return the string `name` of a 200's JSON. An error names the status only: a body can quote a secret."""
        if response.status_code != HTTPStatus.OK:
            msg = f"Tailscale {what}: HTTP {response.status_code}"
            raise TailscaleError(msg)
        try:
            data = response.json()
        except ValueError:
            data = None
        value = data.get(name) if isinstance(data, dict) else None
        if not isinstance(value, str) or not value:
            msg = f"Tailscale {what}: no {name} in the answer"
            raise TailscaleError(msg)
        return value
