"""The US ZIP codes near a position, and a ZIP code's county, from the Census's ZCTAs (tests/new_york.py's)."""

import pytest

from broker.services import us_zips
from broker.services.postcodes import normalize_postcode, postcode_country
from tests import new_york


@pytest.fixture
def zctas(app, tmp_path):
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path))
    with app.app_context():
        yield


def test_the_zip_codes_near_a_position_are_nearest_first(zctas):
    near = us_zips.nearest(*new_york.TIMES_SQUARE, limit=10)

    assert [(found.zip_code, round(found.distance)) for found in near] == [
        ("10018", 473),
        ("10036", 568),
        ("11201", 6853),
    ]
    assert [found.zip_code for found in us_zips.nearest(*new_york.TIMES_SQUARE, limit=1)] == ["10018"]


def test_there_are_no_zip_codes_near_london(zctas):
    assert us_zips.nearest(51.5, -0.12, limit=10) == []


def test_a_zip_codes_county_is_the_censuss(zctas):
    assert us_zips.county("10036") == "New York County"
    assert us_zips.county("99999") is None


def test_without_the_data_there_are_no_zip_codes(app, tmp_path):
    app.config["GEODATA_DIR"] = str(tmp_path)
    with app.app_context():
        assert us_zips.nearest(*new_york.TIMES_SQUARE, limit=10) == []
        assert us_zips.county("10036") is None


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
