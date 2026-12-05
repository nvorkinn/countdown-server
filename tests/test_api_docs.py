"""How a route's declared schemas are enforced (broker/api_docs.py), on a blueprint of its own."""

from typing import TYPE_CHECKING

import pytest
from flask import Blueprint, jsonify
from pydantic import BaseModel, Field

from broker.api_docs import NOT_JSON, ErrorBody, Response, parsed_json, parsed_query, spec
from broker.auth import require_user

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue


class Greeting(BaseModel):
    name: str = Field(min_length=1)


class Greeted(BaseModel):
    greeting: str


class Search(BaseModel):
    q: str


bp = Blueprint("schema_test", __name__, url_prefix="/schema-test")


@bp.post("/greet")
@spec.validate(json=Greeting, resp=Response(HTTP_200=Greeted, HTTP_409=ErrorBody))
def greet():
    name = parsed_json(Greeting).name
    if name == "taken":
        return jsonify(error="that name is taken"), 409
    if name == "wrong":
        return jsonify(greeting=42)
    if name == "unchecked":
        return jsonify(anything="goes"), 202
    return jsonify(greeting=f"hello {name}")


@bp.get("/search")
@spec.validate(query=Search, resp=Response(HTTP_200=None))
def search():
    return jsonify(q=parsed_query(Search).q)


@bp.post("/signed-in")
@require_user
@spec.validate(json=Greeting, resp=Response(HTTP_200=Greeted))
def signed_in_greet():
    return jsonify(greeting=f"hello {parsed_json(Greeting).name}")


@bp.get("/annotated")
@spec.validate(resp=Response(HTTP_200=Greeted))
def annotated() -> ResponseReturnValue:
    return jsonify(greeting="hello")


@pytest.fixture
def api(app):
    app.register_blueprint(bp)
    return app.test_client()


def test_a_request_that_matches_its_schema_reaches_the_view_parsed(api):
    response = api.post("/schema-test/greet", json={"name": "Ada"})
    assert response.status_code == 200
    assert response.get_json() == {"greeting": "hello Ada"}


def test_a_request_that_does_not_match_is_the_apis_own_400(api):
    response = api.post("/schema-test/greet", json={"name": ""})
    assert response.status_code == 400
    assert response.get_json() == {"error": "name: String should have at least 1 character"}


def test_a_request_with_no_body_names_what_is_missing(api):
    response = api.post("/schema-test/greet")
    assert response.status_code == 400
    assert set(response.get_json()) == {"error"}


def test_a_query_is_checked_too(api):
    assert api.get("/schema-test/search?q=tube").get_json() == {"q": "tube"}
    response = api.get("/schema-test/search")
    assert response.status_code == 400
    assert response.get_json() == {"error": "q: Field required"}


def test_an_error_response_is_checked_against_its_model(api):
    response = api.post("/schema-test/greet", json={"name": "taken"})
    assert response.status_code == 409
    assert response.get_json() == {"error": "that name is taken"}


def test_a_response_that_does_not_match_its_schema_is_a_logged_500(api, caplog):
    response = api.post("/schema-test/greet", json={"name": "wrong"})
    assert response.status_code == 500
    assert "POST /schema-test/greet answered with what its schema doesn't allow" in caplog.text


def test_a_status_the_route_does_not_declare_is_not_checked(api):
    response = api.post("/schema-test/greet", json={"name": "unchecked"})
    assert response.status_code == 202
    assert response.get_json() == {"anything": "goes"}


def test_a_caller_is_turned_away_before_their_request_is_looked_at(api):
    assert api.post("/schema-test/signed-in", json={}).status_code == 401


def test_the_schemas_are_in_the_docs(api, client):
    operation = client.get("/apidoc/openapi.json").get_json()["paths"]["/schema-test/greet"]["post"]
    assert "requestBody" in operation
    assert set(operation["responses"]) >= {"200", "400", "409"}


def test_the_schemas_of_a_route_behind_an_auth_decorator_are_in_the_docs(api, client):
    operation = client.get("/apidoc/openapi.json").get_json()["paths"]["/schema-test/signed-in"]["post"]
    assert "requestBody" in operation


def test_a_view_annotated_with_a_type_only_imported_for_type_checking_still_answers(api):
    """SpecTree mustn't resolve a view's annotations: ResponseReturnValue only resolves under type checking."""
    assert api.get("/schema-test/annotated").get_json() == {"greeting": "hello"}


def test_the_docs_show_a_bad_request_as_the_apis_own_error(api, client):
    document = client.get("/apidoc/openapi.json").get_json()
    schema = document["paths"]["/schema-test/greet"]["post"]["responses"]["400"]["content"]["application/json"][
        "schema"
    ]
    assert schema["$ref"].rsplit("/", 1)[-1].startswith("ErrorBody")


@pytest.mark.parametrize("content_type", ["application/x-www-form-urlencoded", "multipart/form-data"])
def test_a_form_sent_to_a_json_route_is_a_400(api, content_type):
    """SpecTree doesn't check a form's body as JSON, so parsed_json refuses it rather than answer a 500."""
    response = api.post("/schema-test/greet", data={"name": "Ada"}, content_type=content_type)
    assert response.status_code == 400
    assert response.get_json() == {"error": NOT_JSON}
