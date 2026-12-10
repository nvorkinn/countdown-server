"""Test the location step of the phone wizard's API (/device/<id>/setup/api/location/...).

The phone posts where it is, picks or types a postcode, ticks the stops near it, and the save sets the touchscreen's
notice board, weather and arrivals and ends the step. Positions are posted, never in an address, and nothing is logged.
The Spotify and Soloist key calls are in test_touchscreen_setup_status.py, with the steps they belong to.
"""

import logging
from urllib.parse import parse_qsl, urlsplit

import pytest
import responses
from countdown_api import fixtures

from broker.clients.postcodes_io import API_BASE as POSTCODES_IO
from broker.clients.tfl import API_BASE as TFL
from broker.db import db
from broker.models import DeviceConfig, TouchscreenSetup
from broker.routes import setup_api
from broker.services import geoip
from tests.routes.test_touchscreen_setup_status import _api, _following, _key_saved, _report, _status
from tests.routes.test_touchscreens import _auth

EXAMPLE = fixtures.load("locate.json")
POSITION = EXAMPLE["near_postcodes_request"]
POSTCODE = EXAMPLE["postcode"]
PLACE = {
    "id": 2643743,
    "name": "London",
    "label": "London, England, United Kingdom",
    "country_code": "GB",
    "latitude": 51.50853,
    "longitude": -0.12574,
}


@pytest.fixture
def at_location(app, client, anonymous_client):
    """Return the id of a touchscreen whose setup is at the location step, with the client its owner's phone."""
    device_id = _following(app, client)
    _key_saved(client, anonymous_client, device_id)
    assert _report(client, {"soloist_signed_in": True}).step == "location"
    return device_id


def _post(client, device_id, call, body=None, status=200):
    """Call one of the location step's routes; return its answer, which nothing may keep."""
    response = _api(client, device_id, f"location/{call}", body)
    assert response.status_code == status, response.get_data(as_text=True)
    assert response.headers["Cache-Control"] == "no-store"
    return response.get_json()


def _postcodes_io_finds(*postcodes):
    responses.get(f"{POSTCODES_IO}/postcodes", json={"status": 200, "result": list(postcodes) or None})


def _postcodes_io_knows(postcode=POSTCODE):
    responses.get(
        f"{POSTCODES_IO}/postcodes/{postcode['postcode'].replace(' ', '%20')}",
        json={"status": 200, "result": postcode | {"quality": 1}},
    )


def _tfl_finds(*stop_points):
    responses.get(f"{TFL}/StopPoint", json={"stopPoints": list(stop_points)})


def _tube(naptan_id, name, distance, *lines):
    return {
        "naptanId": naptan_id,
        "commonName": name,
        "stopType": "NaptanMetroStation",
        "modes": ["tube"],
        "lines": [{"id": line.lower(), "name": line} for line in lines],
        "distance": distance,
    }


def _bus(naptan_id, name, letter, distance, *routes):
    return {
        "naptanId": naptan_id,
        "commonName": name,
        "stopType": "NaptanPublicBusCoachTram",
        "modes": ["bus"],
        "stopLetter": letter,
        "lines": [{"id": route.lower(), "name": route} for route in routes],
        "distance": distance,
    }


def _weather_is(monkeypatch, place=PLACE):
    """Have the position be in `place`, as the place data and Open-Meteo would say; None for a place neither knows."""
    located = geoip.Located("London", 51.50853, -0.12574) if place else None
    monkeypatch.setattr(geoip, "place_near", lambda *_: located)
    monkeypatch.setattr(setup_api.weather, "search_places", lambda _: [place] if place else [])


# --- the step, and leaving it -----------------------------------------------------------------------


def test_the_step_says_whether_a_postcode_is_a_zip_code(app, client, at_location):
    url = f"/device/{at_location}/setup/api/location"

    outside = client.get(url)
    assert (outside.status_code, outside.get_json()) == (200, {"us": False})
    assert outside.headers["Cache-Control"] == "no-store"
    _in_us(app, at_location)
    assert client.get(url).get_json() == {"us": True}


@pytest.mark.parametrize("call", ["near", "postcode", "save"])
@responses.activate
def test_away_from_the_step_nothing_is_looked_up_or_saved(app, client, call):
    device_id = _following(app, client)

    answer = _post(client, device_id, call, {"postcode": "SE17 2PU"} | POSITION, status=409)

    assert answer == {"error": "not_at_step"}
    assert client.get(f"/device/{device_id}/setup/api/location").status_code == 409
    assert len(responses.calls) == 0


def test_skipping_ends_the_step_and_saves_nothing(app, client, at_location):
    response = _api(client, at_location, "location/skip")

    assert (response.status_code, response.get_data()) == (204, b"")
    assert _status(client).step == "presence"
    with app.app_context():
        assert not db.session.get_one(DeviceConfig, at_location).postcode


