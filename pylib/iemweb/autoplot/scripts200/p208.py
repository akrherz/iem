"""
This application generates a map showing the coverage of a given
VTEC alert.  The tricky part here is how time is handled
for events whereby zones/counties can be added / removed from the alert.
If you specific an exact time, you should get the proper extent of the
alert at that time.  If you do not specify the time, you should get the
total inclusion of any zones/counties that were added to the alert.

<p>This plot can be run in three special modes, those are:
<ul>
    <li><strong>Single Event</strong>: Plots for a given WFO and event id.
    </li>
    <li><strong>Same Phen/Sig over multiple WFOs</strong>: The given single
    event is expanded in space to cover any coincident events for the given
    single event.</li>
    <li><strong>Same Phen/Sig over multiple WFOs</strong>: In this case, the
    event id is used to expand the plot.  This makes most sense for SVR + TOR
    watches along with Tropical Alerts as the same event id is used over
    multiple WFOs.</li>
</ul>
</p>
"""

from datetime import UTC, datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo

import geopandas as gpd
import pandas as pd
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import NoDataFound
from pyiem.nws import vtec
from pyiem.plot.geoplot import MapPlot
from pyiem.reference import LATLON, Z_FILL, Z_OVERLAY2, Z_OVERLAY2_LABEL
from pyiem.util import utc

from iemweb.autoplot.description import (
    DateTimeArg,
    IntArg,
    NetworkSelectArg,
    PlotDescription,
    SelectArg,
    VtecPsArg,
    YearArg,
)
from iemweb.autoplot.params import AutoplotParams

TFORMAT = "%b %-d %Y %-I:%M %p %Z"
PDICT = {
    "single": "Plot just this single VTEC Event",
    "expand": "Plot same VTEC Phenom/Sig from any WFO coincident with event",
    "etn": "Plot same VTEC Phenom/Sig + Event ID from any WFO",
}
PDICT3 = {
    "on": "Overlay NEXRAD Mosaic",
    "auto": "Let autoplot decide when to include NEXRAD overlay",
    "off": "No NEXRAD Mosaic Please",
}


class Params(AutoplotParams):
    """Request parameters."""

    valid: Annotated[
        datetime | None,
        DateTimeArg(
            label="UTC Timestamp (inclusive) to plot the given alert at:",
            min="1986/01/01 0000",
            default=lambda: utc().strftime("%Y/%m/%d %H%M"),
        ),
    ] = None
    wfo: Annotated[
        str, NetworkSelectArg(network="WFO", label="Select WFO:")
    ] = "DMX"
    year: Annotated[int, YearArg(min=1986, label="Year")] = 2024
    v: Annotated[
        Any, VtecPsArg(label="VTEC Phenomena and Significance", default="SV.W")
    ] = None
    etn: Annotated[
        int, IntArg(label="VTEC Event Identifier / Sequence Number")
    ] = 1
    opt: Annotated[
        str, SelectArg(options=PDICT, label="Special Plot Options / Modes")
    ] = "single"
    n: Annotated[
        str,
        SelectArg(options=PDICT3, label="Should a NEXRAD Mosaic be overlain:"),
    ] = "auto"


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params,
        description=__doc__ or "",
        cache=300,
        data=True,
        defaults={"_r": "t"},
    )


