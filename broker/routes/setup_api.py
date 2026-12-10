"""The phone wizard's API: what a touchscreen's setup does from its owner's phone (/device/<id>/setup/api/...).

The wizard is the-max-mix's single page, served here at /wizard/<tag>/ (services/wizard_bundles.py), so its calls come
from this site with the owner's login. It reads where the setup stands from GET /api/devices/setup?device_id=
(routes/devices.py) and acts through these, each at the step it belongs to (services/touchscreen_setup.py):

- `spotify`: where to send the phone to sign the touchscreen's first person in to Spotify.
- `soloist-key`: that person's Soloist API key, saved against the code the touchscreen asked for. The phone never
  sees the code, and the key is never logged or shown again.
- `location/...`: where the touchscreen is. The postcodes nearest the phone (`near`), the stations and bus stops near
  a postcode (`postcode`), the save (`save`) and the skip. In the US a postcode is a ZIP code (`us`).

JSON in and out. Every route is for a touchscreen of the signed-in person's (404 otherwise), and nothing keeps an
answer (no-store). The POSTs take only JSON sent by this site's own pages (api_docs.posted_as_json_from_here), so
another site's form can't act for someone signed in. A position is posted, never part of an address, and neither it
nor a postcode is logged.
"""

import functools
import math
import re
from typing import TYPE_CHECKING, Any, Literal

from flask import Blueprint, Response, g, jsonify, url_for
from pydantic import BaseModel

from broker.api_docs import NOT_JSON, ErrorBody, parsed_json, posted_as_json_from_here, spec
from broker.api_docs import Response as Schemas
from broker.auth import View, require_paired_user
from broker.clients import lametro, mta, postcodes_io, weather
from broker.db import db
from broker.models import Device, DeviceConfig
from broker.routes.location import MAX_LATITUDE, MAX_LONGITUDE, _postcodes_near
from broker.routes.pages import _contract_errors, _publish_saved
from broker.routes.place_search import _same_place
from broker.services import config_sections, geoip, setup_location, soloist, spotify_sign_in, touchscreen_setup
from broker.services.postcodes import normalize_postcode, postcode_country

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

bp = Blueprint("setup_api", __name__, url_prefix="/device/<device_id>/setup/api")

# TfL's lines' colours, as the touchscreen draws them: (background, text) by the line's name in lower case.
OVERGROUND = ("#ee7c0e", "#ffffff")
LINE_COLOURS = {
    "bakerloo": ("#a45a2a", "#ffffff"),
    "central": ("#e32017", "#ffffff"),
    "circle": ("#ffd300", "#000000"),
    "district": ("#00782a", "#ffffff"),
    "dlr": ("#00a4a7", "#ffffff"),
    "elizabeth line": ("#6950a1", "#ffffff"),
    "hammersmith & city": ("#f3a9bb", "#000000"),
    "jubilee": ("#a0a5a9", "#000000"),
    "liberty": OVERGROUND,
    "lioness": OVERGROUND,
    "metropolitan": ("#9b0056", "#ffffff"),
    "mildmay": OVERGROUND,
    "northern": ("#111111", "#ffffff"),
    "piccadilly": ("#003688", "#ffffff"),
    "suffragette": OVERGROUND,
    "victoria": ("#0098d4", "#ffffff"),
    "waterloo & city": ("#95cdba", "#000000"),
    "weaver": OVERGROUND,
    "windrush": OVERGROUND,
}
FALLBACK_LINE_COLOURS = ("#3a4252", "#ffffff")
# A station's name without what every station's has.
_STATION_SUFFIX = re.compile(r" (Underground|DLR|Rail) Station$")
_SHORT_COLOUR = re.compile(r"^#([0-9a-f])([0-9a-f])([0-9a-f])$")
KILOMETRE = 1000


class Nothing(BaseModel):
    """A body with nothing to say: {}."""


class SoloistKeyBody(BaseModel):
    """The person's Soloist API key, as pasted."""

    api_key: str = ""


class PositionBody(BaseModel):
    """A position as the phone's browser found its own, and how sure it is (metres). Checked by the view."""

    latitude: Any = None
    longitude: Any = None
    accuracy: Any = None


class PostcodeBody(BaseModel):
    """A postcode or ZIP code, picked or typed."""

    postcode: str = ""


class SaveBody(BaseModel):
    """Where the touchscreen is: the postcode, its position (for the weather's place) and the stops ticked."""

    postcode: str = ""
    latitude: Any = None
    longitude: Any = None
    stop_ids: list[str] = []


class SpotifyTarget(BaseModel):
    """Where the phone goes to sign in to Spotify; null while there is nothing to go to yet."""

    url: str | None


class Located(BaseModel):
    """Whether the touchscreen seems to be in the US, where a postcode is a ZIP code."""

    us: bool


