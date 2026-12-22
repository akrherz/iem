"""iemweb utility functions."""

import fcntl
import os
from collections.abc import Callable
from pathlib import Path

from pyiem.reference import ISO8601
from pyiem.util import LOG, utc
from pyiem.webutil import error_log
from TileCache import InvalidTMSRequest
from TileCache.Service import wsgiHandler

from iemweb import CONTENT_TYPES

MONTH_DICT = {
    "year": "Calendar Year",
    "spring": "Spring (MAM)",
    "fall": "Fall (SON)",
    "winter": "Winter (DJF)",
    "summer": "Summer (JJA)",
    "1": "January",
    "2": "February",
    "3": "March",
    "4": "April",
    "5": "May",
    "6": "June",
    "7": "July",
    "8": "August",
    "9": "September",
    "10": "October",
    "11": "November",
    "12": "December",
}
MONTH_LOOKUP = {
    "jan": [1],
    "feb": [2],
    "mar": [3],
    "apr": [4],
    "may": [5],
    "jun": [6],
    "jul": [7],
    "aug": [8],
    "sep": [9],
    "oct": [10],
    "nov": [11],
    "dec": [12],
    "all": list(range(1, 13)),
    "water_year": list(range(1, 13)),
    "fall": [9, 10, 11],
    "winter": [12, 1, 2],
    "octmar": [10, 11, 12, 1, 2, 3],
    "spring": [3, 4, 5],
    "spring2": [4, 5, 6],
    "summer": [6, 7, 8],
    "gs": [5, 6, 7, 8, 9],
    "mjj": [5, 6, 7],
}


def json_response_dict(init_dict: dict | None = None) -> dict:
    """Supplement the response dict with a generated_at timestamp in ISO8601.

    Example usage: json_response_dict({"data": []})
    """
    gen_at = utc().strftime(ISO8601)
    if init_dict is not None:
        init_dict.setdefault("generated_at", gen_at)
        return init_dict
    return {"generated_at": gen_at}


def vtec_year_cache_control(environ: dict) -> int | None:
    """Return a client cache lifetime for a VTEC event from a past year.

    For use as ``iemapp(cache_control=...)``.  Events issued in a prior year
    rarely change, so clients may cache them for a day.  Current year events
    get no Cache-Control header.
    """
    return 86400 if environ["year"] < utc().year else None


def acquire_slot(name: str, max_processes: int):
    """Try to acquire one of 4 processing slots using file locks."""
    lock_dir = Path("/tmp") / name
    lock_dir.mkdir(exist_ok=True)
    fd = None
    for i in range(max_processes):
        lock_file = lock_dir / f"slot_{i}.lock"
        try:
            fd = os.open(lock_file, os.O_CREAT | os.O_WRONLY | os.O_TRUNC)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # Non-blocking
            return fd  # Successfully acquired slot i
        except OSError:
            if fd is not None:
                # Slot is busy, try next one
                try:
                    os.close(fd)
                except Exception as exp:
                    LOG.debug("Best-effort os.close(%s) failed: %s", fd, exp)
            continue
    return None  # All slots busy


def release_slot(fd):
    """Release the processing slot."""
    if fd is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        except Exception as exp:
            LOG.info("Exception encountered while releasing slot: %s", exp)


def get_ct(environ: dict) -> str:
    """Construct the content type based on our generalized patterns.

    Supported fmt/format values: json, geojson, csv, html, excel, zip.
    For json/geojson with a non-empty callback, return JavaScript for JSONP.
    """
    fmt = environ.get("fmt", environ.get("format", "json"))
    # If JSONP is requested, serve JavaScript
    if fmt in ("json", "geojson") and environ.get("callback"):
        return "application/javascript; charset=utf-8"
    if fmt == "geojson":
        return CONTENT_TYPES.GEOJSON
    if fmt == "json":
        return "application/json; charset=utf-8"
    if fmt == "csv":
        return "text/csv; charset=utf-8"
    if fmt == "html":
        return "text/html"
    if fmt == "excel":
        return "application/vnd.ms-excel"
    if fmt == "zip":
        return "application/octet-stream"
    return "text/plain"


def tms_handler(environ: dict, start_response: Callable, service: dict):
    """Handler for TMS requests and subsequent failures."""
    try:
        return wsgiHandler(environ, start_response, service)
    except InvalidTMSRequest:
        # Previously, we would tee these requests up for app firewall
        # now we just log them and send back a customized image
        # indicating that the request was invalid.
        error_log(
            environ,
            f"InvalidTMS  "
            f"'{environ.get('PATH_INFO')}' "
            f"Ref: {environ.get('HTTP_REFERER')}",
        )
        start_response(
            "200 OK",
            [
                ("Content-Type", "image/png"),
                ("X-IEM-Error", "InvalidTMSRequest"),
            ],
        )
        with open("/opt/iem/htdocs/images/tms_error.png", "rb") as fh:
            return [fh.read()]


def month2months(month: str) -> list[int]:
    """
    Convert a month string to a list of months.

    Args:
        month (str): A month string commonly used by IEM apps

    Returns:
        list: A list of ints (months)
    """
    month = month.lower().strip()
    if month in MONTH_LOOKUP:
        return MONTH_LOOKUP[month]
    return [int(month)]
