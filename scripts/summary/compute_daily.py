"""Compute daily summaries of observed data.

NOTE: We don't want to compute things provided by ASOS DSM/CF6/CLI data.

Called from RUN_12Z.sh with no args and 2 days ago
Called from RUN_MIDNIGHT.sh with no args
"""

import warnings
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

import click
import metpy.calc as mcalc
import numpy as np
import pandas as pd
from metpy.units import units as munits
from pyiem.database import get_dbconnc, get_sqlalchemy_conn, sql_helper
from pyiem.observation import Observation, summary_update
from pyiem.util import logger

LOG = logger()
# bad values into mcalc
warnings.simplefilter("ignore", RuntimeWarning)


def clean(val):
    """Make sure values are floats."""
    if pd.isna(val):
        return val
    if isinstance(val, munits.Quantity):
        return float(val.magnitude)
    return float(val)


def is_new(
    oldval: float | None, newval: float | None, ge: float, le: float
) -> bool:
    """Decision."""
    newval = clean(newval)
    if pd.isnull(oldval) and pd.isnull(newval):
        return False
    if pd.isnull(newval) or newval < ge or newval > le:
        return False
    # QC the old val against current standards
    if pd.isnull(oldval) or oldval < ge or oldval > le:
        oldval = None
    return pd.isnull(oldval) or abs(newval - oldval) > 0.01


def compute_wind_gusts_asos(gdf, currentrow, newdata):
    """Do wind gust logic."""
    dfmax = gdf[["gust", "peak_wind_gust"]].max().max()
    if pd.isnull(dfmax):
        # If database has no gusts, lets not do anything as perhaps
        # This came from a CLI
        return
    # If database gust is larger and within bounds, do nothing
    if (
        pd.notna(currentrow["max_gust"])
        and currentrow["max_gust"] >= dfmax
        and currentrow["max_gust"] < 200  # arb
    ):
        return
    newdata["max_gust"] = dfmax
    # need to figure out timestamp
    peakrows = gdf[gdf["peak_wind_gust"] == dfmax]
    if peakrows.empty:
        peakrows = gdf[gdf["gust"] == dfmax]
        if peakrows.empty:
            return
        newdata["max_gust_ts"] = peakrows.iloc[0]["valid"]
        if is_new(currentrow["max_drct"], peakrows.iloc[0]["drct"], 0, 360):
            newdata["max_drct"] = clean(peakrows.iloc[0]["drct"])
    else:
        newdata["max_gust_ts"] = peakrows.iloc[0]["peak_wind_time"]
        if is_new(
            currentrow["max_drct"], peakrows.iloc[0]["peak_wind_drct"], 0, 360
        ):
            newdata["max_drct"] = clean(peakrows.iloc[0]["peak_wind_drct"])


def get_rwis_obs(dt: date, station: str | None) -> pd.DataFrame:
    """Get RWIS observations for a given date."""
    ssql = " and t.id = :station" if station else ""
    with get_sqlalchemy_conn("rwis") as conn:
        obsdf = pd.read_sql(
            sql_helper(
                """
        select t.id as station, network, d.iemid, drct, sknt, gust, dwpf, tmpf,
        valid at time zone tzname as localvalid, valid, relh, feel from
        alldata d JOIN stations t on (t.iemid = d.iemid)
        where network ~* 'RWIS'
        and valid between :sts and :ets and t.tzname is not null
        {ssql}
        and date(valid at time zone tzname) = :dt
        ORDER by iemid ASC, valid ASC
        """,
                ssql=ssql,
            ),
            conn,
            params={
                "sts": dt - timedelta(days=2),
                "ets": dt + timedelta(days=2),
                "dt": dt,
                "station": station,
            },
            index_col=None,
        )
    return obsdf


def get_asos_obs(dt: date, station: str | None) -> pd.DataFrame:
    """Get ASOS observations for a given date."""
    ssql = " and t.id = :station" if station else ""
    with get_sqlalchemy_conn("asos") as conn:
        obsdf = pd.read_sql(
            sql_helper(
                """
        select station, network, iemid, drct, sknt, gust, dwpf, tmpf,
        valid at time zone tzname as localvalid, valid, relh, feel,
        peak_wind_gust, peak_wind_drct, peak_wind_time,
        peak_wind_time at time zone tzname as local_peak_wind_time from
        alldata d JOIN stations t on (t.id = d.station)
        where network ~* 'ASOS'
        and valid between :sts and :ets and t.tzname is not null {ssql}
        and date(valid at time zone tzname) = :dt
        ORDER by iemid ASC, valid ASC, length(metar) DESC
        """,
                ssql=ssql,
            ),
            conn,
            params={
                "sts": dt - timedelta(days=2),
                "ets": dt + timedelta(days=2),
                "dt": dt,
                "station": station,
            },
            index_col=None,
        )
    return obsdf