class NearPostcodes(Located):
    """The postcodes nearest the phone: the best guess first, the rest in alphabetical order. None when none is near."""

    postcodes: list[str]


class Saved(BaseModel):
    """What a save set: the postcode, the weather's place if one was found, and how many stops."""

    postcode: str
    place: str | None
    stop_count: int


class SavedAnswer(BaseModel):
    """The location is saved, and the step done."""

    saved: Saved


class PlaceAnswer(BaseModel):
    """A postcode as found: its canonical form and where it is."""

    postcode: str
    latitude: float
    longitude: float


class Line(BaseModel):
    """One of a station's lines, in its colours."""

    name: str
    background: str
    text: str


class Station(BaseModel):
    """A station to tick. `bullets`: its lines are drawn as round bullets (New York's, Los Angeles's)."""

    id: str
    name: str
    distance: str
    bullets: bool
    lines: list[Line]


class BusStop(BaseModel):
    """A bus stop to tick: its first routes, the rest counted. `plain`: not in London's bus red."""

    id: str
    name: str
    letter: str
    plain: bool
    distance: str
    routes: list[str]
    more_routes: int


class PostcodeAnswer(BaseModel):
    """The stops near a postcode to pick from (`saved` null), or, with none near, that it is saved already."""

    saved: Saved | None
    us: bool | None = None
    place: PlaceAnswer | None = None
    subway: bool | None = None
    lametro: bool | None = None
    stations: list[Station] | None = None
    bus_stops: list[BusStop] | None = None


class WizardError(BaseModel):
    """Why not, as a word the wizard knows; `us` where it words a postcode's error."""

    error: Literal["not_at_step", "invalid", "spent", "no_position", "not_a_postcode", "unknown", "unavailable"]
    us: bool | None = None


@bp.after_request
def _keep_nothing(response: Response) -> Response:
    # Where someone lives, and where their setup stands right now.
    response.headers["Cache-Control"] = "no-store"
    return response


def _own_post(view: View) -> View:
    """Let a POST through only as JSON from this site's own pages (see the module's docstring): a 400 otherwise."""

    @functools.wraps(view)
    def wrapped(*args: object, **kwargs: object) -> ResponseReturnValue:
        if not posted_as_json_from_here():
            return jsonify(error=NOT_JSON), 400
        return view(*args, **kwargs)

    return wrapped


def _at_location(view: View) -> View:
    """Let the view run only while the touchscreen's setup is at the location step: a 409 otherwise."""

    @functools.wraps(view)
    def wrapped(*args: object, **kwargs: object) -> ResponseReturnValue:
        if _step() != "location":
            return _error("not_at_step", 409)
        return view(*args, **kwargs)

    return wrapped


def _step() -> str | None:
    """Return the step the touchscreen's setup is at; None for one that has reported nothing of it."""
    device = db.session.get_one(Device, g.device_id)
    return touchscreen_setup.step_of(device) if device.setup is not None else None


def _error(error: str, status: int, **more: bool) -> ResponseReturnValue:
    return {"error": error, **more}, status


@bp.post("/spotify")
@require_paired_user
@_own_post
@spec.validate(json=Nothing, resp=Schemas(HTTP_200=SpotifyTarget, HTTP_400=ErrorBody, HTTP_409=WizardError))
def spotify() -> ResponseReturnValue:
    """Answer where the phone goes to sign the touchscreen's first person in to Spotify.

    The sign-in still open if there is one, else a new one from the challenge the touchscreen reported. `url` is null
    while there is nothing to go to: the touchscreen has reported no challenge yet, or the phone is just back from
    Spotify and the touchscreen is catching up. 409 `not_at_step` anywhere but at the `spotify` step.
    """
    if _step() != "spotify":
        return _error("not_at_step", 409)
    device = db.session.get_one(Device, g.device_id)
    sign_in = touchscreen_setup.sign_in_for_phone(device, spotify_sign_in.callback_uri())
    return {"url": url_for("spotify_sign_in_page.start", id=sign_in) if sign_in is not None else None}


@bp.post("/soloist-key")
@require_paired_user
@_own_post
@spec.validate(
    json=SoloistKeyBody, resp=Schemas(HTTP_204=None, HTTP_400=ErrorBody, HTTP_409=WizardError, HTTP_422=WizardError)
)
def soloist_key() -> ResponseReturnValue:
    """Save the Soloist API key of the person the touchscreen last asked for one for.

    Against the code the touchscreen asked for, which the phone never sees. 204 once saved; 422 `invalid` for an
    empty or overlong key, the code unspent; 409 `spent` with no code open (the touchscreen asks for another).
    """
    key = parsed_json(SoloistKeyBody).api_key.strip()
    code = touchscreen_setup.open_code(g.device_id)
    if code is None:
        return _error("spent", 409)
    if not key or len(key) > soloist.MAX_KEY:
        return _error("invalid", 422)
    if soloist.save(code, key) is None:
        return _error("spent", 409)
    return "", 204


