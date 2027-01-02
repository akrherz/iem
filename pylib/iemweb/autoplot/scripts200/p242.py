"""
Presently, this autoplot is a backend for generating Local Storm Report
social media graphics.  You have to know the associated NWS text product
id for it to be of any usage. Perhaps this autoplot will become more useful
in the future for interactive use!
"""

from datetime import UTC
from textwrap import wrap
from typing import Annotated
from zoneinfo import ZoneInfo

import geopandas as gpd
import matplotlib.patheffects as PathEffects
from matplotlib.image import imread
from matplotlib.offsetbox import AnnotationBbox, OffsetImage
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import NoDataFound
from pyiem.network import Table as NetworkTable
from pyiem.plot import MapPlot
from pyiem.plot.geoplot import MAIN_AX_BOUNDS
from pyiem.reference import Z_OVERLAY2

from iemweb.autoplot.description import PlotDescription, TextArg
from iemweb.autoplot.params import AutoplotParams

ICONS = {
    "0": "tropicalstorm.gif",
    "1": "flood.png",
    "2": "other.png",
    "3": "other.png",
    "4": "other.png",
    "5": "ice.png",
    "6": "cold.png",
    "7": "cold.png",
    "8": "fire.png",
    "9": "other.png",
    "a": "other.png",
    "A": "wind.png",
    "B": "downburst.png",
    "C": "funnelcloud.png",
    "D": "winddamage.png",
    "E": "flood.png",
    "F": "flood.png",
    "v": "flood.png",
    "G": "wind.png",
    "h": "hail.png",
    "H": "hail.png",
    "I": "hot.png",
    "J": "fog.png",
    "K": "lightning.gif",
    "L": "lightning.gif",
    "M": "wind.png",
    "N": "wind.png",
    "O": "wind.png",
    "P": "other.png",
    "Q": "tropicalstorm.gif",
    "q": "downburst.png",
    "s": "sleet.png",
    "T": "tornado.png",
    "U": "fire.png",
    "V": "avalanche.gif",
    "W": "waterspout.png",
    "X": "funnelcloud.png",
    "x": "debrisflow.png",
    "Z": "blizzard.png",
}
PE = [PathEffects.withStroke(linewidth=5, foreground="white")]


class Params(AutoplotParams):
    """Request parameters."""

    pid: Annotated[str, TextArg(label="Enter NWS Text Product Identifier")] = (
        "202305080216-KDMX-NWUS53-LSRDMX"
    )


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params, description=__doc__ or "", data=True
    )


def get_image(filename):
    """Get an image"""
    fn = f"/opt/iem/htdocs/lsr/icons/{filename}"
    return OffsetImage(imread(fn, format=filename[-3:]), zoom=0.7)


def overlay_info(fig, df: gpd.GeoDataFrame):
    """Add bling."""
    if len(df.index) > 1:
        msg = ""
        lines = 0
        xpos = 0.5
        for typetext, gdf in df.groupby("typetext"):
            msg += f"_____ {typetext} _____\n"
            for row in gdf.itertuples():
                if lines > 30:
                    fig.text(
                        xpos,
                        0.9,
                        msg,
                        bbox=dict(fc="white", ec="k"),
                        va="top",
                        fontsize=10,
                    )
                    msg = f"_____ {typetext} _____\n"
                    xpos += 0.2
                    lines = 1
                msg += f"{row.city} {row.magnitude}\n"
                lines += 1
        fig.text(
            xpos,
            0.9,
            msg,
            bbox=dict(fc="white", ec="k"),
            va="top",
            fontsize=10,
        )
        return
    row = df.iloc[0]
    remark = ""
    if row["remark"] is not None:
        remark = "\n".join(wrap(row["remark"].strip(), width=50))
    remark = remark.replace("$", "--")
    msg = (
        f"Valid: {row['utc_valid']:%Y-%m-%d %H:%M} UTC\n"
        f"Local Valid: {row['local_valid']:%Y-%m-%d %-I:%M %p}\n"
        f"Location: {row['city']} [{row['county']}], {row['state']}\n"
        f"Source: {row['source']}\n"
        f"Event: {row['typetext']} {row['magnitude']} {row['unit']}\n"
        f"Remark: {remark}"
    )
    fig.text(
        0.5,
        0.85,
        msg,
        bbox=dict(fc="white", ec="k"),
        va="top",
    )


