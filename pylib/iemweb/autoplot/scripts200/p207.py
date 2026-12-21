"""
Generates an analysis map of rainfall, snowfall, or freezing rain data
based on NWS Local Storm Reports, NWS COOP Data, and CoCoRaHS.  This autoplot
presents a number of tunables including:
<ul>
    <li>The window of hours to look before the specified valid time to
    find Local Storm Reports (LSR).</li>
    <li>The option to attempt to inject zeros into the observations prior
    to doing an analysis.  Since the LSRs are all non-zero values, sometimes
    it is good to attempt to add zeros in to keep the reports from bleeding
    into areas that did not receive snow.</li>
    <li>You can pick which
    <a href="https://docs.scipy.org/doc/scipy/reference/generated/scipy.interpolate.RBFInterpolator.html">SciPy.interpolate.RBFInterpolator</a>
    kernel to use.</li>
    <li>You can optionally include any NWS COOP reports that were processed
    by the IEM over the time period that you specified.</li>
</ul>

<br /><br />If you download the data for this analysis, there is a column
called <code>used_for_analysis</code> which denotes if the report was used to
create the grid analysis.  There is a primative quality control routine
that attempts to omit too low of reports.

<br /><br />Having trouble with this app?  If so, please copy/paste the URL
showing the bad image and <a href="/info/contacts.php">email it to us</a>!
"""

from datetime import datetime, timedelta
from typing import Annotated

import geopandas as gpd
import numpy as np
import pandas as pd
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import NoDataFound
from pyiem.plot import MapPlot
from pyiem.plot.colormaps import nwsice, nwssnow
from pyiem.reference import EPSG
from pyproj import Transformer
from scipy.interpolate import RBFInterpolator
from shapely.geometry import Point

from iemweb.autoplot.description import (
    CmapArg,
    CSectorArg,
    DateTimeArg,
    FloatArg,
    IntArg,
    NetworkSelectArg,
    PlotDescription,
    SelectArg,
)
from iemweb.autoplot.params import AutoplotParams

T4326_2163 = Transformer.from_proj(4326, 2163, always_xy=True)
T2163_4326 = Transformer.from_proj(2163, 4326, always_xy=True)
USEME = "used_for_analysis"
PDICT = {
    "cwa": "Plot by NWS Forecast Office",
    "state": "Plot by State / Regional Sector / CONUS",
}
PDICT2 = {
    "multiquadric": "multiquadraic sqrt((r/self.epsilon)**2 + 1)",
    "inverse": "inverse 1.0/sqrt((r/self.epsilon)**2 + 1)",
    "gaussian": "gaussian exp(-(r/self.epsilon)**2)",
    "linear": "linear r",
    "cubic": "cubic r**3",
    "quintic": "quintic r**5",
    "thin_plate": "thin_plate r**2 * log(r)",
}
PDICT3 = {
    "both": "Plot and Contour Values",
    "contour": "Only Contour Values",
    "plot": "Only Plot Values",
}
PDICT4 = {
    "no": "Do not attempt to inject zeros",
    "yes": "Inject zeros where necessary",
    "plot": "Inject zeros and show on plot as red 'Z'",
}
PDICT5 = {
    "yes": "Include any reports, if possible.",
    "no": "Do not include any reports.",
}
PDICT6 = {
    "rain": "Rainfall",
    "snow": "Snowfall",
    "ss": "Snowfall & Sleet",
    "sleet": "Sleet",
    "ice": "Freezing Rain / Ice Storm (LSRs Only)",
}
PDICT7 = {
    "yes": "Clip Display by Plotted Geography",
    "no": "Allow sometimes extrapolation outside of plotted area",
}
PDICT8 = {
    "yes": "Overlay cities",
    "no": "Do not overlay cities",
}
PDICT9 = {
    "yes": "Plot any reported zeros",
    "no": "Do not plot any reported zeros",
}


