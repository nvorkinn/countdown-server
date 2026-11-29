"""The notice board's postcode: a UK or a Norwegian one, or a US ZIP code, in canonical form, and its country."""

import re
from typing import Literal

# UK postcode shape: outward code (e.g. SW1A, N1, EC2V) then inward code (digit + two letters).
UK_POSTCODE_RE = re.compile(r"^([A-Z]{1,2}[0-9][A-Z0-9]?)([0-9][A-Z]{2})$")
# A Norwegian postcode is four digits ("0150"); a UK one always has letters, so the two can't be confused.
NORWEGIAN_POSTCODE_RE = re.compile(r"^[0-9]{4}$")
# A US ZIP code is five digits ("10036"); a ZIP+4 is five, a hyphen and four ("10036-1234"), canonically its five.
US_ZIP_RE = re.compile(r"^[0-9]{5}$")
_US_ZIP_PLUS_4_RE = re.compile(r"^([0-9]{5})-?[0-9]{4}$")


def normalize_postcode(value: str) -> str | None:
    """Return the postcode in canonical form ("SW1A 1AA", "0150", "10036", a ZIP+4 cut to its five digits).

    Return "" if it is blank, or None if it is neither a UK nor a Norwegian postcode nor a US ZIP code.
    """
    compact = re.sub(r"\s+", "", value).upper()
    if not compact:
        return ""
    if NORWEGIAN_POSTCODE_RE.match(compact) or US_ZIP_RE.match(compact):
        return compact
    if zip_plus_4 := _US_ZIP_PLUS_4_RE.match(compact):
        return zip_plus_4[1]
    match = UK_POSTCODE_RE.match(compact)
    return f"{match[1]} {match[2]}" if match else None


def postcode_country(postcode: str) -> Literal["GB", "NO", "US"] | None:
    """Return the country of a normalized postcode: "NO", "US", "GB", or None for none."""
    if not postcode:
        return None
    if NORWEGIAN_POSTCODE_RE.match(postcode):
        return "NO"
    return "US" if US_ZIP_RE.match(postcode) else "GB"
