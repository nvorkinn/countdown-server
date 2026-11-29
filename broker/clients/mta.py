"""New York's subway stations (MTA New York City Transit), for the settings page's stop search and a setup's stops.

From MTA's static GTFS, fetched when the image is built (scripts/fetch_geodata.py `mta`) and read here: each station
(a GTFS parent station, both directions at once) with the routes whose trips stop there, and each route's bullet and
colours. A station's id is MTA: and its parent stop id ("MTA:127", Times Sq-42 St), as the contract's DepartureStop
has it. Nothing is asked of the MTA while the owner waits; without the files there are no stations.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from flask import current_app

from broker.services.geoip import distance_km

PREFIX = "MTA:"
_STOP_ID = re.compile(r"MTA:[A-Z0-9]+")
# How far around a position stations_near looks, in metres, and how many of them it lists.
NEAR_METRES = 1500
NEAR_STATIONS = 6
# How many search results a query lists, best first.
SEARCH_RESULTS = 15
# A route the data has no colours for: the MTA's grey.
FALLBACK_COLOURS = ("#808183", "#FFFFFF")


@dataclass(frozen=True)
class Route:
    """A subway route: its GTFS id, its short name (its bullet, "A", "6X", "S") and its colours as #RRGGBB."""

    route_id: str
    short_name: str
    colour: str
    text_colour: str


@dataclass(frozen=True)
class Station:
    """A subway station (a GTFS parent station): its stop id, its name, its position and its routes' ids."""

    stop_id: str
    name: str
    latitude: float
    longitude: float
    route_ids: tuple[str, ...]


@dataclass(frozen=True)
class Subway:
    """The stations by stop id, and the routes by route id, in the MTA's order."""

    stations: dict[str, Station]
    routes: dict[str, Route]


@lru_cache
def _load(directory: str) -> Subway | None:
    path = Path(directory)
    try:
        with (path / "mta_routes.tsv").open(encoding="utf-8") as f:
            routes = [Route(*line.rstrip("\n").split("\t")) for line in f]
        with (path / "mta_stations.tsv").open(encoding="utf-8") as f:
            stations = [
                Station(stop_id, name, float(lat), float(lon), tuple(filter(None, route_ids.split(","))))
                for stop_id, name, lat, lon, route_ids in (line.rstrip("\n").split("\t") for line in f)
            ]
    except OSError, ValueError, TypeError:
        current_app.logger.info("No MTA subway data in %s, so no New York stations", directory)
        return None
    return Subway({station.stop_id: station for station in stations}, {route.route_id: route for route in routes})


def _subway() -> Subway | None:
    return _load(current_app.config["GEODATA_DIR"])


def is_stop_id(stop_id: str) -> bool:
    """Whether the id is an MTA station's (MTA: and a GTFS parent stop id, "MTA:127")."""
    return bool(_STOP_ID.fullmatch(stop_id))


def _bullets(subway: Subway, route_ids: tuple[str, ...]) -> list[str]:
    """Return a station's bullets in the MTA's order, each once: an express (6X) is its line's (6), a shuttle S."""
    bullets: list[str] = []
    names = {route.short_name for route in subway.routes.values()}
    for route_id in route_ids:
        route = subway.routes.get(route_id)
        name = route.short_name if route is not None else route_id
        if len(name) > 1 and name.endswith("X") and name[:-1] in names:
            name = name[:-1]
        if name not in bullets:
            bullets.append(name)
    return bullets


def _result(subway: Subway, station: Station) -> dict[str, Any]:
    """Return a station as the stop search answers one (tfl's search results' shape), with mode subway."""
    lines = _bullets(subway, station.route_ids)
    return {
        "id": PREFIX + station.stop_id,
        "name": station.name,
        "mode": "subway",
        "letter": "",
        "lines": lines,
        "subtitle": f"Subway • {', '.join(lines)}" if lines else "Subway",
    }


def resolve_stop(stop_id: str) -> dict[str, Any] | None:
    """Return what the settings page shows for an MTA station's id, or None for one the data doesn't have."""
    subway = _subway()
    station = subway.stations.get(stop_id.removeprefix(PREFIX)) if subway and is_stop_id(stop_id) else None
    if subway is None or station is None:
        return None
    result = _result(subway, station)
    return {key: result[key] for key in ("id", "name", "mode", "letter", "lines")} | {
        "line_count": len(result["lines"])
    }


def _plain(text: str) -> str:
    """Reduce a name or a query to lower-case letters and digits, words apart ("Times Sq-42 St" is "times sq 42 st")."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", ascii_text.lower()))


def search_stations(query: str) -> list[dict[str, Any]]:
    """Return the stations whose names have every word of the query, best first, as search results.

    A name starting with the query comes first, then one with a word starting with each of the query's words; at most
    SEARCH_RESULTS. None without the data.
    """
    subway = _subway()
    words = _plain(query).split()
    if subway is None or not words:
        return []
    ranked = []
    for station in subway.stations.values():
        name = _plain(station.name)
        name_words = name.split()
        if all(any(word.startswith(typed) for word in name_words) for typed in words):
            ranked.append((0 if name.startswith(" ".join(words)) else 1, station.name, station))
    ranked.sort(key=lambda item: item[:2])
    return [_result(subway, station) for _, _, station in ranked[:SEARCH_RESULTS]]


def stations_near(latitude: float, longitude: float) -> list[dict[str, Any]]:
    """Return the stations within NEAR_METRES of a position, nearest first, as search results with a `distance`.

    At most NEAR_STATIONS, each `distance` in metres (a float). None outside New York, or without the data.
    """
    subway = _subway()
    if subway is None:
        return []
    near = sorted(
        (
            (distance_km(latitude, longitude, station.latitude, station.longitude) * 1000, station)
            for station in subway.stations.values()
        ),
        key=lambda pair: pair[0],
    )
    return [_result(subway, station) | {"distance": metres} for metres, station in near if metres <= NEAR_METRES][
        :NEAR_STATIONS
    ]


def route_ids(stop_ids: list[str]) -> set[str]:
    """Return the ids of the routes stopping at any of the MTA stations (their ids as DepartureStop's, "MTA:127")."""
    subway = _subway()
    if subway is None:
        return set()
    return {
        route_id
        for stop_id in stop_ids
        if (station := subway.stations.get(stop_id.removeprefix(PREFIX))) is not None
        for route_id in station.route_ids
    }


def line_colours(bullet: str) -> tuple[str, str]:
    """Return a bullet's colours as the MTA paints it: (background, text), the MTA's grey for one it doesn't know."""
    subway = _subway()
    route = next((r for r in subway.routes.values() if r.short_name == bullet), None) if subway else None
    return (route.colour, route.text_colour) if route is not None else FALLBACK_COLOURS