class Params(AutoplotParams):
    """Request parameters."""

    v: Annotated[
        str, SelectArg(label="Which variable to analyze?", options=PDICT6)
    ] = "snow"
    t: Annotated[
        str, SelectArg(options=PDICT, label="Select plot extent type:")
    ] = "state"
    wfo: Annotated[
        str,
        NetworkSelectArg(
            network="WFO", label="Select WFO: (ignored if plotting state)"
        ),
    ] = "DMX"
    csector: Annotated[
        str, CSectorArg(label="Select state/sector to plot")
    ] = "IA"
    p: Annotated[
        str,
        SelectArg(
            options=PDICT3,
            label="Plot or Countour values (for non interactive map):",
        ),
    ] = "both"
    endts: Annotated[
        datetime,
        DateTimeArg(
            label="Date Time (central time zone)",
            min="2006/01/01 0000",
            default=lambda: datetime.now().strftime("%Y/%m/%d %H%M"),
        ),
    ]
    hours: Annotated[int, IntArg(label="Trailing Time Window (hours):")] = 12
    sz: Annotated[
        int,
        IntArg(
            label="Grid cell size for analysis [integer] &gt;=5 (km)",
            min=5,
            max=200,
        ),
    ] = 50
    f: Annotated[
        str,
        SelectArg(
            options=PDICT2,
            label="Which SciPy.interpolate.RBFInterpolator kernel to use?",
        ),
    ] = "linear"
    z: Annotated[
        str,
        SelectArg(
            options=PDICT4,
            label="Shall algorithm attempt to insert zeros into analysis?",
        ),
    ] = "yes"
    zr: Annotated[
        int,
        IntArg(
            ge=1,
            le=10,
            label="If attempting to insert zeros, how many grid cells away "
            "should they be from an observed point? (integer)",
        ),
    ] = 3
    pz: Annotated[
        str,
        SelectArg(
            label="Should any observed zeros be plotted on the map?",
            options=PDICT9,
        ),
    ] = "yes"
    coop: Annotated[
        str, SelectArg(options=PDICT5, label="Include NWS COOP reports too?")
    ] = "no"
    cocorahs: Annotated[
        str, SelectArg(options=PDICT5, label="Include CoCoRaHS reports too?")
    ] = "yes"
    c: Annotated[
        str,
        SelectArg(options=PDICT7, label="Clip display to plotted geography?"),
    ] = "yes"
    ct: Annotated[
        str, SelectArg(options=PDICT8, label="Plot cities on the map?")
    ] = "yes"
    lw: Annotated[
        float,
        FloatArg(
            label="Contour line width (pixels) &lt; 10, 0 disables:",
            min=0,
            max=10,
        ),
    ] = 1
    cmap: Annotated[
        str, CmapArg(label="Select color map for precipitation")
    ] = "jet"


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params,
        description=__doc__ or "",
        data=True,
        cache=60,
        gallery={
            "endts": "2024-01-10 1300",
            "hours": "24",
        },
    )


