"""Test the location step of the phone wizard's API (/device/<id>/setup/api/location/...).

The phone posts where it is, picks or types a postcode, ticks the stops near it, and the save sets the touchscreen's
notice board, weather and arrivals and ends the step. Positions are posted, never in an address, and nothing is logged.
The Spotify and Soloist key calls are in test_touchscreen_setup_status.py, with the steps they belong to.

What each route takes and answers is the store contract's, whose examples are its fixture setup_wizard.json (and
locate.json's for the postcodes near): the answers here are checked against its models and those examples.
"""

import logging
from urllib.parse import parse_qsl, urlsplit

import pytest
import responses
from countdown_api import fixtures
from countdown_api.models import (
    NearbyPostcode,
    NearPostcodesRequest,
    SetupError,
    SetupLocated,
    SetupPostcodeAnswer,
    SetupPostcodeRequest,
    SetupSaved,
    SetupSaveRequest,
)

from broker.clients.kartverket import ADDRESS_SEARCH_URL as KARTVERKET
from broker.clients.postcodes_io import API_BASE as POSTCODES_IO
from broker.clients.tfl import API_BASE as TFL
from broker.db import db
from broker.models import DeviceConfig, TouchscreenSetup
from broker.routes import setup_api
from broker.services import geoip
from tests.routes.test_touchscreen_setup_status import _api, _following, _key_saved, _report, _status
from tests.routes.test_touchscreens import _auth

EXAMPLE = fixtures.load("locate.json")
WIZARD = fixtures.load("setup_wizard.json")
POSITION = EXAMPLE["near_postcodes_request"]
POSTCODE = EXAMPLE["postcode"]
LONDON = WIZARD["london_stops"]
TICKED = WIZARD["save_request"]["stops"]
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
    """Call one of the location step's routes; return its answer, which nothing may keep.

    A refusal the wizard words (a 409 or a 422) is the contract's SetupError, as its example of that error is.
    """
    response = _api(client, device_id, f"location/{call}", body)
    assert response.status_code == status, response.get_data(as_text=True)
    assert response.headers["Cache-Control"] == "no-store"
    answer = response.get_json()
    if status in {409, 422}:
        _refused_as_the_contract_says(status, answer)
    return answer


def _refused_as_the_contract_says(status, answer):
    """Check a refusal is the contract's SetupError, with the status and no field its example of that error lacks."""
    SetupError.model_validate(answer)
    example = WIZARD["errors"][answer["error"]]
    assert status == example["status"]
    assert answer.keys() <= example["body"].keys()


def _same_fields(answer, example):
    """Whether an answer has an example's fields, all the way down; their types are for the contract's models."""
    if isinstance(answer, dict) and isinstance(example, dict):
        return answer.keys() == example.keys() and all(_same_fields(answer[key], example[key]) for key in example)
    if isinstance(answer, list) and isinstance(example, list) and example:
        return all(_same_fields(item, example[0]) for item in answer)
    return True


def _is_the_contracts(answer, model, example):
    """Check an answer is one the contract's model allows, with every field its example of it has, and no other."""
    model.model_validate(answer)
    assert _same_fields(answer, example), answer


def _postcodes_io_finds(*postcodes):
    responses.get(f"{POSTCODES_IO}/postcodes", json={"status": 200, "result": list(postcodes) or None})


def _postcodes_io_knows(postcode=POSTCODE):
    responses.get(
        f"{POSTCODES_IO}/postcodes/{postcode['postcode'].replace(' ', '%20')}",
        json={"status": 200, "result": postcode | {"quality": 1}},
    )


def _tfl_finds(*stop_points):
    responses.get(f"{TFL}/StopPoint", json={"stopPoints": list(stop_points)})


def _tfl_has(stops):
    """Have TfL find the contract's stops (NearbyStopResult each) near a position."""
    _tfl_finds(
        *(
            _tube(stop["id"], stop["name"], stop["distance"], *stop["lines"])
            if stop["mode"] == "tube"
            else _bus(stop["id"], stop["name"], stop["letter"], stop["distance"], *stop["lines"])
            for stop in stops
        )
    )


