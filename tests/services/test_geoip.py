import gzip
import importlib.util
import io
import urllib.error
from datetime import UTC, datetime
from pathlib import Path

import pytest

from broker.services import geoip
from broker.services.geoip import GeoData, Place

PLACES = [
    Place("London", 51.50853, -0.12574, 8961989),
    Place("Croydon", 51.38333, -0.1, 192064),
    Place("Reading", 51.45625, -0.97113, 318014),
    Place("Inverness", 57.47908, -4.22398, 47287),
]


class FakeReader:
    """Stands in for DB-IP's database: {ip: record}, raising for what isn't an IP like maxminddb does."""

    def __init__(self, records):
        self.records = records

    def get(self, ip):
        if not ip[0].isdigit():
            msg = f"{ip} is not a valid IP address"
            raise ValueError(msg)
        return self.records.get(ip)


def _record(lat, lon, city=None):
    record = {"location": {"latitude": lat, "longitude": lon}}
    if city:
        record["city"] = {"names": {"en": city}}
    return record


@pytest.fixture
def geodata(monkeypatch):
    records = {}
    monkeypatch.setattr(geoip, "_load", lambda _directory: GeoData(FakeReader(records), PLACES))  # ty: ignore[invalid-argument-type] -- a stand-in Reader
    return records


def test_suggests_the_biggest_place_nearby_not_the_nearest(app, geodata):
    geodata["81.2.69.1"] = _record(51.40, -0.11, city="Thornton Heath")  # next to Croydon, in Greater London
    with app.app_context():
        assert geoip.suggest_weather_location("81.2.69.1") == "London"


def test_a_city_of_its_own_is_kept_when_the_bigger_one_is_too_far(app, geodata):
    geodata["81.2.69.2"] = _record(51.45, -0.98, city="Reading")
    with app.app_context():
        assert geoip.suggest_weather_location("81.2.69.2") == "Reading"


def test_falls_back_to_the_databases_own_name_with_no_town_nearby(app, geodata):
    geodata["81.2.69.3"] = _record(58.2, -6.38, city="Stornoway")
    with app.app_context():
        assert geoip.suggest_weather_location("81.2.69.3") == "Stornoway"


@pytest.mark.parametrize("ip", ["10.0.0.1", "not-an-ip", "", None])
def test_no_suggestion_for_an_ip_the_database_cant_place(app, geodata, ip):
    geodata["10.0.0.1"] = {"city": {}}
    with app.app_context():
        assert geoip.suggest_weather_location(ip) is None


def test_locating_an_ip_gives_where_it_is_too(app, geodata):
    geodata["81.2.69.1"] = _record(51.40, -0.11)
    with app.app_context():
        assert geoip.locate_ip("81.2.69.1") == geoip.Located("London", 51.40, -0.11)


def test_an_ip_named_but_not_placed_has_no_position(app, geodata):
    geodata["81.2.69.4"] = {"city": {"names": {"en": "Stornoway"}}}
    with app.app_context():
        assert geoip.locate_ip("81.2.69.4") == geoip.Located("Stornoway", None, None)


def test_a_position_is_the_biggest_place_nearby(app, geodata):
    with app.app_context():
        assert geoip.place_near(51.40, -0.11) == geoip.Located("London", 51.40, -0.11)


def test_a_position_out_in_the_country_is_the_nearest_town(app, geodata):
    with app.app_context():
        # The Cairngorms: Inverness is some 60 km away, and nothing bigger is within 25.
        assert geoip.place_near(57.08, -3.67) == geoip.Located("Inverness", 57.08, -3.67)


def test_a_position_far_from_every_town_is_no_place(app, geodata):
    with app.app_context():
        assert geoip.place_near(0.0, -30.0) is None


def test_no_suggestion_without_the_data(app, tmp_path):
    app.config["GEODATA_DIR"] = str(tmp_path)
    with app.app_context():
        assert geoip.suggest_weather_location("81.2.69.1") is None
        assert geoip.place_near(51.5, -0.1) is None


