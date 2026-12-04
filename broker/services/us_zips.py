"""The US ZIP codes near a position, and a ZIP code's county and time zone, from the Census's ZIP code areas (ZCTAs).

For a setup's location step in the US (routes/location.py): the phone says where it is, and is answered the ZIP code
it is in, then the ones whose centres are nearest. The lookup is local, so no position leaves the server. It uses the
Census Gazetteer's ZCTA centres and land areas, the county most of each one's land is in, and each one's boundary, all
fetched when the image is built (scripts/fetch_geodata.py `zctas` and `zcta_shapes`). Without the centres there are
no ZIP codes near anywhere, and no county or time zone. Without the boundaries the nearest centres are all there is.
A ZIP code's time zone is its centre's, from tzfpy's copy of the time zone boundaries (timezone-boundary-builder's,
from OpenStreetMap), so it is local too.
"""

import zlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import tzfpy
from flask import current_app

from broker.services.geoip import distance_km

# How far a ZIP code's centre can be from the position and still be offered: a ZCTA in Manhattan is a few blocks
# across, one upstate tens of kilometres, so its centre can be well away from a home inside it.
NEARBY_KM = 15
# How many ZIP codes are offered at least, however sure the phone is of where it is: the one it is in and a couple
# around it, in case it is wrong or the home is across the street from the ZIP code's edge.
MIN_NEARBY_ZIPS = 3
# The land (the Gazetteer's ALAND, in m²) a ZCTA has at least to be offered: below it a ZIP code is a single building,
# or a post office's boxes, which no one would give as where they live. In Manhattan the 20 ZCTAs under it are all
# office towers (10110, 500 Fifth Avenue, is the largest at 26,711 m²). The smallest one where people live is just
# over it: 10162, the East End Avenue co-ops, 33,146 m² and some 1,600 people. So no higher line is safe, and a few
# non-homes above it stay (26 Federal Plaza's 10278, Penn Plaza's 10119, the Farley post office's 10199), as does
# Rockefeller Center's 10020 (46,754 m², a few blocks). Elsewhere the ZCTAs under it are the same kind: Seattle's,
# Denver's and Washington's office and federal buildings, and small towns' post offices.
MIN_LAND_M2 = 30_000
# zcta_shapes.bin's units: a point's degrees times this (scripts/fetch_geodata.py SHAPE_SCALE).
SHAPE_SCALE = 100_000
_VARINT_MORE = 0x80


@dataclass(frozen=True)
class Zcta:
    """A ZIP Code Tabulation Area: its ZIP code, its centre, its county ("" if unknown) and its land in m²."""

    zip_code: str
    latitude: float
    longitude: float
    county: str
    land: int


@dataclass(frozen=True)
class ZipNear:
    """A ZIP code near a position, and how far its centre is from it in metres."""

    zip_code: str
    latitude: float
    longitude: float
    distance: float


@dataclass(frozen=True)
class _Bounds:
    """Where a ZCTA's boundary is: its bounding box, in degrees, and its rings' place in zcta_shapes.bin."""

    zip_code: str
    south: float
    west: float
    north: float
    east: float
    offset: int
    length: int


@lru_cache
def _load(directory: str) -> dict[str, Zcta] | None:
    try:
        with (Path(directory) / "zctas.tsv").open(encoding="utf-8") as f:
            zctas = [
                Zcta(zip_code, float(lat), float(lon), county, int(land))
                for zip_code, lat, lon, county, land in (line.rstrip("\n").split("\t") for line in f)
            ]
    except OSError, ValueError:
        current_app.logger.info("No US ZIP code data in %s, so no ZIP codes near a position", directory)
        return None
    return {zcta.zip_code: zcta for zcta in zctas}


@lru_cache
def _load_bounds(directory: str) -> list[_Bounds] | None:
    try:
        with (Path(directory) / "zcta_shapes.tsv").open(encoding="utf-8") as f:
            rows = [line.rstrip("\n").split("\t") for line in f]
        return [
            _Bounds(zip_code, float(south), float(west), float(north), float(east), int(offset), int(length))
            for zip_code, south, west, north, east, offset, length in rows
        ]
    except OSError, ValueError:
        current_app.logger.info("No US ZIP code boundaries in %s, so only their centres", directory)
        return None


def _numbers(data: bytes) -> list[int]:
    """Return the whole numbers zigzag varints `data` holds (scripts/fetch_geodata.py _varints)."""
    numbers: list[int] = []
    value = shift = 0
    for byte in data:
        value |= (byte & (_VARINT_MORE - 1)) << shift
        if byte & _VARINT_MORE:
            shift += 7
            continue
        numbers.append((value >> 1) ^ -(value & 1))
        value = shift = 0
    return numbers


