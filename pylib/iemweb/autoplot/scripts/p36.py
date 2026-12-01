"""
This plot summarizes the frequency of one month
being warmer/wetter than another month for that calendar year.
"""

import calendar
from datetime import date, datetime
from typing import Annotated

import matplotlib.patheffects as PathEffects
import numpy as np
import pandas as pd
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import NoDataFound
from pyiem.plot import figure_axes
from sqlalchemy.engine import Connection

from iemweb.autoplot import ARG_STATION
from iemweb.autoplot.description import PlotDescription, SelectArg
from iemweb.autoplot.params import AutoplotParams

PDICT = {
    "high": "High Temperature Warmer",
    "low": "Low Temperature Warmer",
    "avg": "Average Temperature Warmer",
    "precip": "Total Precipitation Wetter",
}
COLSQL = {
    "high": "avg(high)",
    "low": "avg(low)",
    "avg": "avg((high+low)/2.)",
    "precip": "sum(precip)",
}
PDICT2 = {
    "no": "Don't include current month",
    "yes": "Include current month",
}


class Params(AutoplotParams):
    """Request parameters."""

    station: Annotated[str, ARG_STATION] = "IATAME"
    var: Annotated[
        str, SelectArg(options=PDICT, label="Which Variable to Compare")
    ] = "avg"
    inc: Annotated[
        str, SelectArg(options=PDICT2, label="Include Current Month?")
    ] = "no"


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params, description=__doc__ or "", data=True
    )


def real_plotter(ctx: Params, conn: Connection):
    """Go"""
    station = ctx.station

    varname = ctx.var
    last_date = date.today().replace(day=1)
    if ctx.inc == "yes":
        last_date = date.today()

    res = conn.execute(
        sql_helper(
            """
        SELECT year, month, {cols} from alldata WHERE
        station = :station and day < :ets
        GROUP by year, month ORDER by year ASC
        """,
            cols=COLSQL[varname],
        ),
        {"station": station, "ets": last_date},
    )
    row = res.fetchone()
    if row is None:
        raise NoDataFound("No results found for query")

    baseyear = row[0]
    avgs = np.ones((datetime.now().year - baseyear + 1, 12)) * -99.0
    avgs[row[0] - baseyear, row[1] - 1] = row[2]
    for row in res:
        avgs[row[0] - baseyear, row[1] - 1] = row[2]

    matrix = np.zeros((12, 12))
    lastyear = np.zeros((12, 12))
    rows = []
    for i in range(12):
        for j in range(12):
            # How many years was i warmer than j
            t = np.where(
                np.logical_and(
                    avgs[:, j] > -99,
                    np.logical_and(avgs[:, i] > avgs[:, j], avgs[:, i] > -99),
                ),
                1,
                0,
            )
            matrix[i, j] = np.sum(t)
            lastyear[i, j] = datetime.now().year - np.argmax(t[::-1])
            lyear = lastyear[i, j] if matrix[i, j] > 0 else None
            rows.append(
                dict(
                    month1=(i + 1),
                    month2=(j + 1),
                    years=matrix[i, j],
                    lastyear=lyear,
                )
            )
    df = pd.DataFrame(rows)

    subtitle = f"{ctx.sname} [{baseyear}-]"
    title = f"Years that Month with {PDICT[varname]} than other Month"
    (fig, ax) = figure_axes(title=title, subtitle=subtitle, apctx=ctx)
    x, y = np.meshgrid(np.arange(-0.5, 12.5, 1), np.arange(-0.5, 12.5, 1))
    res = ax.pcolormesh(x, y, np.transpose(matrix))
    for i in range(12):
        for j in range(12):
            txt = ax.text(
                i,
                j,
                "%s" % ("%.0f" % (matrix[i, j],) if i != j else "-"),
                va="center",
                ha="center",
                color="white",
            )
            txt.set_path_effects(
                [PathEffects.withStroke(linewidth=2, foreground="k")]
            )
            if matrix[i, j] > 0 and matrix[i, j] < 10:
                txt = ax.text(
                    i,
                    j - 0.5,
                    f"{lastyear[i, j]:.0f}",
                    fontsize=9,
                    va="bottom",
                    ha="center",
                    color="white",
                )
                txt.set_path_effects(
                    [PathEffects.withStroke(linewidth=2, foreground="k")]
                )

    ax.set_xticks(range(12))
    ax.set_xticklabels(calendar.month_abbr[1:])
    ax.set_yticks(range(12))
    ax.set_yticklabels(calendar.month_abbr[1:])
    ax.set_xlim(-0.5, 11.5)
    ax.set_ylim(-0.5, 11.5)
    fig.colorbar(res)
    ax.set_xlabel(
        f"This Month was {'Warmer' if varname != 'precip' else 'Wetter'} "
        "than..."
    )
    ax.set_ylabel("...this month for same year")

    return fig, df


def plotter(ctx: Params):
    """Go plot stuff."""
    with get_sqlalchemy_conn("coop") as conn:
        return real_plotter(ctx, conn)
