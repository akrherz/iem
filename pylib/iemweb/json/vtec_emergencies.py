""".. title:: NWS Warnings with Emergency Significance

Return to `API Services </api/#json>`_

Changelog
---------

- 2024-08-09: Initial documentation update

"""

import json

from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.reference import ISO8601
from pyiem.web.fields import CALLBACK_FIELD
from pyiem.webutil import CGIModel, iemapp
from sqlalchemy.engine import Connection

from iemweb.mlib import rectify_wfo
from iemweb.util import json_response_dict


class Schema(CGIModel):
    """See how we are called."""

    callback: CALLBACK_FIELD = None


def run(conn: Connection):
    """Generate data."""
    data = json_response_dict({"events": []})
    res = conn.execute(
        sql_helper("""
        SELECT vtec_year, wfo, eventid,
        phenomena, significance,
        min(product_issue at time zone 'UTC') as utc_product_issue,
        min(init_expire at time zone 'UTC') as utc_init_expire,
        min(issue at time zone 'UTC') as utc_issue,
        max(expire at time zone 'UTC') as utc_expire,
        array_to_string(array_agg(distinct substr(ugc, 1, 2)), ',')
        as states
        from warnings
        WHERE phenomena in ('TO', 'FF') and significance = 'W'
        and is_emergency
        GROUP by vtec_year, wfo, eventid, phenomena, significance
        ORDER by utc_issue ASC
    """)
    )
    for row in res.mappings():
        uri = (
            f"/vtec/?year={row['vtec_year']}&wfo={rectify_wfo(row['wfo'])}&"
            f"phenomena={row['phenomena']}&significance={row['significance']}&"
            f"eventid={row['eventid']:04.0f}"
        )
        data["events"].append(
            dict(
                year=row["vtec_year"],
                phenomena=row["phenomena"],
                significance=row["significance"],
                eventid=row["eventid"],
                issue=row["utc_issue"].strftime(ISO8601),
                product_issue=row["utc_product_issue"].strftime(ISO8601),
                expire=row["utc_expire"].strftime(ISO8601),
                init_expire=row["utc_init_expire"].strftime(ISO8601),
                uri=uri,
                wfo=row["wfo"],
                states=row["states"],
            )
        )
    return json.dumps(data)


@iemapp(
    help=__doc__,
    schema=Schema,
    memcachekey="/json/vtec_emergencies",
    memcacheexpire=3600,
    cache_control=3600,
)
def application(_environ, start_response):
    """Answer request."""
    with get_sqlalchemy_conn("postgis") as conn:
        payload = run(conn)
    start_response("200 OK", [("Content-type", "application/json")])
    return payload