def load_data(ctx: Params, basets: datetime, endts: datetime):
    """Generate a dataframe with the data we want to analyze."""
    typs = {
        "rain": ["R"],
        "snow": ["S"],
        "ice": ["5"],
        "sleet": ["s"],
        "ss": ["S", "s"],
    }
    with get_sqlalchemy_conn("postgis") as conn:
        df: gpd.GeoDataFrame = gpd.read_postgis(
            sql_helper(
                """SELECT state, wfo,
            max(magnitude::real) as val, ST_x(geom) as lon, ST_y(geom) as lat,
            ST_Transform(geom, 2163) as geo
            from lsrs WHERE type = ANY(:typs) and magnitude >= 0 and
            valid >= :basets and valid <= :endts
            GROUP by state, wfo, lon, lat, geo
            ORDER by val DESC
            """
            ),
            conn,
            params={
                "typs": typs[ctx.v],
                "basets": basets,
                "endts": endts,
            },
            index_col=None,
            geom_col="geo",
        )  # type: ignore
    df[USEME] = True
    df["nwsli"] = df.index.values
    df["plotme"] = True
    df["source"] = "LSR"
    # Figure out which days we need to look for COOP/CoCoRaHS data, we make
    # some life choices here wanting a morning timestamp within the period
    days = [
        dt
        for dt in pd.date_range(basets.date(), endts.date())
        if basets < datetime(dt.year, dt.month, dt.day, 7) < endts
    ]
    if ctx.coop == "yes" and ctx.v not in ["ice", "sleet"]:
        with get_sqlalchemy_conn("iem") as conn:
            coopdf: gpd.GeoDataFrame = gpd.read_postgis(
                sql_helper(
                    """SELECT state, wfo, id as nwsli, count(*) as count,
                sum({col}) as val, ST_x(geom) as lon, ST_y(geom) as lat,
                ST_Transform(geom, 2163) as geo
                from summary s JOIN stations t on (s.iemid = t.iemid)
                WHERE s.day = ANY(:days)
                and t.network ~* 'COOP' and {col} >= 0 and
                coop_valid >= :basets and coop_valid <= :endts
                GROUP by state, wfo, nwsli, lon, lat, geo
                ORDER by val DESC
                """,
                    col="snow" if ctx.v in ["snow", "ss"] else "pday",
                ),
                conn,
                params={
                    "days": days,
                    "basets": basets,
                    "endts": endts,
                },
                index_col=None,
                geom_col="geo",
            )  # type: ignore
        if not coopdf.empty:
            coopdf[USEME] = True
            coopdf["plotme"] = True
            coopdf["source"] = "COOP"
            if df.empty:
                df = coopdf
            else:
                df = pd.concat([df, coopdf], ignore_index=True, sort=False)
    if ctx.cocorahs == "yes" and ctx.v not in ["ice", "sleet"]:
        with get_sqlalchemy_conn("coop") as conn:
            cocodf: gpd.GeoDataFrame = gpd.read_postgis(
                sql_helper(
                    """SELECT state, wfo, id as nwsli, count(*) as count,
                sum({col}) as val, ST_x(geom) as lon, ST_y(geom) as lat,
                ST_Transform(geom, 2163) as geo
                from alldata_cocorahs s JOIN stations t on (s.iemid = t.iemid)
                WHERE s.day = ANY(:days)
                and t.network ~* '_COCORAHS' and {col} >= 0 and
                obvalid >= :basets and obvalid <= :endts and
                ST_Contains(
                    ST_MakeEnvelope(:minx, :miny, :maxx, :maxy, 2163),
                    ST_transform(geom, 2163)
                )
                GROUP by state, wfo, nwsli, lon, lat, geo
                ORDER by val DESC
                """,
                    col="snow" if ctx.v in ["snow", "ss"] else "precip",
                ),
                conn,
                params={
                    "days": days,
                    "basets": basets,
                    "endts": endts,
                    "minx": ctx["bnds2163"][0],
                    "miny": ctx["bnds2163"][1],
                    "maxx": ctx["bnds2163"][2],
                    "maxy": ctx["bnds2163"][3],
                },
                index_col=None,
                geom_col="geo",
            )  # type: ignore
        if not cocodf.empty:
            cocodf[USEME] = True
            cocodf["plotme"] = True
            cocodf["source"] = "COCORAHS"
            if df.empty:
                df = cocodf
            else:
                df = pd.concat([df, cocodf], ignore_index=True, sort=False)
    return df


def compute_grid_bounds(ctx: Params, csector):
    """Figure out where to look."""

    # Lame, we create a temp Map object to get the bounds
    if ctx.t == "cwa":
        sector = "cwa"
    else:
        sector = "state" if len(csector) == 2 else csector
    mp = MapPlot(
        apctx=ctx,
        sector=sector,
        nocaption=True,
        state=csector,
        cwa=(ctx.wfo if len(ctx.wfo) == 3 else ctx.wfo[1:]),
        axisbg="white",
    )
    panel = mp.panels[0]
    xmin, xmax, ymin, ymax = panel.get_extent()
    transformer = Transformer.from_crs(panel.crs, EPSG[2163], always_xy=True)
    xmin, ymin, xmax, ymax = transformer.transform_bounds(
        xmin, ymin, xmax, ymax
    )
    mp.close()

    buffer = 20000.0  # metres
    return [
        xmin - buffer,  # minx
        ymin - buffer,  # miny
        xmax + buffer,  # maxx
        ymax + buffer,  # maxy
    ]


