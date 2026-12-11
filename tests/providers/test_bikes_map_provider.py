"""The bikes map provider (broker/providers/bikes_map.py) and its cuts (broker/services/bikes_map.py).

The database is a real one; the `pmtiles` CLI and Protomaps are never reached. A cut is given a fake CLI (`run`) that
writes what it's told to, and the list of builds is answered by `responses`. The provider is given a fake cut.
"""

import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
import requests
import responses
from countdown_api import fixtures

from broker.db import db
from broker.models import Device, DeviceConfig
from broker.providers import bikes_map as provider_module
from broker.providers.bikes_map import RECUT_S, RETRY_S, BikesMapProvider
from broker.providers.loop import read_only_app
from broker.services import bike_share, bikes_map
from tests.fake_store import FakeStore

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC).timestamp()
MIDTOWN = fixtures.load("device_bikes.json")["devices"][0]["bikes_config"]
MIDTOWN_MEMBER = bike_share.member(MIDTOWN["position"]["latitude"], MIDTOWN["position"]["longitude"])
LONDON = {"enabled": True, "position": {"latitude": 51.50072, "longitude": -0.12463}}
LONDON_MEMBER = bike_share.member(51.50072, -0.12463)
BUILD = "https://build.protomaps.com/20261211.pmtiles"
BUILDS = [
    {"key": "20261209.pmtiles", "version": "4.15.2"},
    {"key": "20261211.pmtiles", "version": "4.15.2"},
    {"key": "20261210.pmtiles", "version": "4.15.2"},
]


def _add_touchscreen(app, device_id: str, bikes, *, paired: bool = True) -> None:
    with app.app_context():
        device = Device(
            device_id=device_id,
            type="touchscreen",
            created_at=datetime.now(UTC),
            paired_at=datetime.now(UTC) if paired else None,
            owner="user-1" if paired else None,
            display_secret_hash=f"hash-of-{device_id}",
        )
        device.config = DeviceConfig(postcode="", bikes=bikes)
        db.session.add(device)
        db.session.commit()


def _set_bikes(app, device_id: str, bikes) -> None:
    with app.app_context():
        db.session.get_one(DeviceConfig, device_id).bikes = bikes
        db.session.commit()


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


class FakeCut:
    """bikes_map.cut as the provider calls it: writes a map in place, or raises what it's told to."""

    def __init__(self):
        self.cuts: list[tuple[str, str]] = []
        self.fail: bikes_map.CutError | None = None

    def __call__(self, root: Path, member: str, build: str) -> None:
        self.cuts.append((member, build))
        if self.fail is not None:
            raise self.fail
        root.mkdir(parents=True, exist_ok=True)
        bikes_map.path(root, member).write_bytes(bikes_map.MAGIC + build.encode())


@pytest.fixture
def provider_app(app):
    provider_app = read_only_app()
    yield provider_app
    with provider_app.app_context():
        db.engine.dispose()


@pytest.fixture
def root(tmp_path):
    return tmp_path / "bikes-map"


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def cut():
    return FakeCut()


class Builds:
    """bikes_map.latest_build as the provider calls it: always BUILD, counting the calls."""

    def __init__(self):
        self.calls = 0

    def __call__(self) -> str:
        self.calls += 1
        return BUILD


@pytest.fixture
def builds():
    return Builds()


@pytest.fixture
def provider(provider_app, root, clock, cut, builds):
    return BikesMapProvider(
        provider_app, FakeStore(decode_responses=True), root=root, clock=clock, latest_build=builds, cut=cut
    )


def _age(path: Path, seconds: float) -> None:
    """Make a map look cut `seconds` before NOW."""
    then = NOW - seconds
    os.utime(path, (then, then))


# --- the provider: when to cut, and what to delete -------------------------------------------------------


