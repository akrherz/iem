"""Update metadata to assign HAS_HML property to DCP sites with HML data.

Run from RUN_0Z.sh
"""

import pandas as pd
import requests
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.util import logger
from sqlalchemy.engine import Connection

LOG = logger()


def deal_with_unknown(station: str, conn: Connection):
    """Figure out what to do."""
    LOG.info("Unknown station %s logic is running", station)
    # 1. Is this site a COOP?
    res = conn.execute(
        sql_helper("""
        SELECT iemid, network from stations where id = :station
        and network ~* 'COOP'
    """),
        {"station": station},
    )
    if res.rowcount == 1:
        LOG.warning("Station %s is a COOP only?", station)
        return
    # 2. Does this site exist upstream
    try:
        resp = requests.get(
            f"https://api.water.noaa.gov/nwps/v1/gauges/{station}",
            timeout=60,
        )
        resp.raise_for_status()
    except Exception:
        LOG.warning("Station %s does not exist in NWPS", station)
        return
    meta = resp.json()
    if -3 < meta["longitude"] < 3:
        LOG.warning(
            "Station %s has lon: %s lat: %s, skipping",
            station,
            meta["longitude"],
            meta["latitude"],
        )
        return
    state = meta["state"]["abbreviation"]
    res = conn.execute(
        sql_helper("""
        insert into stations
        (id, name, state, country, network, online, metasite,
        plot_name, geom)
        values (:station, :name, :state, 'US', :network, 't', 'f', :name,
        ST_Point(:lon, :lat, 4326)) returning iemid
        """),
        {
            "station": station,
            "name": meta["name"].replace(",", " ")[:64],
            "state": state,
            "network": f"{state}_DCP",
            "lon": meta["longitude"],
            "lat": meta["latitude"],
        },
    )
    result = res.fetchone()
    if result is None:
        LOG.warning("Failed to insert station %s into mesosite", station)
        return
    iemid = result[0]
    LOG.warning("Adding mesosite entry %s for %s", iemid, station)
    conn.execute(
        sql_helper("""
        INSERT into station_attributes(iemid, attr, value)
        VALUES (:iemid, 'HAS_HML', '1')
        """),
        {"iemid": iemid},
    )
    conn.commit()


def load_sites(conn: Connection) -> pd.DataFrame:
    """Figure out what we have."""
    return pd.read_sql(
        sql_helper("""
SELECT id, network from stations s JOIN station_attributes a ON
(s.iemid = a.iemid) WHERE a.attr = 'HAS_HML'
        """),
        conn,
        index_col="id",
    )


def load_obs(conn: Connection) -> pd.DataFrame:
    """Figure out who has HML data."""
    return pd.read_sql(
        sql_helper("""
    select distinct station from hml_observed_data where
    valid > now() - '7 days'::interval
                 """),
        conn,
        index_col="station",
    )


def main():
    """Go."""
    with get_sqlalchemy_conn("mesosite") as conn:
        currentdf = load_sites(conn)
        LOG.info("mesosite has %s sites with HAS_HML", len(currentdf.index))
    with get_sqlalchemy_conn("hml") as conn:
        obsdf = load_obs(conn)
        LOG.info("hml has %s sites with HML data", len(obsdf.index))
    # Find the difference
    addsites = obsdf.index.difference(currentdf.index)
    LOG.info("Adding %s sites to mesosite", len(addsites))
    if addsites.empty:
        return
    with get_sqlalchemy_conn("mesosite") as conn:
        for station in addsites:
            res = conn.execute(
                sql_helper(
                    """
            INSERT into station_attributes(iemid, attr, value)
            SELECT iemid, 'HAS_HML', '1' from stations where id = :station
            and network ~* 'DCP' returning iemid
            """
                ),
                {"station": station},
            )
            if res.rowcount == 0:
                deal_with_unknown(station, conn)
            else:
                LOG.warning("Added HAS_HML for %s to mesosite", station)
        conn.commit()


if __name__ == "__main__":
    main()
