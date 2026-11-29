"""Download the place data the settings and setup pages use: weather places, US ZIP codes and New York's subway.

The files land in the given directory and are read by broker/services/geoip.py (the IP database and the
places), broker/services/us_zips.py (the ZIP codes) and broker/clients/mta.py (the subway's stations). Run
when the image is built; standard library only, as it runs before the app's dependencies are installed.

    fetch_geodata.py versions            each file's version, as `dbip=...`, `places=...`, `zctas=...` and
                                         `mta=...` lines
    fetch_geodata.py dbip DIR [VERSION]  the DB-IP database (VERSION, from `versions`, names its month)
    fetch_geodata.py places DIR          the GeoNames places
    fetch_geodata.py zctas DIR           the US Census ZIP Code Tabulation Areas' centres and counties
    fetch_geodata.py mta DIR             MTA New York City Transit's subway stations and lines

A version is the month and ETag of the file on the server, read with a HEAD request. The release and
test builds pass them in as build args, so the image's build cache keeps each file until it changes on
the server: DB-IP's about once a month, GeoNames' daily.

- dbip-city-lite.mmdb: DB-IP's IP to City Lite database, published monthly (https://db-ip.com, CC BY 4.0).
- places.tsv: GeoNames' towns and cities of over 15,000 people, as name, latitude, longitude and
  population (https://www.geonames.org, CC BY 4.0).
- zctas.tsv: each US ZIP Code Tabulation Area (a ZIP code's area, roughly) as its ZIP code, the latitude and
  longitude of its centre (the Census Gazetteer's internal point) and the county most of its land is in
  (the Census's ZCTA to county relationship file), for the ZIP codes near a position (public domain).
- mta_stations.tsv and mta_routes.tsv: the subway's stations from MTA's static GTFS, each as its parent
  stop id, name, latitude, longitude and the route ids of the trips stopping there; and each route as its
  id, short name, colour and text colour (https://new.mta.info/developers).
"""

import csv
import gzip
import io
import re
import shutil
import sys
import urllib.error
import urllib.request
import zipfile

# Imported for real, not under TYPE_CHECKING: the release workflow runs `versions` on the runner's own Python (3.12),
# which evaluates annotations when it defines a function.
from collections.abc import Iterator  # noqa: TC003 -- see above
from datetime import UTC, datetime
from http import HTTPStatus
from http.client import HTTPResponse  # noqa: TC003 -- see above
from pathlib import Path

DBIP_URL = "https://download.db-ip.com/free/dbip-city-lite-{month}.mmdb.gz"
GEONAMES_URL = "https://download.geonames.org/export/dump/cities15000.zip"
ZCTA_GAZETTEER_URL = (
    "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2025_Gazetteer/2025_Gaz_zcta_national.zip"
)
ZCTA_COUNTIES_URL = "https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_county20_natl.txt"
# Where web.mta.info/developers/data/nyct/subway/google_transit.zip redirects, over HTTPS.
MTA_GTFS_URL = "https://rrgtfsfeeds.s3.amazonaws.com/gtfs_subway.zip"

# Parts of a bigger place (PPLX, e.g. a London neighbourhood), and places that are historical,
# abandoned or destroyed: none of them is what someone would call where they live.
SKIPPED_FEATURE_CODES = {"PPLX", "PPLH", "PPLQ", "PPLW", "PPLCH"}


# DB-IP answers 403 to urllib's default "Python-urllib" agent.
USER_AGENT = "countdown-server-build (+https://github.com/nvorkinn/countdown-server)"


def _open(url: str, method: str = "GET") -> HTTPResponse:
    if not url.startswith("https://"):
        msg = f"Refusing to fetch a non-HTTPS URL: {url}"
        raise ValueError(msg)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method=method)  # noqa: S310 -- scheme checked above
    return urllib.request.urlopen(request, timeout=120)  # noqa: S310 -- scheme checked above


def _etag(url: str) -> str | None:
    """Return the file's ETag (Last-Modified if it has none), cut down to a safe build arg; None if it isn't there."""
    try:
        with _open(url, method="HEAD") as response:
            tag = response.headers.get("ETag") or response.headers.get("Last-Modified") or ""
    except urllib.error.HTTPError as e:
        if e.code != HTTPStatus.NOT_FOUND:
            raise
        return None
    return re.sub(r"[^A-Za-z0-9.-]+", "-", tag).strip("-") or "unknown"