def test_a_new_position_is_cut_from_the_newest_build(app, provider, root, cut):
    _add_touchscreen(app, "aaaaaaaaaaaa", MIDTOWN)

    assert provider.run_cycle() == 1

    assert cut.cuts == [(MIDTOWN_MEMBER, BUILD)]
    assert bikes_map.path(root, MIDTOWN_MEMBER).read_bytes().startswith(bikes_map.MAGIC)


def test_two_touchscreens_round_one_position_share_its_map(app, provider, cut):
    _add_touchscreen(app, "aaaaaaaaaaaa", MIDTOWN)
    _add_touchscreen(
        app, "bbbbbbbbbbbb", {"enabled": True, "position": {"latitude": 40.758031, "longitude": -73.98547}}
    )

    provider.run_cycle()

    assert cut.cuts == [(MIDTOWN_MEMBER, BUILD)]


def test_a_map_already_cut_isnt_cut_again_until_a_month_on(app, provider, root, cut, clock):
    _add_touchscreen(app, "aaaaaaaaaaaa", MIDTOWN)
    provider.run_cycle()
    _age(bikes_map.path(root, MIDTOWN_MEMBER), RECUT_S - 60)

    provider.run_cycle()
    assert len(cut.cuts) == 1

    clock.now += 120
    provider.run_cycle()
    assert len(cut.cuts) == 2


def test_nothing_due_asks_for_no_build(app, provider, builds):
    _add_touchscreen(app, "aaaaaaaaaaaa", {"enabled": False, "position": MIDTOWN["position"]})
    _add_touchscreen(app, "bbbbbbbbbbbb", MIDTOWN, paired=False)

    assert provider.run_cycle() == 0

    assert builds.calls == 0


def test_a_position_no_one_is_around_any_more_has_its_map_deleted(app, provider, root):
    _add_touchscreen(app, "aaaaaaaaaaaa", MIDTOWN)
    _add_touchscreen(app, "bbbbbbbbbbbb", LONDON)
    provider.run_cycle()
    assert len(bikes_map.maps(root)) == 2

    _set_bikes(app, "bbbbbbbbbbbb", {"enabled": False, "position": LONDON["position"]})
    provider.run_cycle()

    assert set(bikes_map.maps(root)) == {bikes_map.file_name(MIDTOWN_MEMBER)}


def test_a_cut_left_half_done_is_deleted_once_its_too_old_to_be_under_way(provider, root):
    root.mkdir()
    under_way, dead = root / ".aaaa.pmtiles", root / ".bbbb.pmtiles"
    under_way.write_bytes(b"PM")
    dead.write_bytes(b"PM")
    _age(under_way, 10)
    _age(dead, bikes_map.CUT_TIMEOUT_S + 10)

    provider.run_cycle()

    assert under_way.exists()
    assert not dead.exists()


def test_a_failed_cut_waits_before_another_try_however_many_saves_nudge(app, provider, cut, clock, caplog):
    _add_touchscreen(app, "aaaaaaaaaaaa", MIDTOWN)
    cut.fail = bikes_map.CutError("the CLI exited with 1")

    provider.run_cycle()
    provider.nudged = True
    provider.run_cycle()
    assert len(cut.cuts) == 1
    assert "the CLI exited with 1" in caplog.text

    cut.fail = None
    clock.now += RETRY_S
    assert provider.run_cycle() == 1


def test_no_build_to_cut_from_cuts_nothing_and_says_so(app, provider_app, root, clock, cut, caplog):
    def no_build():
        msg = "the list of builds couldn't be read (ConnectionError)"
        raise bikes_map.BuildsUnavailableError(msg)

    provider = BikesMapProvider(provider_app, FakeStore(), root=root, clock=clock, latest_build=no_build, cut=cut)
    _add_touchscreen(app, "aaaaaaaaaaaa", MIDTOWN)

    assert provider.run_cycle() == 0

    assert cut.cuts == []
    assert "no build" in caplog.text


