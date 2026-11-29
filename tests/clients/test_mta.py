"""New York's subway stations, from the place data scripts/fetch_geodata.py writes (tests/new_york.py's)."""

import pytest

from broker.clients import mta
from tests import new_york


@pytest.fixture
def subway(app, tmp_path):
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path))
    with app.app_context():
        yield


@pytest.mark.parametrize(
    ("stop_id", "is_one"),
    [
        ("MTA:127", True),
        ("MTA:R16", True),
        ("127", False),
        ("MTA:", False),
        ("MTA:127N ", False),
        ("NSR:Quay:1", False),
    ],
)
def test_an_mta_stop_id_is_mta_and_a_station(stop_id, is_one):
    assert mta.is_stop_id(stop_id) is is_one


def test_a_search_matches_every_word_and_puts_names_starting_with_it_first(subway):
    results = mta.search_stations("times sq")

    assert [result["id"] for result in results] == ["MTA:127", "MTA:R16"]
    assert results[0] == {
        "id": "MTA:127",
        "name": "Times Sq-42 St",
        "mode": "subway",
        "letter": "",
        "lines": ["1", "2", "3"],
        "subtitle": "Subway • 1, 2, 3",
    }
    assert [result["id"] for result in mta.search_stations("42")] == ["MTA:631", "MTA:127", "MTA:R16"]
    assert mta.search_stations("brooklyn bridge") == []
    assert mta.search_stations("--") == []


def test_an_express_is_shown_as_its_lines_bullet(subway):
    assert mta.search_stations("grand central")[0]["lines"] == ["4", "5", "6"]


def test_the_stations_near_a_position_are_nearest_first_within_a_walk(subway):
    near = mta.stations_near(*new_york.TIMES_SQUARE)

    assert [(result["id"], round(result["distance"])) for result in near] == [
        ("MTA:127", 0),
        ("MTA:R16", 93),
        ("MTA:631", 978),
    ]


def test_there_are_no_stations_near_london(subway):
    assert mta.stations_near(51.5, -0.12) == []


def test_a_saved_station_resolves_for_the_settings_page(subway):
    assert mta.resolve_stop("MTA:R16") == {
        "id": "MTA:R16",
        "name": "Times Sq-42 St",
        "mode": "subway",
        "letter": "",
        "lines": ["N", "Q", "R", "W"],
        "line_count": 4,
    }
    assert mta.resolve_stop("MTA:999") is None


def test_the_routes_of_stations_are_every_route_stopping_there(subway):
    assert mta.route_ids(["MTA:127", "MTA:631", "MTA:999"]) == {"1", "2", "3", "4", "5", "6", "6X"}


def test_a_bullet_has_its_routes_colours(subway):
    assert mta.line_colours("N") == ("#F6BC26", "#000000")
    assert mta.line_colours("Z") == mta.FALLBACK_COLOURS


def test_without_the_data_there_are_no_stations(app, tmp_path):
    app.config["GEODATA_DIR"] = str(tmp_path)
    with app.app_context():
        assert mta.search_stations("times") == []
        assert mta.stations_near(*new_york.TIMES_SQUARE) == []
        assert mta.resolve_stop("MTA:127") is None
        assert mta.route_ids(["MTA:127"]) == set()
        assert mta.line_colours("1") == mta.FALLBACK_COLOURS
