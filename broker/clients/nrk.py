"""NRK (radio.nrk.no): an owner's NRK session, and the psapi calls a touchscreen's Podcasts tab makes with it.

NRK has no sign-in for other apps, so sign_in() signs in exactly as radio.nrk.no's web login does: radio.nrk.no's
login sends the browser to innlogging.nrk.no's OpenID Connect authorize, which asks how to hash the password
(getHashingInstructions, scrypt), takes the email and password (logginn), and hands back to radio.nrk.no, whose own
session (the `nrk.login` cookie) then gives out access tokens (auth/session/tokenforsub). What's kept is a Session:
the cookie, the token, its expiry and NRK's id for the person (`sub`); renew() swaps the cookie for a new token.
nrk-psapi (MIT) does the same, asynchronously: this is the same flow in requests, with no more of it than is needed.

The psapi (psapi.nrk.no) calls: the catalogue's shows, episodes, playback manifests and search need no login; the
owner's favourites and listening progress (radio/userdata/<sub>/...) take the token as a bearer.

Nothing here logs, and no error's message holds the email, password, cookie, token or anything NRK said: only which
step failed and its status.
"""

import hashlib
import time
from dataclasses import dataclass
from http import HTTPStatus
from http.cookiejar import Cookie
from typing import Any
from urllib.parse import parse_qsl, quote, quote_plus, urlsplit

import requests

LOGIN_BASE = "https://radio.nrk.no"
AUTH_BASE = "https://innlogging.nrk.no"
PSAPI_BASE = "https://psapi.nrk.no"
# Where radio.nrk.no's login returns to, and its web client's id at innlogging.nrk.no.
RETURN_URL = "https://radio.nrk.no/mittinnhold"
CLIENT_ID = "radio.nrk.no.web"
SESSION_COOKIE = "nrk.login"
# NRK's login is a browser's: it's asked as one.
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
# The psapi version radio.nrk.no asks for.
PSAPI_ACCEPT = "application/json;api-version=3.5"
TIMEOUT = 15
# scrypt's memory, at most: NRK's recipe (cscrypt:17:8:1:32) needs 128 MiB, which hashlib's default refuses.
SCRYPT_MAX_MEMORY = 512 * 1024 * 1024
# A recipe's parts: cscrypt, log2 N, r, p and the hash's length.
RECIPE_PARTS = 5


class NrkError(Exception):
    """NRK couldn't be asked, or answered something unexpected. The message never holds anything personal."""


class SignInRefusedError(NrkError):
    """NRK refused the email and password."""


class SessionRefusedError(NrkError):
    """NRK refused the session or its token: the person is signed out, and has to sign in again."""


class NotFoundError(NrkError):
    """NRK has no such thing (a 404)."""


@dataclass(frozen=True)
class Session:
    """What a sign-in leaves: radio.nrk.no's session cookie, an access token, when it expires and the person's sub."""

    cookie: str
    access_token: str
    expires_at: float
    user_id: str


def _http() -> requests.Session:
    http = requests.Session()
    http.headers["User-Agent"] = USER_AGENT
    return http


def _send(http: requests.Session, method: str, url: str, step: str, **kwargs: Any) -> requests.Response:  # noqa: ANN401 -- requests' own keywords
    try:
        return http.request(method, url, timeout=TIMEOUT, **kwargs)
    except requests.RequestException as error:
        # The error's type only: its text can quote the request.
        msg = f"Couldn't reach NRK for {step} ({type(error).__name__})"
        raise NrkError(msg) from None


def _check(response: requests.Response, step: str) -> requests.Response:
    """Return a 2xx `response`; raise the error its status means otherwise."""
    if response.status_code in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}:
        msg = f"NRK refused {step} ({response.status_code})"
        raise SessionRefusedError(msg)
    if response.status_code == HTTPStatus.NOT_FOUND:
        msg = f"NRK has nothing for {step}"
        raise NotFoundError(msg)
    if not 200 <= response.status_code < 300:  # noqa: PLR2004 -- the 2xx range
        msg = f"NRK answered {step} with {response.status_code}"
        raise NrkError(msg)
    return response


def _json(response: requests.Response, step: str) -> Any:  # noqa: ANN401 -- NRK's JSON
    try:
        return response.json()
    except ValueError:
        msg = f"NRK's answer to {step} wasn't JSON"
        raise NrkError(msg) from None