def test_the_logs_never_say_where(app, provider, root, cut, caplog):
    caplog.set_level("DEBUG")
    _add_touchscreen(app, "aaaaaaaaaaaa", MIDTOWN)
    _add_touchscreen(app, "bbbbbbbbbbbb", LONDON)
    provider.run_cycle()
    cut.fail = bikes_map.CutError("the CLI exited with 1")
    _age(bikes_map.path(root, LONDON_MEMBER), RECUT_S + 1)
    _set_bikes(app, "aaaaaaaaaaaa", None)

    provider.run_cycle()

    assert caplog.records
    for secret in (MIDTOWN_MEMBER, LONDON_MEMBER, "40.75", "-73.98", "51.50", "-0.12"):
        assert secret not in caplog.text
    for member in (MIDTOWN_MEMBER, LONDON_MEMBER):
        assert bikes_map.file_name(member) not in caplog.text


def test_it_starts_with_the_default_root_and_hourly(provider_app, monkeypatch):
    monkeypatch.delenv("BIKES_MAP_ROOT", raising=False)

    provider = BikesMapProvider(provider_app, FakeStore())

    assert provider.root == Path(provider_module.DEFAULT_ROOT)
    assert provider.interval_s() == 60 * 60


# --- the cut itself, with the CLI faked ---------------------------------------------------------------


class FakeCli:
    """subprocess.run as cut() calls it: records the command and writes `writes` to the output, or fails."""

    def __init__(self, writes: bytes = bikes_map.MAGIC + b"tiles", error: Exception | None = None):
        self.writes = writes
        self.error = error
        self.commands: list[list[str]] = []
        self.kwargs: dict = {}

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        self.kwargs = kwargs
        Path(command[3]).write_bytes(self.writes)
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(command, 0)


def test_a_cut_runs_the_cli_on_the_area_round_the_position_from_zoom_12(root):
    cli = FakeCli()

    bikes_map.cut(root, MIDTOWN_MEMBER, BUILD, run=cli)

    [command] = cli.commands
    assert command[:3] == ["pmtiles", "extract", BUILD]
    assert f"--bbox={','.join(str(edge) for edge in bikes_map.bbox(MIDTOWN_MEMBER))}" in command
    assert "--minzoom=12" in command
    # Up to the build's own maximum: the CLI's default.
    assert not [arg for arg in command if arg.startswith("--maxzoom")]
    assert cli.kwargs["check"] is True
    assert cli.kwargs["timeout"] == bikes_map.CUT_TIMEOUT_S
    assert bikes_map.path(root, MIDTOWN_MEMBER).read_bytes() == bikes_map.MAGIC + b"tiles"


def test_a_cut_is_written_beside_its_place_and_renamed_into_it(root):
    cli = FakeCli()

    bikes_map.cut(root, MIDTOWN_MEMBER, BUILD, run=cli)

    written = Path(cli.commands[0][3])
    assert written.parent == root
    assert written.name.startswith(".")
    assert not written.exists()
    assert [path.name for path in root.iterdir()] == [bikes_map.file_name(MIDTOWN_MEMBER)]


@pytest.mark.parametrize(
    ("cli", "reason"),
    [
        (
            FakeCli(error=subprocess.CalledProcessError(1, ["pmtiles", "--bbox=-73.9,40.7"], stderr=b"40.7580")),
            "exited",
        ),
        (FakeCli(error=subprocess.TimeoutExpired(["pmtiles", "--bbox=-73.9,40.7"], 600)), "longer than"),
        (FakeCli(writes=b"<html>not an archive</html>"), "PMTiles"),
    ],
    ids=["exits", "times-out", "not-pmtiles"],
)
def test_a_failed_cut_keeps_the_map_there_was_and_never_says_where(root, cli, reason):
    root.mkdir()
    kept = bikes_map.path(root, MIDTOWN_MEMBER)
    kept.write_bytes(b"the last cut")

    with pytest.raises(bikes_map.CutError) as raised:
        bikes_map.cut(root, MIDTOWN_MEMBER, BUILD, run=cli)

    assert reason in str(raised.value)
    assert "40.7" not in str(raised.value)
    # Nor does the error it came from, which names the command and its output: it's left out of a traceback.
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None or raised.value.__suppress_context__
    assert kept.read_bytes() == b"the last cut"
    assert [path.name for path in root.iterdir()] == [kept.name]