@bp.get("/location")
@require_paired_user
@_at_location
@spec.validate(resp=Schemas(HTTP_200=Located, HTTP_409=WizardError))
def location() -> ResponseReturnValue:
    """Answer whether the touchscreen seems to be in the US, by its weather's place: how the step words a postcode."""
    return {"us": _in_us()}


@bp.post("/location/near")
@require_paired_user
@_own_post
@_at_location
@spec.validate(
    json=PositionBody,
    resp=Schemas(HTTP_200=NearPostcodes, HTTP_400=ErrorBody, HTTP_409=WizardError, HTTP_422=WizardError),
)
def near() -> ResponseReturnValue:
    """Answer the postcodes nearest the position the phone found for itself.

    The nearest as the best guess, the rest in alphabetical order. None with no postcode near (outside the UK and
    the US, say) or with postcodes.io not answering: the owner types theirs. 422 `no_position` for a position that
    isn't one.
    """
    body = parsed_json(PositionBody)
    position = _position(body.latitude, body.longitude)
    if position is None:
        return _error("no_position", 422)
    accuracy = _number(body.accuracy) or 0
    try:
        found = _postcodes_near(*position, max(accuracy, 0))
    except postcodes_io.PostcodesUnavailableError:
        found = []
    if not found:
        return {"us": _in_us(), "postcodes": []}
    return {
        "us": found[0].get("country") == "US",
        "postcodes": [found[0]["postcode"], *sorted(postcode["postcode"] for postcode in found[1:])],
    }


@bp.post("/location/postcode")
@require_paired_user
@_own_post
@_at_location
@spec.validate(
    json=PostcodeBody,
    resp=Schemas(HTTP_200=PostcodeAnswer, HTTP_400=ErrorBody, HTTP_409=WizardError, HTTP_422=WizardError),
)
def postcode() -> ResponseReturnValue:
    """Take the postcode picked or typed, and answer the stops near it; with none near, save it and end the step.

    422 `not_a_postcode` for what isn't a UK or Norwegian postcode or a US ZIP code, `unknown` for one its source
    doesn't know and `unavailable` when it couldn't be asked, each with `us` for how to word it.
    """
    typed = parsed_json(PostcodeBody).postcode.strip()
    try:
        place = setup_location.find_postcode(typed)
    except setup_location.NotAPostcodeError:
        return _error("not_a_postcode", 422, us=_in_us(typed))
    except setup_location.LookupUnavailableError:
        return _error("unavailable", 422, us=_in_us(typed))
    if place is None:
        return _error("unknown", 422, us=_in_us(typed))
    stations, bus_stops = setup_location.stops_near(place.latitude, place.longitude)
    if not stations and not bus_stops:
        return _save(place.postcode, (place.latitude, place.longitude), [])
    return {
        "saved": None,
        "us": _in_us(place.postcode),
        "place": {"postcode": place.postcode, "latitude": place.latitude, "longitude": place.longitude},
        # New York's: its subway's stations, never a bus stop (stops.near).
        "subway": any(stop.get("source") == "mta" for stop in stations),
        # Los Angeles's: LA Metro's, whose terms ask for Metro to be credited as the data's source.
        "lametro": any(stop.get("source") == "lametro" for stop in stations + bus_stops),
        "stations": [_station(stop) for stop in stations],
        "bus_stops": [_bus_stop(stop) for stop in bus_stops],
    }


@bp.post("/location/save")
@require_paired_user
@_own_post
@_at_location
@spec.validate(
    json=SaveBody, resp=Schemas(HTTP_200=SavedAnswer, HTTP_400=ErrorBody, HTTP_409=WizardError, HTTP_422=WizardError)
)
def save() -> ResponseReturnValue:
    """Save the postcode, the weather's place at its position and the stops ticked, which ends the step.

    422 `not_a_postcode` for a postcode that isn't one, `unavailable` when it can't be checked or saved just now.
    """
    body = parsed_json(SaveBody)
    return _save(body.postcode, _position(body.latitude, body.longitude), body.stop_ids)


@bp.post("/location/skip")
@require_paired_user
@_own_post
@spec.validate(json=Nothing, resp=Schemas(HTTP_204=None, HTTP_400=ErrorBody))
def skip() -> ResponseReturnValue:
    """Leave where the touchscreen is for later, in its settings, and go on with its setup."""
    touchscreen_setup.location_done(g.device_id)
    return "", 204