# --- the postcodes near the phone ------------------------------------------------------------------


@responses.activate
def test_the_phones_position_gets_the_best_guess_and_the_rest_in_order(client, at_location):
    found = [{**postcode, "country": "England"} for postcode in EXAMPLE["near_postcodes"]]
    _postcodes_io_finds(*found)

    answer = _post(client, at_location, "near", POSITION)

    nearest, others = found[0]["postcode"], sorted(postcode["postcode"] for postcode in found[1:])
    assert answer == {"us": False, "postcodes": [nearest, *others]}
    # Asked of postcodes.io, as far out as the phone is unsure.
    assert len(responses.calls) == 1
    asked = dict(parse_qsl(urlsplit(str(responses.calls[0].request.url)).query))
    assert asked == {
        "lon": str(POSITION["longitude"]),
        "lat": str(POSITION["latitude"]),
        "limit": "10",
        "radius": "200",
    }


@pytest.mark.parametrize(
    "position",
    [
        {},
        {"latitude": 51.5},
        {"latitude": "51.5", "longitude": "-0.1"},
        {"latitude": True, "longitude": 0},
        {"latitude": 91, "longitude": 0},
        {"latitude": 51.5, "longitude": 181},
        {"latitude": None, "longitude": 0},
    ],
)
@responses.activate
def test_a_position_that_isnt_one_is_refused(client, at_location, position):
    assert _post(client, at_location, "near", position, status=422) == {"error": "no_position"}
    assert len(responses.calls) == 0


@responses.activate
def test_with_no_postcode_near_there_are_none_to_offer(client, at_location):
    _postcodes_io_finds()

    assert _post(client, at_location, "near", {"latitude": 59.91, "longitude": 10.75}) == {
        "us": False,
        "postcodes": [],
    }


@responses.activate
def test_when_postcodes_io_fails_there_are_none_and_no_position_is_logged(client, at_location, caplog):
    responses.get(f"{POSTCODES_IO}/postcodes", status=503)

    with caplog.at_level(logging.DEBUG):
        answer = _post(client, at_location, "near", POSITION | {"accuracy": -5})

    assert answer == {"us": False, "postcodes": []}
    assert str(POSITION["latitude"]) not in caplog.text


# --- a postcode picked or typed, and its stops ------------------------------------------------------


@responses.activate
def test_a_postcode_answers_the_stations_and_bus_stops_near_it(client, at_location):
    _postcodes_io_knows()
    _tfl_finds(
        _bus("490014501K", "Westmoreland Road", "K", 136.2, "40", "68", "176", "468", "N68", "12", "148", "171"),
        _tube("940GZZLUKNG", "Kennington Underground Station", 1062.0, "Northern"),
        _tube("940GZZLUEAC", "Elephant & Castle Underground Station", 1198.4, "Bakerloo", "Northern"),
    )

    answer = _post(client, at_location, "postcode", {"postcode": " se172pu "})

    assert answer == {
        "saved": None,
        "us": False,
        # The postcode in its canonical form, with where it is, for the save.
        "place": {
            "postcode": POSTCODE["postcode"],
            "latitude": POSTCODE["latitude"],
            "longitude": POSTCODE["longitude"],
        },
        "subway": False,
        "lametro": False,
        # Stations by their own names, their lines in TfL's colours.
        "stations": [
            {
                "id": "940GZZLUKNG",
                "name": "Kennington",
                "distance": "1.1 km",
                "bullets": False,
                "lines": [{"name": "Northern", "background": "#111111", "text": "#ffffff"}],
            },
            {
                "id": "940GZZLUEAC",
                "name": "Elephant & Castle",
                "distance": "1.2 km",
                "bullets": False,
                "lines": [
                    {"name": "Bakerloo", "background": "#a45a2a", "text": "#ffffff"},
                    {"name": "Northern", "background": "#111111", "text": "#ffffff"},
                ],
            },
        ],
        # A bus stop with its letter, its first six routes, and the rest counted.
        "bus_stops": [
            {
                "id": "490014501K",
                "name": "Westmoreland Road",
                "letter": "K",
                "plain": False,
                "distance": "140 m",
                "routes": ["40", "68", "176", "468", "N68", "12"],
                "more_routes": 2,
            }
        ],
    }
    assert _status(client).step == "location"


