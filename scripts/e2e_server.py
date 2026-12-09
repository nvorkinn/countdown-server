"""Run the broker for the browser tests (e2e/): a fresh database, an in-memory Redis, and nothing outside reached.

Playwright starts it (e2e/playwright.config.ts) and opens the pages a touchscreen's setup sends its owner's phone
through. Each test plays its own touchscreen over the device API, as a real one would, so the server seeds nothing.
What differs from the local settings site (scripts/dev_server.py):

- No one is signed in. A test's browser sends the login proxy's Remote-Sub header itself, a user of its own, so tests
  share nothing and run side by side.
- No environment banner, so the pages look as production's do.
- The throttles on registering and on wrong pairing codes are out of the way: every test comes from 127.0.0.1.
- A request to anywhere outside fails at once (`responses`, with nothing registered), so a test never depends on
  another site, and a page that would call one says what it says when that site is down.
- Spotify's sign-in page is a stand-in here (/__e2e__/spotify/authorize), which sends the phone straight back as
  Spotify does once the person has answered: signed in, or refused where the browser's `e2e_spotify` cookie says
  "declines". A browser test can't answer for Spotify itself, as Playwright doesn't intercept a redirect's target.

Usage: uv run python scripts/e2e_server.py [--port 5100]
"""

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from unittest import mock
from urllib.parse import urlencode

import responses
from flask import Blueprint, redirect, request

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from broker.services import spotify_sign_in
from broker.services.pair_throttle import PairThrottle
from scripts.dev_server import make_app

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

# More than a whole run registers or mistypes.
NO_LIMIT = 1_000_000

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

    app = make_app(args.port, environment="prod")
    for throttle in ("pair_throttle", "register_throttle"):
        app.extensions[throttle] = PairThrottle(max_events=NO_LIMIT)
    app.register_blueprint(stand_ins)
    stand_in = f"http://127.0.0.1:{args.port}/__e2e__/spotify/authorize"
    mock.patch.object(spotify_sign_in, "AUTHORIZE_URL", stand_in).start()
    # Every request the broker makes itself, for as long as the server runs.
    responses.start()
    app.run(port=args.port)


if __name__ == "__main__":
    main()
