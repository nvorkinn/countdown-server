"""The US ZIP codes near a position, and a ZIP code's county, from the Census's ZIP Code Tabulation Areas.

For a setup's location step in the US (routes/location.py): the phone says where it is, and is answered the ZIP codes
whose centres are nearest. The lookup is local, so no position leaves the server: the Census Gazetteer's ZCTA centres
and the county most of each one's land is in, fetched when the image is built (scripts/fetch_geodata.py `zctas`).
Without the file there are simply no ZIP codes near anywhere, and no county.
"""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from flask import current_app

from broker.services.geoip import distance_km

# How far a ZIP code's centre can be from the position and still be offered: a ZCTA in Manhattan is a few blocks
# across, one upstate tens of kilometres, so its centre can be well away from a home inside it.
NEARBY_KM = 15


@dataclass(frozen=True)
class Zcta:
    """A ZIP Code Tabulation Area: its ZIP code, its centre, and its county ("" if unknown)."""

    zip_code: str
    latitude: float
    longitude: float
    county: str


@dataclass(frozen=True)
class ZipNear:
    """A ZIP code near a position, and how far its centre is from it in metres."""

    zip_code: str
    latitude: float
    longitude: float
    distance: float


@lru_cache
def _load(directory: str) -> dict[str, Zcta] | None:
    try:
        with (Path(directory) / "zctas.tsv").open(encoding="utf-8") as f:
            zctas = [
                Zcta(zip_code, float(lat), float(lon), county)
                for zip_code, lat, lon, county in (line.rstrip("\n").split("\t") for line in f)
            ]
    except OSError, ValueError:
        current_app.logger.info("No US ZIP code data in %s, so no ZIP codes near a position", directory)
        return None
    return {zcta.zip_code: zcta for zcta in zctas}


def nearest(latitude: float, longitude: float, limit: int) -> list[ZipNear]:
    """Return the ZIP codes whose centres are within NEARBY_KM of a position, nearest first, at most `limit`.

    None outside the US, or without the data.
    """
    zctas = _load(current_app.config["GEODATA_DIR"])
    if zctas is None:
        return []
    max_degrees = NEARBY_KM / 111  # a degree of latitude is ~111 km; skips most ZIP codes cheaply
    near = sorted(
        (
            (distance_km(latitude, longitude, z.latitude, z.longitude), z)
            for z in zctas.values()
            if abs(z.latitude - latitude) <= max_degrees
        ),
        key=lambda pair: pair[0],
    )
    return [ZipNear(z.zip_code, z.latitude, z.longitude, km * 1000) for km, z in near if km <= NEARBY_KM][:limit]


def county(zip_code: str) -> str | None:
    """Return the county a ZIP code is in ("New York County"), or None if it isn't known (or there's no data)."""
    zctas = _load(current_app.config["GEODATA_DIR"])
    zcta = zctas.get(zip_code) if zctas is not None else None
    return (zcta.county or None) if zcta is not None else None
