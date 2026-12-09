"""Run the broker for the browser tests (e2e/): a fresh database, an in-memory Redis, and nothing outside reached.

Playwright starts it (e2e/playwright.config.ts) and opens the pages a touchscreen's setup sends its owner's phone
through. Each test plays its own touchscreen over the device API, as a real one would, so the server seeds nothing.
What differs from the local settings site (scripts/dev_server.py):

- No one is signed in. A test's browser sends the login proxy's Remote-Sub header itself, a user of its own, so tests
  share nothing and run side by side.
- No environment banner, so the pages look as production's do.
- The throttles on registering and on wrong pairing codes are out of the way, as every test comes from 127.0.0.1,
  and so is the limit on screens waiting unpaired, as many tests leave theirs so.
- Nothing outside is reached (`responses` answers every request the broker makes): the location step's postcodes,
  ZIP codes and stops are the few below, and a request to anywhere else fails at once.
- Spotify's sign-in page is a stand-in here (/__e2e__/spotify/authorize), which sends the phone straight back as
  Spotify does once the person has answered: signed in, or refused where the browser's `e2e_spotify` cookie says
  "declines". A browser test can't answer for Spotify itself, as Playwright doesn't intercept a redirect's target.

Usage: uv run python scripts/e2e_server.py [--port 5100]
"""

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING
from unittest import mock
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

import responses
from countdown_api import fixtures
from flask import Blueprint, redirect, request

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from broker.clients import zippopotam
from broker.clients.postcodes_io import API_BASE as POSTCODES_IO
from broker.clients.tfl import API_BASE as TFL
from broker.routes import setup_location
from broker.services import geoip, registration, spotify_sign_in
from broker.services.pair_throttle import PairThrottle
from scripts.dev_server import make_app
from tests import los_angeles, new_york

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue
    from requests import PreparedRequest

# More than a whole run registers, mistypes or leaves unpaired.
NO_LIMIT = 1_000_000

# The store contract's example of the location step, in Walworth (south London): the phone's position, the postcodes
# nearest it and the postcode typed.
WALWORTH = fixtures.load("locate.json")
# A postcode with no stop near it (the Scilly Isles'), and one postcodes.io can't be asked about.
NO_STOPS_POSTCODE = {"postcode": "TR21 0PR", "latitude": 49.9146, "longitude": -6.3153, "country": "England"}
FAILING_POSTCODE = "EC1A 1BB"
# The stops TfL has near Walworth, the bus stop on more routes than the page shows and one with a name too long for
# its line.
WALWORTH_STOPS = [
    {
        "naptanId": "490014501K",
        "commonName": "Westmoreland Road",
        "stopType": "NaptanPublicBusCoachTram",
        "modes": ["bus"],
        "stopLetter": "K",
        "lines": [{"id": r.lower(), "name": r} for r in ("40", "68", "176", "468", "N68", "12", "148", "171")],
        "distance": 136.2,
    },
    {
        "naptanId": "490000073W",
        "commonName": "Elephant & Castle / New Kent Road towards Old Kent Road and Bricklayers Arms",
        "stopType": "NaptanPublicBusCoachTram",
        "modes": ["bus"],
        "stopLetter": "W",
        "lines": [{"id": r.lower(), "name": r} for r in ("53", "63", "363")],
        "distance": 880.0,
    },
    {
        "naptanId": "940GZZLUKNG",
        "commonName": "Kennington Underground Station",
        "stopType": "NaptanMetroStation",
        "modes": ["tube"],
        "lines": [{"id": "northern", "name": "Northern"}],
        "distance": 1062.0,
    },
    {
        "naptanId": "940GZZLUEAC",
        "commonName": "Elephant & Castle Underground Station",
        "stopType": "NaptanMetroStation",
        "modes": ["tube"],
        "lines": [{"id": "bakerloo", "name": "Bakerloo"}, {"id": "northern", "name": "Northern"}],
        "distance": 1198.4,
    },
]
# ZIP codes as Zippopotam.us places them: Times Square's, by the subway stations of tests/new_york.py, and Downtown
# Los Angeles's, by LA Metro's stops of tests/los_angeles.py.
ZIP_CODES = {
    "10036": {"place name": "New York City", "state": "New York", "latitude": "40.7580", "longitude": "-73.9855"},
    "90017": {
        "place name": "Los Angeles",
        "state": "California",
        "latitude": str(los_angeles.DOWNTOWN[0]),
        "longitude": str(los_angeles.DOWNTOWN[1]),
    },
}
# What Open-Meteo has for London, for the weather a saved postcode sets.
LONDON = {
    "id": 2643743,
    "name": "London",
    "label": "London, England, United Kingdom",
    "country_code": "GB",
    "latitude": 51.50853,
    "longitude": -0.12574,
}
Answer = tuple[int, dict[str, str], str]


