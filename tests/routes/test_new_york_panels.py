"""A New York device's notices (GET /api/devices/notices): the NWS's alerts at its ZIP code, the MTA's about its stations.

device_notices_new_york.json is what getNotices answers a Manhattan touchscreen: the National Weather Service's alerts
stored for 10036, and the MTA's subway alerts narrowed to those about its station (Times Sq-42 St) or the lines that
stop there, which the broker knows from the subway's static GTFS (tests/new_york.py's stations).
"""

import json

from countdown_api import fixtures
from countdown_api.models import DeviceNotices

from tests import new_york
from tests.routes.test_touchscreen_panels import PANELS, _stored
from tests.routes.test_touchscreen_panels import device as device  # noqa: F401 -- the fixture, used by name
from tests.routes.test_touchscreens import _auth

NEW_YORK = fixtures.load("device_notices_new_york.json")
NWS = {place["postcode"]: place for place in fixtures.load("nws.json")["places"]}
MTA_ALERTS = fixtures.load("mta_alerts.json")


def _manhattan(app, tmp_path, device_id: str, **changes) -> None:
    """Store device_notices_new_york.json's touchscreen (10036, Times Sq-42 St) and the NWS and MTA alerts' examples."""
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path))
    config = {
        **PANELS["config"],
        "arrivals": {"stops": [{"source": "mta", "id": stop_id} for stop_id in NEW_YORK["mta_stops"]]},
        "notice_board": {"postcode": NEW_YORK["postcode"], "country": "US"},
        "parcels": {"enabled": False},
        **changes,
    }
    store = _stored(app, device_id, config)
    for place in NWS.values():
        store[place["key"]] = json.dumps(place["value"])
    store[MTA_ALERTS["key"]] = json.dumps(MTA_ALERTS["value"])


def test_a_new_york_device_has_its_nws_alerts_and_the_mta_alerts_about_its_station(app, client, device, tmp_path):  # noqa: F811 -- the fixture
    _manhattan(app, tmp_path, device)

    notices = client.get("/api/devices/notices", headers=_auth()).get_json()

    assert notices == NEW_YORK["notices"]
    assert DeviceNotices.model_validate(notices).nws is not None


def test_an_alert_about_a_platform_is_about_its_station(app, client, device, tmp_path):  # noqa: F811 -- the fixture
    # Without the place data the station's lines aren't known, so only the alert naming its platform (127N) is left.
    _manhattan(app, tmp_path, device)
    app.config["GEODATA_DIR"] = str(tmp_path / "none")

    notices = client.get("/api/devices/notices", headers=_auth()).get_json()

    assert [alert["stop_ids"] for alert in notices["mta_alerts"]["alerts"]] == [["127N"]]


def test_a_new_york_device_without_subway_stops_has_no_mta_alerts(app, client, device, tmp_path):  # noqa: F811 -- the fixture
    _manhattan(app, tmp_path, device, arrivals={"stops": []})

    notices = client.get("/api/devices/notices", headers=_auth()).get_json()

    assert notices.get("mta_alerts") is None
    assert notices["nws"] == NWS[NEW_YORK["postcode"]]["value"]
    assert (notices["floods"], notices["metalerts"], notices["tfl_network"]) == (None, None, None)


def test_a_london_device_reads_no_new_york_alerts(app, client, device, tmp_path):  # noqa: F811 -- the fixture
    _manhattan(app, tmp_path, device, notice_board={"postcode": "SE17 3LL", "country": "GB"}, arrivals={"stops": []})

    notices = client.get("/api/devices/notices", headers=_auth()).get_json()

    assert notices.get("nws") is None
    assert notices.get("mta_alerts") is None
