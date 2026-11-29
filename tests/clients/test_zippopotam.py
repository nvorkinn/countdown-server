import logging

import pytest
import requests
import responses

from broker.clients.zippopotam import LOOKUP_URL, ZipLookupUnavailableError, lookup

TIMES_SQUARE = {
    "country": "United States",
    "country abbreviation": "US",
    "post code": "10036",
    "places": [
        {
            "place name": "New York City",
            "longitude": "-73.9918",
            "latitude": "40.7597",
            "state": "New York",
            "state abbreviation": "NY",
        }
    ],
}


@responses.activate
def test_a_zip_code_is_where_its_first_place_is():
    responses.get(LOOKUP_URL.format(zip="10036"), json=TIMES_SQUARE)

    assert lookup("10036") == {
        "latitude": 40.7597,
        "longitude": -73.9918,
        "place": "New York City",
        "state": "New York",
    }


@responses.activate
@pytest.mark.parametrize("zip_code", ["1003", "10036/../x", "1003a", "10036\n"])
def test_what_isnt_five_digits_is_never_asked_about(zip_code):
    with pytest.raises(ValueError, match="five-digit"):
        lookup(zip_code)

    assert len(responses.calls) == 0


@responses.activate
@pytest.mark.parametrize("answer", [{"status": 404, "json": {}}, {"json": {**TIMES_SQUARE, "places": []}}])
def test_a_zip_code_zippopotam_doesnt_know_is_none(answer):
    responses.get(LOOKUP_URL.format(zip="00000"), **answer)

    assert lookup("00000") is None


@responses.activate
@pytest.mark.parametrize(
    "answer",
    [
        {"body": requests.ConnectionError("https://api.zippopotam.us/us/10036")},
        {"status": 503, "json": {}},
        {"json": {"places": "none"}},
        {"json": {"places": [{"latitude": "north"}]}},
        {"body": "not json"},
    ],
)
def test_an_unanswered_lookup_is_unavailable_and_logs_no_zip_code(answer, caplog):
    responses.get(LOOKUP_URL.format(zip="10036"), **answer)

    with caplog.at_level(logging.WARNING), pytest.raises(ZipLookupUnavailableError):
        lookup("10036")

    assert "Couldn't ask Zippopotam.us" in caplog.text
    assert "10036" not in caplog.text
