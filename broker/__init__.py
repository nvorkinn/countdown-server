"""countdown-server: a Flask app that pairs screens with their owners, keeps their settings and serves their frames.

Every route it serves is listed at /apidoc (/apidoc/swagger/, /apidoc/redoc/, /apidoc/scalar/ and the OpenAPI
document, /apidoc/openapi.json), from the routes registered here and their views' docstrings, for anyone signed in.
"""

import os

import redis
from flask import Flask, request
from spectree import SpecTree
from werkzeug.middleware.proxy_fix import ProxyFix

from . import cli, config, cors, log_format, request_log
from . import db as db_module
from .auth import current_user, current_username
from .routes import (
    account,
    apple_music_link,
    backgrounds,
    clips,
    devices,
    frames,
    location,
    pages,
    place_search,
    podcast_search,
    register,
    setup_location,
    soloist_page,
    spotify_oauth,
    spotify_sign_in_page,
    status,
    stop_search,
)
from .services.pair_throttle import (
    MAX_REGISTRATION_LOCKOUT_SECONDS,
    REGISTRATIONS_PER_MINUTE,
    SIGNUPS_PER_MINUTE,
    PairThrottle,
)


def create_app() -> Flask:
    """Build the app: logging, config, database, throttles, blueprints and the CLI."""
    # Before app.logger is first used, as Flask gives it a plain-text handler of its own if nothing else would write
    # its records.
    log_format.configure_logging()
    app = Flask(__name__)

    # Caddy is the only thing that reaches the app (gunicorn is not published; only the reverse proxy shares its
    # network), so trust the one X-Forwarded-For hop it adds: request.remote_addr is then the visitor's IP rather than
    # Caddy's, which the /pair and /register throttles depend on.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1)

    config.load(app)
    db_module.init_app(app)

    request_log.init_app(app)
    cors.init_app(app)
    app.context_processor(
        lambda: {"username": current_username(), "environment_label": app.config["ENVIRONMENT_LABEL"]}
    )

    app.extensions["pair_throttle"] = PairThrottle()
    # The public sign-up makes an account in Pocket ID per call, so every call counts, like /register.
    app.extensions["signup_throttle"] = PairThrottle(
        max_events=SIGNUPS_PER_MINUTE, max_lockout=MAX_REGISTRATION_LOCKOUT_SECONDS
    )
    app.extensions["register_throttle"] = PairThrottle(
        max_events=REGISTRATIONS_PER_MINUTE, max_lockout=MAX_REGISTRATION_LOCKOUT_SECONDS
    )

    app.extensions["redis"] = redis.Redis.from_url(
        os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
        password=os.environ.get("REDIS_PASSWORD"),
        decode_responses=True,
        socket_timeout=1,  # a dead Redis can't hang a config save
        socket_connect_timeout=1,
    )
    # The same Redis for the screens' frames, which are bytes (services/frame_record.py): redis-py decodes per client,
    # not per call.
    app.extensions["redis_bytes"] = redis.Redis.from_url(
        os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
        password=os.environ.get("REDIS_PASSWORD"),
        socket_timeout=1,  # a dead Redis can't hang a screen's poll for long: it's told to ask again
        socket_connect_timeout=1,
    )

    app.register_blueprint(devices.bp)
    app.register_blueprint(clips.bp)
    app.register_blueprint(backgrounds.bp)
    app.register_blueprint(spotify_oauth.bp)
    app.register_blueprint(apple_music_link.bp)
    app.register_blueprint(pages.bp)
    app.register_blueprint(account.bp)
    app.register_blueprint(register.bp)
    app.register_blueprint(soloist_page.bp)
    app.register_blueprint(spotify_sign_in_page.bp)
    app.register_blueprint(stop_search.bp)
    app.register_blueprint(place_search.bp)
    app.register_blueprint(podcast_search.bp)
    app.register_blueprint(location.bp)
    app.register_blueprint(setup_location.bp)
    app.register_blueprint(frames.bp)
    app.register_blueprint(status.bp)

    _register_route_docs(app)

    app.cli.add_command(cli.devices)
    app.cli.add_command(cli.weather)
    app.cli.add_command(cli.config)
    app.cli.add_command(cli.store)

    return app


ROUTE_DOCS_PATH = "apidoc"


def _register_route_docs(app: Flask) -> None:
    """Serve the docs of every route the app serves, at /apidoc, built from app.url_map and the views' docstrings.

    Only for someone signed in. Caddy sends /apidoc on the settings site through the login, and the screens' API
    doesn't serve it, but the app checks too, as require_user does.
    """
    spec = SpecTree("flask", title="countdown-server", version="0.0.0", path=ROUTE_DOCS_PATH)
    spec.register(app)

    @app.before_request
    def require_user_for_route_docs() -> tuple[str, int] | None:
        if request.path.startswith(f"/{ROUTE_DOCS_PATH}/") and current_user() is None:
            return "Sign in required.", 401
        return None