def _fetch_geodata():
    path = Path(__file__).resolve().parents[2] / "scripts" / "fetch_geodata.py"
    spec = importlib.util.spec_from_file_location("fetch_geodata", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _geonames_line(name, feature_code, lat="51.5", lon="-0.1", population="100000"):
    fields = [""] * 19
    fields[1], fields[4], fields[5], fields[7], fields[14] = name, lat, lon, feature_code, population
    return "\t".join(fields) + "\n"


def test_fetch_keeps_towns_and_cities_but_not_parts_of_them():
    cities = io.StringIO(
        _geonames_line("London", "PPLC") + _geonames_line("Soho", "PPLX") + _geonames_line("Croydon", "PPLA3")
    )
    places = list(_fetch_geodata().places_from_geonames(cities))
    assert [p[0] for p in places] == ["London", "Croydon"]
    assert places[0] == ("London", "51.5", "-0.1", "100000")


def test_fetch_tries_this_month_then_last():
    fetch = _fetch_geodata()
    assert fetch._months(datetime(2026, 10, 1, tzinfo=UTC)) == ["2026-10", "2026-09"]
    assert fetch._months(datetime(2027, 1, 1, tzinfo=UTC)) == ["2027-01", "2026-12"]


def test_fetch_dbip_sends_a_user_agent_and_writes_the_database(monkeypatch, tmp_path):
    fetch = _fetch_geodata()

    def urlopen(request, timeout):
        assert request.full_url == fetch.DBIP_URL.format(month="2026-10")
        assert request.get_header("User-agent") == fetch.USER_AGENT
        assert timeout == 120
        return io.BytesIO(gzip.compress(b"database"))

    monkeypatch.setattr(fetch.urllib.request, "urlopen", urlopen)
    fetch.fetch_dbip(tmp_path, datetime(2026, 10, 1, tzinfo=UTC))

    assert (tmp_path / "dbip-city-lite.mmdb").read_bytes() == b"database"


class _Head(io.BytesIO):
    """A HEAD response: headers and no body."""

    def __init__(self, headers):
        super().__init__()
        self.headers = headers


def test_the_dbip_version_is_the_newest_months_etag(monkeypatch):
    fetch = _fetch_geodata()
    asked = []

    def urlopen(request, timeout):
        assert request.get_method() == "HEAD"
        asked.append(request.full_url)
        if "2026-11" in request.full_url:
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)  # ty: ignore[invalid-argument-type] -- no headers needed
        return _Head({"ETag": '"6ae6ed32-395709f"'})

    monkeypatch.setattr(fetch.urllib.request, "urlopen", urlopen)
    assert fetch.dbip_version(datetime(2026, 11, 1, tzinfo=UTC)) == "2026-10/6ae6ed32-395709f"
    assert asked == [fetch.DBIP_URL.format(month="2026-11"), fetch.DBIP_URL.format(month="2026-10")]


def test_a_version_without_an_etag_is_the_last_modified_time_made_safe_for_a_build_arg(monkeypatch):
    fetch = _fetch_geodata()
    monkeypatch.setattr(
        fetch.urllib.request,
        "urlopen",
        lambda _request, timeout: _Head({"Last-Modified": "Thu, 19 Nov 2026 02:52:31 GMT"}),  # noqa: ARG005 -- urlopen's
    )
    assert fetch.places_version() == "Thu-19-Nov-2026-02-52-31-GMT"


def test_fetch_dbip_downloads_the_month_its_version_names(monkeypatch, tmp_path):
    fetch = _fetch_geodata()

    def urlopen(request, timeout):
        assert request.full_url == fetch.DBIP_URL.format(month="2026-10")
        return io.BytesIO(gzip.compress(b"october"))

    monkeypatch.setattr(fetch.urllib.request, "urlopen", urlopen)
    fetch.fetch_dbip(tmp_path, datetime(2026, 11, 20, tzinfo=UTC), version="2026-10/6ae6ed32-395709f")

    assert (tmp_path / "dbip-city-lite.mmdb").read_bytes() == b"october"


def test_versions_prints_one_line_per_file_for_github_output(monkeypatch, capsys):
    fetch = _fetch_geodata()
    monkeypatch.setattr(fetch, "dbip_version", lambda: "2026-11/abc")
    monkeypatch.setattr(fetch, "places_version", lambda: "def")
    monkeypatch.setattr(fetch, "zctas_version", lambda: "ghi.jkl")
    monkeypatch.setattr(fetch, "zcta_shapes_version", lambda: "pqr")
    monkeypatch.setattr(fetch, "mta_version", lambda: "mno")
    monkeypatch.setattr(fetch, "lametro_version", lambda: "stu.vwx")
    fetch.main(["versions"])
    assert capsys.readouterr().out == (
        "dbip=2026-11/abc\nplaces=def\nzctas=ghi.jkl\nzcta_shapes=pqr\nmta=mno\nlametro=stu.vwx\n"
    )


def test_an_unknown_command_prints_the_usage():
    with pytest.raises(SystemExit, match=r"fetch_geodata\.py versions"):
        _fetch_geodata().main(["everything"])
