"""Los Angeles's rail stations and bus stops (LA Metro), for the settings page's stop search and a setup's stops.

From LA Metro's static GTFS, its rail feed's and its bus feed's, fetched when the image is built
(scripts/fetch_geodata.py `lametro`) and read here: each rail station (a GTFS parent station, both directions at once)
with the letters of its lines, and each bus stop (one side of a street) with its lines' names and the way its buses
leave it. Rail and bus stop ids overlap, so an id names its feed: LAMETRO:rail:80122S (7th Street / Metro Center
Station), LAMETRO:bus:3, as the contract's DepartureStop has them. Nothing is asked of Metro while the owner waits;
without the files there are none. Metro's terms ask for Metro to be credited as the data's source: the pages that show
its stops say so.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from flask import current_app

from broker.services.geoip import distance_km

PREFIX = "LAMETRO:"
RAIL = "LAMETRO:rail:"
BUS = "LAMETRO:bus:"
_STOP_ID = re.compile(r"LAMETRO:(rail|bus):[A-Za-z0-9]+")
# What its stop search and stops near a position answer as a stop's area: Metro's GTFS doesn't name a stop's city.
AREA = "Los Angeles"
# How far around a position stops_near looks for rail stations and bus stops, in metres; how many stations it lists
# at most, and how many stops in all: the stations keep their places, as hundreds of bus stops are nearer.
NEAR_RAIL_METRES = 1500
NEAR_RAIL_STATIONS = 6
NEAR_BUS_METRES = 500
NEAR_RESULTS = 20
# How many search results a query lists, best first: the rail stations, then the bus stops.
SEARCH_RESULTS = 15
# How many of a bus stop's lines its subtitle names before "(+n more)".
SUBTITLE_LINES = 6
# Metro Rail's lines' colours, (background, text), by letter, as Metro paints them (its rail GTFS's routes.txt).
LINE_COLOURS = {
    "A": ("#0072BC", "#FFFFFF"),
    "B": ("#EB131B", "#FFFFFF"),
    "C": ("#58A738", "#FFFFFF"),
    "D": ("#A05DA5", "#FFFFFF"),
    "E": ("#FDB913", "#000000"),
    "K": ("#E56DB1", "#000000"),
}
# A line Metro hasn't a colour for here: its grey.
FALLBACK_COLOURS = ("#808183", "#FFFFFF")
# The way a bus stop's buses leave it, as Metro writes it on its stops ("NB") and in full.
HEADINGS = {"N": ("NB", "Northbound"), "E": ("EB", "Eastbound"), "S": ("SB", "Southbound"), "W": ("WB", "Westbound")}


@dataclass(frozen=True)
class Stop:
    """A rail station or a bus stop: its id as the contract has it, its name, position, lines and (a bus stop's) way.

    `words` is its name as a search compares it (with a bus stop's way, "sb", so "vermont sunset sb" finds one side).
    """

    stop_id: str
    name: str
    latitude: float
    longitude: float
    lines: tuple[str, ...]
    heading: str
    words: tuple[str, ...]


@dataclass(frozen=True)
class Network:
    """The rail stations and the bus stops, each by its id (LAMETRO:rail:..., LAMETRO:bus:...), in the files' order."""

    rail: dict[str, Stop]
    bus: dict[str, Stop]


def _plain(text: str) -> str:
    """Reduce a name or a query to lower-case letters and digits, words apart ("Vermont / Sunset", "vermont sunset")."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", ascii_text.lower()))


def _stop(prefix: str, line: str) -> Stop:
    """Return a stop from its file's line: a rail station's five fields, a bus stop's six (its way last)."""
    stop_id, name, latitude, longitude, lines, *rest = line.rstrip("\n").split("\t")
    heading = rest[0] if rest else ""
    words = _plain(name).split() + ([HEADINGS[heading][0].lower()] if heading in HEADINGS else [])
    route_names = tuple(filter(None, lines.split(",")))
    return Stop(prefix + stop_id, name, float(latitude), float(longitude), route_names, heading, tuple(words))


@lru_cache
def _load(directory: str) -> Network | None:
    path = Path(directory)
    try:
        with (path / "lametro_rail.tsv").open(encoding="utf-8") as f:
            rail = [_stop(RAIL, line) for line in f]
        with (path / "lametro_bus.tsv").open(encoding="utf-8") as f:
            bus = [_stop(BUS, line) for line in f]
    except OSError, ValueError, TypeError:
        current_app.logger.info("No LA Metro data in %s, so no Los Angeles stops", directory)
        return None
    return Network({stop.stop_id: stop for stop in rail}, {stop.stop_id: stop for stop in bus})


def _network() -> Network | None:
    return _load(current_app.config["GEODATA_DIR"])


def is_stop_id(stop_id: str) -> bool:
    """Whether the id is an LA Metro stop's: LAMETRO:rail: or LAMETRO:bus: and a GTFS stop id."""
    return bool(_STOP_ID.fullmatch(stop_id))


def _result(stop: Stop) -> dict[str, Any]:
    """Return a stop as the stop search answers one (tfl's search results' shape): metro for rail, bus for bus.

    A bus stop's letter is the way its buses leave it, as Metro writes it ("SB"), which tells apart the two sides of a
    street, and so does its subtitle ("Southbound • 204, 754").
    """
    if stop.stop_id.startswith(RAIL):
        lines = list(stop.lines)
        return {
            "id": stop.stop_id,
            "name": stop.name,
            "mode": "metro",
            "letter": "",
            "lines": lines,
            "subtitle": f"Metro Rail • {', '.join(lines)}" if lines else "Metro Rail",
        }
    letter, way = HEADINGS.get(stop.heading, ("", "Bus"))
    shown = ", ".join(stop.lines[:SUBTITLE_LINES])
    if len(stop.lines) > SUBTITLE_LINES:
        shown += f" (+{len(stop.lines) - SUBTITLE_LINES} more)"
    return {
        "id": stop.stop_id,
        "name": stop.name,
        "mode": "bus",
        "letter": letter,
        "lines": list(stop.lines),
        "subtitle": f"{way} • {shown}" if shown else way,
    }


def _find(network: Network, stop_id: str) -> Stop | None:
    return network.rail.get(stop_id) or network.bus.get(stop_id)


def resolve_stop(stop_id: str) -> dict[str, Any] | None:
    """Return what the settings page shows for an LA Metro stop's id, or None for one the data doesn't have."""
    network = _network()
    stop = _find(network, stop_id) if network and is_stop_id(stop_id) else None
    if stop is None:
        return None
    result = _result(stop)
    return {key: result[key] for key in ("id", "name", "mode", "letter", "lines")} | {"line_count": len(stop.lines)}


def _matches(stops: dict[str, Stop], words: list[str]) -> list[Stop]:
    """Return the stops whose names have a word starting with each of the query's, names starting with it first."""
    query = " ".join(words)
    ranked = [
        (0 if " ".join(stop.words).startswith(query) else 1, stop.name, stop.heading, stop)
        for stop in stops.values()
        if all(any(word.startswith(typed) for word in stop.words) for typed in words)
    ]
    ranked.sort(key=lambda item: item[:3])
    return [stop for *_, stop in ranked]


def search_stops(query: str) -> list[dict[str, Any]]:
    """Return the rail stations, then the bus stops, whose names have every word of the query, as search results.

    In each, a name starting with the query comes first, then one with a word starting with each of the query's words;
    at most SEARCH_RESULTS in all. A query's "nb", "eb", "sb" or "wb" picks a bus stop's side. None without the data.
    """
    network = _network()
    words = _plain(query).split()
    if network is None or not words:
        return []
    found = _matches(network.rail, words) + _matches(network.bus, words)
    return [_result(stop) for stop in found[:SEARCH_RESULTS]]


def _within(stops: dict[str, Stop], latitude: float, longitude: float, metres: float) -> list[tuple[float, Stop]]:
    """Return the stops within `metres` of a position, nearest first, each with its distance in metres."""
    # A degree of latitude is 111 km: a box first, so most of the 12,000 bus stops are passed over unmeasured.
    box = metres / 111_000 * 2
    near = (
        (distance_km(latitude, longitude, stop.latitude, stop.longitude) * 1000, stop)
        for stop in stops.values()
        if abs(stop.latitude - latitude) <= box and abs(stop.longitude - longitude) <= box * 1.5
    )
    return sorted(((metres_away, stop) for metres_away, stop in near if metres_away <= metres), key=lambda p: p[0])


def stops_near(latitude: float, longitude: float) -> list[dict[str, Any]]:
    """Return the rail stations and bus stops near a position, nearest first, as search results with a `distance`.

    Up to NEAR_RAIL_STATIONS stations within NEAR_RAIL_METRES, and the nearest bus stops within NEAR_BUS_METRES to
    make NEAR_RESULTS in all, as stops.near does London's: Downtown has more bus stops a short walk away than that.
    Each `distance` in metres (a float). None outside Los Angeles County, or without the data.
    """
    network = _network()
    if network is None:
        return []
    rail = _within(network.rail, latitude, longitude, NEAR_RAIL_METRES)[:NEAR_RAIL_STATIONS]
    bus = _within(network.bus, latitude, longitude, NEAR_BUS_METRES)[: NEAR_RESULTS - len(rail)]
    nearest = sorted(rail + bus, key=lambda pair: pair[0])
    return [_result(stop) | {"distance": metres} for metres, stop in nearest]


def line_colours(letter: str) -> tuple[str, str]:
    """Return a Metro Rail line's colours as Metro paints it, (background, text); grey for one it doesn't know."""
    return LINE_COLOURS.get(letter, FALLBACK_COLOURS)