def hash_password(password: str, recipe: dict[str, Any]) -> str:
    """Return the password hashed as NRK's recipe says (its `algorithm`, cscrypt:<log2 N>:<r>:<p>:<length>, and salt).

    As innlogging.nrk.no's page hashes it: scrypt of the password with the salt as it's written, in hex.
    """
    algorithm, salt = recipe.get("algorithm"), recipe.get("salt")
    parts = algorithm.split(":") if isinstance(algorithm, str) else []
    well_formed = len(parts) == RECIPE_PARTS and parts[0] == "cscrypt" and all(p.isdigit() for p in parts[1:])
    if not well_formed or not isinstance(salt, str):
        msg = "NRK asked for a password hash it doesn't usually"
        raise NrkError(msg)
    log_n, r, p, length = (int(part) for part in parts[1:])
    return hashlib.scrypt(
        password.encode(), salt=salt.encode(), n=1 << log_n, r=r, p=p, dklen=length, maxmem=SCRYPT_MAX_MEMORY
    ).hex()


def sign_in(email: str, password: str) -> Session:
    """Sign in to NRK as radio.nrk.no does, and return the session it leaves. The password isn't kept.

    Raises SignInRefusedError when NRK refuses the email and password, and NrkError when it can't be asked or answers
    something unexpected.
    """
    http = _http()
    # radio.nrk.no's login, which redirects to innlogging.nrk.no's authorize and from there to its login page. The
    # authorize request's query (the last redirect's: the client, redirect URI, state and PKCE challenge) is what its
    # callback takes once the password is in.
    start = _check(
        _send(http, "GET", f"{LOGIN_BASE}/auth/web/login", "the login", params={"returnUrl": RETURN_URL}), "the login"
    )
    authorize = start.history[-1].url if start.history else start.url
    query = parse_qsl(urlsplit(authorize).query, keep_blank_values=True)
    if not query:
        msg = "NRK's login didn't redirect to its sign-in"
        raise NrkError(msg)
    instructions = _json(
        _check(
            _send(http, "POST", f"{AUTH_BASE}/getHashingInstructions", "the hashing", json={"email": email}),
            "the hashing",
        ),
        "the hashing",
    )
    recipe = instructions.get("current") if isinstance(instructions, dict) else None
    if not isinstance(recipe, dict):
        msg = "NRK's hashing instructions had no recipe"
        raise NrkError(msg)
    body = {
        "username": email,
        "password": password,
        "hashedPassword": {"current": {"recipe": recipe, "hash": hash_password(password, recipe)}, "next": None},
        "clientId": CLIENT_ID,
        "addUser": False,
    }
    # NRK's parameter is the exit URL already encoded, which the query's own encoding then encodes again.
    exit_url = {"encodedExitUrl": quote_plus(RETURN_URL)}
    login = _send(http, "POST", f"{AUTH_BASE}/logginn", "the sign-in", params=exit_url, json=body)
    if login.status_code in {HTTPStatus.BAD_REQUEST, HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}:
        msg = f"NRK refused the email and password ({login.status_code})"
        raise SignInRefusedError(msg)
    _check(login, "the sign-in")
    _check(
        _send(http, "GET", f"{AUTH_BASE}/connect/authorize/callback", "the callback", params=query), "the callback"
    )
    try:
        return _token_for_sub(http)
    except SessionRefusedError as error:
        msg = "NRK signed in but gave no session"
        raise NrkError(msg) from error


def renew(cookie: str) -> Session:
    """Swap radio.nrk.no's session cookie for a new access token, as radio.nrk.no does before its token expires.

    The Session has the cookie as NRK last set it. Raises SessionRefusedError when NRK refuses the session (signed
    out), and NrkError when it can't be asked or answers something unexpected.
    """
    http = _http()
    http.cookies.set(SESSION_COOKIE, cookie, domain="radio.nrk.no", path="/")
    return _token_for_sub(http)


def _token_for_sub(http: requests.Session) -> Session:
    """Ask radio.nrk.no's session for an access token for the person signed in (`_`), as its pages do."""
    _check(_send(http, "POST", f"{LOGIN_BASE}/auth/csrf_init", "the session"), "the session")
    _check(_send(http, "GET", f"{LOGIN_BASE}/auth/contextinfo", "the session"), "the session")
    response = _check(_send(http, "POST", f"{LOGIN_BASE}/auth/session/tokenforsub/_", "the token"), "the token")
    answer = _json(response, "the token")
    session = answer.get("session") if isinstance(answer, dict) else None
    if not isinstance(session, dict) or answer.get("state") not in {None, "LoggedIn"}:
        msg = "NRK's session isn't signed in"
        raise SessionRefusedError(msg)
    user = session.get("user")
    token = session.get("accessToken")
    user_id = user.get("sub") if isinstance(user, dict) else None
    expiry = session.get("serverEpochExpiry")
    if not isinstance(expiry, int | float) or isinstance(expiry, bool):
        expires_in = session.get("expiresIn")
        expiry = None
        if isinstance(expires_in, int | float) and not isinstance(expires_in, bool):
            expiry = time.time() + expires_in
    # The one this answer set, else the one the session had (the jar can hold it for radio.nrk.no and .radio.nrk.no).
    jar = [c.value for c in http.cookies if isinstance(c, Cookie) and c.name == SESSION_COOKIE and c.value]
    cookie = response.cookies.get(SESSION_COOKIE) or (jar[-1] if jar else None)
    if not (isinstance(token, str) and token and isinstance(user_id, str) and user_id and expiry and cookie):
        msg = "NRK's token answer is missing a part"
        raise NrkError(msg)
    return Session(cookie=cookie, access_token=token, expires_at=float(expiry), user_id=user_id)


