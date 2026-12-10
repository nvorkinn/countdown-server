"""The routes' docs and schemas: SpecTree, which documents every route at /apidoc and enforces the schemas declared.

Every route the app serves is listed at /apidoc (/apidoc/swagger/, /apidoc/redoc/, /apidoc/scalar/ and the OpenAPI
document, /apidoc/openapi.json), from app.url_map and the views' docstrings, for anyone signed in.

A JSON route declares its schemas with `@spec.validate(...)`, under its auth decorator so a caller is turned away
before their request is looked at:

    @bp.put("/config/<section>")
    @require_device_or_owner
    @spec.validate(json=SomeModel, resp=Response(HTTP_200=ConfigResponse, HTTP_409=ErrorBody))
    def put_config_section(section): ...

The schemas are enforced, not just documented:

- A request that doesn't match its schema (json, query, headers...) never reaches the view: it's a 400
  {"error": "..."}, the API's usual error, naming each field that's wrong. The view reads the parsed request with
  `parsed_json(SomeModel)` (or parsed_query), typed as the model, rather than SpecTree's untyped `request.context`.
  SpecTree doesn't read a form's body (application/x-www-form-urlencoded, multipart) as JSON, so leaves it unchecked:
  parsed_json raises BodyNotJsonError for one, which is a 400 too unless the view catches it to answer otherwise.
- A response is checked against the model its status declares. One that doesn't match is a 500, and logged, as it's
  the broker's bug, not the caller's. A status the route doesn't declare, or declares as None, isn't checked: so give
  a status a model only if every response the view answers with it matches.
- A route that streams (server-sent events, a file passed through) can't be decorated: SpecTree reads the whole
  response to check it.
"""

from typing import TYPE_CHECKING, Any

from flask import Flask, current_app, json, request
from pydantic import BaseModel
from spectree import Response, SpecTree

from broker.auth import current_user

if TYPE_CHECKING:
    from flask import Response as FlaskResponse

__all__ = [
    "NOT_JSON",
    "ROUTE_DOCS_PATH",
    "BodyNotJsonError",
    "ErrorBody",
    "Response",
    "init_app",
    "parsed_json",
    "parsed_query",
    "posted_as_json_from_here",
    "spec",
]

ROUTE_DOCS_PATH = "apidoc"


class ErrorBody(BaseModel):
    """The body of the API's errors: what's wrong, for a person to read."""

    error: str


class BodyNotJsonError(Exception):
    """A JSON route was sent a form, whose body SpecTree doesn't check: answered as a 400 (init_app)."""


NOT_JSON = "send the body as JSON, with Content-Type: application/json"


def _parsed[M: BaseModel](part: str, model: type[M]) -> M:
    context = request.context  # ty: ignore[missing-attribute] -- SpecTree sets it on the request it validated
    value = getattr(context, part)
    if part == "json" and value is None and request.mimetype in spec.backend.FORM_MIMETYPE:
        raise BodyNotJsonError(NOT_JSON)
    if not isinstance(value, model):
        msg = f"the request's {part} wasn't validated as {model.__name__}: is the view decorated with spec.validate?"
        raise TypeError(msg)
    return value


def parsed_json[M: BaseModel](model: type[M]) -> M:
    """Return the request's JSON body as `@spec.validate(json=model)` parsed it."""
    return _parsed("json", model)


def parsed_query[M: BaseModel](model: type[M]) -> M:
    """Return the request's query string as `@spec.validate(query=model)` parsed it."""
    return _parsed("query", model)


def posted_as_json_from_here() -> bool:
    """Whether a POST from a signed-in person's browser is JSON, and not from another site's page.

    The login is a cookie, which a browser sends with another site's form too. A form can't say it is
    application/json (SpecTree would read a text/plain one as an empty body), and a script that says so is held back
    by the browser's preflight, which nothing here answers for the settings site. Where the browser says what sent
    the request (Sec-Fetch-Site), it has to be this site's own page as well.
    """
    return (
        request.mimetype == "application/json" and request.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
    )


def _describe(errors: list[dict[str, Any]]) -> str:
    """Return pydantic's errors as one line: each field's place in the request and what's wrong with it."""
    described = []
    for error in errors:
        where = ".".join(str(part) for part in error.get("loc", ()))
        described.append(f"{where}: {error['msg']}" if where else error["msg"])
    return "; ".join(described)


def _before(_request: object, response: FlaskResponse | None, error: Exception | None, *_: object) -> None:
    """Turn SpecTree's 400 for a request that doesn't match its schema into the API's own error, {"error": ...}."""
    if error is None or response is None:
        return
    response.set_data(json.dumps({"error": _describe(response.get_json())}))


def _after(_request: object, _response: object, error: Exception | None, *_: object) -> None:
    """Log a response that doesn't match its schema, which SpecTree has made a 500."""
    if error is not None:
        current_app.logger.error(
            "%s %s answered with what its schema doesn't allow: %s", request.method, request.path, error
        )


spec = SpecTree(
    "flask",
    title="countdown-server",
    version="0.0.0",
    path=ROUTE_DOCS_PATH,
    validation_error_status=400,
    # What the docs show as a request's 400: the API's own error, which _before makes it.
    validation_error_model=ErrorBody,
    # Otherwise SpecTree resolves each view's annotations on every call, to pass it the parsed request by them: the
    # views here annotate their return with flask.typing's ResponseReturnValue, which only resolves under type checking
    # (a NameError), and read the request with parsed_json instead.
    annotations=False,
    before=_before,
    after=_after,
)


def init_app(app: Flask) -> None:
    """Serve the docs at /apidoc, only to someone signed in.

    Caddy sends /apidoc on the settings site through the login, and the screens' API doesn't serve it, but the app
    checks too, as require_user does.
    """
    spec.register(app)
    # SpecTree keeps the document it built for the first app; build each app's own (the tests make many).
    spec.__dict__.pop("_spec", None)

    @app.errorhandler(BodyNotJsonError)
    def refuse_a_form(error: BodyNotJsonError) -> tuple[dict[str, str], int]:
        return {"error": str(error)}, 400

    @app.before_request
    def require_user_for_route_docs() -> tuple[str, int] | None:
        if request.path.startswith(f"/{ROUTE_DOCS_PATH}/") and current_user() is None:
            return "Sign in required.", 401
        return None