def test_a_maps_name_is_the_positions_hash_never_the_position():
    name = bikes_map.file_name(MIDTOWN_MEMBER)

    assert name.endswith(".pmtiles")
    assert "40.75" not in name
    assert name == bikes_map.file_name(bike_share.member(40.758031, -73.985469))
    assert name != bikes_map.file_name(LONDON_MEMBER)


def test_the_area_reaches_about_1500_m_each_way():
    west, south, east, north = bikes_map.bbox("51.5007,-0.1246")

    assert north - 51.5007 == pytest.approx(1500 / 111_320, rel=1e-3)
    assert 51.5007 - south == pytest.approx(1500 / 111_320, rel=1e-3)
    # A degree of longitude is shorter by the cosine of the latitude, so the area is as wide as it is tall.
    assert east - (-0.1246) == pytest.approx((1500 / 111_320) / 0.6224, rel=1e-3)
    assert west < -0.1246 < east


def test_the_area_stays_within_the_map_near_the_poles_and_the_antimeridian():
    west, south, east, north = bikes_map.bbox("89.0000,179.9990")

    assert north <= bikes_map.MAX_LATITUDE
    assert east <= 180.0
    assert -180.0 <= west < 179.999
    assert south < north


# --- the newest build -------------------------------------------------------------------------------------


@responses.activate
def test_the_newest_daily_build_of_schema_4_is_the_one_cut_from():
    builds = [
        *BUILDS,
        {"key": "20261212.pmtiles", "version": "5.0.0"},
        {"key": "planet-latest.pmtiles", "version": "4.15.2"},
        {"key": "20261212-extra.pmtiles", "version": "4.15.2"},
        "not a build",
    ]
    responses.get(bikes_map.BUILDS_URL, json=builds)

    assert bikes_map.latest_build() == BUILD


@responses.activate
@pytest.mark.parametrize(
    "answer",
    [
        {"status": 503},
        {"body": "not json"},
        {"json": {"builds": BUILDS}},
        {"json": [{"key": "20261211.pmtiles", "version": "3.7.1"}]},
        {"body": requests.ConnectionError("down")},
    ],
    ids=["503", "not-json", "not-a-list", "no-schema-4", "unreachable"],
)
def test_no_newest_build_is_an_error_to_try_again_on(answer):
    responses.get(bikes_map.BUILDS_URL, **answer)

    with pytest.raises(bikes_map.BuildsUnavailableError):
        bikes_map.latest_build()


# --- the CLI ----------------------------------------------------------------------------------------------


def test_the_cli_version_is_its_first_line():
    def run(command, **_kwargs):
        return subprocess.CompletedProcess(command, 0, stdout="pmtiles 1.31.2, commit a3e4951\n")

    assert bikes_map.cli_version(run=run) == "pmtiles 1.31.2, commit a3e4951"


def test_a_cli_that_cant_be_run_is_an_error_in_the_log(provider_app, root, caplog):
    def missing():
        msg = "the pmtiles CLI can't be run (FileNotFoundError)"
        raise bikes_map.CutError(msg)

    provider = BikesMapProvider(provider_app, FakeStore(), root=root, cli_version=missing)

    assert provider.check_cli() is False
    assert [record.levelname for record in caplog.records] == ["ERROR"]
    assert "FileNotFoundError" in caplog.text


def test_a_missing_cli_is_a_cut_error():
    def run(_command, **_kwargs):
        raise FileNotFoundError(2, "No such file or directory", "pmtiles")

    with pytest.raises(bikes_map.CutError, match="FileNotFoundError"):
        bikes_map.cli_version(run=run)