def add_zeros(df: pd.DataFrame, ctx: Params):
    """Add values of zero where we believe appropriate."""
    cellsize = ctx.sz * 1000.0
    if ctx.zr < 1 or ctx.zr > 10:
        raise NoDataFound(
            "Invalid number of grid cells for zero insertion, "
            "must be between 1 and 10"
        )
    newrows = []
    if ctx.z in ["yes", "plot"]:
        xvals = np.arange(
            ctx["bnds2163"][0], ctx["bnds2163"][2], cellsize * ctx.zr
        )
        yvals = np.arange(
            ctx["bnds2163"][1], ctx["bnds2163"][3], cellsize * ctx.zr
        )
        grid_points = [(x, y) for y in yvals for x in xvals]
        if grid_points:
            cands = pd.DataFrame(grid_points, columns=["x", "y"])
            cand_gdf = gpd.GeoDataFrame(
                cands,
                geometry=gpd.points_from_xy(cands["x"], cands["y"]),
                crs=EPSG[2163],
            )

            has_obs = np.zeros(len(cand_gdf.index), dtype=bool)
            if not df.empty:
                point_gdf = gpd.GeoDataFrame(
                    df[["geo"]].copy(),
                    geometry="geo",
                    crs=EPSG[2163],
                )
                joined = gpd.sjoin_nearest(
                    cand_gdf,
                    point_gdf,
                    how="left",
                    max_distance=cellsize * 1.5,
                )
                has_obs = (
                    joined.groupby(level=0)["index_right"]
                    .apply(lambda col: col.notna().any())
                    .reindex(cand_gdf.index, fill_value=False)
                    .to_numpy()
                )

            for row in cand_gdf.loc[~has_obs, ["x", "y"]].itertuples():
                (lon, lat) = T2163_4326.transform(row.x, row.y)
                newrows.append(
                    {
                        "geo": Point(row.x, row.y),  # type: ignore
                        "lon": lon,
                        "lat": lat,
                        "val": 0,
                        "nwsli": f"Z{len(newrows) + 1}",
                        USEME: True,
                        "plotme": False,
                        "state": "Z",
                    }
                )
    if newrows:
        if not df.empty:
            df = pd.concat(
                (
                    df,
                    gpd.GeoDataFrame(newrows, geometry="geo", crs=EPSG[2163]),
                ),
                ignore_index=True,
                sort=False,
            )
        else:
            df = gpd.GeoDataFrame(newrows, geometry="geo", crs=EPSG[2163])
        # Ensure we end up with val being float
        df["val"] = pd.to_numeric(df["val"])
    # compute a cell index for each row
    df["xcell"] = ((df["geo"].x - ctx["bnds2163"][0]) / cellsize).astype(int)
    df["ycell"] = ((df["geo"].y - ctx["bnds2163"][1]) / cellsize).astype(int)

    for _, gdf in df.groupby(["xcell", "ycell"]):
        if len(gdf.index) == 1:
            continue
        # Find the max value in this cell
        maxval = gdf["val"].max()
        df.loc[gdf[gdf["val"] < (maxval * 0.8)].index, USEME] = False
        df.loc[gdf[gdf["val"] < (maxval * 0.8)].index, "plotme"] = False
    return df


def do_analysis(df: pd.DataFrame, ctx: Params):
    """Do the analysis finally."""
    # cull dups to prevent gridding badness
    df2 = (
        df[["geo", "val"]]
        .groupby([df["geo"].x, df["geo"].y])
        .first()
        .reset_index()
    )
    if df2.empty:
        raise NoDataFound("No Data Found.")
    if len(df2.index) == 1:
        raise NoDataFound(
            "Analysis requires observations at at "
            "least two distinct locations."
        )
    sz = ctx.sz * 1000.0
    # Introduce some jitter
    xi = np.arange(ctx["bnds2163"][0], ctx["bnds2163"][2] + sz, sz / 1.9)
    yi = np.arange(ctx["bnds2163"][1], ctx["bnds2163"][3] + sz, sz / 1.9)
    xi, yi = np.meshgrid(xi, yi)
    lons, lats = T2163_4326.transform(xi, yi)
    points = np.column_stack(
        (df2["level_0"].to_numpy(), df2["level_1"].to_numpy())
    )
    kernel = {
        "inverse": "inverse_multiquadric",
        "thin_plate": "thin_plate_spline",
    }.get(ctx.f, ctx.f)
    epsilon = None
    if ctx.f in {"multiquadric", "inverse", "gaussian"}:
        # Rbf divides distances by epsilon; RBFInterpolator multiplies by it.
        edges = np.ptp(points, axis=0)
        edges = edges[edges > 0]
        epsilon = 1.0 / np.power(
            np.prod(edges) / len(points), 1.0 / len(edges)
        )
    gridder = RBFInterpolator(  # type: ignore
        points,
        df2["val"].to_numpy(),
        kernel=kernel,
        epsilon=epsilon,
        degree=-1,
    )
    queries = np.column_stack((xi.ravel(), yi.ravel()))
    vals = gridder(queries).reshape(xi.shape)
    vals[np.isnan(vals)] = 0
    vals[vals < 0] = 0
    # Apply a smoother
    return lons, lats, vals