def _months(now: datetime) -> list[str]:
    """Return this month and last: a new month's file can take a day or two to appear."""
    last = (now.year, now.month - 1) if now.month > 1 else (now.year - 1, 12)
    return [f"{now.year}-{now.month:02d}", f"{last[0]}-{last[1]:02d}"]


def dbip_version(now: datetime | None = None) -> str:
    """Return the newest DB-IP City Lite file's month and ETag, as `month/etag`."""
    for month in _months(now or datetime.now(UTC)):
        tag = _etag(DBIP_URL.format(month=month))
        if tag is not None:
            return f"{month}/{tag}"
    msg = "No DB-IP City Lite file for this month or last"
    raise SystemExit(msg)


def places_version() -> str:
    """Return the GeoNames cities file's ETag."""
    return _etag(GEONAMES_URL) or "unknown"


def zctas_version() -> str:
    """Return the ZIP code files' ETags, the gazetteer's then the counties'."""
    return f"{_etag(ZCTA_GAZETTEER_URL) or 'unknown'}.{_etag(ZCTA_COUNTIES_URL) or 'unknown'}"


def mta_version() -> str:
    """Return the subway's static GTFS's ETag."""
    return _etag(MTA_GTFS_URL) or "unknown"


def fetch_dbip(out: Path, now: datetime | None = None, version: str = "") -> None:
    """Download the DB-IP City Lite database into `out`: the month `version` names, else the newest."""
    months = [version.split("/", maxsplit=1)[0]] if version else _months(now or datetime.now(UTC))
    for month in months:
        try:
            with (
                _open(DBIP_URL.format(month=month)) as response,
                gzip.open(response) as mmdb,
                (out / "dbip-city-lite.mmdb").open("wb") as f,
            ):
                shutil.copyfileobj(mmdb, f)
        except urllib.error.HTTPError as e:
            if e.code != HTTPStatus.NOT_FOUND:
                raise
        else:
            print(f"DB-IP City Lite {month}")
            return
    msg = "No DB-IP City Lite file for this month or last"
    raise SystemExit(msg)


def places_from_geonames(cities: Iterator[str]) -> Iterator[tuple[str, str, str, str]]:
    """Yield (name, latitude, longitude, population) for each place in a GeoNames cities file worth naming."""
    for line in cities:
        fields = line.rstrip("\n").split("\t")
        if fields[7] in SKIPPED_FEATURE_CODES:
            continue
        yield fields[1], fields[4], fields[5], fields[14]


def fetch_places(out: Path) -> None:
    """Download GeoNames' cities and write the ones worth naming to `out`/places.tsv."""
    with _open(GEONAMES_URL) as response:
        archive = zipfile.ZipFile(io.BytesIO(response.read()))
    with archive.open("cities15000.txt") as raw, (out / "places.tsv").open("w", encoding="utf-8") as f:
        count = 0
        for place in places_from_geonames(io.TextIOWrapper(raw, encoding="utf-8")):
            f.write("\t".join(place) + "\n")
            count += 1
    print(f"GeoNames: {count} places")


def zctas_from_gazetteer(gazetteer: Iterator[str]) -> Iterator[tuple[str, str, str]]:
    """Yield (ZIP code, latitude, longitude) for each ZCTA in the Census Gazetteer's file (pipe-separated)."""
    rows = csv.DictReader(gazetteer, delimiter="|")
    for row in rows:
        fields = {key.strip(): (value or "").strip() for key, value in row.items() if key}
        if fields.get("GEOID") and fields.get("INTPTLAT") and fields.get("INTPTLONG"):
            yield fields["GEOID"], fields["INTPTLAT"], fields["INTPTLONG"]


def counties_of_zctas(relationships: Iterator[str]) -> dict[str, str]:
    """Return each ZCTA's county, the one most of its land is in, from the Census's ZCTA to county file."""
    best: dict[str, tuple[int, str]] = {}
    for row in csv.DictReader(relationships, delimiter="|"):
        fields = {key.strip(): (value or "").strip() for key, value in row.items() if key}
        zcta, county = fields.get("GEOID_ZCTA5_20"), fields.get("NAMELSAD_COUNTY_20")
        if not zcta or not county:
            continue
        land = int(fields.get("AREALAND_PART") or 0)
        if zcta not in best or land > best[zcta][0]:
            best[zcta] = (land, county)
    return {zcta: county for zcta, (_, county) in best.items()}


