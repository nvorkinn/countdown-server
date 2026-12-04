"""The US ZIP codes near a position, and a ZIP code's county and time zone, from tests/new_york.py's ZCTAs."""

from pathlib import Path

import pytest

from broker.services import us_zips
from broker.services.postcodes import normalize_postcode, postcode_country
from tests import new_york


@pytest.fixture
def zctas(app, tmp_path):
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path))
    with app.app_context():
        yield


def _zips(near: list[us_zips.ZipNear]) -> list[tuple[str, int]]:
    return [(found.zip_code, round(found.distance)) for found in near]


def test_a_phone_in_times_square_is_offered_its_zip_code_first_and_no_buildings(zctas):
    # Its centre is the third nearest: 10020's (Rockefeller Center) and 10110's (an office building) are nearer.
    near = us_zips.nearest(*new_york.TIMES_SQUARE_PHONE, radius=2000, limit=10)

    assert _zips(near) == [("10036", 480), ("10020", 451), ("10018", 646), ("10019", 895), ("10119", 983)]


def test_the_zip_code_a_position_is_in_is_the_one_whose_boundary_it_is_inside(zctas):
    assert us_zips.containing(*new_york.TIMES_SQUARE_PHONE) == "10036"
    assert us_zips.containing(*new_york.TIMES_SQUARE) == "10018"  # 42nd Street's south side
    assert us_zips.containing(40.7583, -73.9795) == "10020"  # Rockefeller Center
    # 500 Fifth Avenue is its own ZIP code's, but that's an office building's: no one's home.
    assert us_zips.containing(40.7545, -73.9823) is None
    assert us_zips.containing(51.5, -0.12) is None


def test_a_surer_phone_is_offered_fewer_zip_codes_but_never_fewer_than_a_few(zctas):
    sure = us_zips.nearest(*new_york.TIMES_SQUARE_PHONE, radius=200, limit=10)
    unsure = us_zips.nearest(*new_york.TIMES_SQUARE_PHONE, radius=900, limit=10)

    assert _zips(sure) == [("10036", 480), ("10020", 451), ("10018", 646)]
    assert _zips(unsure) == [("10036", 480), ("10020", 451), ("10018", 646), ("10019", 895)]
    assert len(us_zips.nearest(*new_york.TIMES_SQUARE_PHONE, radius=2000, limit=2)) == 2


def test_without_the_boundaries_the_zip_codes_are_the_nearest_centres(app, tmp_path):
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path, shapes=False))
    with app.app_context():
        near = us_zips.nearest(*new_york.TIMES_SQUARE_PHONE, radius=200, limit=10)

    assert _zips(near) == [("10020", 451), ("10036", 480), ("10018", 646)]


def test_unreadable_boundaries_are_as_good_as_none(zctas, app):
    (Path(app.config["GEODATA_DIR"]) / "zcta_shapes.bin").write_bytes(b"not zlib")

    assert us_zips.containing(*new_york.TIMES_SQUARE_PHONE) is None
    assert us_zips.nearest(*new_york.TIMES_SQUARE_PHONE, radius=200, limit=1)[0].zip_code == "10020"


def test_there_are_no_zip_codes_near_london(zctas):
    assert us_zips.nearest(51.5, -0.12, radius=2000, limit=10) == []


def test_a_zip_codes_county_is_the_censuss(zctas):
    assert us_zips.county("10036") == "New York County"
    assert us_zips.county("99999") is None


@pytest.mark.parametrize(
    ("zip_code", "zone"),
    [
        ("10036", "America/New_York"),
        ("90012", "America/Los_Angeles"),
        ("60601", "America/Chicago"),
        ("80202", "America/Denver"),
        ("85004", "America/Phoenix"),
        ("99999", None),
    ],
)
def test_a_zip_codes_time_zone_is_where_its_centre_is(zctas, zip_code, zone):
    assert us_zips.time_zone(zip_code) == zone


def test_without_the_data_there_are_no_zip_codes(app, tmp_path):
    app.config["GEODATA_DIR"] = str(tmp_path)
    with app.app_context():
        assert us_zips.nearest(*new_york.TIMES_SQUARE, radius=2000, limit=10) == []
        assert us_zips.containing(*new_york.TIMES_SQUARE) is None
        assert us_zips.county("10036") is None
        assert us_zips.time_zone("10036") is None


@pytest.mark.parametrize(
    ("typed", "canonical", "country"),
    [
        ("10036", "10036", "US"),
        (" 10036-1234 ", "10036", "US"),
        ("10036 1234", "10036", "US"),
        ("0150", "0150", "NO"),
        ("se17 2pu", "SE17 2PU", "GB"),
    ],
)
def test_a_zip_code_is_its_five_digits_and_in_the_us(typed, canonical, country):
    assert normalize_postcode(typed) == canonical
    assert postcode_country(canonical) == country


@pytest.mark.parametrize("typed", ["100", "100361", "10036-12", "10036-12345", "A0036"])
def test_what_isnt_a_zip_codes_shape_isnt_a_postcode(typed):
    assert normalize_postcode(typed) is None
