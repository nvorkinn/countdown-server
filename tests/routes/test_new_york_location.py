"""The location step's routes in New York: a US ZIP code's lookup, the ZIP codes and subway stations near a position.

Zippopotam.us is mocked (responses); the ZIP codes' centres and the subway's stations are tests/new_york.py's, as
scripts/fetch_geodata.py writes them.
"""

import logging

import pytest
import responses
from countdown_api.models import NearbyPostcode, NearbyStopResult, Postcode

from broker.clients.zippopotam import LOOKUP_URL
from broker.db import db
from broker.models import DeviceConfig
from broker.services import renderer_config
from tests import new_york
from tests.routes.test_touchscreen_setup_location import _html, _url
from tests.routes.test_touchscreen_setup_status import _following, _key_saved, _report

TIMES_SQUARE_ZIP = {
    "post code": "10036",
    "places": [{"place name": "New York City", "latitude": "40.7597", "longitude": "-73.9918", "state": "New York"}],
}


@pytest.fixture
def at_location(app, client, anonymous_client):
    """Return the id of a touchscreen whose setup is at the location step, with the client its owner's phone."""
    device_id = _following(app, client)
    _key_saved(client, anonymous_client, device_id)
    assert _report(client, {"soloist_signed_in": True}).step == "location"
    return device_id


@pytest.fixture
def device(app, paired_client, tmp_path):
    """Return a client that sends a paired screen's secret, with New York's place data in the app's GEODATA_DIR."""
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path))
    client, _, secret = paired_client
    client.environ_base["HTTP_AUTHORIZATION"] = f"Bearer {secret}"
    return client


@responses.activate
@pytest.mark.parametrize("typed", ["10036", "10036-1234", " 10036 "])
def test_a_zip_code_is_where_zippopotam_says_in_its_county(device, typed):
    responses.get(LOOKUP_URL.format(zip="10036"), json=TIMES_SQUARE_ZIP)

    response = device.get("/api/postcodes/lookup", query_string={"postcode": typed})

    assert response.status_code == 200
    assert response.get_json() == {
        "postcode": "10036",
        "latitude": 40.7597,
        "longitude": -73.9918,
        "country": "United States",
        "region": None,
        "admin_district": "New York County",
    }
    Postcode.model_validate(response.get_json())


@responses.activate
def test_a_zip_code_zippopotam_doesnt_know_is_a_404_and_one_it_cant_answer_a_502(device, caplog):
    responses.get(LOOKUP_URL.format(zip="00000"), status=404, json={})
    responses.get(LOOKUP_URL.format(zip="10036"), status=500)

    with caplog.at_level(logging.DEBUG):
        assert device.get("/api/postcodes/lookup?postcode=00000").status_code == 404
        assert device.get("/api/postcodes/lookup?postcode=10036").status_code == 502

    assert "10036" not in caplog.text


@responses.activate
def test_the_zip_codes_near_a_position_in_new_york_are_the_nearest_centres(device):
    latitude, longitude = new_york.TIMES_SQUARE

    response = device.post("/api/postcodes/near", json={"latitude": latitude, "longitude": longitude, "accuracy": 30})

    assert response.status_code == 200
    found = response.get_json()
    assert [(postcode["postcode"], postcode["country"]) for postcode in found] == [
        ("10018", "US"),
        ("10036", "US"),
        ("11201", "US"),
    ]
    assert found[0]["distance"] == 473
    assert all(NearbyPostcode.model_validate(postcode) for postcode in found)
    assert len(responses.calls) == 0  # nothing asked of postcodes.io


@responses.activate
def test_the_stops_near_a_position_in_new_york_are_its_subway_stations(device):
    latitude, longitude = new_york.TIMES_SQUARE

    found = device.get("/api/stops/near", query_string={"latitude": latitude, "longitude": longitude}).get_json()

    assert [(stop["id"], stop["source"], stop["area"], stop["distance"]) for stop in found] == [
        ("MTA:127", "mta", "New York", 0),
        ("MTA:R16", "mta", "New York", 93),
        ("MTA:631", "mta", "New York", 978),
    ]
    assert found[0]["value"] == {"source": "mta", "id": "MTA:127"}
    assert all(NearbyStopResult.model_validate(stop) for stop in found)
    assert len(responses.calls) == 0  # nothing asked of TfL


@responses.activate
def test_the_stop_search_lists_new_york_stations_after_londons_and_norways(device):
    responses.get("https://api.tfl.gov.uk/StopPoint/Search", json={"matches": []})
    responses.post("https://api.entur.io/journey-planner/v3/graphql", json={"data": {}})
    responses.get("https://api.entur.io/geocoder/v1/autocomplete", json={"features": []})

    found = device.get("/api/stops/search?q=times sq").get_json()

    assert [(stop["id"], stop["source"], stop["mode"]) for stop in found] == [
        ("MTA:127", "mta", "subway"),
        ("MTA:R16", "mta", "subway"),
    ]
    assert found[0]["value"] == {"source": "mta", "id": "MTA:127"}


@responses.activate
def test_a_setups_zip_code_offers_its_subway_stations_with_their_bullets(app, client, at_location, tmp_path):
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path))
    responses.get(LOOKUP_URL.format(zip="10036"), json=TIMES_SQUARE_ZIP)

    page = _html(client.post(_url(at_location, "/postcode"), data={"postcode": "10036-1234"}))

    assert "The touchscreen can show live subway times" in page
    assert 'name="postcode" value="10036"' in page
    # Times Sq's two stations; Grand Central's is over a walk away from the ZIP code's place.
    assert page.count('name="stop" value="MTA:') == 2
    assert '<span class="chip is-bullet" style="background: #F6BC26; color: #000000">N</span>' in page
    assert "Bus stops" not in page


@responses.activate
def test_a_setups_save_in_new_york_saves_the_zip_code_and_its_stations(app, client, at_location, tmp_path):
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path))

    page = _html(client.post(_url(at_location, "/save"), data={"postcode": "10036", "stop": ["MTA:127", "MTA:R16"]}))

    assert "You're all set!" in page
    with app.app_context():
        config = db.session.get_one(DeviceConfig, at_location)
        assert (config.postcode, config.tfl_stop_ids) == ("10036", ["MTA:127", "MTA:R16"])
        assert renderer_config.build(config, pairing_code=None).timezone == "America/New_York"


@pytest.mark.parametrize(
    ("country", "stop_ids", "zone"),
    [("US", [], "America/New_York"), (None, ["MTA:127"], "America/New_York"), (None, [], "Europe/London")],
)
def test_new_york_keeps_new_yorks_time(country, stop_ids, zone):
    assert renderer_config.timezone(country, stop_ids) == zone