def compute_things(df):
    # derive some parameters
    df["u"], df["v"] = mcalc.wind_components(
        df["sknt"].values * munits.knots, df["drct"].values * munits.deg
    )
    df["localvalid_lag"] = df.groupby("iemid")["localvalid"].shift(1)
    df["timedelta"] = df["localvalid"] - df["localvalid_lag"]
    ndf = df[pd.isna(df["timedelta"])]
    df.loc[ndf.index.values, "timedelta"] = pd.to_timedelta(
        ndf["localvalid"].dt.hour * 3600.0
        + ndf["localvalid"].dt.minute * 60.0,
        unit="s",
    )
    df["timedelta"] = df["timedelta"] / np.timedelta64(1, "s")


def do_rh(ldf: pd.DataFrame, currentrow: dict, newdata: dict):
    """Process RH fields."""
    hasdf = ldf[pd.notna(ldf["relh"])]
    # Basic requirements
    if len(hasdf.index) < 2:
        return
    totsecs = hasdf["timedelta"].sum()
    newval = (hasdf["relh"] * hasdf["timedelta"]).sum() / totsecs
    if is_new(
        currentrow["avg_rh"],
        newval,
        1,
        100,
    ):
        newdata["avg_rh"] = clean(newval)

    if is_new(currentrow["min_rh"], hasdf["relh"].min(), 1, 100):
        newdata["min_rh"] = clean(hasdf["relh"].min())
    if is_new(currentrow["max_rh"], hasdf["relh"].max(), 1, 100):
        newdata["max_rh"] = clean(hasdf["relh"].max())


def do_wind(ldf: pd.DataFrame, currentrow: dict, newdata: dict):
    """Process wind fields."""
    hasdf = ldf[pd.notna(ldf["sknt"]) & pd.notna(ldf["drct"])]
    if len(hasdf.index) < 2:
        return
    totsecs = hasdf["timedelta"].sum()
    uavg = (hasdf["u"] * hasdf["timedelta"]).sum() / totsecs
    vavg = (hasdf["v"] * hasdf["timedelta"]).sum() / totsecs
    newval = mcalc.wind_direction(uavg * munits.knots, vavg * munits.knots)
    if is_new(
        currentrow["vector_avg_drct"],
        newval,
        0,
        360,
    ):
        newdata["vector_avg_drct"] = clean(newval)
    newval = (hasdf["sknt"] * hasdf["timedelta"]).sum() / totsecs
    if is_new(
        currentrow["avg_sknt"],
        newval,
        0,
        150,  # arb
    ):
        newdata["avg_sknt"] = clean(newval)
    newval = hasdf["sknt"].max()
    if is_new(
        currentrow["max_sknt"],
        newval,
        0,
        150,  # arb
    ):
        newdata["max_sknt"] = clean(newval)


def do_temp(ldf: pd.DataFrame, currentrow: dict, newdata: dict):
    """Process temperature fields."""
    hasdf = ldf[pd.notna(ldf["feel"])]
    if len(hasdf.index) > 1:
        totsecs = hasdf["timedelta"].sum()
        if is_new(
            currentrow["max_feel"],
            hasdf["feel"].max(),
            -150,
            200,
        ):
            newdata["max_feel"] = clean(hasdf["feel"].max())
        newval = (hasdf["feel"] * hasdf["timedelta"]).sum() / totsecs
        if is_new(
            currentrow["avg_feel"],
            newval,
            -150,
            200,
        ):
            newdata["avg_feel"] = clean(newval)
        if is_new(
            currentrow["min_feel"],
            hasdf["feel"].min(),
            -150,
            200,
        ):
            newdata["min_feel"] = clean(hasdf["feel"].min())

    hasdf = ldf[pd.notna(ldf["dwpf"])]
    if len(hasdf.index) > 1:
        newval = hasdf["dwpf"].max()
        if is_new(
            currentrow["max_dwpf"],
            newval,
            -150,
            100,
        ):
            newdata["max_dwpf"] = clean(newval)

        newval = hasdf["dwpf"].min()
        if is_new(
            currentrow["min_dwpf"],
            newval,
            -150,
            100,
        ):
            newdata["min_dwpf"] = clean(newval)

    hasdf = ldf[pd.notna(ldf["tmpf"])]
    if len(hasdf.index) > 1:
        # Careful here to not overwrite what ACIS may provide, so we
        # constrain this elsewhere to be currently null
        newval = hasdf["tmpf"].max()
        if pd.isna(currentrow["max_tmpf"]) and is_new(
            currentrow["max_tmpf"],
            newval,
            -150,
            140,
        ):
            newdata["max_tmpf"] = clean(newval)

        newval = hasdf["tmpf"].min()
        if pd.isna(currentrow["min_tmpf"]) and is_new(
            currentrow["min_tmpf"],
            newval,
            -150,
            140,
        ):
            newdata["min_tmpf"] = clean(newval)


