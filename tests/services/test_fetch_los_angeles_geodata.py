"""scripts/fetch_geodata.py's Los Angeles files: LA Metro's rail stations and bus stops, from small GTFS feeds."""

import io
import zipfile

from tests.services.test_geoip import _fetch_geodata


def _gtfs(files: dict[str, str]) -> zipfile.ZipFile:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return zipfile.ZipFile(buffer)


# Metro's rail routes have no short name: a line's letter is its route id's. The E Line's trips stop at 7th Street /
# Metro Center's light rail platform, the B Line's at its subway platform; Downtown Long Beach has only the A Line.
RAIL = {
    "routes.txt": "route_id,route_short_name,route_long_name,route_type,route_color,route_text_color\n"
    "801,,Metro A Line,0,0072BC,FFFFFF\n802,,Metro B Line,1,EB131B,FFFFFF\n804,,Metro E Line,0,FDB913,000000\n",
    "trips.txt": "route_id,service_id,trip_id,direction_id,shape_id\n"
    "801,wk,a1,0,801NB\n804,wk,e1,0,804EB\n802,wk,b1,0,802NB\n",
    "stops.txt": "stop_id,stop_code,stop_name,stop_lat,stop_lon,location_type,parent_station\n"
    "80101,80101,Downtown Long Beach Station,33.768071,-118.192921,0,80101S\n"
    "80101S,80101S,Downtown Long Beach Station,  33.768071,-118.192921,1,\n"
    "80122,80122,7th Street / Metro Center Station - Metro A & E Lines,34.04861,-118.258822,0,80122S\n"
    "80122S,80122S,7th Street / Metro Center Station,34.04861,-118.258822,1,\n"
    "80122A,80122A,7th Street / Metro Center Station - 7th & Figueroa Elevator,34.04916,-118.25933,2,80122S\n"
    "80211,80211,7th Street / Metro Center Station - Metro B & D Lines,34.048634,-118.258682,0,80122S\n",
    "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
    "a1,05:02:00,05:02:00,80101,1\na1,05:40:00,05:40:00,80122,2\ne1,06:00:00,06:00:00,80122,1\n"
    "b1,06:10:00,06:10:00,80211,1\n",
}


def test_each_rail_station_has_the_letters_of_the_lines_stopping_at_its_platforms():
    assert _fetch_geodata().lametro_rail_from_gtfs(_gtfs(RAIL)) == [
        ("80101S", "Downtown Long Beach Station", "33.768071", "-118.192921", "A"),
        ("80122S", "7th Street / Metro Center Station", "34.04861", "-118.258822", "A,B,E"),
    ]


# Vermont Avenue, south to north: Santa Monica Bl, the two sides of Sunset (the northbound stop north of the
# crossing, the southbound south of it) and Hollywood Bl; and two stops on an east-west road, on the G Line.
BUS_STOPS = [
    ("1", "Vermont / Santa Monica", "34.090500", "-118.291700"),
    ("140959", "Vermont / Sunset", "34.097660", "-118.291909"),
    ("3976", "Vermont / Sunset", "34.098433", "-118.291608"),
    ("2", "Vermont / Hollywood", "34.101600", "-118.291700"),
    ("10", "North Hollywood Station", "34.168500", "-118.376800"),
    ("11", "Laurel Canyon Station", "34.168600", "-118.396800"),
    ("99", "A stop no bus stops at", "34.0", "-118.0"),
]
BUS = {
    "routes.txt": "route_id,route_short_name,route_long_name,route_type,route_color,route_text_color\n"
    "754-13201,754,Metro Rapid Line,3,,\n2-13201,2,Metro Local Line,3,,\n"
    "901-13201,,Metro G Line (Orange) 901,3,FC4C02,FFFFFF\n"
    "697-13196,LAX / Metro Transit Center -  SoFi Stadium Express,,3,,\n",
    # A 754 and a 2 north, one shape between them, and a 754 south; another 754 north, of the same shape, whose stops
    # aren't read again; a G Line trip west and an event's express the same way.
    "trips.txt": "route_id,service_id,trip_id,direction_id,shape_id\n"
    "754-13201,wk,n754,0,754N\n754-13201,wk,s754,1,754S\n2-13201,wk,n2,0,2N\n754-13201,sa,n754b,0,754N\n"
    "901-13201,wk,g,1,901W\n697-13196,ev,x,0,697\n",
    "stops.txt": "stop_id,stop_code,stop_name,stop_lat,stop_lon,location_type,parent_station\n"
    + "".join(f"{stop_id},{stop_id},{name},  {lat},{lon},,\n" for stop_id, name, lat, lon in BUS_STOPS),
    # In each trip's order but n754's, whose rows aren't.
    "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
    "n754,05:03:00,05:03:00,3976,2\nn754,05:00:00,05:00:00,1,1\nn754,05:05:00,05:05:00,2,3\n"
    "s754,06:00:00,06:00:00,2,1\ns754,06:03:00,06:03:00,140959,2\ns754,06:05:00,06:05:00,1,3\n"
    "n2,07:00:00,07:00:00,1,1\nn2,07:03:00,07:03:00,3976,2\nn2,07:05:00,07:05:00,2,3\n"
    "n754b,08:00:00,08:00:00,1,1\nn754b,08:03:00,08:03:00,3976,2\nn754b,08:05:00,08:05:00,2,3\n"
    "g,09:00:00,09:00:00,10,1\ng,09:04:00,09:04:00,11,2\nx,10:00:00,10:00:00,10,1\nx,10:04:00,10:04:00,11,2\n",
}


def test_each_bus_stop_has_its_lines_and_the_way_its_buses_leave_it():
    rows = _fetch_geodata().lametro_bus_from_gtfs(_gtfs(BUS))

    assert rows == [
        # Buses leave both ends of the street both ways: no one way.
        ("1", "Vermont / Santa Monica", "34.090500", "-118.291700", "2,754", ""),
        ("140959", "Vermont / Sunset", "34.097660", "-118.291909", "754", "S"),
        ("3976", "Vermont / Sunset", "34.098433", "-118.291608", "2,754", "N"),
        ("2", "Vermont / Hollywood", "34.101600", "-118.291700", "2,754", ""),
        # The G Line by its letter, an event's express by what it is; a trip's last stop, the way it came.
        ("10", "North Hollywood Station", "34.168500", "-118.376800", "G,SoFi Stadium Express", "W"),
        ("11", "Laurel Canyon Station", "34.168600", "-118.396800", "G,SoFi Stadium Express", "W"),
    ]


def test_a_bus_stops_lines_are_in_number_order():
    fetch = _fetch_geodata()

    assert sorted(["J", "754", "14/37", "2", "487/489", "60"], key=fetch._natural) == [
        "2",
        "14/37",
        "60",
        "487/489",
        "754",
        "J",
    ]