@responses.activate
def test_only_so_many_stations_and_bus_stops_are_offered(client, at_location):
    _postcodes_io_knows()
    _tfl_finds(
        *(_tube(f"940GZZLU{n}", f"Station {n} Underground Station", 300 + n, "Victoria") for n in range(7)),
        *(_bus(f"49000000{n}A", f"Stop {n}", "A", 100 + n, "1") for n in range(8)),
    )

    answer = _post(client, at_location, "postcode", {"postcode": POSTCODE["postcode"]})

    assert (len(answer["stations"]), len(answer["bus_stops"])) == (5, 5)


@pytest.mark.parametrize("typed", ["", "nowhere", "SE17", "SW1A 1AA and more"])
@responses.activate
def test_what_isnt_a_postcode_is_refused(client, at_location, typed):
    answer = _post(client, at_location, "postcode", {"postcode": typed}, status=422)

    assert answer == {"error": "not_a_postcode", "us": False}
    assert len(responses.calls) == 0


@responses.activate
def test_a_postcode_no_one_knows_is_unknown(client, at_location):
    responses.get(f"{POSTCODES_IO}/postcodes/ZZ9%209ZZ", status=404, json={"status": 404})

    assert _post(client, at_location, "postcode", {"postcode": "zz99zz"}, status=422) == {
        "error": "unknown",
        "us": False,
    }


@responses.activate
def test_a_postcode_that_cant_be_looked_up_can_be_tried_again(client, at_location):
    responses.get(f"{POSTCODES_IO}/postcodes/SE17%202PU", status=503)

    assert _post(client, at_location, "postcode", {"postcode": "SE17 2PU"}, status=422) == {
        "error": "unavailable",
        "us": False,
    }
    assert _status(client).step == "location"


# --- the save ---------------------------------------------------------------------------------------


@responses.activate
def test_the_save_sets_the_postcode_the_weather_and_the_stops_and_ends_the_step(app, client, at_location, monkeypatch):
    _weather_is(monkeypatch)
    body = {
        "postcode": POSTCODE["postcode"],
        "latitude": POSTCODE["latitude"],
        "longitude": POSTCODE["longitude"],
        "stop_ids": ["940GZZLUKNG", "490014501K"],
    }

    answer = _post(client, at_location, "save", body)

    assert answer == {"saved": {"postcode": POSTCODE["postcode"], "place": "London", "stop_count": 2}}
    with app.app_context():
        config = db.session.get_one(DeviceConfig, at_location)
        assert config.postcode == POSTCODE["postcode"]
        assert (config.weather_place_id, config.weather_location) == (PLACE["id"], "London")
        assert config.tfl_stop_ids == ["940GZZLUKNG", "490014501K"]
        assert db.session.get_one(TouchscreenSetup, at_location).location_done_at is not None
    # Both screens move on, and the touchscreen reads what was saved in its config.
    assert _status(client).step == "presence"
    saved = client.get("/api/devices/config", headers=_auth()).get_json()
    assert saved["notice_board"]["postcode"] == POSTCODE["postcode"]
    assert [stop["id"] for stop in saved["arrivals"]["stops"]] == ["940GZZLUKNG", "490014501K"]


@responses.activate
def test_with_no_stops_ticked_the_arrivals_stay_as_they_were(app, client, at_location, monkeypatch):
    _weather_is(monkeypatch)
    with app.app_context():
        db.session.get_one(DeviceConfig, at_location).tfl_stop_ids = ["940GZZLUOVL"]
        db.session.commit()
    body = {"postcode": POSTCODE["postcode"], "latitude": 51.48, "longitude": -0.09, "stop_ids": []}

    assert _post(client, at_location, "save", body)["saved"]["stop_count"] == 0
    with app.app_context():
        assert db.session.get_one(DeviceConfig, at_location).tfl_stop_ids == ["940GZZLUOVL"]


@responses.activate
def test_a_weather_place_that_cant_be_found_doesnt_stop_the_save(app, client, at_location, monkeypatch):
    _weather_is(monkeypatch, place=None)
    with app.app_context():
        before = db.session.get_one(DeviceConfig, at_location).weather_location
    body = {"postcode": POSTCODE["postcode"], "latitude": 51.48, "longitude": -0.09, "stop_ids": ["940GZZLUKNG"]}

    answer = _post(client, at_location, "save", body)

    assert answer == {"saved": {"postcode": POSTCODE["postcode"], "place": None, "stop_count": 1}}
    with app.app_context():
        config = db.session.get_one(DeviceConfig, at_location)
        assert config.postcode == POSTCODE["postcode"]
        assert config.weather_location == before


@responses.activate
def test_the_weather_stays_as_it_was_when_open_meteo_cant_be_asked(app, client, at_location, monkeypatch):
    monkeypatch.setattr(geoip, "place_near", lambda *position: geoip.Located("London", *position))

    def unavailable(_):
        raise setup_api.weather.GeocodingUnavailableError

    monkeypatch.setattr(setup_api.weather, "search_places", unavailable)
    body = {"postcode": POSTCODE["postcode"], "latitude": 51.48, "longitude": -0.09}

    assert _post(client, at_location, "save", body)["saved"]["place"] is None
    assert _status(client).step == "presence"


