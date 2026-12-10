"""The location step's routes in New York: a US ZIP code's lookup, the ZIP codes and subway stations near a position.

Zippopotam.us is mocked (responses); the ZIP codes' centres and the subway's stations are tests/new_york.py's, as
scripts/fetch_geodata.py writes them.
"""

import logging
from unittest.mock import patch

import pytest
import responses
from countdown_api import fixtures
from countdown_api.models import NearbyPostcode, NearbyStopResult, Postcode, SetupPostcodeAnswer

from broker.clients.zippopotam import LOOKUP_URL
from broker.db import db
from broker.models import DeviceConfig
from broker.services import renderer_config, us_zips
from tests import new_york
from tests.routes.test_touchscreen_setup_api import _is_the_contracts, _post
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


def _near(device, position: tuple[float, float], accuracy: float) -> list[dict]:
    body = {"latitude": position[0], "longitude": position[1], "accuracy": accuracy}
    response = device.post("/api/postcodes/near", json=body)
    assert response.status_code == 200
    return response.get_json()


@responses.activate
def test_a_phone_in_times_square_is_offered_10036_first_and_no_office_buildings(device):
    found = _near(device, new_york.TIMES_SQUARE_PHONE, 2000)

    # What dev offered before: 10020, 10110, 10036, 10112, 10111, 10018, 10173, 10103, 10165, 10169.
    assert [(postcode["postcode"], postcode["distance"]) for postcode in found] == [
        ("10036", 480),
        ("10020", 451),
        ("10018", 646),
        ("10019", 895),
        ("10119", 983),
    ]
    assert {postcode["country"] for postcode in found} == {"US"}
    assert all(NearbyPostcode.model_validate(postcode) for postcode in found)
    assert len(responses.calls) == 0  # nothing asked of postcodes.io


@responses.activate
def test_a_surer_phone_is_offered_fewer_zip_codes(device):
    sure = _near(device, new_york.TIMES_SQUARE_PHONE, 150)
    unsure = _near(device, new_york.TIMES_SQUARE_PHONE, 2000)

    assert [postcode["postcode"] for postcode in sure] == ["10036", "10020", "10018"]
    assert len(unsure) > len(sure)
    assert [postcode["postcode"] for postcode in unsure][: len(sure)] == [postcode["postcode"] for postcode in sure]


@responses.activate
def test_a_position_outside_the_us_is_still_postcodes_ios_to_answer(device):
    responses.get("https://api.postcodes.io/postcodes", json={"status": 200, "result": None})

    assert _near(device, (51.5, -0.1), 640.4) == []
    assert "radius=640" in str(responses.calls[0].request.url)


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
def test_a_setups_zip_code_offers_its_subway_stations_and_no_bus_stop(app, client, at_location, tmp_path):
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path))
    responses.get(LOOKUP_URL.format(zip="10036"), json=TIMES_SQUARE_ZIP)

    answer = _post(client, at_location, "postcode", {"postcode": "10036-1234"})

    # As the contract's example of a New York ZIP code: the ZIP code in its county, and the subway's stations.
    _is_the_contracts(answer, SetupPostcodeAnswer, fixtures.load("setup_wizard.json")["new_york_stops"])
    assert answer["postcode"] == {
        "postcode": "10036",
        "latitude": 40.7597,
        "longitude": -73.9918,
        "country": "United States",
        "region": None,
        "admin_district": "New York County",
    }
    # Times Sq's two stations, nearest first; Grand Central's is over a walk away from the ZIP code's place.
    stations = answer["stations"]
    assert sorted((station["id"], station["source"], station["mode"]) for station in stations) == [
        ("MTA:127", "mta", "subway"),
        ("MTA:R16", "mta", "subway"),
    ]
    assert all(station["value"] == {"source": "mta", "id": station["id"]} for station in stations)
    assert [station["distance"] for station in stations] == sorted(station["distance"] for station in stations)
    assert "N" in [line for station in stations for line in station["lines"]]
    assert (answer["bus_stops"], answer["saved"]) == ([], None)


@responses.activate
def test_a_setups_save_in_new_york_saves_the_zip_code_and_its_stations(app, client, at_location, tmp_path):
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path))

    stops = [{"source": "mta", "id": "MTA:127"}, {"source": "mta", "id": "MTA:R16"}]

    answer = _post(client, at_location, "save", {"postcode": "10036", "stops": stops})

    assert answer == {"postcode": "10036", "place": None, "stop_count": 2}
    with app.app_context():
        config = db.session.get_one(DeviceConfig, at_location)
        assert (config.postcode, config.tfl_stop_ids) == ("10036", ["MTA:127", "MTA:R16"])
        assert renderer_config.build(config, pairing_code=None).timezone == "America/New_York"


@pytest.mark.parametrize(
    ("postcode", "stop_ids", "zone"),
    [
        ("10036", [], "America/New_York"),
        ("90012", ["MTA:127"], "America/Los_Angeles"),
        ("", ["MTA:127"], "America/New_York"),
        ("", [], "Europe/London"),
    ],
)
def test_a_us_screen_keeps_its_zip_codes_time(app, tmp_path, postcode, stop_ids, zone):
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path))
    with app.app_context():
        assert renderer_config.timezone(postcode, stop_ids) == zone


def test_without_the_zip_code_data_a_us_screen_keeps_new_yorks_time(app, tmp_path):
    app.config["GEODATA_DIR"] = str(tmp_path)
    with app.app_context():
        assert renderer_config.timezone("90012", []) == "America/New_York"


def test_a_failed_zip_code_zone_lookup_keeps_new_yorks_time_and_the_config(app, tmp_path, caplog):
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path))
    with app.app_context(), patch.object(us_zips, "time_zone", side_effect=OSError):
        assert renderer_config.timezone("90012", []) == "America/New_York"
    assert "Couldn't find a ZIP code's time zone: OSError" in caplog.text
    assert "90012" not in caplog.text
