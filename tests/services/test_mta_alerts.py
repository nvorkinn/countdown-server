"""Which of the MTA's subway alerts a device is sent (broker/services/panels.py `_about_stations`).

The alerts are the MTA's own, from its camsys/subway-alerts.json feed in November 2026, as countdown's provider stores
them (informed entities split into route_ids and stop_ids). A device at Times Sq-42 St (MTA:127, the 1, 2 and 3) was
sent every alert on the 1, 2 and 3, the Bronx's skipped stops and boarding changes too; now only those naming its
station, those about the whole of one of its lines, and only while they're in force. What getNotices answers with them
is in tests/routes/test_new_york_panels.py.
"""

from datetime import UTC, datetime, timedelta

import pytest

from broker.services import panels
from tests import new_york

# A Saturday in December, 1 am in New York.
NOW = datetime(2026, 12, 12, 6, 0, tzinfo=UTC)
# In force from before NOW until after it.
ON = [{"start": "2026-12-12T03:45:00Z", "end": "2026-12-14T10:00:00Z"}]


def _alert(alert_id: str, alert_type: str, route_ids: list[str], stop_ids: list[str], header: str, periods=ON):
    return {
        "id": alert_id,
        "alert_type": alert_type,
        "route_ids": route_ids,
        "stop_ids": stop_ids,
        "header_text": header,
        "description_text": None,
        "active_periods": periods,
    }


# Elsewhere on the 2: skipped stops, a boarding change and a stop not served, each naming its own stops in the Bronx.
JACKSON_AV = _alert(
    "lmm:planned_work:36706",
    "Planned - Stops Skipped",
    ["2"],
    ["220", "221"],
    "In the Bronx, Manhattan-bound [2] skips Jackson Av",
)
WEST_FARMS = _alert(
    "lmm:planned_work:36697",
    "Planned - Stops Skipped",
    ["2", "5"],
    ["213", "214", "215", "216", "217", "218", "219", "220", "221"],
    "In the Bronx, Manhattan-bound [2][5] skips West Farms Sq-E Tremont Av, 174 St, Freeman St, Simpson St, "
    "Intervale Av, Prospect Av and Jackson Av",
)
E_180_ST = _alert(
    "lmm:planned_work:36695",
    "Boarding Change",
    ["2"],
    ["213"],
    "In the Bronx, all [2] trains at E 180 St board from the uptown platform",
)
WAKEFIELD = _alert(
    "lmm:planned_work:36511", "Planned - Part Suspended", ["2"], ["201"], "In the Bronx, no [2] at Wakefield-241 St"
)
# A stretch run local that starts at Times Sq-42 St, and local stops skipped where downtown trains board at it.
RUNS_LOCAL = _alert(
    "lmm:planned_work:36515",
    "Planned - Express to Local",
    ["2", "3"],
    ["228", "137", "130", "128", "127", "126", "121"],
    "In Manhattan, uptown [2] and [3] run local from Times Sq-42 St to 96 St",
)
SKIPS_LOCALS = _alert(
    "lmm:planned_work:36408",
    "Planned - Stops Skipped",
    ["1", "2"],
    ["123", "124", "125", "126", "127"],
    "In Manhattan, downtown [1] and [2] local skip 86 St, 79 St, 66 St-Lincoln Center, 59 St-Columbus Circle and 50 St",
)
# The whole of a line: its informed entities name the route and no stop.
EVERY_15_MINUTES = _alert(
    "lmm:planned_work:36705", "Reduced Service", ["2"], [], "[2] runs approximately every 15 minutes"
)
# Another line's, which doesn't stop at Times Sq-42 St.
E_DELAYS = _alert(
    "lmm:alert:278435:26",
    "Delays",
    ["E"],
    [],
    "Downtown [E] trains are running with delays after EMS responded to someone in need of medical assistance on a "
    "train at 7 Av.",
    periods=[{"start": "2026-12-12T05:49:24Z", "end": "2026-12-12T06:20:00Z"}],
)
# One of the station's platforms.
ELEVATOR = _alert(
    "lmm:alert:449790",
    "Station Notice",
    [],
    ["127N"],
    "The elevator to the uptown 1, 2, 3 platform at Times Sq-42 St is out of service.",
)