def _close(a: float, b: float) -> bool:
    return abs(a - b) < 0.01  # noqa: PLR2004 -- about a kilometre


def _json(body: object, status: int = 200) -> Answer:
    return status, {"Content-Type": "application/json"}, json.dumps(body)


def _query(asked: PreparedRequest) -> dict[str, str]:
    return dict(parse_qsl(urlsplit(str(asked.url)).query))


def _postcodes_near(asked: PreparedRequest) -> Answer:
    """Answer for the postcodes near a position, as postcodes.io does: Walworth's there, none anywhere else."""
    params = _query(asked)
    position = WALWORTH["near_postcodes_request"]
    there = _close(float(params["lat"]), position["latitude"]) and _close(float(params["lon"]), position["longitude"])
    return _json({"status": 200, "result": WALWORTH["near_postcodes"] if there else None})


def _postcode(asked: PreparedRequest) -> Answer:
    """Answer for one postcode, as postcodes.io does: the two it knows here, a failure for one, a 404 for any other."""
    typed = unquote(str(asked.url).rsplit("/", 1)[1])
    if typed == FAILING_POSTCODE:
        return _json({"status": 503}, 503)
    for known in (WALWORTH["postcode"], NO_STOPS_POSTCODE):
        if typed == known["postcode"]:
            return _json({"status": 200, "result": known | {"quality": 1}})
    return _json({"status": 404, "error": "Postcode not found"}, 404)


def _stops_near(asked: PreparedRequest) -> Answer:
    """Answer for the stops near a position, as TfL does: Walworth's there, none anywhere else."""
    params = _query(asked)
    there = _close(float(params["lat"]), WALWORTH["postcode"]["latitude"])
    return _json({"stopPoints": WALWORTH_STOPS if there else []})


def _zip_code(asked: PreparedRequest) -> Answer:
    """Answer for one ZIP code, as Zippopotam.us does."""
    place = ZIP_CODES.get(str(asked.url).rsplit("/", 1)[1])
    return _json({"places": [place]}) if place else _json({}, 404)


def answer_for_outside(geodata: Path) -> None:
    """Stand in for everything outside the broker that its pages ask, for as long as the server runs.

    `geodata` is the place data's directory, which gets New York's ZIP codes and subway stations and Los Angeles's
    stops (the tests' own). The weather's place is always London, as the place data and Open-Meteo would say of a
    London position.
    """
    new_york.write(geodata)
    los_angeles.write(geodata)
    outside = responses.RequestsMock(assert_all_requests_are_fired=False)
    outside.add_callback(responses.GET, f"{POSTCODES_IO}/postcodes", callback=_postcodes_near)
    outside.add_callback(responses.GET, re.compile(re.escape(POSTCODES_IO) + "/postcodes/.+"), callback=_postcode)
    outside.add_callback(responses.GET, f"{TFL}/StopPoint", callback=_stops_near)
    zip_url = re.escape(zippopotam.LOOKUP_URL).replace(re.escape("{zip}"), r"\d{5}")
    outside.add_callback(responses.GET, re.compile(zip_url), callback=_zip_code)
    outside.start()
    mock.patch.object(geoip, "place_near", lambda *position: geoip.Located("London", *position)).start()
    mock.patch.object(setup_location.weather, "search_places", return_value=[LONDON]).start()


stand_ins = Blueprint("e2e", __name__, url_prefix="/__e2e__")


@stand_ins.get("/spotify/authorize")
def spotify_authorize() -> ResponseReturnValue:
    """Answer as Spotify's sign-in page does in the end: back to the redirect address, with a code or an error."""
    declines = request.cookies.get("e2e_spotify") == "declines"
    answer = {"error": "access_denied"} if declines else {"code": "e2e-not-a-real-code"}
    return redirect(f"{request.args['redirect_uri']}?{urlencode({'state': request.args['state']} | answer)}")


def main() -> None:
    """Start the broker for the browser tests."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=5100)
    args = parser.parse_args()

    geodata = Path(tempfile.mkdtemp(prefix="countdown-e2e-geodata-"))
    os.environ["GEODATA_DIR"] = str(geodata)
    app = make_app(args.port, environment="prod")
    for throttle in ("pair_throttle", "register_throttle"):
        app.extensions[throttle] = PairThrottle(max_events=NO_LIMIT)
    mock.patch.object(registration, "MAX_UNPAIRED_SCREENS", NO_LIMIT).start()
    app.register_blueprint(stand_ins)
    stand_in = f"http://127.0.0.1:{args.port}/__e2e__/spotify/authorize"
    mock.patch.object(spotify_sign_in, "AUTHORIZE_URL", stand_in).start()
    answer_for_outside(geodata)
    app.run(port=args.port)


if __name__ == "__main__":
    main()
