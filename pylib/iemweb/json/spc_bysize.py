""".. title:: SPC Outlooks Sorted by Size

Return to `API Services </api/#json>`_

Documentation for /json/spc_bysize.py
-------------------------------------

This service emits unofficial IEM accounting of SPC outlooks sorted by size.
This service is great at finding problems in the IEM archive :(  Attempts
are made to generate links to the SPC website, to confirm the entries listed.

Changelog
---------

- 2025-04-07: Added sort={asc|desc} to control sort order.
- 2024-08-14: Documentation Update

Example Requests
----------------

Get the largest day 3 slight risks since 2020

https://mesonet.agron.iastate.edu/json/spc_bysize.py\
?day=3&threshold=SLGT&category=CATEGORICAL&syear=2020

"""

import json
import time
from collections.abc import Callable
from datetime import date, timedelta
from typing import Annotated

from pydantic import Field
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.nws.products.spcpts import imgsrc_from_row
from pyiem.reference import ISO8601
from pyiem.web.fields import CALLBACK_FIELD, OUTLOOK_DAY_FIELD
from pyiem.webutil import CGIModel, iemapp
from sqlalchemy.engine import Connection

from iemweb.util import json_response_dict


class Schema(CGIModel):
    """See how we are called."""

    callback: CALLBACK_FIELD = None
    category: Annotated[str, Field(description="SPC outlook category")] = (
        "CATEGORICAL"
    )
    day: OUTLOOK_DAY_FIELD
    sort: Annotated[
        str,
        Field(
            description="how to sort the results,",
            pattern="^(asc|desc|ASC|DESC)$",
        ),
    ] = "desc"
    syear: Annotated[
        int, Field(description="Inclusive start year to query")
    ] = 1987
    threshold: Annotated[
        str, Field(description="SPC outlook threshold to query")
    ]


def dowork(environ, conn: Connection) -> str:
    """Actually do stuff"""

    data = json_response_dict({"outlooks": []})
    hits = []
    sts = time.perf_counter()
    res = conn.execute(
        sql_helper(
            """
        SELECT product_issue at time zone 'UTC' as i,
        expire at time zone 'UTC' as e,
        ST_Area(st_transform(geom, 9311)) / 1000000. as area_sqkm, cycle,
        product_issue at time zone 'UTC' as product_issue, category, day
        from spc_outlooks WHERE outlook_type = :ot and
        day = :day and threshold = :threshold
        and category = :cat and issue > :sdate and geom is not null
        ORDER by area_sqkm {order} NULLS LAST LIMIT 100
    """,
            order="ASC" if environ["sort"].lower() == "asc" else "DESC",
        ),
        {
            "day": environ["day"],
            "threshold": environ["threshold"],
            "cat": environ["category"],
            "ot": "F" if environ["category"].startswith("F") else "C",
            "sdate": date(environ["syear"], 1, 1),
        },
    )
    data["query_time[s]"] = round(time.perf_counter() - sts, 2)
    for row in res.mappings():
        key = f"{row['e']:%Y%m%d}"
        if key in hits:
            continue
        hits.append(key)
        data["outlooks"].append(
            {
                "date": f"{(row['e'] - timedelta(hours=13)):%Y-%m-%d}",
                "issued": row["i"].strftime(ISO8601),
                "area_sqkm": round(row["area_sqkm"], 2),
                "imgsrc": imgsrc_from_row(row),  # type: ignore
                "cycle": row["cycle"],
            }
        )
        if len(data["outlooks"]) >= 10:
            break
    return json.dumps(data)


def get_mckey(environ: dict) -> str:
    """Figure out the key for this request."""
    return (
        f"/json/spc_bysize.json|{environ['category']}|{environ['day']}|"
        f"{environ['syear']}|{environ['threshold']}|{environ['sort']}"
    ).replace(" ", "")


@iemapp(
    help=__doc__,
    schema=Schema,
    memcachekey=get_mckey,
    memcacheexpire=300,
    cache_control=300,
)
def application(environ: dict, start_response: Callable):
    """Answer request."""
    with get_sqlalchemy_conn("postgis") as conn:
        res = dowork(environ, conn)
    start_response("200 OK", [("Content-type", "application/json")])
    return res