def plotter(ctx: Params):
    """Go"""
    utcvalid = ctx.valid
    wfo = ctx.wfo
    if wfo == "_ALL":
        wfo = "DMX"
    if wfo == "NHC":
        ctx.opt = "expand"
    tzname = ctx["_nt"].sts[wfo]["tzname"]
    p1 = ctx["phenomenav"][:2]
    s1 = ctx["significancev"][:1]
    etn = ctx.etn
    year = ctx.year
    params = {
        "wfo": wfo[-3:],
        "etn": etn,
        "s1": s1,
        "p1": p1,
        "year": year,
    }
    with get_sqlalchemy_conn("postgis") as conn:
        wfolim = "w.wfo = :wfo and" if wfo != "NHC" else ""
        df: gpd.GeoDataFrame = gpd.read_postgis(  # type: ignore
            sql_helper(
                """
            SELECT w.ugc, simple_geom, u.name,
            (case when issue > expire then product_issue else issue end)
            at time zone 'UTC' as issue,
            expire at time zone 'UTC' as expire,
            init_expire at time zone 'UTC' as init_expire,
            1 as val,
            status, is_emergency, is_pds, w.wfo
            from warnings w JOIN ugcs u on (w.gid = u.gid)
            WHERE {wfolim} vtec_year = :year and eventid = :etn and
            significance = :s1 and phenomena = :p1 ORDER by issue ASC
        """,
                wfolim=wfolim,
            ),
            conn,
            params=params,
            index_col="ugc",
            geom_col="simple_geom",
        )
    if df.empty:
        raise NoDataFound("VTEC Event was not found, sorry.")
    if ctx.opt == "expand":
        # Get all phenomena coincident with the above alert
        with get_sqlalchemy_conn("postgis") as conn:
            df: gpd.GeoDataFrame = gpd.read_postgis(  # type: ignore
                sql_helper("""
                SELECT w.ugc, simple_geom, u.name,
                issue at time zone 'UTC' as issue,
                expire at time zone 'UTC' as expire,
                init_expire at time zone 'UTC' as init_expire,
                status, is_emergency, is_pds, w.wfo
                from warnings w JOIN ugcs u on (w.gid = u.gid)
                WHERE vtec_year = :year and significance = :s1 and
                phenomena = :p1 and issue < :expire and expire > :issue
                ORDER by issue ASC
            """),
                conn,
                params={
                    "year": year,
                    "s1": s1,
                    "p1": p1,
                    "expire": df["expire"].min(),
                    "issue": df["issue"].min(),
                },
                index_col="ugc",
                geom_col="simple_geom",
            )
    elif ctx.opt == "etn":
        # Get all phenomena coincident with the above alert
        with get_sqlalchemy_conn("postgis") as conn:
            df: gpd.GeoDataFrame = gpd.read_postgis(  # type: ignore
                sql_helper("""
                SELECT w.ugc, simple_geom, u.name,
                issue at time zone 'UTC' as issue,
                expire at time zone 'UTC' as expire,
                init_expire at time zone 'UTC' as init_expire,
                status, is_emergency, is_pds, w.wfo
                from warnings w JOIN ugcs u on (w.gid = u.gid)
                WHERE vtec_year = :year and significance = :s1 and
                phenomena = :p1 and eventid = :etn
                ORDER by issue ASC
            """),
                conn,
                params=params,
                index_col="ugc",
                geom_col="simple_geom",
            )
    if df.empty:
        raise NoDataFound("VTEC Event was not found, sorry.")
    with get_sqlalchemy_conn("postgis") as conn:
        sbwdf = gpd.read_postgis(  # type: ignore
            sql_helper("""
            SELECT status, geom, wfo,
            polygon_begin at time zone 'UTC' as polygon_begin,
            polygon_end at time zone 'UTC' as polygon_end from sbw
            WHERE vtec_year = :year and wfo = :wfo and eventid = :etn and
            significance = :s1 and
            phenomena = :p1 ORDER by polygon_begin ASC
        """),
            conn,
            params=params,
            geom_col="geom",
        )
    if not sbwdf.empty and ctx.opt == "expand":
        # Get all phenomena coincident with the above alert
        with get_sqlalchemy_conn("postgis") as conn:
            sbwdf = gpd.read_postgis(  # type: ignore
                sql_helper("""
                SELECT status, geom, wfo,
                polygon_begin at time zone 'UTC' as polygon_begin,
                polygon_end at time zone 'UTC' as polygon_end from sbw
                WHERE vtec_year = :year and status = 'NEW' and
                significance = :s1 and
                phenomena = :p1 and issue < :expire and expire > :issue
                ORDER by polygon_begin ASC
            """),
                conn,
                params={
                    "year": year,
                    "s1": s1,
                    "p1": p1,
                    "expire": df["expire"].min(),
                    "issue": df["issue"].min(),
                },
                geom_col="geom",
            )
    elif not sbwdf.empty and ctx.opt == "etn":
        # Get all phenomena coincident with the above alert
        with get_sqlalchemy_conn("postgis") as conn:
            sbwdf = gpd.read_postgis(  # type: ignore
                sql_helper("""
                SELECT status, geom, wfo,
                polygon_begin at time zone 'UTC' as polygon_begin,
                polygon_end at time zone 'UTC' as polygon_end from sbw
                WHERE vtec_year = :year and status = 'NEW' and
                significance = :s1 and phenomena = :p1 and eventid = :etn
                ORDER by polygon_begin ASC
            """),
                conn,
                params=params,
                geom_col="geom",
            )

    if utcvalid is None:
        utcvalid = df["issue"].max()
    else:
        # hack for an assumption below
        utcvalid = pd.Timestamp(utcvalid.replace(tzinfo=None))

    def m(valid):
        """Convert to our local timestamp."""
        return (
            valid.tz_localize(ZoneInfo("UTC"))
            .astimezone(ZoneInfo(tzname))
            .strftime(TFORMAT)
        )

    df["color"] = vtec.NWS_COLORS.get(f"{p1}.{s1}", "#FF0000") + "D0"
    if not sbwdf.empty:
        df["color"] = "#D2B48CD0"
    if len(df.wfo.unique()) == 1:
        bounds = df["simple_geom"].total_bounds
        if not sbwdf.empty:
            bounds = sbwdf["geom"].total_bounds
    else:
        df2 = df[~df["wfo"].isin(["AJK", "AFC", "AFG", "HFO", "JSJ"])]
        bounds = df2["simple_geom"].total_bounds
    # Check for dateline wrapping
    if (bounds[2] - bounds[0]) > 180:
        bounds = [-177, 32, -110, 72]
    buffer = 0.4
    _pds = " (PDS) " if True in df["is_pds"].values else ""
    lbl = vtec.get_ps_string(p1, s1)
    if df["is_emergency"].any():
        lbl = f"{vtec.VTEC_PHENOMENA.get(p1, p1)} Emergency"
    title = f"{year} {wfo} {_pds} {lbl} ({p1}.{s1}) #{etn}"
    if ctx.opt in ["expand", "etn"]:
        title = (
            f"{year} NWS {vtec.VTEC_PHENOMENA.get(p1, p1)} "
            f"{vtec.VTEC_SIGNIFICANCE.get(s1, s1)} ({p1}.{s1})"
        )
        if ctx.opt == "etn":
            title += f" #{etn}"
    mp = MapPlot(
        apctx=ctx,
        subtitle=(
            f"Map Valid: {m(utcvalid)}, Event: {m(df['issue'].min())} "
            f"to {m(df['expire'].max())}"
        ),
        title=title,
        sector="spherical_mercator",
        west=bounds[0] - buffer,
        south=bounds[1] - buffer,
        east=bounds[2] + buffer,
        north=bounds[3] + buffer,
        nocaption=True,
    )
    if len(df.wfo.unique()) == 1 and wfo not in ["PHEB", "PAAQ"]:
        mp.sector = "cwa"
        mp.cwa = wfo[-3:]
    # CAN statements come here with time == expire :/
    if ctx.opt == "single":
        df2: gpd.GeoDataFrame = df[
            (df["issue"] <= utcvalid) & (df["expire"] > utcvalid)
        ]
    else:
        df2 = df
    if df2.empty and mp.ax is not None:
        mp.ax.text(
            0.5,
            0.5,
            "Event No Longer Active",
            zorder=1000,
            transform=mp.ax.transAxes,
            fontsize=24,
            bbox=dict(color="white"),
            ha="center",
        )
    else:
        # We have the geometries already, so can't we just use them?
        # The issue is that pyiem doesn't really support zones changes
        (
            df2.to_crs(mp.panels[0].crs).plot(
                ax=mp.panels[0].ax,
                aspect=None,
                ec="white",
                fc=df2["color"].values,
                zorder=Z_FILL,
            )
        )

    if not sbwdf.empty:
        color = vtec.NWS_COLORS.get(f"{p1}.{s1}", "#FF0000")
        poly = sbwdf.iloc[0]["geom"]
        df2 = sbwdf[
            (sbwdf["polygon_begin"] <= utcvalid)
            & (sbwdf["polygon_end"] > utcvalid)
        ]
        if not df2.empty:
            # draw new
            mp.panels[0].add_geometries(
                [poly],
                LATLON,
                facecolor="None",
                edgecolor="k",
                zorder=Z_OVERLAY2,
            )
            poly = df2.iloc[0]["geom"]
            mp.panels[0].add_geometries(
                [poly],
                LATLON,
                facecolor=color,
                alpha=0.5,
                edgecolor="k",
                zorder=Z_OVERLAY2,
            )
    if ctx.n != "off" and (
        (p1 in ["SV", "TO", "FF", "MA"] and s1 == "W") or ctx.n == "on"
    ):
        prod = "N0Q" if df["issue"].iloc[0].year > 2010 else "N0R"
        radval = mp.overlay_nexrad(
            utcvalid.to_pydatetime().replace(tzinfo=UTC),
            product=prod,
            caxpos=(0.02, 0.07, 0.3, 0.005),
        )
        if radval is not None and mp.ax is not None:
            tstamp = radval.astimezone(ZoneInfo(tzname)).strftime("%-I:%M %p")
            mp.ax.text(
                0.01,
                0.99,
                f"NEXRAD: {tstamp}",
                transform=mp.ax.transAxes,
                bbox=dict(color="white"),
                va="top",
                zorder=Z_OVERLAY2_LABEL + 100,
            )
    mp.fill_cwas(
        {"HFO": 0},
        ec="green",
        fc="None",
        plotmissing=True,
        draw_colorbar=False,
        lw=2,
    )
    return mp.fig, df.drop("simple_geom", axis=1)
