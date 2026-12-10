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
- The phone wizard is a stand-in. GitHub's releases are answered here (WIZARDS says how for each tag), every archive's
  attestation holds up, and the unpacked bundles are served at /wizard/<tag>/ by the server itself, as Caddy serves
  them on a host.
- Spotify's sign-in page is a stand-in here (/__e2e__/spotify/authorize), which sends the phone straight back as
  Spotify does once the person has answered: signed in, or refused where the browser's `e2e_spotify` cookie says
  "declines". A browser test can't answer for Spotify itself, as Playwright doesn't intercept a redirect's target.

Usage: uv run python scripts/e2e_server.py [--port 5100]
"""

import argparse
import io
import json
import os
import re
import sys
import tarfile
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING
from unittest import mock
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

import responses
from countdown_api import fixtures
from flask import Blueprint, current_app, redirect, request, send_from_directory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from broker.clients import attestations, zippopotam
from broker.clients.postcodes_io import API_BASE as POSTCODES_IO
from broker.clients.tfl import API_BASE as TFL
from broker.routes import setup_api
from broker.services import geoip, registration, spotify_sign_in, wizard_bundles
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
# A postcode postcodes.io can't be asked about.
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
# The releases a test's touchscreen may say it runs, and how GitHub answers for each one's wizard: with the archive,
# never (the phone waits), or with a failure the first time and the archive the next (Try again). Any other tag has
# no such release.
WIZARDS = {"v1.0.0": "there", "v1.0.1": "never", "v1.0.2": "second-try"}
WIZARD_PAGE = (
    b'<!doctype html><html lang="en"><head><meta charset="utf-8">'
    b'<meta name="viewport" content="width=device-width, initial-scale=1"><title>Phone wizard</title></head>'
    b"<body><main><h1>Phone wizard stand-in</h1></main></body></html>"
)
# How long the answer that never comes is held: longer than any test waits for it.
NEVER_S = 120
Answer = tuple[int, dict[str, str], str | bytes]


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
    """Answer for one postcode, as postcodes.io does: the one it knows here, a failure for one, a 404 for any other."""
    typed = unquote(str(asked.url).rsplit("/", 1)[1])
    if typed == FAILING_POSTCODE:
        return _json({"status": 503}, 503)
    known = WALWORTH["postcode"]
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


def _wizard_archive() -> bytes:
    """Return a wizard's archive as a release publishes it: the built site at its top, here one page."""
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as tar:
        page = tarfile.TarInfo("index.html")
        page.size = len(WIZARD_PAGE)
        tar.addfile(page, io.BytesIO(WIZARD_PAGE))
    return packed.getvalue()


_asked_for: set[str] = set()


def _wizard(asked: PreparedRequest) -> Answer:
    """Answer for a release's wizard archive, as GitHub does, each tag as WIZARDS says."""
    tag = str(asked.url).rsplit("/", 2)[1]
    how = WIZARDS.get(tag)
    first = tag not in _asked_for
    _asked_for.add(tag)
    if how == "never":
        threading.Event().wait(NEVER_S)
        return 504, {}, ""
    if how == "there" or (how == "second-try" and not first):
        return 200, {"Content-Type": "application/gzip"}, _wizard_archive()
    return (503 if how else 404), {}, ""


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
    outside.add_callback(responses.GET, re.compile(re.escape(wizard_bundles.RELEASES) + "/.+"), callback=_wizard)
    outside.start()
    mock.patch.object(geoip, "place_near", lambda *position: geoip.Located("London", *position)).start()
    mock.patch.object(setup_api.weather, "search_places", return_value=[LONDON]).start()
    # Whether an archive is the release's own is GitHub's and Sigstore's to say: here every one is.
    mock.patch.object(attestations, "verify", return_value=None).start()


stand_ins = Blueprint("e2e", __name__, url_prefix="/__e2e__")


@stand_ins.get("/spotify/authorize")
def spotify_authorize() -> ResponseReturnValue:
    """Answer as Spotify's sign-in page does in the end: back to the redirect address, with a code or an error."""
    declines = request.cookies.get("e2e_spotify") == "declines"
    answer = {"error": "access_denied"} if declines else {"code": "e2e-not-a-real-code"}
    return redirect(f"{request.args['redirect_uri']}?{urlencode({'state': request.args['state']} | answer)}")


wizards = Blueprint("e2e_wizards", __name__)


@wizards.get("/wizard/<tag>/")
def wizard(tag: str) -> ResponseReturnValue:
    """Serve an unpacked wizard's page, as Caddy does on a host (docker-compose.yml)."""
    return send_from_directory(Path(current_app.config["WIZARD_ROOT"]) / tag, "index.html")


def main() -> None:
    """Start the broker for the browser tests."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=5100)
    args = parser.parse_args()

    geodata = Path(tempfile.mkdtemp(prefix="countdown-e2e-geodata-"))
    os.environ["GEODATA_DIR"] = str(geodata)
    os.environ["WIZARD_ROOT"] = tempfile.mkdtemp(prefix="countdown-e2e-wizard-")
    app = make_app(args.port, environment="prod")
    for throttle in ("pair_throttle", "register_throttle"):
        app.extensions[throttle] = PairThrottle(max_events=NO_LIMIT)
    mock.patch.object(registration, "MAX_UNPAIRED_SCREENS", NO_LIMIT).start()
    app.register_blueprint(stand_ins)
    app.register_blueprint(wizards)
    stand_in = f"http://127.0.0.1:{args.port}/__e2e__/spotify/authorize"
    mock.patch.object(spotify_sign_in, "AUTHORIZE_URL", stand_in).start()
    answer_for_outside(geodata)
    app.run(port=args.port)


if __name__ == "__main__":
    main()
