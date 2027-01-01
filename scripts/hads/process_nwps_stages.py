"""Sync NWPS entries for flood stages!

Called from windrose/daily_drive_network.py
"""

import click
import requests
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.network import Table as NetworkTable
from pyiem.util import logger
from sqlalchemy.engine import Connection

LOG = logger()
DICTION = ("action", "minor", "moderate", "major")
COUNTS = {
    "updates": 0,
    "not_found_nwps": 0,
}


def process_site(dbconn: Connection, nwsli: str, meta: dict):
    """Do our processing work"""

    url = f"https://api.water.noaa.gov/nwps/v1/gauges/{nwsli}"

    try:
        res = requests.get(url, timeout=30)
        if res.status_code == 404:
            COUNTS["not_found_nwps"] += 1
            return
        if res.status_code != 200:
            LOG.info("Failed to fetch %s, got %s", url, res.status_code)
            return
        res = res.json()
        if res.get("code") == 5:
            LOG.info("No data found for %s", nwsli)
            return
    except Exception as exp:
        LOG.exception(exp)
        return

    msg = ""
    for name, entry in res.get("flood", {}).get("categories", {}).items():
        if name not in DICTION:
            LOG.info("Ignoring unknown label %s for %s", name, nwsli)
            continue
        key = f"sigstage_{name}"
        val = entry["stage"]
        if val < 0:
            continue
        # is this updated info?
        current = meta.get(key)
        if current is None or abs(current - val) > 0.01:
            msg += f"{name}: {current}->{val} "
        meta[key] = val
    if msg == "":
        return

    LOG.info("updating %s with %s", nwsli, msg)
    dbconn.execute(
        sql_helper("""
        UPDATE stations SET
        sigstage_action = :sigstage_action,
        sigstage_minor = :sigstage_minor,
        sigstage_moderate = :sigstage_moderate,
        sigstage_major = :sigstage_major
        WHERE iemid = :iemid
    """),
        {
            "sigstage_action": meta.get("sigstage_action"),
            "sigstage_minor": meta.get("sigstage_minor"),
            "sigstage_moderate": meta.get("sigstage_moderate"),
            "sigstage_major": meta.get("sigstage_major"),
            "iemid": meta["iemid"],
        },
    )
    dbconn.commit()
    COUNTS["updates"] += 1


@click.command()
@click.option("--network", required=True, help="IEM Network Identifier")
def main(network):
    """Go Main Go"""
    nt = NetworkTable(network)
    with get_sqlalchemy_conn("mesosite", rw=True) as dbconn:
        for sid, meta in nt.sts.items():
            process_site(dbconn, sid, meta)
    LOG.warning(
        "Processing complete. Updates: %s, Not Found NWPS: %s",
        COUNTS["updates"],
        COUNTS["not_found_nwps"],
    )


if __name__ == "__main__":
    main()
