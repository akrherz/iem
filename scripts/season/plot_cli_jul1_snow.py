"""Plot CLI snow.

Called from RUN_SUMMARY.sh
"""

from datetime import datetime

import click
import pandas as pd
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.plot import MapPlot


@click.command()
@click.option("--date", "dtin", type=click.DateTime(), required=True)
@click.option("--realtime", is_flag=True)
def main(dtin: datetime, realtime: bool):
    """Go Main Go"""
    dt = dtin.date()
    routes = "ac" if realtime else "a"
    with get_sqlalchemy_conn("iem") as conn:
        df = pd.read_sql(
            sql_helper("""
        select station, st_x(geom), st_y(geom), snow_jul1, snow_jul1_normal
        from cli_data c JOIN stations t on (t.id = c.station)
        WHERE c.valid = :dt and t.network = 'NWSCLI'
        and snow_jul1 is not null and snow_jul1_normal is not null
        and t.id not in ('RAP', 'DVN', 'FGF', 'OAX', 'MPX')
        """),
            conn,
            index_col="station",
            params={"dt": dt},
        )
    df["departure"] = df["snow_jul1"] - df["snow_jul1_normal"]
    df["colors"] = df["departure"].apply(
        lambda x: "#ff0000" if x < 0 else "#0000ff"
    )

    year = dt.year if dt.month > 6 else dt.year - 1

    mp = MapPlot(
        sector="midwest",
        axisbg="white",
        title="Winter Season NWS Total Snowfall (inches)",
        subtitle=(
            f"1 July {year} thru {dt:%-d %B %Y}, based on CLI reporting sites."
        ),
    )
    mp.plot_values(
        df["st_x"].to_numpy(),
        df["st_y"].to_numpy(),
        df["snow_jul1"].to_numpy(),
        fmt="%.1f",
        labelbuffer=1,
    )
    pqstr = (
        f"data {routes} {dt:%Y%m%d}0000 summary/mw_season_snowfall.png "
        "mw_season_snowfall.png png"
    )
    mp.postprocess(view=False, pqstr=pqstr)
    mp.close()

    # Depature
    mp = MapPlot(
        sector="midwest",
        axisbg="white",
        title="Winter Season NWS Total Snowfall Departure (inches)",
        subtitle=(
            f"1 July {year} - {dt:%-d %B %Y}, based on CLI reporting sites."
        ),
    )
    mp.plot_values(
        df["st_x"].values,
        df["st_y"].values,
        df["departure"].values,
        color=df["colors"].values,
        fmt="%.1f",
        labelbuffer=1,
    )
    pqstr = (
        f"data {routes} {dt:%Y%m%d}0000 "
        "summary/mw_season_snowfall_departure.png "
        "mw_season_snowfall_departure.png png"
    )
    mp.postprocess(view=False, pqstr=pqstr)
    mp.close()


if __name__ == "__main__":
    main()
