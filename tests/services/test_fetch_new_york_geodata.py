"""scripts/fetch_geodata.py's New York files: the Census's ZIP codes, counties and boundaries, the subway's stations."""

import io
import struct
import zipfile

import pytest

from broker.services import us_zips
from tests.services.test_geoip import _fetch_geodata

GAZETTEER = (
    "GEOID|ALAND|AWATER|ALAND_SQMI|AWATER_SQMI|INTPTLAT|INTPTLONG                                     \n"
    "10036|1158340|0|0.447|0|40.759792|-73.990685          \n"
    "11201|2470428|0|0.954|0|40.693682|-73.989693          \n"
)
COUNTIES = (
    "﻿OID_ZCTA5_20|GEOID_ZCTA5_20|NAMELSAD_COUNTY_20|AREALAND_PART\n"
    "|||100\n"
    "1|10036|New York County|1158340\n"
    "2|11201|Queens County|10\n"
    "3|11201|Kings County|2470418\n"
)


def test_each_zcta_is_its_centre_and_the_county_most_of_its_land_is_in():
    fetch = _fetch_geodata()

    assert list(fetch.zctas_from_gazetteer(io.StringIO(GAZETTEER))) == [
        ("10036", "40.759792", "-73.990685", "1158340"),
        ("11201", "40.693682", "-73.989693", "2470428"),
    ]
    assert fetch.counties_of_zctas(io.StringIO(COUNTIES.removeprefix("﻿"))) == {
        "10036": "New York County",
        "11201": "Kings County",
    }


def _shapefile(records: list[tuple[str, list[list[tuple[float, float]]] | None]]) -> tuple[bytes, bytes]:
    """Return a shapefile's .shp and .dbf with a polygon (or a null shape, for None) and a ZCTA5CE20 per record."""
    shp = bytearray(100)
    for number, (_, rings) in enumerate(records, start=1):
        if rings is None:
            content = struct.pack("<i", 0)
        else:
            points = [point for ring in rings for point in ring]
            starts = [sum(len(ring) for ring in rings[:i]) for i in range(len(rings))]
            content = struct.pack("<i4d2i", 5, 0, 0, 0, 0, len(rings), len(points))
            content += struct.pack(f"<{len(rings)}i", *starts)
            content += struct.pack(f"<{2 * len(points)}d", *(coordinate for point in points for coordinate in point))
        shp += struct.pack(">2i", number, len(content) // 2) + content
    fields = [(b"AFFGEOID20", 14), (b"ZCTA5CE20", 5)]
    header_length = 32 + 32 * len(fields) + 1
    dbf = bytearray(struct.pack("<4xIHH20x", len(records), header_length, 1 + sum(width for _, width in fields)))
    for name, width in fields:
        dbf += name.ljust(11, b"\0") + b"C" + bytes(4) + bytes([width]) + bytes(15)
    dbf += b"\r"
    for zip_code, _ in records:
        dbf += b" " + f"860Z200US{zip_code}".encode().ljust(14) + zip_code.encode()
    return bytes(shp), bytes(dbf)


def test_each_zctas_boundary_is_its_rings_kept_to_about_a_metre(tmp_path):
    fetch = _fetch_geodata()
    square = [(-73.99, 40.75), (-73.98, 40.75), (-73.98, 40.76), (-73.99, 40.76), (-73.99, 40.75)]
    hole = [(-73.986, 40.754), (-73.984, 40.754), (-73.984, 40.756), (-73.986, 40.754)]
    shp, dbf = _shapefile([("10036", [square, hole]), ("00000", None), ("10018", [[(-73.9912345678, 40.7512345678)]])])

    shapes = list(fetch.zcta_shapes_from_shapefile(shp, dbf))
    assert shapes == [("10036", [square, hole]), ("10018", [[(-73.9912345678, 40.7512345678)]])]
    assert fetch.write_zcta_shapes(tmp_path, iter(shapes)) == 2

    index = [line.split("\t") for line in (tmp_path / "zcta_shapes.tsv").read_text(encoding="utf-8").splitlines()]
    assert [row[:5] for row in index] == [
        ["10036", "40.75000", "-73.99000", "40.76000", "-73.98000"],
        ["10018", "40.75123", "-73.99123", "40.75123", "-73.99123"],
    ]
    blob = (tmp_path / "zcta_shapes.bin").read_bytes()
    (first_offset, first_length), (second_offset, second_length) = ((int(row[5]), int(row[6])) for row in index)
    assert (first_offset, second_offset, len(blob)) == (0, first_length, first_length + second_length)
    # broker/services/us_zips.py reads them back, in 1e-5 degrees.
    assert us_zips._rings(blob[:first_length])[1] == [
        (-7398600, 4075400),
        (-7398400, 4075400),
        (-7398400, 4075600),
        (-7398600, 4075400),
    ]
    assert us_zips._rings(blob[second_offset:]) == [[(-7399123, 4075123)]]


def test_a_shapefile_without_zip_codes_isnt_the_zctas():
    shp, dbf = _shapefile([])

    with pytest.raises(ValueError, match="ZCTA5CE20"):
        list(_fetch_geodata().zcta_shapes_from_shapefile(shp, dbf.replace(b"ZCTA5CE20", b"GEOID20\0\0")))


def _gtfs() -> zipfile.ZipFile:
    files = {
        "routes.txt": "route_id,route_short_name,route_color,route_text_color,route_sort_order\n"
        '6X,6X,00933C,,8\n1,1,EE352E,FFFFFF,1\n6,6,00933C,FFFFFF,7\nGS,S,"808183",FFFFFF,30\n',
        "trips.txt": "route_id,trip_id\n1,t1\n6,t6\n6X,t6x\nGS,ts\n",
        "stops.txt": "stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station\n"
        "127,Times Sq-42 St,40.755290,-73.987495,1,\n127N,Times Sq-42 St,40.755290,-73.987495,,127\n"
        "631,Grand Central-42 St,40.751776,-73.976848,1,\n631S,Grand Central-42 St,40.751776,-73.976848,,631\n"
        "901,Grand Central-42 St,40.752769,-73.979189,1,\n",
        "stop_times.txt": "trip_id,stop_id,arrival_time\nt1,127N,00:01:00\nt6x,631S,00:02:00\nt6,631S,00:03:00\n"
        "ts,127N,00:04:00\nunknown,631S,00:05:00\n",
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return zipfile.ZipFile(buffer)


def test_each_station_has_the_routes_whose_trips_stop_at_its_platforms_in_the_mtas_order():
    stations, routes = _fetch_geodata().subway_from_gtfs(_gtfs())

    assert stations == [
        ("127", "Times Sq-42 St", "40.755290", "-73.987495", "1,GS"),
        ("631", "Grand Central-42 St", "40.751776", "-73.976848", "6,6X"),
        ("901", "Grand Central-42 St", "40.752769", "-73.979189", ""),
    ]
    assert routes == [
        ("1", "1", "#EE352E", "#FFFFFF"),
        ("6", "6", "#00933C", "#FFFFFF"),
        ("6X", "6X", "#00933C", "#FFFFFF"),
        ("GS", "S", "#808183", "#FFFFFF"),
    ]