# The psapi.


def _psapi(  # noqa: PLR0913 -- the request's parts
    method: str,
    path: str,
    step: str,
    *,
    token: str | None = None,
    params: dict[str, Any] | None = None,
    json: Any = None,  # noqa: ANN401 -- a JSON body
) -> requests.Response:
    headers = {"Accept": PSAPI_ACCEPT, "User-Agent": USER_AGENT}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    try:
        response = requests.request(
            method, f"{PSAPI_BASE}{path}", params=params, json=json, headers=headers, timeout=TIMEOUT
        )
    except requests.RequestException as error:
        msg = f"Couldn't reach NRK for {step} ({type(error).__name__})"
        raise NrkError(msg) from None
    return _check(response, step)


def _segment(value: str) -> str:
    """Return a path segment, escaped: ids come from NRK and the device, and never make a path of their own."""
    return quote(value, safe="")


def favourites(token: str, user_id: str) -> Any:  # noqa: ANN401 -- NRK's JSON
    """Return the person's favourites as NRK answers them (radio.nrk.no's "Mitt innhold"), those they marked."""
    path = f"/radio/userdata/{_segment(user_id)}/favourites"
    params = {"favouriteType": "manual", "sortOrder": "descending", "pageSize": 50}
    return _json(_psapi("GET", path, "the favourites", token=token, params=params), "the favourites")


def podcast(podcast_id: str) -> dict[str, Any]:
    """Return the catalogue's show (radio/catalog/podcast/<id>). NotFoundError for none."""
    answer = _json(_psapi("GET", f"/radio/catalog/podcast/{_segment(podcast_id)}", "a show"), "a show")
    return answer if isinstance(answer, dict) else {}


def episodes(podcast_id: str, page_size: int) -> dict[str, Any]:
    """Return the show's newest `page_size` episodes, newest first, as the catalogue answers them."""
    path = f"/radio/catalog/podcast/{_segment(podcast_id)}/episodes"
    answer = _json(_psapi("GET", path, "a show's episodes", params={"pageSize": page_size, "sort": "desc"}), "episodes")
    return answer if isinstance(answer, dict) else {}


def progresses(token: str, user_id: str, href: str) -> Any:  # noqa: ANN401 -- NRK's JSON
    """Return the person's progress on a page of episodes: the `progresses` link that page has, for their id."""
    path = href.replace("{userId}", _segment(user_id))
    if not path.startswith("/radio/userdata/"):
        msg = "a progresses link that isn't the person's userdata"
        raise NrkError(msg)
    return _json(_psapi("GET", path, "the progresses", token=token), "the progresses")


def _progress_path(user_id: str, podcast_id: str, episode_id: str) -> str:
    # NRK's id for it is "<show>|<episode>", the bar escaped.
    return f"/radio/userdata/{_segment(user_id)}/progress/podcastepisode/{_segment(f'{podcast_id}|{episode_id}')}"


def episode_progress(token: str, user_id: str, podcast_id: str, episode_id: str) -> Any:  # noqa: ANN401 -- NRK's JSON
    """Return the person's progress on one episode as NRK answers it; None when they haven't started it (a 404)."""
    try:
        response = _psapi("GET", _progress_path(user_id, podcast_id, episode_id), "the progress", token=token)
    except NotFoundError:
        return None
    if response.status_code == HTTPStatus.NO_CONTENT or not response.content:
        return None
    return _json(response, "the progress")


def put_progress(token: str, user_id: str, podcast_id: str, episode_id: str, position: str) -> None:
    """Save where the person is in an episode (an ISO 8601 duration, PT57M7S), as radio.nrk.no does while it plays."""
    body = {"position": position, "startPlaybackPosition": position}
    _psapi("PUT", _progress_path(user_id, podcast_id, episode_id), "the progress", token=token, json=body)


def manifest(episode_id: str) -> dict[str, Any]:
    """Return an episode's playback manifest (playback/manifest/podcast/<id>). NotFoundError for none."""
    answer = _json(_psapi("GET", f"/playback/manifest/podcast/{_segment(episode_id)}", "the manifest"), "the manifest")
    return answer if isinstance(answer, dict) else {}


def search(query: str) -> dict[str, Any]:
    """Return NRK's search for `query`, podcasts only, as radio.nrk.no's search answers it."""
    params = {"q": query, "type": "podcast", "take": 20, "skip": 0, "page": 1}
    answer = _json(_psapi("GET", "/radio/search/search", "the search", params=params), "the search")
    return answer if isinstance(answer, dict) else {}
