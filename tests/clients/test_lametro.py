"""LA's rail stations and bus stops, from the place data scripts/fetch_geodata.py writes (tests/los_angeles.py's)."""

import pytest

from broker.clients import lametro
from tests import los_angeles


@pytest.fixture
def metro(app, tmp_path):
    app.config["GEODATA_DIR"] = str(los_angeles.write(tmp_path))
    with app.app_context():
        yield


@pytest.mark.parametrize(
    ("stop_id", "is_one"),
    [
        ("LAMETRO:rail:80122S", True),
        ("LAMETRO:bus:3976", True),
        ("LAMETRO:80122S", False),
        ("LAMETRO:bus:", False),
        ("LAMETRO:tram:1", False),
        ("MTA:127", False),
    ],
)
def test_an_la_metro_stop_id_names_its_feed(stop_id, is_one):
    assert lametro.is_stop_id(stop_id) is is_one


def test_a_search_finds_a_rail_station_with_its_lines(metro):
    assert lametro.search_stops("7th street") == [
        {
            "id": "LAMETRO:rail:80122S",
            "name": "7th Street / Metro Center Station",
            "mode": "metro",
            "letter": "",
            "lines": ["A", "B", "D", "E"],
            "subtitle": "Metro Rail • A, B, D, E",
        }
    ]


def test_a_search_finds_a_bus_stop_with_its_lines_and_way(metro):
    assert lametro.search_stops("grand 3rd") == [
        {
            "id": "LAMETRO:bus:13560",
            "name": "Grand / 3rd",
            "mode": "bus",
            "letter": "SB",
            "lines": ["14/37", "53", "55", "60", "62", "70", "76", "78", "487/489", "J"],
            "subtitle": "Southbound • 14/37, 53, 55, 60, 62, 70 (+4 more)",
        }
    ]


def test_a_search_lists_the_rail_stations_before_the_bus_stops(metro):
    found = lametro.search_stops("vermont sunset")

    assert [result["id"] for result in found] == [
        "LAMETRO:rail:80206S",
        "LAMETRO:bus:3976",
        "LAMETRO:bus:140959",
    ]


def test_two_bus_stops_of_one_name_are_told_apart_by_the_way_their_buses_go(metro):
    found = lametro.search_stops("vermont / sunset")[1:]

    assert [(result["name"], result["letter"], result["subtitle"]) for result in found] == [
        ("Vermont / Sunset", "NB", "Northbound • 206, 217, 754"),
        ("Vermont / Sunset", "SB", "Southbound • 204, 754"),
    ]
    assert [result["id"] for result in lametro.search_stops("vermont sunset sb")] == ["LAMETRO:bus:140959"]


def test_a_bus_stop_its_buses_leave_every_way_is_just_a_bus_stop(metro):
    assert lametro.search_stops("el monte busway")[0] | {"lines": None} == {
        "id": "LAMETRO:bus:70",
        "name": "El Monte Busway Layover",
        "mode": "bus",
        "letter": "",
        "lines": None,
        "subtitle": "Bus • 487/489",
    }


def test_a_search_with_nothing_in_la_finds_nothing(metro):
    assert lametro.search_stops("times sq") == []
    assert lametro.search_stops("--") == []


def test_downtown_has_7th_street_metro_center_first_and_its_nearest_stations_and_bus_stops(metro):
    near = lametro.stops_near(*los_angeles.DOWNTOWN)

    assert [(result["id"], round(result["distance"])) for result in near] == [
        ("LAMETRO:rail:80122S", 21),
        ("LAMETRO:bus:15746", 26),
        ("LAMETRO:bus:3674", 37),
        ("LAMETRO:bus:65300042", 105),
        ("LAMETRO:bus:5019", 108),
        ("LAMETRO:bus:5017", 140),
        ("LAMETRO:bus:15750", 153),
        ("LAMETRO:bus:2535", 168),
        ("LAMETRO:rail:80212S", 697),
        ("LAMETRO:rail:80121S", 1122),
    ]
    # Grand / 3rd is 806 m away, too far for a bus stop; Union Station, 2.4 km, for a station.


def test_the_rail_stations_keep_their_places_among_many_bus_stops(metro, monkeypatch):
    # Downtown has dozens of bus stops nearer than Pershing Square: with room for four stops, the stations take two.
    monkeypatch.setattr(lametro, "NEAR_RESULTS", 4)

    near = lametro.stops_near(*los_angeles.DOWNTOWN)

    assert [result["id"] for result in near] == [
        "LAMETRO:rail:80122S",
        "LAMETRO:bus:15746",
        "LAMETRO:rail:80212S",
        "LAMETRO:rail:80121S",
    ]


def test_there_are_no_stops_near_new_york(metro):
    assert lametro.stops_near(40.75529, -73.987495) == []


def test_a_saved_stop_resolves_for_the_settings_page(metro):
    assert lametro.resolve_stop("LAMETRO:bus:140959") == {
        "id": "LAMETRO:bus:140959",
        "name": "Vermont / Sunset",
        "mode": "bus",
        "letter": "SB",
        "lines": ["204", "754"],
        "line_count": 2,
    }
    union_station = lametro.resolve_stop("LAMETRO:rail:80214S")
    assert union_station is not None
    assert union_station["lines"] == ["A", "B", "D"]
    # Rail and bus ids overlap: each feed's is its own.
    assert lametro.resolve_stop("LAMETRO:bus:80214S") is None
    assert lametro.resolve_stop("LAMETRO:rail:999S") is None


def test_a_rail_line_has_metros_colours(metro):
    assert lametro.line_colours("A") == ("#0072BC", "#FFFFFF")
    assert lametro.line_colours("E") == ("#FDB913", "#000000")
    assert lametro.line_colours("Z") == lametro.FALLBACK_COLOURS


def test_without_the_data_there_are_no_stops(app, tmp_path):
    app.config["GEODATA_DIR"] = str(tmp_path)
    with app.app_context():
        assert lametro.search_stops("7th") == []
        assert lametro.stops_near(*los_angeles.DOWNTOWN) == []
        assert lametro.resolve_stop("LAMETRO:rail:80122S") is None