def _rings(blob: bytes) -> list[list[tuple[int, int]]]:
    """Return a ZCTA's rings from its zcta_shapes.bin blob (encode_shape), each point as (x, y) in SHAPE_SCALE units."""
    numbers = iter(_numbers(zlib.decompress(blob)))
    rings = []
    for _ in range(next(numbers)):
        ring = []
        x = y = 0
        for _ in range(next(numbers)):
            x += next(numbers)
            y += next(numbers)
            ring.append((x, y))
        rings.append(ring)
    return rings


def _inside(x: float, y: float, rings: list[list[tuple[int, int]]]) -> bool:
    """Return whether a point is inside the rings: inside an odd number of them, so not in a hole (even-odd rule)."""
    inside = False
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
            if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                inside = not inside
    return inside


def containing(latitude: float, longitude: float) -> str | None:
    """Return the ZIP code whose ZCTA a position is in, or None if it is in none (or there are no boundaries).

    A building's or a post office's (under MIN_LAND_M2) doesn't count: one is offered as no one's home.
    """
    directory = current_app.config["GEODATA_DIR"]
    bounds, zctas = _load_bounds(directory), _load(directory) or {}
    if bounds is None:
        return None
    candidates = [
        box
        for box in bounds
        if box.south <= latitude <= box.north
        and box.west <= longitude <= box.east
        and (box.zip_code not in zctas or zctas[box.zip_code].land >= MIN_LAND_M2)
    ]
    if not candidates:
        return None
    x, y = longitude * SHAPE_SCALE, latitude * SHAPE_SCALE
    try:
        with (Path(directory) / "zcta_shapes.bin").open("rb") as f:
            for box in candidates:
                f.seek(box.offset)
                if _inside(x, y, _rings(f.read(box.length))):
                    return box.zip_code
    except (OSError, zlib.error, StopIteration) as e:
        current_app.logger.warning("Couldn't read the US ZIP code boundaries in %s: %s", directory, e)
    return None


def nearest(latitude: float, longitude: float, radius: float, limit: int) -> list[ZipNear]:
    """Return the ZIP codes a position is likely in: first the one it is in, then those whose centres are nearest.

    Those whose centres are within `radius` metres of it (the phone's accuracy, within the caller's bounds), and at
    least MIN_NEARBY_ZIPS within NEARBY_KM. At most `limit`, and never a building's or a post office's. None
    outside the US, or without the data.
    """
    zctas = _load(current_app.config["GEODATA_DIR"])
    if zctas is None:
        return []
    max_degrees = NEARBY_KM / 111  # a degree of latitude is ~111 km; skips most ZIP codes cheaply
    near = sorted(
        (
            (distance_km(latitude, longitude, z.latitude, z.longitude) * 1000, z)
            for z in zctas.values()
            if abs(z.latitude - latitude) <= max_degrees and z.land >= MIN_LAND_M2
        ),
        key=lambda pair: pair[0],
    )
    near = [(metres, z) for metres, z in near if metres <= NEARBY_KM * 1000]
    # A ZCTA can be far bigger than NEARBY_KM in the country, so the one it is in may have no centre near.
    inside = zctas.get(containing(latitude, longitude) or "")
    others = [(metres, z) for metres, z in near if z != inside]
    wanted = MIN_NEARBY_ZIPS - (inside is not None)
    picked = [(metres, z) for metres, z in others if metres <= radius]
    if len(picked) < wanted:
        picked = others[:wanted]
    if inside is not None:
        # First, however far its centre is: NearbyPostcode.distance is still the centre's, as for the others.
        picked.insert(0, (distance_km(latitude, longitude, inside.latitude, inside.longitude) * 1000, inside))
    return [ZipNear(z.zip_code, z.latitude, z.longitude, metres) for metres, z in picked][:limit]


def county(zip_code: str) -> str | None:
    """Return the county a ZIP code is in ("New York County"), or None if it isn't known (or there's no data)."""
    zctas = _load(current_app.config["GEODATA_DIR"])
    zcta = zctas.get(zip_code) if zctas is not None else None
    return (zcta.county or None) if zcta is not None else None


def time_zone(zip_code: str) -> str | None:
    """Return the IANA time zone a ZIP code's centre is in ("America/Chicago"), or None if it isn't known.

    None for a ZIP code the data doesn't have (or without the data), and for a centre in no country's zone (the sea's
    Etc/GMT ones).
    """
    zctas = _load(current_app.config["GEODATA_DIR"])
    zcta = zctas.get(zip_code) if zctas is not None else None
    return _zone_at(zcta.latitude, zcta.longitude) if zcta is not None else None


@lru_cache
def _zone_at(latitude: float, longitude: float) -> str | None:
    zone = tzfpy.get_tz(longitude, latitude)  # longitude first
    return zone if zone and not zone.startswith("Etc/") else None
