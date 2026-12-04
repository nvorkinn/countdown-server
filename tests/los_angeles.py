"""A little of LA Metro's stop data, as scripts/fetch_geodata.py writes it: a few rail stations and bus stops.

For the tests of Los Angeles's stops (clients/lametro.py and what uses it): write() puts the files in a directory,
which a test makes the app's GEODATA_DIR. The rows are the real ones, from Metro's GTFS of December 2026.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

# Parent station id, name, latitude, longitude, lines' letters: Downtown's stations, one in Hollywood and one in
# Pasadena.
RAIL = [
    ("80121S", "Pico Station", "34.040735", "-118.266118", "A,E"),
    ("80122S", "7th Street / Metro Center Station", "34.04861", "-118.258822", "A,B,D,E"),
    ("80206S", "Vermont / Sunset Station", "34.097708", "-118.291756", "B"),
    ("80212S", "Pershing Square Station", "34.049316", "-118.251259", "B,D"),
    ("80214S", "Union Station", "34.056197", "-118.234249", "A,B,D"),
    ("80418S", "Memorial Park Station", "34.148356", "-118.147512", "A"),
]
# Stop id, name, latitude, longitude, lines' names, the way its buses go: the bus stops nearest 7th Street / Metro
# Center, nearest first, the two sides of Vermont / Sunset, Downtown's busiest stop and a layover where buses turn.
BUS = [
    ("15746", "7th / Flower", "34.048717", "-118.258538", "51", "W"),
    ("3674", "Flower / 7th", "34.048546", "-118.259061", "460,J", "S"),
    ("65300042", "Figueroa / 7th", "34.049473", "-118.259604", "J", "E"),
    ("5019", "Figueroa / 7th", "34.049159", "-118.259890", "460", "N"),
    ("5017", "7th / Figueroa", "34.049409", "-118.260125", "51", "E"),
    ("15750", "7th / Hope", "34.048013", "-118.257440", "51", "W"),
    ("2535", "7th / Hope", "34.047733", "-118.257512", "51", "E"),
    ("3976", "Vermont / Sunset", "34.098433", "-118.291608", "206,217,754", "N"),
    ("140959", "Vermont / Sunset", "34.097660", "-118.291909", "204,754", "S"),
    ("13560", "Grand / 3rd", "34.052881", "-118.251572", "14/37,53,55,60,62,70,76,78,487/489,J", "S"),
    ("70", "El Monte Busway Layover", "34.054490", "-118.237358", "487/489", ""),
]
# Downtown, at 7th and Flower, by 7th Street / Metro Center's entrances.
DOWNTOWN = (34.0488, -118.2588)


def write(directory: Path) -> Path:
    """Write LA Metro's rail stations and bus stops into `directory`."""
    for name, rows in (("lametro_rail.tsv", RAIL), ("lametro_bus.tsv", BUS)):
        (directory / name).write_text("".join("\t".join(row) + "\n" for row in rows), encoding="utf-8")
    return directory