def _but_for_wording(answer):
    """Return a postcode's answer without what the server words in its own way for one of TfL's stops.

    Its subtitle ("Underground • Northern"), and a Tube station's name, which the server answers without its
    "Underground Station" (clients/tfl.py) where the contract's example has TfL's own.
    """

    def plain(stop):
        return stop | {"subtitle": "", "name": stop["name"].removesuffix(" Underground Station")}

    return answer | {kind: [plain(stop) for stop in answer[kind]] for kind in ("stations", "bus_stops")}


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
    assert (outside.status_code, outside.get_json()) == (200, WIZARD["located"])
    SetupLocated.model_validate(outside.get_json())
    assert outside.headers["Cache-Control"] == "no-store"
    _in_us(app, at_location)
    assert client.get(url).get_json() == {"us": True}


@pytest.mark.parametrize("call", ["near", "postcode", "save"])
@responses.activate
def test_away_from_the_step_nothing_is_looked_up_or_saved(app, client, call):
    device_id = _following(app, client)

    answer = _post(client, device_id, call, {"postcode": "SE17 2PU"} | POSITION, status=409)

    assert answer == WIZARD["errors"]["not_at_step"]["body"]
    located = client.get(f"/device/{device_id}/setup/api/location")
    assert (located.status_code, located.get_json()) == (409, answer)
    assert len(responses.calls) == 0


def test_skipping_ends_the_step_and_saves_nothing(app, client, at_location):
    response = _api(client, at_location, "location/skip")

    assert (response.status_code, response.get_data()) == (204, b"")
    assert _status(client).step == "presence"
    with app.app_context():
        assert not db.session.get_one(DeviceConfig, at_location).postcode


# --- the postcodes near the phone ------------------------------------------------------------------


@responses.activate
def test_the_phones_position_gets_the_postcodes_nearest_it_nearest_first(client, at_location):
    NearPostcodesRequest.model_validate(POSITION)
    found = [{**postcode, "country": "England"} for postcode in EXAMPLE["near_postcodes"]]
    _postcodes_io_finds(*found)

    answer = _post(client, at_location, "near", POSITION)

    # What POST /api/postcodes/near answers (test_near_postcodes.py): the contract's example, not sorted again.
    assert answer == EXAMPLE["near_postcodes"]
    for postcode in answer:
        NearbyPostcode.model_validate(postcode)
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
    assert _post(client, at_location, "near", position, status=422) == WIZARD["errors"]["no_position"]["body"]
    assert len(responses.calls) == 0


@responses.activate
def test_with_no_postcode_near_there_are_none_to_offer(client, at_location):
    _postcodes_io_finds()

    assert _post(client, at_location, "near", {"latitude": 59.91, "longitude": 10.75}) == []


@responses.activate
def test_when_postcodes_io_fails_there_are_none_and_no_position_is_logged(client, at_location, caplog):
    responses.get(f"{POSTCODES_IO}/postcodes", status=503)

    with caplog.at_level(logging.DEBUG):
        answer = _post(client, at_location, "near", POSITION | {"accuracy": -5})

    assert answer == []
    assert str(POSITION["latitude"]) not in caplog.text


# --- a postcode picked or typed, and its stops ------------------------------------------------------


@responses.activate
def test_a_postcode_answers_where_it_is_and_the_stations_and_bus_stops_near_it(client, at_location):
    SetupPostcodeRequest.model_validate(WIZARD["postcode_request"])
    _postcodes_io_knows()
    _tfl_has(EXAMPLE["stops_near"])

    answer = _post(client, at_location, "postcode", WIZARD["postcode_request"])

    # The contract's example: the postcode as GET /api/postcodes/lookup answers it, and the stops as GET
    # /api/stops/near does, the stations apart from the bus stops and each nearest first. Nothing is saved yet.
    _is_the_contracts(answer, SetupPostcodeAnswer, LONDON)
    assert _but_for_wording(answer) == _but_for_wording(LONDON)
    assert _status(client).step == "location"


