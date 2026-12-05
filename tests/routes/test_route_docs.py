"""The routes' docs at /apidoc (broker/__init__.py): every route the broker serves, from its view's docstring."""

import re

import pytest

from broker.api_docs import ROUTE_DOCS_PATH

DOC_PAGES = ["/apidoc/openapi.json", "/apidoc/swagger/", "/apidoc/redoc/", "/apidoc/scalar/"]


def _document(client) -> dict:
    response = client.get("/apidoc/openapi.json")
    assert response.status_code == 200
    return response.get_json()


@pytest.mark.parametrize("page", DOC_PAGES)
def test_the_docs_are_for_someone_signed_in(client, page):
    assert client.get(page).status_code == 200


@pytest.mark.parametrize("page", DOC_PAGES)
def test_the_docs_turn_away_a_request_that_did_not_come_through_the_login(anonymous_client, page):
    assert anonymous_client.get(page).status_code == 401


def test_every_route_the_broker_serves_is_in_the_docs(app, client):
    documented = {(method.upper(), path) for path, item in _document(client)["paths"].items() for method in item}
    served = set()
    for rule in app.url_map.iter_rules():
        if rule.endpoint == "static" or rule.rule.startswith(f"/{ROUTE_DOCS_PATH}/"):
            continue
        # Flask's <device_id> (or <string:device_id>) is OpenAPI's {device_id}.
        path = re.sub(r"<(?:[^:<>]+:)?([^<>]+)>", r"{\1}", rule.rule)
        served |= {(method, path) for method in rule.methods - {"HEAD", "OPTIONS"}}
    assert sorted(served - documented) == []


def test_a_route_is_described_by_its_views_docstring(client):
    operation = _document(client)["paths"]["/api/devices/register"]["post"]
    assert operation["summary"] == "Give a device its identity."
    assert "Throttled per IP" in operation["description"]


def test_a_path_parameter_is_in_the_docs(client):
    operation = _document(client)["paths"]["/device/{device_id}"]["get"]
    assert [parameter["name"] for parameter in operation["parameters"]] == ["device_id"]