@pytest.mark.parametrize("position", [{}, {"latitude": None, "longitude": None}, {"latitude": "x", "longitude": 1}])
@responses.activate
def test_a_save_without_a_position_sets_the_postcode_alone(app, client, at_location, position):
    answer = _post(client, at_location, "save", {"postcode": POSTCODE["postcode"]} | position)

    assert answer == {"saved": {"postcode": POSTCODE["postcode"], "place": None, "stop_count": 0}}
    with app.app_context():
        assert db.session.get_one(DeviceConfig, at_location).postcode == POSTCODE["postcode"]


@responses.activate
def test_a_save_of_what_isnt_a_postcode_saves_nothing(app, client, at_location):
    body = {"postcode": "nowhere", "stop_ids": ["940GZZLUKNG"]}

    assert _post(client, at_location, "save", body, status=422) == {"error": "not_a_postcode"}
    assert _status(client).step == "location"
    with app.app_context():
        config = db.session.get_one(DeviceConfig, at_location)
        assert not config.postcode
        assert not config.tfl_stop_ids


def test_a_save_whose_stops_arent_a_list_of_ids_is_a_400(client, at_location):
    answer = _post(client, at_location, "save", {"postcode": POSTCODE["postcode"], "stop_ids": "all"}, status=400)

    assert "stop_ids" in answer["error"]
    assert _status(client).step == "location"


@responses.activate
def test_a_save_takes_no_more_stops_than_are_offered(app, client, at_location):
    body = {"postcode": POSTCODE["postcode"], "stop_ids": [f"49000000{n}A" for n in range(12)]}

    assert _post(client, at_location, "save", body)["saved"]["stop_count"] == 10
    with app.app_context():
        assert len(db.session.get_one(DeviceConfig, at_location).tfl_stop_ids) == 10


@responses.activate
def test_a_postcode_with_no_stops_near_is_saved_at_once(app, client, at_location, monkeypatch):
    _weather_is(monkeypatch)
    _postcodes_io_knows()
    _tfl_finds()

    answer = _post(client, at_location, "postcode", {"postcode": POSTCODE["postcode"]})

    assert answer == {"saved": {"postcode": POSTCODE["postcode"], "place": "London", "stop_count": 0}}
    assert _status(client).step == "presence"


@responses.activate
def test_when_tfl_fails_the_postcode_is_saved_without_stops_logging_no_position(
    app, client, at_location, monkeypatch, caplog
):
    _weather_is(monkeypatch)
    _postcodes_io_knows()
    responses.get(f"{TFL}/StopPoint", status=500)

    with caplog.at_level(logging.DEBUG):
        answer = _post(client, at_location, "postcode", {"postcode": POSTCODE["postcode"]})

    assert answer["saved"]["stop_count"] == 0
    assert str(POSTCODE["latitude"]) not in caplog.text


# --- a ZIP code in the US -------------------------------------------------------------------------


def _in_us(app, device_id):
    with app.app_context():
        db.session.get_one(DeviceConfig, device_id).weather_country_code = "US"
        db.session.commit()


def test_zip_codes_found_near_the_phone_are_zip_codes(client, at_location, monkeypatch):
    found = [{"postcode": "10036", "latitude": 40.76, "longitude": -73.99, "distance": 120, "country": "US"}]
    monkeypatch.setattr(setup_api, "_postcodes_near", lambda *_: found)

    assert _post(client, at_location, "near", POSITION) == {"us": True, "postcodes": ["10036"]}


def test_with_none_near_a_screen_whose_weather_is_in_the_us_is_asked_for_its_zip_code(
    app, client, at_location, monkeypatch
):
    _in_us(app, at_location)
    monkeypatch.setattr(setup_api, "_postcodes_near", lambda *_: [])

    assert _post(client, at_location, "near", POSITION) == {"us": True, "postcodes": []}


def test_a_typed_zip_code_is_called_one_and_a_typed_postcode_a_postcode(app, client, at_location, monkeypatch):
    # Whatever the screen's weather says, what was typed tells.
    _in_us(app, at_location)
    monkeypatch.setattr(setup_api.setup_location, "find_postcode", lambda _: None)

    zip_code = _post(client, at_location, "postcode", {"postcode": "10036"}, status=422)
    postcode = _post(client, at_location, "postcode", {"postcode": "SE17 2PU"}, status=422)

    assert zip_code == {"error": "unknown", "us": True}
    assert postcode == {"error": "unknown", "us": False}
