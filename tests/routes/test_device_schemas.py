"""The schemas a device's routes declare (routes/devices.py, broker/api_docs.py): enforced, and in the route docs.

A request its schema refuses is the API's own 400 before the view is called, so before the view's own checks: a
touchscreen no one has paired yet is told what's wrong with its request rather than that it isn't paired.
"""

import pytest

from broker.services.pair_throttle import MAX_REGISTRATION_LOCKOUT_SECONDS, REGISTRATIONS_PER_MINUTE, PairThrottle
from tests.routes.test_podcasts import PROGRESS_URL
from tests.routes.test_touchscreens import CONFIG_URL, TOUCHSCREEN, _auth, _paired, _register, _registered

REGISTRATION = TOUCHSCREEN["registration"]


def _refused(response, field):
    assert response.status_code == 400
    assert set(response.get_json()) == {"error"}
    assert response.get_json()["error"].startswith(f"{field}: ")


# --- requests -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({**REGISTRATION, "secret": "short"}, "secret"),
        ({**REGISTRATION, "width": "1280"}, "width"),
        ({**REGISTRATION, "height": True}, "height"),
        ({**REGISTRATION, "width": 0}, "width"),
        ({**REGISTRATION, "type": "kettle"}, "type"),
        ({**REGISTRATION, "brightness_control": "yes"}, "brightness_control"),
        ({**REGISTRATION, "name": 7}, "name"),
    ],
)
def test_a_registration_its_schema_refuses_is_a_400(client, body, field):
    _refused(_register(client, body), field)


def test_a_registration_with_no_body_is_a_400(client):
    response = client.post("/api/devices/register")
    assert response.status_code == 400
    assert "secret" in response.get_json()["error"]


def test_a_registration_with_a_null_type_is_refused(client):
    response = _register(client, {**REGISTRATION, "type": None})
    assert (response.status_code, response.get_json()) == (400, {"error": "type must be one of epaper, touchscreen"})


def test_a_registrations_blank_name_is_no_name(client):
    assert _register(client, {**REGISTRATION, "name": "  "}).status_code == 201


@pytest.fixture
def register_throttle(app):
    app.extensions["register_throttle"] = PairThrottle(
        max_events=REGISTRATIONS_PER_MINUTE, max_lockout=MAX_REGISTRATION_LOCKOUT_SECONDS
    )


@pytest.mark.usefixtures("register_throttle")
def test_a_registration_its_schema_refuses_still_counts_towards_the_limit(client):
    for _ in range(REGISTRATIONS_PER_MINUTE):
        assert _register(client, {**REGISTRATION, "width": "wide"}).status_code == 400

    assert _register(client, {**REGISTRATION, "width": "wide"}).status_code == 429


def test_a_config_its_schema_refuses_is_a_400(app, client):
    _registered(app, client)
    response = client.put(CONFIG_URL, json={"type": "kettle"}, headers=_auth())
    assert response.status_code == 400
    assert set(response.get_json()) == {"error"}


def test_a_soloist_code_for_a_person_its_schema_refuses_is_a_400(app, client):
    _registered(app, client)
    _refused(client.post("/api/devices/soloist/codes", json={"person": "a/b"}, headers=_auth()), "person")


def test_a_soloist_code_ignores_what_else_is_sent(app, client):
    _paired(app, client)
    response = client.post("/api/devices/soloist/codes", json={"person": "ada", "colour": "red"}, headers=_auth())
    assert response.status_code == 201


def test_a_soloist_key_without_a_person_is_a_400(app, client):
    _registered(app, client)
    _refused(client.get("/api/devices/soloist/key", headers=_auth()), "person")
    _refused(client.get("/api/devices/soloist/key?person=", headers=_auth()), "person")


def test_a_spotify_sign_in_its_schema_refuses_is_a_400(app, client):
    _registered(app, client)
    _refused(client.post("/api/devices/spotify/sign-ins", json={}, headers=_auth()), "client_id")


def test_a_setup_report_its_schema_refuses_is_a_400(app, client):
    _registered(app, client)
    _refused(client.put("/api/devices/setup", json={"finished": "yes"}, headers=_auth()), "finished")


def test_a_progress_report_its_schema_refuses_is_a_400(app, client):
    _registered(app, client)
    _refused(client.put(PROGRESS_URL, json={"position_s": "12"}, headers=_auth()), "position_s")
    _refused(client.put(PROGRESS_URL, json={"position_s": -1}, headers=_auth()), "position_s")


# --- the docs -----------------------------------------------------------------------------------


def _operation(client, path, method):
    return client.get("/apidoc/openapi.json").get_json()["paths"][path][method]


def test_the_registrations_schemas_are_in_the_docs(client):
    operation = _operation(client, "/api/devices/register", "post")
    assert "requestBody" in operation
    assert set(operation["responses"]) >= {"200", "201", "400", "429", "503"}


def test_the_configs_schemas_are_in_the_docs(client):
    assert set(_operation(client, "/api/devices/config", "get")["responses"]) >= {"200", "304"}
    put = _operation(client, "/api/devices/config", "put")
    assert "requestBody" in put
    assert set(put["responses"]) >= {"200", "400", "403", "409"}


def test_the_soloist_keys_query_is_in_the_docs(client):
    operation = _operation(client, "/api/devices/soloist/key", "get")
    assert [parameter["name"] for parameter in operation["parameters"] if parameter["in"] == "query"] == ["person"]
    assert set(operation["responses"]) >= {"200", "400", "404", "409"}