def prettyprint(val, decimals=1):
    """Make trace pretty."""
    if val == 0:
        return "0"
    if 0 < val < 0.1:
        return "T"
    return f"{val:.1f}" if decimals == 1 else f"{val:.2f}"


def prettyprint2(val):
    """Lazy."""
    return prettyprint(val, 2)


def plotter(ctx: Params):
    """Go"""
    ctx.sz = max(5, ctx.sz)
    if ctx.hours > 300:
        ctx.hours = 300
    endts = ctx.endts
    basets = endts - timedelta(hours=ctx.hours)
    # figure out our grid bounds
    csector = ctx.pop("csector")
    if ctx.t == "state" and len(csector) > 2:
        ctx.sz = max(50, ctx.sz)
    ctx["bnds2163"] = compute_grid_bounds(ctx, csector)
    # Retrieve available obs
    df = load_data(ctx, basets, endts)
    # add zeros and QC
    df = add_zeros(df, ctx)
    df["label"] = df["val"].apply(
        prettyprint2 if ctx.v == "ice" else prettyprint
    )
    # do gridding
    df2 = df[df[USEME]]
    lons, lats, vals = do_analysis(df2, ctx)

    rng = [0.01, 1, 2, 3, 4, 6, 8, 12, 18, 24, 30, 36]
    cmap = nwssnow()
    if ctx.v == "ice":
        rng = [0.01, 0.1, 0.25, 0.5, 0.75, 1, 2]
        cmap = nwsice()
    elif ctx.v == "rain":
        rng = [0.01, 0.1, 0.5, 1, 2, 3, 5, 10]
        cmap = ctx.cmap
    if ctx.t == "cwa":
        sector = "cwa"
    else:
        sector = "state" if len(csector) == 2 else csector

    _t = " & COOP" if ctx.coop == "yes" else ""
    _t += " & CoCoRaHS" if ctx.cocorahs == "yes" else ""
    title = f"NWS Local Storm Report{_t} Snowfall Total Analysis"
    if ctx.v == "ice":
        title = "NWS Local Storm Reports of Freezing Rain + Ice"
    elif ctx.v == "rain":
        title = f"NWS Local Storm Report{_t} Rainfall Total Analysis"
    elif ctx.v == "sleet":
        title = "NWS Local Storm Report Sleet Total Analysis"
    elif ctx.v == "ss":
        title = f"NWS Local Storm Report{_t} Snowfall + Sleet Total Analysis"
    obcnt = len(df2[df2["state"] != "Z"].index)
    mp = MapPlot(
        apctx=ctx,
        sector=sector,
        nocaption=True,
        state=csector,
        cwa=(ctx.wfo if len(ctx.wfo) == 3 else ctx.wfo[1:]),
        axisbg="white",
        title=title,
        subtitle=(
            f"{obcnt:.0f} reports over past {ctx.hours:.0f} hours "
            f"till {endts:%d %b %Y %I:%M %p}, "
            f"grid size: {ctx.sz:.0f}km, RBFInterpolator: {ctx.f}"
        ),
    )
    if len(vals) > 1 and df2["val"].max() > 0 and ctx.p in ["both", "contour"]:
        mp.contourf(
            lons,
            lats,
            vals,
            rng,
            cmap=cmap,
            clip_on=(ctx.c == "yes"),
            linewidths=ctx.lw,
            spacing="proportional",
        )
        # Allow analysis to bleed outside the CWA per request.
        if ctx.t == "cwa":
            mp.draw_mask(sector="conus")
            mp.draw_cwas(linewidth=2)
    if sector not in ["conus", "midwest"] and not (
        ctx.t == "state" and len(csector) > 2
    ):
        mp.drawcounties()
    if ctx.ct == "yes":
        mp.drawcities(isolated=True, textoutlinewidth=0)
    if not df.empty and ctx.p in ["both", "plot"]:
        df2 = df[df["plotme"]]
        if ctx.pz == "no":
            df2 = df2[df2["val"] > 0]
        if not df2.empty:
            mp.plot_values(
                df2["lon"].values,
                df2["lat"].values,
                df2["label"].values,
                fmt="%s",
                labelbuffer=2,
            )
    if ctx.z == "plot":
        df2 = df[df["state"] == "Z"]
        if not df2.empty:
            mp.plot_values(
                df2["lon"].values,
                df2["lat"].values,
                df2["state"].values,
                fmt="%s",
                color="#FF0000",
                labelbuffer=0,
            )
    return mp.fig, df.drop(["geo", "plotme"], axis=1)
