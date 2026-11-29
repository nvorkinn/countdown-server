"""scripts/fetch_geodata.py's New York files: the Census's ZIP codes with their counties, and the subway's stations."""

import io
import zipfile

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
        ("10036", "40.759792", "-73.990685"),
        ("11201", "40.693682", "-73.989693"),
    ]
    assert fetch.counties_of_zctas(io.StringIO(COUNTIES.removeprefix("﻿"))) == {
        "10036": "New York County",
        "11201": "Kings County",
    }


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
