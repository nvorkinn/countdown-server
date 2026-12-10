import hashlib

import pytest
from sqlalchemy import select

from broker.auth import hash_secret
from broker.db import db
from broker.models import Device
from broker.services import pairing

SECRET = "a-very-long-device-secret-value"
SCREEN_SECRET = SECRET  # the screen's own, as register_device registers it


def token_for_secret(secret=SCREEN_SECRET):
    """Compute what the device does: SHA-256 of "pairing:" and the hex SHA-256 of its secret."""
    return hashlib.sha256(f"pairing:{hashlib.sha256(secret.encode()).hexdigest()}".encode()).hexdigest()


def _pair(client, token=None):
    return client.post("/pair/token", json={"token": token or token_for_secret()})


def _owner(app, device_id):
    with app.app_context():
        return db.session.get_one(Device, device_id).owner


def test_the_token_is_derived_from_the_secret_the_way_a_device_would():
    assert pairing.token_for(hash_secret(SECRET)) == token_for_secret(SECRET)


def test_a_device_registering_stores_its_token(app, register_device):
    device_id, _ = register_device(SECRET)
    with app.app_context():
        assert db.session.get_one(Device, device_id).pairing_token == token_for_secret()


def test_the_token_pairs_the_user_with_a_registered_device(app, client, register_device):
    device_id, _ = register_device(SECRET)

    response = _pair(client)

    assert response.status_code == 200
    assert response.get_json() == {"status": "paired", "type": "epaper", "device_id": device_id}
    assert _owner(app, device_id) == "user-1"
    assert client.get("/device").status_code == 200


def test_the_device_never_shows_a_code_once_paired_by_token(app, client, register_device):
    device_id, _ = register_device(SECRET)
    with app.app_context():
        pairing.issue_code(device_id)
    _pair(client)
    with app.app_context():
        assert pairing.live_code(device_id) is None


def test_the_browser_waits_for_a_device_that_has_not_registered_yet(client, register_device):
    assert _pair(client).status_code == 202
    assert _pair(client).get_json() == {"status": "waiting"}
    assert client.get("/device").status_code == 302  # nothing to show yet

    register_device(SECRET)

    assert _pair(client).status_code == 200
    assert client.get("/device").status_code == 200


def test_pairing_again_as_the_same_user_is_fine(client, register_device):
    register_device(SECRET)
    assert _pair(client).status_code == 200
    assert _pair(client).status_code == 200


def test_a_device_with_an_owner_is_not_taken_by_another_user(app, client, register_device):
    device_id, _ = register_device(SECRET)
    _pair(client)
    other = app.test_client()
    other.environ_base["HTTP_REMOTE_SUB"] = "someone-else"

    response = _pair(other)

    assert response.status_code == 409
    assert _owner(app, device_id) == "user-1"


def test_a_different_secret_does_not_pair_with_the_device(app, client, register_device):
    device_id, _ = register_device(SECRET)

    assert _pair(client, token_for_secret("some-other-device-secret-0123")).status_code == 202
    assert _owner(app, device_id) is None


@pytest.mark.parametrize("token", ["", "short", "z" * 64, "A" * 64, None, 5])
def test_a_malformed_token_is_refused(client, token):
    response = client.post("/pair/token", json={"token": token})

    assert (response.status_code, response.get_json()) == (400, {"status": "invalid"})


@pytest.mark.parametrize(
    "request_kwargs", [{}, {"json": {}}, {"json": ["token"]}, {"data": {"token": "a" * 64}}], ids=repr
)
def test_a_body_that_isnt_a_token_is_invalid_too(client, request_kwargs):
    response = client.post("/pair/token", **request_kwargs)

    assert (response.status_code, response.get_json()) == (400, {"status": "invalid"})


def test_the_route_docs_have_the_pairing_requests_body_and_answers(client):
    operation = client.get("/apidoc/openapi.json").get_json()["paths"]["/pair/token"]["post"]

    assert "requestBody" in operation
    assert set(operation["responses"]) >= {"200", "202", "400", "409"}


def test_pairing_by_token_needs_the_login_proxy_header(anonymous_client, register_device):
    register_device(SECRET)
    assert _pair(anonymous_client).status_code == 401


def test_the_pairing_page_carries_the_token_script_and_a_code_fallback(client):
    page = client.get("/pair/add").get_data(as_text=True)
    # The script takes a token from the link's fragment (tests/browser/pair.test.cjs); the query had neither.
    assert '<script src="/static/pair.js" data-token="" data-code=""' in page
    assert 'name="code"' in page


def test_the_pairing_page_passes_on_a_query_token(client):
    token = token_for_secret()
    assert f'data-token="{token}" data-code=""' in client.get(f"/pair/add?t={token}").get_data(as_text=True)


def test_the_pairing_page_passes_on_a_query_code(client):
    page = client.get("/pair/add?code=abc234").get_data(as_text=True)
    # To its script, which sends the form it is filled into.
    assert 'data-token="" data-code="ABC234"' in page
    assert 'value="ABC234"' in page


def test_devices_registered_without_a_token_column_value_cannot_be_paired_by_token(app, client, register_device):
    device_id, _ = register_device(SECRET)
    with app.app_context():
        db.session.get_one(Device, device_id).pairing_token = None
        db.session.commit()
        assert db.session.scalar(select(Device).where(Device.pairing_token == token_for_secret())) is None
    assert _pair(client).status_code == 202


def test_a_touchscreen_paired_by_its_qr_code_is_said_to_be_one(client):
    registered = client.post(
        "/api/devices/register", json={"secret": SECRET, "type": "touchscreen", "width": 1280, "height": 800}
    )
    assert registered.status_code == 201

    response = _pair(client)

    assert response.status_code == 200
    assert response.get_json() == {
        "status": "paired",
        "type": "touchscreen",
        "device_id": registered.get_json()["device_id"],
    }


def test_the_done_page_ends_the_visit_with_no_way_on_to_the_settings(client, register_device):
    register_device(SECRET)
    _pair(client)

    page = client.get("/pair/done")

    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "Your screen is ready." in html
    assert "window.close(" in html
    assert 'id="closePage"' in html
    # No sidebar, so no link to the screen's settings or the account.
    assert 'class="sidebar"' not in html
    assert "/device" not in html
    assert "/account" not in html


def test_the_pairing_page_tells_its_script_where_to_pair_and_where_to_go_on_to(client):
    html = client.get(f"/pair/add?t={token_for_secret()}").get_data(as_text=True)

    # The script goes on to the setup of the touchscreen it has just paired, by its id, under the settings' address,
    # and not of whichever the person paired last (tests/browser/pair.test.cjs).
    assert 'data-pair-url="/pair/token" data-settings-url="/device"></script>' in html