@responses.activate
def test_a_postcodes_stops_are_the_ones_the_stops_near_it_route_answers(client, at_location):
    _postcodes_io_knows()
    _tfl_has(EXAMPLE["stops_near"])

    answer = _post(client, at_location, "postcode", {"postcode": " se17  2pu "})

    near = client.get("/api/stops/near", query_string=EXAMPLE["near_query"]).get_json()
    assert answer["postcode"] == POSTCODE
    assert answer["stations"] == [stop for stop in near if stop["mode"] == "tube"]
    assert answer["bus_stops"] == [stop for stop in near if stop["mode"] == "bus"]


@responses.activate
def test_only_so_many_stations_and_bus_stops_are_offered(client, at_location):
    _postcodes_io_knows()
    _tfl_finds(
        *(_tube(f"940GZZLU{n}", f"Station {n} Underground Station", 300 + n, "Victoria") for n in range(7)),
        *(_bus(f"49000000{n}A", f"Stop {n}", "A", 100 + n, "1") for n in range(8)),
    )

    answer = _post(client, at_location, "postcode", {"postcode": POSTCODE["postcode"]})

    assert (len(answer["stations"]), len(answer["bus_stops"])) == (5, 5)
    # The nearest of each.
    assert [stop["distance"] for stop in answer["stations"]] == [300, 301, 302, 303, 304]
    assert [stop["distance"] for stop in answer["bus_stops"]] == [100, 101, 102, 103, 104]
    SetupPostcodeAnswer.model_validate(answer)


@pytest.mark.parametrize("typed", ["", "nowhere", "SE17", "SW1A 1AA and more"])
@responses.activate
def test_what_isnt_a_postcode_is_refused(client, at_location, typed):
    answer = _post(client, at_location, "postcode", {"postcode": typed}, status=422)

    assert answer == WIZARD["errors"]["not_a_postcode"]["body"]
    assert len(responses.calls) == 0


def test_a_request_with_no_postcode_is_one_that_isnt_a_postcode(client, at_location):
    assert _post(client, at_location, "postcode", {}, status=422) == WIZARD["errors"]["not_a_postcode"]["body"]
    assert "postcode" in _post(client, at_location, "postcode", {"postcode": 5}, status=400)["error"]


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

    answer = _post(client, at_location, "postcode", {"postcode": "SE17 2PU"}, status=422)

    assert answer == WIZARD["errors"]["unavailable"]["body"]
    assert _status(client).step == "location"


# --- the save ---------------------------------------------------------------------------------------


@responses.activate
def test_the_save_sets_the_postcode_the_weather_and_the_stops_and_ends_the_step(app, client, at_location, monkeypatch):
    _weather_is(monkeypatch)
    # The contract's example: the postcode as it was answered, its position, and the values of two of its results.
    body = WIZARD["save_request"]
    SetupSaveRequest.model_validate(body)
    assert body == {key: POSTCODE[key] for key in ("postcode", "latitude", "longitude")} | {"stops": TICKED}
    assert all(stop in [found["value"] for found in LONDON["stations"] + LONDON["bus_stops"]] for stop in TICKED)

    answer = _post(client, at_location, "save", body)

    assert answer == WIZARD["saved"]
    SetupSaved.model_validate(answer)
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
    body = {"postcode": POSTCODE["postcode"], "latitude": 51.48, "longitude": -0.09, "stops": []}

    assert _post(client, at_location, "save", body)["stop_count"] == 0
    with app.app_context():
        assert db.session.get_one(DeviceConfig, at_location).tfl_stop_ids == ["940GZZLUOVL"]


