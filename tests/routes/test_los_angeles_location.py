"""Los Angeles's stops in the routes: the stops near a position, the stop search, a setup's stops, the subscriptions.

LA Metro's rail stations and bus stops are tests/los_angeles.py's, and the ZIP codes' centres tests/new_york.py's, as
scripts/fetch_geodata.py writes them; Zippopotam.us is mocked (responses).
"""

import json
from datetime import datetime

import pytest
import responses
from countdown_api import fixtures
from countdown_api import keys as store_keys
from countdown_api.models import NearbyStopResult, SetupPostcodeAnswer, StopSearchResult

from broker.clients.zippopotam import LOOKUP_URL
from broker.db import db
from broker.models import DeviceConfig
from broker.services import panels, renderer_config, stops
from tests import los_angeles, new_york
from tests.routes.test_new_york_panels import MTA_ALERTS, NWS
from tests.routes.test_touchscreen_panels import PANELS, _stored
from tests.routes.test_touchscreen_setup_api import _is_the_contracts, _post
from tests.routes.test_touchscreen_setup_status import _following, _key_saved, _report
from tests.routes.test_touchscreens import _auth, _paired

# Downtown LA's ZIP code, as Zippopotam.us answers it, at 7th and Flower.
DOWNTOWN_ZIP = {
    "post code": "90017",
    "places": [
        {
            "place name": "Los Angeles",
            "latitude": str(los_angeles.DOWNTOWN[0]),
            "longitude": str(los_angeles.DOWNTOWN[1]),
            "state": "California",
        }
    ],
}


def _geodata(tmp_path) -> str:
    return str(los_angeles.write(new_york.write(tmp_path)))


@pytest.fixture
def device(app, paired_client, tmp_path):
    """Return a client that sends a paired screen's secret, with LA's and New York's data in the app's GEODATA_DIR."""
    app.config["GEODATA_DIR"] = _geodata(tmp_path)
    client, _, secret = paired_client
    client.environ_base["HTTP_AUTHORIZATION"] = f"Bearer {secret}"
    return client


@pytest.fixture
def at_location(app, client, anonymous_client, tmp_path):
    """Return the id of a touchscreen whose setup is at the location step, with the client its owner's phone."""
    app.config["GEODATA_DIR"] = _geodata(tmp_path)
    device_id = _following(app, client)
    _key_saved(client, anonymous_client, device_id)
    assert _report(client, {"soloist_signed_in": True}).step == "location"
    return device_id


@pytest.mark.parametrize(
    ("stop_id", "source"),
    [
        ("LAMETRO:rail:80122S", "lametro"),
        ("LAMETRO:bus:81403", "lametro"),
        ("MTA:127", "mta"),
        ("NSR:StopPlace:58366", "entur"),
        ("490000254W", "tfl"),
    ],
)
def test_an_la_metro_id_is_lametros(stop_id, source):
    assert stops.source_of(stop_id) == source


@responses.activate
def test_the_stops_near_downtown_la_are_metros_rail_stations_and_bus_stops(device):
    latitude, longitude = los_angeles.DOWNTOWN

    found = device.get("/api/stops/near", query_string={"latitude": latitude, "longitude": longitude}).get_json()

    assert found[0] | {"lines": None, "subtitle": None} == {
        "id": "LAMETRO:rail:80122S",
        "name": "7th Street / Metro Center Station",
        "mode": "metro",
        "letter": "",
        "lines": None,
        "subtitle": None,
        "source": "lametro",
        "area": "Los Angeles",
        "indent": False,
        "value": {"source": "lametro", "id": "LAMETRO:rail:80122S"},
        "distance": 21,
    }
    assert [stop["mode"] for stop in found].count("metro") == 3
    assert {stop["source"] for stop in found} == {"lametro"}
    assert all(NearbyStopResult.model_validate(stop) for stop in found)
    assert len(responses.calls) == 0  # nothing asked of TfL


@responses.activate
def test_the_stop_search_lists_la_stops_after_new_yorks(device):
    responses.get("https://api.tfl.gov.uk/StopPoint/Search", json={"matches": []})
    responses.post("https://api.entur.io/journey-planner/v3/graphql", json={"data": {}})
    responses.get("https://api.entur.io/geocoder/v1/autocomplete", json={"features": []})

    found = device.get("/api/stops/search?q=vermont sunset").get_json()

    assert [(stop["id"], stop["mode"], stop["letter"], stop["area"]) for stop in found] == [
        ("LAMETRO:rail:80206S", "metro", "", "Los Angeles"),
        ("LAMETRO:bus:3976", "bus", "NB", "Los Angeles"),
        ("LAMETRO:bus:140959", "bus", "SB", "Los Angeles"),
    ]
    assert found[1]["value"] == {"source": "lametro", "id": "LAMETRO:bus:3976"}
    assert all(StopSearchResult.model_validate(stop) for stop in found)


