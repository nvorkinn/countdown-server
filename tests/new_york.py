"""A little of New York's place data, as scripts/fetch_geodata.py writes it: a few ZIP codes and subway stations.

And a ZIP code in each of a few other US cities, for the time zone a ZIP code is in.

For the tests of the US ZIP codes (services/us_zips.py) and the subway's stations (clients/mta.py): write() puts the
files in a directory, which a test makes the app's GEODATA_DIR.
"""

from typing import TYPE_CHECKING

from tests.services.test_geoip import _fetch_geodata

if TYPE_CHECKING:
    from pathlib import Path

# ZIP code, latitude, longitude, county, land in m²: the Census's for every ZCTA whose centre is within a kilometre of
# TIMES_SQUARE_PHONE, nearest first, and one in Brooklyn. Most of Midtown's are a single office building's.
ZCTAS = [
    ("10020", "40.759174", "-73.980715", "New York County", "46754"),
    ("10110", "40.754499", "-73.982256", "New York County", "26711"),
    ("10036", "40.759792", "-73.990685", "New York County", "1158340"),
    ("10112", "40.758904", "-73.979044", "New York County", "24865"),
    ("10111", "40.759531", "-73.978585", "New York County", "24769"),
    ("10018", "40.755327", "-73.992696", "New York County", "891039"),
    ("10173", "40.754131", "-73.979364", "New York County", "12297"),
    ("10103", "40.76078", "-73.97767", "New York County", "24776"),
    ("10165", "40.752131", "-73.978722", "New York County", "13058"),
    ("10169", "40.754515", "-73.976393", "New York County", "5396"),
    ("10177", "40.755139", "-73.975934", "New York County", "5421"),
    ("10019", "40.765735", "-73.985065", "New York County", "1706504"),
    ("10167", "40.754648", "-73.974771", "New York County", "12396"),
    ("10119", "40.750644", "-73.992733", "New York County", "65943"),
    ("10172", "40.755273", "-73.974315", "New York County", "12415"),
    ("11201", "40.6937", "-73.989859", "Kings County", "3506671"),
    # Downtown ZIP codes in other time zones, about where their centres are: Los Angeles (Pacific), Chicago (Central),
    # Denver (Mountain) and Phoenix (Mountain with no daylight saving), for a ZIP code's time zone.
    ("90012", "34.0614", "-118.2385", "Los Angeles County", "8350000"),
    ("60601", "41.8858", "-87.6181", "Cook County", "990000"),
    ("80202", "39.7530", "-104.9993", "Denver County", "2860000"),
    ("85004", "33.4515", "-112.0686", "Maricopa County", "6100000"),
]
# Some of their boundaries, from the Census's cartographic boundary file, simplified to within about 5 m: rings of
# (longitude, latitude). Times Square's ZIP code, the one south of 42nd Street, Rockefeller Center's (two blocks) and
# an office building's (500 Fifth Avenue).
ZCTA_SHAPES = {
    "10036": [
        (
            "-74.00377 40.76356, -74.00135 40.7629, -74.00286 40.76469, -73.99989 40.76342, -73.99918 40.76414, "
            "-74.00206 40.76591, -73.9989 40.76459, -73.99849 40.76424, -73.99757 40.76549, -73.99555 40.76463, "
            "-73.99509 40.76525, -73.99296 40.76436, -73.99344 40.76374, -73.99229 40.76326, -73.99006 40.76281, "
            "-73.98977 40.76237, -73.98917 40.76235, -73.98745 40.76122, -73.98701 40.76104, -73.98656 40.76166, "
            "-73.98446 40.76077, -73.98481 40.7601, -73.97812 40.75728, -73.9804 40.75415, -73.98362 40.75552, "
            "-73.9846 40.75418, -73.99028 40.75657, -73.99307 40.75783, -73.99263 40.75843, -73.99394 40.75898, "
            "-73.99482 40.75767, -73.99641 40.75834, -73.99594 40.75898, -73.99752 40.7588, -73.99924 40.75953, "
            "-73.99879 40.76015, -74.00162 40.76135, -74.00104 40.76197, -74.00172 40.76221, -74.00377 40.76356"
        ),
    ],
    "10018": [
        (
            "-74.0072 40.75927, -74.00474 40.75903, -74.00383 40.76013, -74.0023 40.76154, -74.00459 40.76249, "
            "-74.00172 40.76221, -74.00104 40.76197, -74.00162 40.76135, -73.99879 40.76015, -73.99924 40.75953, "
            "-73.99752 40.7588, -73.99594 40.75898, -73.99641 40.75834, -73.99482 40.75767, -73.99394 40.75898, "
            "-73.99263 40.75843, -73.99307 40.75783, -73.98745 40.75537, -73.9846 40.75418, -73.98412 40.75484, "
            "-73.98089 40.75348, -73.98408 40.7491, -73.99013 40.75166, -73.98969 40.75228, -73.99253 40.75347, "
            "-73.99298 40.75285, -73.9936 40.75312, -73.99339 40.75343, -73.99525 40.75422, -73.99547 40.75391, "
            "-73.99582 40.75406, -73.99535 40.75469, -73.99685 40.75529, -73.99843 40.75556, -73.99866 40.75525, "
            "-74.0015 40.75645, -74.00007 40.7584, -74.00284 40.75969, -74.00559 40.75589, -74.00615 40.75619, "
            "-74.00496 40.75787, -74.0072 40.75927"
        ),
    ],
    "10020": [
        "-73.98089 40.75927, -73.97765 40.75791, -73.97812 40.75728, -73.98134 40.75865, -73.98089 40.75927",
        "-73.98326 40.76109, -73.98043 40.7599, -73.98089 40.75927, -73.98373 40.76046, -73.98326 40.76109",
    ],
    "10110": ["-73.98362 40.75552, -73.9804 40.75415, -73.98089 40.75348, -73.98412 40.75484, -73.98362 40.75552"],
}
# Stop id, name, latitude, longitude, route ids: Times Sq's 1/2/3 and N/Q/R/W stations, Grand Central's 4/5/6 (and the
# 6 express) and one in the Bronx.
STATIONS = [
    ("127", "Times Sq-42 St", "40.755290", "-73.987495", "1,2,3"),
    ("R16", "Times Sq-42 St", "40.754672", "-73.986754", "N,Q,R,W"),
    ("631", "Grand Central-42 St", "40.751776", "-73.976848", "4,5,6,6X"),
    ("101", "Van Cortlandt Park-242 St", "40.889248", "-73.898583", "1"),
]
ROUTES = [
    ("1", "1", "#D82233", "#FFFFFF"),
    ("2", "2", "#D82233", "#FFFFFF"),
    ("3", "3", "#D82233", "#FFFFFF"),
    ("4", "4", "#009952", "#FFFFFF"),
    ("5", "5", "#009952", "#FFFFFF"),
    ("6", "6", "#009952", "#FFFFFF"),
    ("6X", "6X", "#009952", "#FFFFFF"),
    ("N", "N", "#F6BC26", "#000000"),
    ("Q", "Q", "#F6BC26", "#000000"),
    ("R", "R", "#F6BC26", "#000000"),
    ("W", "W", "#F6BC26", "#000000"),
]
# Times Square, by its 1/2/3 station (on 42nd Street's south side, so in 10018).
TIMES_SQUARE = (40.75529, -73.987495)
# Where a phone in Times Square found itself (Duffy Square, at 46th Street), in 10036.
TIMES_SQUARE_PHONE = (40.7577, -73.9857)


def _ring(text: str) -> list[tuple[float, float]]:
    return [(float(longitude), float(latitude)) for longitude, latitude in (p.split() for p in text.split(","))]


def write(directory: Path, *, shapes: bool = True) -> Path:
    """Write the ZIP codes (with their boundaries, unless not `shapes`) and the subway's files into `directory`."""
    for name, rows in (("zctas.tsv", ZCTAS), ("mta_stations.tsv", STATIONS), ("mta_routes.tsv", ROUTES)):
        (directory / name).write_text("".join("\t".join(row) + "\n" for row in rows), encoding="utf-8")
    if shapes:
        _fetch_geodata().write_zcta_shapes(
            directory, ((zip_code, [_ring(ring) for ring in rings]) for zip_code, rings in ZCTA_SHAPES.items())
        )
    return directory