@pytest.fixture
def at_times_square(app, tmp_path, monkeypatch):
    """Answer for MTA:127 (the 1, 2 and 3, tests/new_york.py's stations) at NOW: the alerts' ids it keeps."""
    app.config["GEODATA_DIR"] = str(new_york.write(tmp_path))
    monkeypatch.setattr(panels, "clock", lambda: NOW)

    def kept(*alerts: dict) -> list[str]:
        stored = {"fetched_at": "2026-12-12T05:59:30Z", "alerts": list(alerts)}
        with app.app_context():
            answer = panels._about_stations(stored, ["MTA:127"])
        assert answer is not None
        assert answer["fetched_at"] == stored["fetched_at"]
        return [alert["id"] for alert in answer["alerts"]]

    return kept


def test_alerts_about_stops_elsewhere_on_its_lines_are_left_out(at_times_square):
    assert at_times_square(JACKSON_AV, WEST_FARMS, E_180_ST, WAKEFIELD) == []


def test_alerts_naming_its_station_are_kept(at_times_square):
    assert at_times_square(RUNS_LOCAL, SKIPS_LOCALS, ELEVATOR) == [RUNS_LOCAL["id"], SKIPS_LOCALS["id"], ELEVATOR["id"]]


def test_alerts_about_the_whole_of_one_of_its_lines_are_kept(at_times_square):
    assert at_times_square(EVERY_15_MINUTES, E_DELAYS) == [EVERY_15_MINUTES["id"]]


def test_a_mix_keeps_the_feeds_order(at_times_square):
    feed = [JACKSON_AV, EVERY_15_MINUTES, E_180_ST, RUNS_LOCAL, E_DELAYS, WAKEFIELD, ELEVATOR, WEST_FARMS]

    assert at_times_square(*feed) == [EVERY_15_MINUTES["id"], RUNS_LOCAL["id"], ELEVATOR["id"]]


def _at(start: datetime | None, end: datetime | None) -> dict:
    return {"start": start and start.isoformat(), "end": end and end.isoformat()}


@pytest.mark.parametrize(
    ("periods", "in_force"),
    [
        ([], True),
        ([_at(NOW - timedelta(hours=1), NOW + timedelta(hours=1))], True),
        ([_at(None, NOW + timedelta(minutes=1))], True),
        ([_at(NOW - timedelta(days=30), None)], True),
        ([_at(NOW + panels.MTA_LEAD - timedelta(minutes=1), NOW + timedelta(hours=4))], True),
        ([_at(NOW + panels.MTA_LEAD + timedelta(minutes=1), NOW + timedelta(hours=4))], False),
        ([_at(NOW - timedelta(hours=4), NOW - timedelta(minutes=1))], False),
        ([_at(NOW - timedelta(hours=4), NOW)], False),
        ([_at(NOW - timedelta(days=1), NOW - timedelta(hours=20)), _at(NOW + timedelta(days=1), None)], False),
        ([_at(NOW - timedelta(days=1), NOW - timedelta(hours=20)), _at(NOW - timedelta(hours=1), None)], True),
        ([{"start": "2026-12-12T05:00:00", "end": "2026-12-12T07:00:00"}], True),
    ],
    ids=[
        "always",
        "on",
        "since-before-the-feed-says",
        "until-further-notice",
        "starting-within-the-lead",
        "starting-later",
        "over",
        "over-just-now",
        "next-weekend",
        "its-second-period",
        "without-an-offset",
    ],
)
def test_only_alerts_in_force_are_kept(at_times_square, periods, in_force):
    alert = {**EVERY_15_MINUTES, "active_periods": periods}

    assert at_times_square(alert) == ([alert["id"]] if in_force else [])


def test_planned_work_weeks_ahead_isnt_sent_yet(at_times_square):
    # The 2's reduced service on 27 December, as the feed had it on 29 November.
    later = {**EVERY_15_MINUTES, "active_periods": [{"start": "2026-12-27T12:45:00Z", "end": "2026-12-27T15:00:00Z"}]}

    assert at_times_square(later, ELEVATOR) == [ELEVATOR["id"]]


def test_no_stored_alerts_are_none(app):
    with app.app_context():
        assert panels._about_stations(None, ["MTA:127"]) is None