@responses.activate
def test_a_weather_place_that_cant_be_found_doesnt_stop_the_save(app, client, at_location, monkeypatch):
    _weather_is(monkeypatch, place=None)
    with app.app_context():
        before = db.session.get_one(DeviceConfig, at_location).weather_location
    body = {"postcode": POSTCODE["postcode"], "latitude": 51.48, "longitude": -0.09, "stops": TICKED[:1]}

    answer = _post(client, at_location, "save", body)

    assert answer == {"postcode": POSTCODE["postcode"], "place": None, "stop_count": 1}
    SetupSaved.model_validate(answer)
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

    assert _post(client, at_location, "save", body)["place"] is None
    assert _status(client).step == "presence"


@pytest.mark.parametrize("position", [{}, {"latitude": None, "longitude": None}, {"latitude": "x", "longitude": 1}])
@responses.activate
def test_a_save_without_a_position_sets_the_postcode_alone(app, client, at_location, position):
    answer = _post(client, at_location, "save", {"postcode": POSTCODE["postcode"]} | position)

    assert answer == {"postcode": POSTCODE["postcode"], "place": None, "stop_count": 0}
    with app.app_context():
        assert db.session.get_one(DeviceConfig, at_location).postcode == POSTCODE["postcode"]


@pytest.mark.parametrize("postcode", [{"postcode": "nowhere"}, {"postcode": ""}, {}])
@responses.activate
def test_a_save_of_what_isnt_a_postcode_saves_nothing(app, client, at_location, postcode):
    body = postcode | {"stops": TICKED}

    assert _post(client, at_location, "save", body, status=422) == {"error": "not_a_postcode"}
    assert _status(client).step == "location"
    with app.app_context():
        config = db.session.get_one(DeviceConfig, at_location)
        assert not config.postcode
        assert not config.tfl_stop_ids


@pytest.mark.parametrize(
    ("stops", "named"),
    [
        ("all", "stops"),
        (["940GZZLUKNG"], "stops.0"),
        ([{"id": "940GZZLUKNG"}], "stops.0.source"),
        ([{"source": "bus", "id": "940GZZLUKNG"}], "stops.0.source"),
    ],
)
def test_a_save_whose_stops_arent_results_values_is_a_400(client, at_location, stops, named):
    answer = _post(client, at_location, "save", {"postcode": POSTCODE["postcode"], "stops": stops}, status=400)

    assert named in answer["error"]
    assert _status(client).step == "location"


@responses.activate
def test_a_save_of_a_stop_that_isnt_its_sources_saves_nothing(app, client, at_location):
    # A New York station's id, said to be TfL's: not the value of any result.
    body = {"postcode": POSTCODE["postcode"], "stops": [*TICKED, {"source": "tfl", "id": "MTA:127"}]}

    answer = _post(client, at_location, "save", body, status=400)

    assert "source" in answer["error"]
    assert _status(client).step == "location"
    with app.app_context():
        config = db.session.get_one(DeviceConfig, at_location)
        assert not config.postcode
        assert not config.tfl_stop_ids


@responses.activate
def test_a_save_takes_no_more_stops_than_are_offered(app, client, at_location):
    stops = [{"source": "tfl", "id": f"49000000{n}A"} for n in range(12)]

    assert _post(client, at_location, "save", {"postcode": POSTCODE["postcode"], "stops": stops})["stop_count"] == 10
    with app.app_context():
        assert db.session.get_one(DeviceConfig, at_location).tfl_stop_ids == [stop["id"] for stop in stops[:10]]


@responses.activate
def test_what_else_a_wizard_sends_is_ignored(client, at_location):
    # A field this server doesn't know, as a later wizard's might be: the rest is taken as it is.
    _postcodes_io_finds()

    assert _post(client, at_location, "near", POSITION | {"heading": 90}) == []
    assert _post(client, at_location, "save", {"postcode": POSTCODE["postcode"], "floor": 2}) == {
        "postcode": POSTCODE["postcode"],
        "place": None,
        "stop_count": 0,
    }