def pprint(val: Any):
    """Pretty."""
    if pd.isna(val):
        return "None"
    if isinstance(val, datetime):
        return str(val)
    return f"{val:.2f}"


def process_network_class(
    dt: date, netclass: str, get_func: Callable, one_station: str | None
):
    """Process this date timestamp"""
    iemaccess, icursor = get_dbconnc("iem")
    table = f"summary_{dt.year}"
    # Get what we currently know, just grab everything
    ssql = " and t.id = :station" if one_station else ""
    with get_sqlalchemy_conn("iem") as conn:
        current = pd.read_sql(
            sql_helper(
                """
    SELECT s.*, t.id, t.tzname
    from {table} s JOIN stations t on (s.iemid = t.iemid)
    WHERE day = :dt and network ~* :netclass {ssql}
            """,
                table=table,
                ssql=ssql,
            ),
            conn,
            params={"dt": dt, "netclass": netclass, "station": one_station},
            index_col="iemid",
        )
    LOG.info("Found %s summary entries for %s", len(current.index), netclass)
    obsdf = get_func(dt, one_station)
    if obsdf.empty:
        LOG.warning("no %s database entries for %s", netclass, dt)
        return
    compute_things(obsdf)

    updates = 0
    too_few_obs = 0
    no_summary_entries = 0
    for iemid, gdf in obsdf.groupby("iemid"):
        if len(gdf.index) < 6:
            too_few_obs += 1
            continue
        newdata = {}
        if iemid not in current.index:
            # Need to create an entry
            LOG.info("Creating new summary entry for iemid %s", iemid)
            icursor.execute(
                f"INSERT INTO {table} (iemid, day) VALUES (%s, %s)",  # type: ignore
                (iemid, dt),
            )
            no_summary_entries += 1
            # Create an empty row
            current.loc[iemid] = None
        currentrow = current.loc[iemid]
        if netclass == "ASOS":
            compute_wind_gusts_asos(gdf, currentrow, newdata)
        do_rh(gdf, currentrow, newdata)
        do_wind(gdf, currentrow, newdata)
        do_temp(gdf, currentrow, newdata)

        # If nothing changes...
        if not newdata:
            continue

        iemob = Observation(iemid=iemid, tzname=currentrow["tzname"], valid=dt)
        iemob.load(icursor)
        logmsg = []
        for key, val in newdata.items():
            logmsg.append(f"{key} {pprint(currentrow[key])}->{pprint(val)}")
            # Need to avoid greatest/least db logic
            iemob.data[f"force_{key}"] = val
        LOG.info("%s[%s] %s", currentrow["id"], iemid, ", ".join(logmsg))
        if summary_update(icursor, iemob.data) != 1:
            LOG.info(
                " update of %s[%s] was 0",
                gdf.iloc[0]["station"],
                gdf.iloc[0]["network"],
            )
            continue
        updates += 1
        if updates % 100 == 0:
            icursor.close()
            iemaccess.commit()
            icursor = iemaccess.cursor()

    LOG.info(
        "Updates %s, Too Few Obs: %s, No Summary Entries: %s, Original: %s",
        updates,
        too_few_obs,
        no_summary_entries,
        len(current.index),
    )
    icursor.close()
    iemaccess.commit()
    iemaccess.close()


@click.command()
@click.option(
    "--date", "dt", type=click.DateTime(), required=True, help="Date"
)
@click.option("--station", required=False, help="Force a single station.")
def main(dt: datetime, station: str | None):
    """Go Main Go"""
    dt_ = dt.date()
    settings = {
        "ASOS": get_asos_obs,
        "RWIS": get_rwis_obs,
    }
    for netclass, get_func in settings.items():
        try:
            process_network_class(dt_, netclass, get_func, station)
        except Exception as exp:
            LOG.exception(
                "compute_daily %s %s failed %s",
                netclass,
                dt_,
                str(exp),
                exc_info=exp,
            )


if __name__ == "__main__":
    main()
