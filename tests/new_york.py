"""A little of New York's place data, as scripts/fetch_geodata.py writes it: a few ZIP codes and subway stations.

For the tests of the US ZIP codes (services/us_zips.py) and the subway's stations (clients/mta.py): write() puts the
files in a directory, which a test makes the app's GEODATA_DIR.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

# ZIP code, latitude, longitude, county: Times Square's, Midtown's and one in Brooklyn.
ZCTAS = [
    ("10036", "40.759792", "-73.990685", "New York County"),
    ("10018", "40.755319", "-73.993114", "New York County"),
    ("11201", "40.693682", "-73.989693", "Kings County"),
]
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
# Times Square, by its 1/2/3 station.
TIMES_SQUARE = (40.75529, -73.987495)


def write(directory: Path) -> Path:
    """Write the ZIP codes and the subway's files into `directory`, and return it."""
    for name, rows in (("zctas.tsv", ZCTAS), ("mta_stations.tsv", STATIONS), ("mta_routes.tsv", ROUTES)):
        (directory / name).write_text("".join("\t".join(row) + "\n" for row in rows), encoding="utf-8")
    return directory