def _save(postcode: str, position: tuple[float, float] | None, stop_ids: list[str]) -> ResponseReturnValue:
    """Save where the touchscreen is and end the step, answering what was set; or why it can't be saved."""
    config = db.session.get_one(DeviceConfig, g.device_id)
    # The weather is the town's at the postcode's position. Not found, or not to be had just now, it stays as it was.
    place = _weather_place(*position) if position is not None else None
    try:
        # Refused, it isn't a postcode after all.
        problem = "not_a_postcode" if setup_location.save(config, postcode, place, stop_ids) is not None else None
    except config_sections.SectionUnavailableError:
        problem = "unavailable"
    if problem is None and _contract_errors(config):
        problem = "unavailable"
    if problem is not None:
        db.session.rollback()
        return _error(problem, 422)
    saved_postcode, saved_stops = config.postcode, len(stop_ids[: setup_location.MOST_STOPS])
    db.session.commit()
    _publish_saved(g.device_id, turned=False)
    touchscreen_setup.location_done(g.device_id)
    return {"saved": {"postcode": saved_postcode, "place": place["name"] if place else None, "stop_count": saved_stops}}


def _in_us(typed: str = "") -> bool:
    """Whether the place is in the US, by what is known so far: a ZIP-shaped `typed`, else the screen's weather place.

    Anything else typed (a UK or Norwegian postcode, or something that isn't one) says it isn't.
    """
    if typed.strip():
        return postcode_country(normalize_postcode(typed) or "") == "US"
    config = db.session.get(DeviceConfig, g.device_id)
    return config is not None and config.weather_country_code == "US"


def _weather_place(latitude: float, longitude: float) -> dict[str, Any] | None:
    """Return the town or city at a position as Open-Meteo has it, for the weather; None with none, or no answer."""
    located = geoip.place_near(latitude, longitude)
    if located is None:
        return None
    try:
        places = weather.search_places(located.name)
    except weather.GeocodingUnavailableError:
        return None
    return _same_place(places, located)


def _number(value: object) -> float | None:
    """Return a JSON number as a float; None for anything else (a string, true, null) and for what isn't finite."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _position(latitude: object, longitude: object) -> tuple[float, float] | None:
    """Return a posted latitude and longitude as a position, or None if they aren't one."""
    lat, lon = _number(latitude), _number(longitude)
    if lat is None or lon is None or abs(lat) > MAX_LATITUDE or abs(lon) > MAX_LONGITUDE:
        return None
    return lat, lon


def _distance(metres: float) -> str:
    """Return a distance as the stops show it: "140 m", or "1.2 km" from a kilometre on."""
    if metres >= KILOMETRE:
        return f"{metres / KILOMETRE:.1f} km"
    return f"{round(metres / 10) * 10} m"


def _station(stop: dict[str, Any]) -> dict[str, Any]:
    """Return what a station's card shows: its name without "Underground Station", its lines in their colours.

    A Tube station's in TfL's, a New York subway station's bullets in the MTA's (its routes' GTFS colours), an LA
    Metro Rail station's letters in Metro's, in circles as Metro draws them too.
    """
    source = stop.get("source")
    name = _STATION_SUFFIX.sub("", stop["name"])
    return {
        "id": stop["id"],
        # Every Metro Rail station's name ends in it ("7th Street / Metro Center Station").
        "name": name.removesuffix(" Station") if source == "lametro" else name,
        "distance": _distance(stop["distance"]),
        "bullets": source in {"mta", "lametro"},
        "lines": [_line(source, line) for line in stop.get("lines", [])],
    }


def _line(source: str | None, line: str) -> dict[str, str]:
    """Return a station's line in its colours, as its source paints them: each "#rrggbb"."""
    if source == "mta":
        background, text = mta.line_colours(line)
    elif source == "lametro":
        background, text = lametro.line_colours(line)
    else:
        background, text = LINE_COLOURS.get(line.lower(), FALLBACK_LINE_COLOURS)
    return {"name": line, "background": _six_digits(background), "text": _six_digits(text)}


def _six_digits(colour: str) -> str:
    """Return a hex colour in lower case with six digits ("#fff" is "#ffffff")."""
    return _SHORT_COLOUR.sub(r"#\1\1\2\2\3\3", colour.lower())


def _bus_stop(stop: dict[str, Any]) -> dict[str, Any]:
    """Return what a bus stop's card shows: its name and letter, and its first routes with the rest counted."""
    routes = stop.get("lines", [])
    return {
        "id": stop["id"],
        "name": stop["name"],
        "letter": stop.get("letter", ""),
        # Plain, not in London's bus red: LA Metro's lines, and the way its buses go ("SB") for a letter.
        "plain": stop.get("source") == "lametro",
        "distance": _distance(stop["distance"]),
        "routes": routes[: setup_location.MOST_ROUTES],
        "more_routes": max(0, len(routes) - setup_location.MOST_ROUTES),
    }
