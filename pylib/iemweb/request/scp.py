""".. title:: Satellite Cloud Product (SCP) Request

Return to `API Services </api/#cgi>`_

Documentation for /cgi-bin/request/scp.py
--------------------------------------------

This script is used to request Satellite Cloud Product (SCP) data from the
IEM's ASOS database.

Examples:
---------

Download all 2023 data for KBUR

https://mesonet.agron.iastate.edu/cgi-bin/request/scp.py?\
station=KBUR&sts=2023-01-01T00:00Z&ets=2024-01-01T00:00Z

"""

from io import StringIO
from typing import Annotated

from pydantic import AwareDatetime, Field
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import IncompleteWebRequest
from pyiem.web.fields import (
    DAY_OF_MONTH_FIELD_OPTIONAL,
    HOUR_FIELD,
    MINUTE_FIELD,
    MONTH_FIELD_OPTIONAL,
    YEAR_FIELD_OPTIONAL,
)
from pyiem.webutil import CGIModel, ListOrCSVType, iemapp


class Schema(CGIModel):
    """Our schema for this request"""

    ets: Annotated[
        AwareDatetime | None,
        Field(
            description=(
                "End timestamp with timezone included to request data for."
            ),
        ),
    ] = None
    station: Annotated[
        ListOrCSVType | None,
        Field(
            description=("Four or Five character station identifier(s)."),
        ),
    ] = None
    sts: Annotated[
        AwareDatetime | None,
        Field(
            description=(
                "Start timestamp with timezone included to request data for."
            ),
        ),
    ] = None
    year1: YEAR_FIELD_OPTIONAL = None
    year2: YEAR_FIELD_OPTIONAL = None
    month1: MONTH_FIELD_OPTIONAL = None
    month2: MONTH_FIELD_OPTIONAL = None
    day1: DAY_OF_MONTH_FIELD_OPTIONAL = None
    day2: DAY_OF_MONTH_FIELD_OPTIONAL = None
    hour1: HOUR_FIELD = 0
    hour2: HOUR_FIELD = 0
    minute1: MINUTE_FIELD = 0
    minute2: MINUTE_FIELD = 0


@iemapp(schema=Schema, help=__doc__)
def application(environ, start_response):
    """Do Something"""
    if environ["sts"] is None or environ["ets"] is None:
        raise IncompleteWebRequest("Both start and end time must be provided!")
    params = {
        "sts": environ["sts"],
        "ets": environ["ets"],
        "station": environ["station"],
    }
    slimiter = "station = ANY(:station)" if environ["station"] else ""
    sio = StringIO()
    sio.write("station,utc_valid,mid,high,cldtop1,cldtop2,eca,source\n")
    with get_sqlalchemy_conn("asos") as conn:
        res = conn.execute(
            sql_helper(
                """
            SELECT station, valid at time zone 'UTC' as utc_valid, mid, high,
            cldtop1, cldtop2, eca, source from scp_alldata
            WHERE valid >= :sts and valid < :ets and {slimiter}
            ORDER by valid ASC
        """,
                slimiter=slimiter,
            ),
            params,
        )
        for row in res:
            sio.write(
                ("%s,%s,%s,%s,%s,%s,%s,%s\n")
                % (
                    row[0],
                    row[1].strftime("%Y-%m-%d %H:%M:%S"),
                    row[2],
                    row[3],
                    row[4],
                    row[5],
                    row[6],
                    row[7],
                )
            )
    start_response("200 OK", [("Content-type", "text/plain")])
    return sio.getvalue()
