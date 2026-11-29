"""Looks a US ZIP code up with Zippopotam.us (keyless): where it is, for a setup's location step and the settings.

A ZIP code says where someone lives: it is never logged, nor is a request's URL, which has it in its path.
"""

import logging
import re
from http import HTTPStatus
from typing import Any

import requests

LOOKUP_URL = "https://api.zippopotam.us/us/{zip}"
# Asked while the owner waits, so a slow answer is worth less than a "try again".
TIMEOUT = 4
_ZIP = re.compile(r"[0-9]{5}")

logger = logging.getLogger(__name__)


class ZipLookupUnavailableError(Exception):
    """Zippopotam.us couldn't be asked, or answered with something that isn't a ZIP code's place."""


def _reason(error: Exception) -> str:
    """Say what went wrong without the error's own text, which quotes the URL and so the ZIP code."""
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return f"{type(error).__name__} {error.response.status_code}"
    return type(error).__name__


def lookup(zip_code: str) -> dict[str, Any] | None:
    """Return where a five-digit US ZIP code is: {latitude, longitude, place, state}, from its first place.

    None for a ZIP code Zippopotam.us doesn't know (a 404, or no place with a position). Raises
    ZipLookupUnavailableError if it couldn't be asked. Raises ValueError for what isn't five digits, which is never
    sent: it would be part of the URL's path.
    """
    if not _ZIP.fullmatch(zip_code):
        msg = "not a five-digit ZIP code"
        raise ValueError(msg)
    # Made again from its number, so the path is only ever five digits.
    path_zip = f"{int(zip_code):05d}"
    try:
        response = requests.get(LOOKUP_URL.format(zip=path_zip), timeout=TIMEOUT)
        if response.status_code == HTTPStatus.NOT_FOUND:
            return None
        response.raise_for_status()
        places = response.json()["places"]
        if not isinstance(places, list):
            raise TypeError  # noqa: TRY301 -- the same answer as any other that isn't a ZIP code's
        if not places:
            return None
        place = places[0]
        latitude, longitude = float(place["latitude"]), float(place["longitude"])
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        logger.warning("Couldn't ask Zippopotam.us about a ZIP code: %s", _reason(e))  # not which, nor the URL
        raise ZipLookupUnavailableError from e
    name, state = place.get("place name"), place.get("state")
    return {
        "latitude": latitude,
        "longitude": longitude,
        "place": name if isinstance(name, str) and name else None,
        "state": state if isinstance(state, str) and state else None,
    }
