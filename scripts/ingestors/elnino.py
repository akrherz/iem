"""Ingest the El Nino.

YR MON  NINO1+2   ANOM   NINO3    ANOM   NINO4    ANOM NINO3.4    ANOM

Called from RUN_0Z.sh
"""

import pandas as pd
import requests
from pyiem.database import get_dbconnc, get_sqlalchemy_conn


def main():
    """Go Main Go"""
    mesosite, mcursor = get_dbconnc("coop")

    # Get max date
    with get_sqlalchemy_conn("coop") as engine:
        current = pd.read_sql(
            "SELECT * from elnino order by monthdate asc",
            engine,
            index_col="monthdate",
            parse_dates=["monthdate"],
        )

    url = "https://www.cpc.ncep.noaa.gov/data/indices/sstoi.indices"
    data = requests.get(url, timeout=30).text.split("\n")

    for line in data[1:]:
        tokens = line.strip().split()
        if len(tokens) < 3:
            continue
        entry: dict[str, float] = {}
        (
            yr,
            mo,
            entry["nino12"],
            entry["anom_12"],
            entry["nino3"],
            entry["anom_3"],
            entry["nino4"],
            entry["anom_4"],
            entry["nino34"],
            entry["anom_34"],
        ) = [float(x) for x in tokens]
        dt = pd.Timestamp(year=int(yr), month=int(mo), day=1)
        if dt not in current.index:
            print(f"Found new El Nino entry for {dt}")
            mcursor.execute(
                "INSERT into elnino(monthdate, nino12, anom_12, nino3, "
                "anom_3, nino4, anom_4, nino34, anom_34) "
                "values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    dt,
                    entry["nino12"],
                    entry["anom_12"],
                    entry["nino3"],
                    entry["anom_3"],
                    entry["nino4"],
                    entry["anom_4"],
                    entry["nino34"],
                    entry["anom_34"],
                ),
            )
            current.loc[dt] = entry

        dbrow = current.loc[dt]
        if all(dbrow[k] == entry[k] for k in entry):
            continue

        mcursor.execute(
            "UPDATE elnino SET anom_12 = %s, anom_3 = %s, "
            "anom_4 = %s, anom_34 = %s, nino12 = %s, nino3 = %s, nino4 = %s, "
            "nino34 = %s WHERE monthdate = %s",
            (
                entry["anom_12"],
                entry["anom_3"],
                entry["anom_4"],
                entry["anom_34"],
                entry["nino12"],
                entry["nino3"],
                entry["nino4"],
                entry["nino34"],
                dt,
            ),
        )

    url = "https://www.cpc.ncep.noaa.gov/data/indices/soi.3m.txt"
    data = requests.get(url, timeout=30).content.decode("ascii").split("\n")

    for line in data[1:]:
        if len(line) < 3:
            continue
        year = int(line[:4])
        pos = 4
        for month in range(1, 13):
            soi = float(line[pos : pos + 6])
            pos += 6
            dt = pd.Timestamp(year, month, 1)
            if soi < -999:
                continue
            if dt in current.index:
                if current.loc[dt]["soi_3m"] != soi:
                    print(
                        f"soi_3m update {dt.year}-{dt.month}-01: "
                        f"{current.loc[dt]['soi_3m']} -> {soi}"
                    )
                    mcursor.execute(
                        "UPDATE elnino SET soi_3m = %s WHERE monthdate = %s",
                        (soi, dt),
                    )
                continue
            mcursor.execute(
                "INSERT into elnino(monthdate, soi_3m) values (%s, %s)",
                (dt, soi),
            )

    mesosite.commit()
    mesosite.close()


if __name__ == "__main__":
    main()