def get_df(table, product_id) -> gpd.GeoDataFrame:
    """Find me data."""
    with get_sqlalchemy_conn("postgis") as conn:
        df = gpd.read_postgis(
            sql_helper(
                """
            SELECT *, null as local_valid,
            valid at time zone 'UTC' as utc_valid
            from {table} WHERE (product_id = :pid or product_id_summary = :pid)
            ORDER by magnitude DESC NULLS LAST
            """,
                table=table,
            ),
            conn,
            params={"pid": product_id},
            geom_col="geom",
            parse_dates=[
                "utc_valid",
            ],
        )  # type: ignore
    if not df.empty:
        df["utc_valid"] = df["utc_valid"].dt.tz_localize(UTC)
        nt = NetworkTable("WFO")
        wfo = product_id[14:17]
        if wfo not in nt.sts:
            wfo = f"P{wfo}"
        if wfo in nt.sts:
            tzinfo = ZoneInfo(nt.sts[wfo]["tzname"])
        else:
            tzinfo = ZoneInfo("America/Chicago")
        df["local_valid"] = df["utc_valid"].dt.tz_convert(tzinfo)
    return df


def plotter(ctx: Params):
    """Go"""
    product_id = ctx.pid
    if len(product_id) < 28:  # arb
        raise NoDataFound("Invalid product identifier")
    # Can we find data?
    df = get_df(f"lsrs_{product_id[:4]}", product_id)
    if df.empty:
        df = get_df("lsrs", product_id)
    if df.empty:
        raise NoDataFound("Failed to find LSRs by given product identifier!")
    df["magnitude"] = df["magnitude"].astype(object).fillna("")
    if len(df.index) == 1:
        title = f"LSR: {df.at[0, 'city']} {df.at[0, 'typetext']}"
        timeinfo = f"@ {df.at[0, 'local_valid']:%-d %b %Y %-I:%M %p}"
        pos = MAIN_AX_BOUNDS
    else:
        title = "Local Storm Reports"
        mindt = df["local_valid"].min()
        maxdt = df["local_valid"].max()
        d1 = f"{mindt:%-d %b %Y %-I:%M %p}"
        d2 = f"{maxdt:%-d %b %Y %-I:%M %p}"
        if mindt.date() == maxdt.date():
            d2 = f"{maxdt:%-I:%M %p}"
        timeinfo = f"between {d1} and {d2}"
        pos = [0.01, 0.05, 0.5, 0.85]

    bounds = df["geom"].total_bounds
    minext = min(bounds[3] - bounds[1], bounds[2] - bounds[0])
    buffer = 0.2 if minext < 0.2 else 0

    # Bias to the east, for overlay
    mp = MapPlot(
        title=f"NWS {product_id[14:17]} {title} {timeinfo}",
        subtitle=f"LSRs found in product_id: {product_id}",
        apctx=ctx,
        sector="spherical_mercator",
        west=bounds[0] - buffer,
        south=bounds[1] - buffer,
        east=bounds[2] + buffer,
        north=bounds[3] + buffer,
        nocaption=True,
        axes_position=pos,
    )
    for typ, gdf in df.to_crs(mp.panels[0].crs).groupby("type"):
        if typ in ["R", "S"]:
            for row in gdf.iloc[::-1].itertuples():
                mp.panels[0].ax.text(
                    row.geom.x,  # type: ignore
                    row.geom.y,  # type: ignore
                    row.magnitude,
                    color="k",
                    zorder=Z_OVERLAY2 + 1,
                ).set_path_effects(PE)
            continue
        pngfn = ICONS.get(typ)
        if pngfn is None:
            mp.panels[0].ax.scatter(
                gdf["geom"].x,
                gdf["geom"].y,
                marker="o",
                s=300,
                zorder=Z_OVERLAY2,
            )
            continue
        img = get_image(pngfn)
        for row in gdf.itertuples():
            ab = AnnotationBbox(
                img,
                (row.geom.x, row.geom.y),  # type: ignore
                frameon=False,
                zorder=Z_OVERLAY2,
            )
            mp.panels[0].ax.add_artist(ab)

    mp.draw_cwas(linewidth=2)
    overlay_info(mp.fig, df)

    return mp.fig, df