@responses.activate
def test_a_postcode_with_no_stops_near_is_saved_at_once(app, client, at_location, monkeypatch):
    _weather_is(monkeypatch)
    _postcodes_io_knows()
    _tfl_finds()

    answer = _post(client, at_location, "postcode", {"postcode": POSTCODE["postcode"]})

    assert answer == {
        "postcode": POSTCODE,
        "stations": [],
        "bus_stops": [],
        "saved": {"postcode": POSTCODE["postcode"], "place": "London", "stop_count": 0},
    }
    assert _status(client).step == "presence"


@responses.activate
def test_a_norwegian_postcode_has_no_stops_to_offer_and_is_saved_at_once(app, client, at_location, monkeypatch):
    # The contract's example of it: Oslo's 0150, where Kartverket has its first address.
    example = WIZARD["saved_at_once"]
    oslo = example["postcode"]
    address = {
        "representasjonspunkt": {"lat": oslo["latitude"], "lon": oslo["longitude"]},
        "kommunenavn": oslo["admin_district"].upper(),
    }
    responses.get(KARTVERKET, json={"adresser": [address]})
    _weather_is(monkeypatch, PLACE | {"name": example["saved"]["place"]})

    answer = _post(client, at_location, "postcode", {"postcode": oslo["postcode"]})

    assert answer == example
    SetupPostcodeAnswer.model_validate(answer)
    assert _status(client).step == "presence"
    with app.app_context():
        assert db.session.get_one(DeviceConfig, at_location).postcode == oslo["postcode"]


@responses.activate
def test_when_tfl_fails_the_postcode_is_saved_without_stops_logging_no_position(
    app, client, at_location, monkeypatch, caplog
):
    _weather_is(monkeypatch)
    _postcodes_io_knows()
    responses.get(f"{TFL}/StopPoint", status=500)

    with caplog.at_level(logging.DEBUG):
        answer = _post(client, at_location, "postcode", {"postcode": POSTCODE["postcode"]})

    assert (answer["stations"], answer["bus_stops"], answer["saved"]["stop_count"]) == ([], [], 0)
    assert str(POSTCODE["latitude"]) not in caplog.text


# --- a ZIP code in the US -------------------------------------------------------------------------


def _in_us(app, device_id):
    with app.app_context():
        db.session.get_one(DeviceConfig, device_id).weather_country_code = "US"
        db.session.commit()


def test_zip_codes_found_near_the_phone_are_answered_as_they_were_found(client, at_location, monkeypatch):
    # The ZIP code the phone is in first, though the next one's centre is nearer (us_zips).
    found = [
        {"postcode": "10036", "latitude": 40.76, "longitude": -73.99, "distance": 420, "country": "US"},
        {"postcode": "10018", "latitude": 40.755, "longitude": -73.993, "distance": 120, "country": "US"},
    ]
    monkeypatch.setattr(setup_api, "_postcodes_near", lambda *_: found)

    assert _post(client, at_location, "near", POSITION) == found


def test_with_none_near_a_screen_whose_weather_is_in_the_us_is_still_answered_none(
    app, client, at_location, monkeypatch
):
    # What to call a postcode there is the step's own answer (GET location), not this one's.
    _in_us(app, at_location)
    monkeypatch.setattr(setup_api, "_postcodes_near", lambda *_: [])

    assert _post(client, at_location, "near", POSITION) == []
    assert client.get(f"/device/{at_location}/setup/api/location").get_json() == {"us": True}


def test_a_typed_zip_code_is_called_one_and_a_typed_postcode_a_postcode(app, client, at_location, monkeypatch):
    # Whatever the screen's weather says, what was typed tells.
    _in_us(app, at_location)
    monkeypatch.setattr(setup_api.setup_location, "find_postcode", lambda _: None)

    zip_code = _post(client, at_location, "postcode", {"postcode": "10036"}, status=422)
    postcode = _post(client, at_location, "postcode", {"postcode": "SE17 2PU"}, status=422)

    assert zip_code == WIZARD["errors"]["unknown"]["body"]
    assert postcode == {"error": "unknown", "us": False}