def fetch_zctas(out: Path) -> None:
    """Download the Census's ZCTAs and their counties, and write each to `out`/zctas.tsv."""
    with _open(ZCTA_GAZETTEER_URL) as response:
        archive = zipfile.ZipFile(io.BytesIO(response.read()))
    name = next(member for member in archive.namelist() if member.endswith(".txt"))
    with archive.open(name) as raw:
        centres = list(zctas_from_gazetteer(io.TextIOWrapper(raw, encoding="utf-8-sig")))
    with _open(ZCTA_COUNTIES_URL) as response:
        counties = counties_of_zctas(io.TextIOWrapper(response, encoding="utf-8-sig"))
    with (out / "zctas.tsv").open("w", encoding="utf-8") as f:
        for zcta, latitude, longitude in centres:
            f.write("\t".join((zcta, latitude, longitude, counties.get(zcta, ""))) + "\n")
    print(f"Census: {len(centres)} ZCTAs")


def _csv(archive: zipfile.ZipFile, name: str) -> Iterator[dict[str, str]]:
    with archive.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))


def subway_from_gtfs(archive: zipfile.ZipFile) -> tuple[list[tuple[str, ...]], list[tuple[str, ...]]]:
    """Return the subway's stations and routes from its static GTFS, as mta_stations.tsv's and mta_routes.tsv's rows.

    A station is a stop of location_type 1 (a parent station), with the route ids of every trip stopping at its
    platforms, in the routes' own order (route_sort_order); a route its id, short name and #-colours.
    """
    routes = sorted(_csv(archive, "routes.txt"), key=lambda route: int(route.get("route_sort_order") or 0))
    order = {route["route_id"]: index for index, route in enumerate(routes)}
    route_of = {trip["trip_id"]: trip["route_id"] for trip in _csv(archive, "trips.txt")}
    stations: dict[str, dict[str, str]] = {}
    parent_of: dict[str, str] = {}
    for stop in _csv(archive, "stops.txt"):
        if stop.get("location_type") == "1":
            stations[stop["stop_id"]] = stop
        elif stop.get("parent_station"):
            parent_of[stop["stop_id"]] = stop["parent_station"]
    served: dict[str, set[str]] = {station: set() for station in stations}
    for stop_time in _csv(archive, "stop_times.txt"):
        station = parent_of.get(stop_time["stop_id"], stop_time["stop_id"])
        route = route_of.get(stop_time["trip_id"])
        if route is not None and station in served:
            served[station].add(route)
    station_rows: list[tuple[str, ...]] = [
        (
            station_id,
            stop["stop_name"],
            stop["stop_lat"],
            stop["stop_lon"],
            ",".join(sorted(served[station_id], key=lambda route: order.get(route, len(order)))),
        )
        for station_id, stop in stations.items()
    ]
    route_rows: list[tuple[str, ...]] = [
        (
            route["route_id"],
            route.get("route_short_name") or route["route_id"],
            f"#{route.get('route_color') or '808183'}",
            f"#{route.get('route_text_color') or 'FFFFFF'}",
        )
        for route in routes
    ]
    return station_rows, route_rows


def fetch_mta(out: Path) -> None:
    """Download the subway's static GTFS and write its stations and routes to `out`."""
    with _open(MTA_GTFS_URL) as response:
        archive = zipfile.ZipFile(io.BytesIO(response.read()))
    station_rows, route_rows = subway_from_gtfs(archive)
    for name, rows in (("mta_stations.tsv", station_rows), ("mta_routes.tsv", route_rows)):
        with (out / name).open("w", encoding="utf-8") as f:
            f.writelines("\t".join(row) + "\n" for row in rows)
    print(f"MTA: {len(station_rows)} stations, {len(route_rows)} routes")


def main(args: list[str]) -> None:
    """Run the command `args` names (see the module's docstring)."""
    match args:
        case ["versions"]:
            print(f"dbip={dbip_version()}")
            print(f"places={places_version()}")
            print(f"zctas={zctas_version()}")
            print(f"mta={mta_version()}")
        case ["dbip", directory, *version] if len(version) <= 1:
            out = Path(directory)
            out.mkdir(parents=True, exist_ok=True)
            fetch_dbip(out, version="".join(version))
        case ["places", directory]:
            out = Path(directory)
            out.mkdir(parents=True, exist_ok=True)
            fetch_places(out)
        case ["zctas" | "mta" as kind, directory]:
            out = Path(directory)
            out.mkdir(parents=True, exist_ok=True)
            (fetch_zctas if kind == "zctas" else fetch_mta)(out)
        case _:
            raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