@responses.activate
def test_a_setups_zip_code_offers_metros_rail_stations_and_bus_stops(client, at_location):
    responses.get(LOOKUP_URL.format(zip="90017"), json=DOWNTOWN_ZIP)

    answer = _post(client, at_location, "postcode", {"postcode": "90017"})

    # As the contract's example of a Los Angeles ZIP code: LA Metro's, by each stop's source; not New York's subway.
    _is_the_contracts(answer, SetupPostcodeAnswer, fixtures.load("setup_wizard.json")["los_angeles_stops"])
    assert (answer["postcode"]["postcode"], answer["postcode"]["country"]) == ("90017", "United States")
    stations, bus_stops = answer["stations"], answer["bus_stops"]
    assert {stop["source"] for stop in stations + bus_stops} == {"lametro"}
    # The three nearest stations and five nearest bus stops, each as Metro names it and nearest first.
    assert [(stop["id"].startswith("LAMETRO:rail:"), stop["mode"]) for stop in stations] == [(True, "metro")] * 3
    assert [(stop["id"].startswith("LAMETRO:bus:"), stop["mode"]) for stop in bus_stops] == [(True, "bus")] * 5
    for kind in (stations, bus_stops):
        assert [stop["distance"] for stop in kind] == sorted(stop["distance"] for stop in kind)
    metro_center = next(station for station in stations if station["name"] == "7th Street / Metro Center Station")
    assert metro_center["value"] == {"source": "lametro", "id": metro_center["id"]}
    assert "E" in metro_center["lines"]
    flower = next(stop for stop in bus_stops if stop["name"] == "Flower / 7th")
    assert flower["letter"] == "SB"
    assert "460" in [line for stop in bus_stops for line in stop["lines"]]
    assert answer["saved"] is None


@responses.activate
def test_a_setups_save_in_los_angeles_saves_its_stops_and_pacific_time(app, client, at_location):
    stop_ids = ["LAMETRO:rail:80122S", "LAMETRO:bus:3674"]

    stops = [{"source": "lametro", "id": stop_id} for stop_id in stop_ids]

    answer = _post(client, at_location, "save", {"postcode": "90012", "stops": stops})

    assert answer == {"postcode": "90012", "place": None, "stop_count": 2}
    with app.app_context():
        config = db.session.get_one(DeviceConfig, at_location)
        assert config.tfl_stop_ids == stop_ids
        built = renderer_config.build(config, pairing_code=None)
        assert [(stop.source, stop.id) for stop in built.arrivals.stops] == [
            ("lametro", stop_id) for stop_id in stop_ids
        ]
        assert built.timezone == "America/Los_Angeles"


def test_la_stops_are_subscribed_for_the_la_metro_provider(app, paired_client, fake_redis, tmp_path):
    app.config["GEODATA_DIR"] = _geodata(tmp_path)
    client, _, _ = paired_client

    client.post("/device", data={"stops_order": "LAMETRO:rail:80122S,LAMETRO:bus:3976,MTA:127", "interval": "20"})

    assert fake_redis.sets["v1:sub:lametro"] == {"LAMETRO:rail:80122S", "LAMETRO:bus:3976"}
    assert fake_redis.sets["v1:sub:mta"] == {"MTA:127"}
    assert "v1:sub:tfl" not in fake_redis.sets


def test_the_settings_page_shows_a_saved_la_stop_and_credits_metro(app, paired_client, tmp_path):
    app.config["GEODATA_DIR"] = _geodata(tmp_path)
    client, device_id, _ = paired_client
    with app.app_context():
        db.session.get_one(DeviceConfig, device_id).tfl_stop_ids = ["LAMETRO:rail:80122S", "LAMETRO:bus:140959"]
        db.session.commit()

    page = client.get(f"/device/{device_id}").get_data(as_text=True)

    assert "7th Street / Metro Center Station" in page
    assert 'class="mode-icon mode-lametro"' in page
    assert "Data: LA Metro" in page


def test_a_us_screen_with_only_la_stops_has_its_nws_alerts_and_no_mta_alerts(app, client, tmp_path, monkeypatch):
    monkeypatch.setattr(panels, "clock", lambda: datetime.fromisoformat(MTA_ALERTS["value"]["fetched_at"]))
    device_id = _paired(app, client)
    app.config["GEODATA_DIR"] = _geodata(tmp_path)
    config = {
        **PANELS["config"],
        "arrivals": {"stops": [{"source": "lametro", "id": "LAMETRO:rail:80122S"}]},
        "notice_board": {"postcode": "90012", "country": "US"},
        "parcels": {"enabled": False},
    }
    store = _stored(app, device_id, config)
    # The NWS's alerts as stored for a Los Angeles ZIP code, and the MTA's for the whole subway.
    store[store_keys.nws("90012")] = json.dumps(NWS["10036"]["value"])
    store[MTA_ALERTS["key"]] = json.dumps(MTA_ALERTS["value"])

    notices = client.get("/api/devices/notices", headers=_auth()).get_json()

    assert notices["nws"] == NWS["10036"]["value"]
    assert notices.get("mta_alerts") is None
    assert (notices["tfl_stops"], notices["entur_stops"]) == ([], [])


def test_the_about_page_lists_los_angeles(client):
    page = client.get("/about").get_data(as_text=True)

    assert "LA Metro" in page
