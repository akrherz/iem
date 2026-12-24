""".. title:: Impact Based Warning Tags by WFO/State and Year

Return to `API Services </api/#json>`_

Documentation for /json/ibw_tags.py
-----------------------------------

This service returns a JSON representation of Impact Based Warning Tags
(IBW) for a given year and WFO/State identifier.

Changelog
---------

- 2026-03-03: Legacy `gentime` root attribute was removed.  Use the
  `generated_at` parameter.
- 2025-08-14: Added support to query by state

Usage Examples
--------------

Provide all 2024 warnings from Omaha with the CONSIDERABLE damage tag.

https://mesonet.agron.iastate.edu/json/ibw_tags.py?\
year=2024&wfo=OAX&damagetag=CONSIDERABLE

Provide all 2024 warnings for Iowa with the destructive damage tag.

https://mesonet.agron.iastate.edu/json/ibw_tags.py?\
year=2024&state=IA&damagetag=DESTRUCTIVE

"""

import json
from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.reference import ISO8601
from pyiem.util import utc
from pyiem.web.fields import CALLBACK_FIELD, STATE_FIELD_OPTIONAL
from pyiem.webutil import CGIModel, iemapp

from iemweb.mlib import rectify_wfo
from iemweb.util import json_response_dict

DAMAGE_TAGS = "CONSIDERABLE DESTRUCTIVE CATASTROPHIC".split()
IEM = "https://mesonet.agron.iastate.edu"


class Schema(CGIModel):
    """See how we are called."""

    callback: CALLBACK_FIELD = None
    damagetag: Annotated[
        str | None,
        Field(
            description="Damage Tag",
            pattern=r"^(CONSIDERABLE|DESTRUCTIVE|CATASTROPHIC)$",
        ),
    ] = None
    state: STATE_FIELD_OPTIONAL = None
    wfo: Annotated[
        str | None, Field(description="WFO Identifier", max_length=4)
    ] = None
    year: Annotated[
        int, Field(description="Year to query", ge=2000, le=utc().year)
    ]

    @field_validator("damagetag", mode="before")
    @classmethod
    def uppercase_damagetag(cls, v):
        """Normalize damage tags before pattern validation."""
        return v.upper() if isinstance(v, str) else v

    @model_validator(mode="after")
    def validate_wfo_or_damagetag(self):
        """Ensure we have either a WFO or a damage tag"""
        if self.wfo is None and self.damagetag is None and self.state is None:
            raise ValueError(
                "Either a WFO, damage tag, or state must be provided"
            )
        return self


def ptime(val: datetime | None) -> str | None:
    """Pretty print a timestamp"""
    if val is None:
        return val
    return val.strftime(ISO8601)


def run(query: Schema) -> str:
    """Actually generate output"""
    params = {
        "wfo": query.wfo,
        "state": query.state,
        "year": query.year,
    }
    sbw_wfolimiter = " w.wfo = :wfo and "
    cbw_wfolimiter = " w.wfo = :wfo and "
    damagelimiter = ""
    if query.damagetag is not None:
        sbw_wfolimiter = ""
        cbw_wfolimiter = ""
        params["damagetag"] = query.damagetag
        damagelimiter = (
            " (damagetag = :damagetag or floodtag_damage = :damagetag) and "
        )
    if query.state is not None:
        cbw_wfolimiter = " substr(w.ugc, 1, 2) = :state and "
        sbw_wfolimiter = ""  # Best we can do, the join cleans up our mess

    res = json_response_dict(
        {
            "year": query.year,
            "wfo": query.wfo,
            "state": query.state,
            "results": [],
        }
    )
    with get_sqlalchemy_conn("postgis") as conn:
        cursor = conn.execute(
            sql_helper(
                """
    WITH stormbased as (
     SELECT eventid, phenomena, issue at time zone 'UTC' as utc_issue,
     expire at time zone 'UTC' as utc_expire,
     polygon_begin at time zone 'UTC' as utc_polygon_begin,
     polygon_end at time zone 'UTC' as utc_polygon_end,
     status, windtag, hailtag, tornadotag, tml_sknt, damagetag, wfo,
     floodtag_flashflood, floodtag_damage, floodtag_heavyrain,
     floodtag_dam, floodtag_leeve, waterspouttag, product_id
     from sbw w WHERE {damagelimiter} {sbw_wfolimiter}
     phenomena in ('SV', 'TO', 'FF', 'MA')
     and w.vtec_year = :year and significance = 'W' and status != 'EXP' and
     status != 'CAN'
 ),

 countybased as (
    select string_agg( u.name || ' ['||u.state||']', ', ') as locations,
    eventid, phenomena, w.wfo from warnings w JOIN ugcs u
    ON (u.gid = w.gid) WHERE {cbw_wfolimiter}
    w.vtec_year = :year and significance = 'W' and
    phenomena in ('SV', 'TO', 'FF', 'MA')
    and eventid is not null GROUP by w.wfo, eventid, phenomena
 )

 SELECT c.eventid, c.locations, s.utc_issue, s.utc_expire,
 s.utc_polygon_begin, s.utc_polygon_end, s.status, s.windtag, s.hailtag,
 s.tornadotag, s.tml_sknt, s.damagetag, s.wfo, s.phenomena as ph,
 s.floodtag_flashflood, s.floodtag_damage, s.floodtag_heavyrain,
 s.floodtag_dam, s.floodtag_leeve, s.waterspouttag, product_id
 from countybased c JOIN stormbased s ON (c.eventid = s.eventid and
 c.phenomena = s.phenomena and c.wfo = s.wfo)
 ORDER by s.wfo ASC, eventid ASC, utc_polygon_begin ASC
     """,
                sbw_wfolimiter=sbw_wfolimiter,
                cbw_wfolimiter=cbw_wfolimiter,
                damagelimiter=damagelimiter,
            ),
            params,
        )

        for row in cursor.mappings():
            href = (
                f"{IEM}/vtec/?year={query.year}&wfo={rectify_wfo(row['wfo'])}&"
                f"phenomena={row['ph']}&significance=W&"
                f"eventid={row['eventid']:04.0f}"
            )
            data = dict(
                eventid=row["eventid"],
                locations=row["locations"],
                issue=ptime(row["utc_issue"]),
                expire=ptime(row["utc_expire"]),
                polygon_begin=ptime(row["utc_polygon_begin"]),
                polygon_end=ptime(row["utc_polygon_end"]),
                status=row["status"],
                windtag=row["windtag"],
                hailtag=row["hailtag"],
                tornadotag=row["tornadotag"],
                tml_sknt=row["tml_sknt"],
                damagetag=row["damagetag"],
                tornadodamagetag=row["damagetag"]
                if row["ph"] == "TO"
                else None,
                thunderstormdamagetag=row["damagetag"]
                if row["ph"] == "SV"
                else None,
                href=href,
                wfo=row["wfo"],
                phenomena=row["ph"],
                floodtag_flashflood=row["floodtag_flashflood"],
                floodtag_damage=row["floodtag_damage"],
                floodtag_heavyrain=row["floodtag_heavyrain"],
                floodtag_dam=row["floodtag_dam"],
                floodtag_leeve=row["floodtag_leeve"],
                waterspouttag=row["waterspouttag"],
                product_id=row["product_id"],
                product_href=f"{IEM}/p.php?pid={row['product_id']}",
                product_text=f"{IEM}/api/1/nwstext/{row['product_id']}",
            )
            res["results"].append(data)

    return json.dumps(res)


@iemapp(help=__doc__, schema=Schema, cache_control=3600)
def application(environ: dict, start_response: Callable):
    """Answer request."""
    query: Schema = environ["_cgimodel_schema"]
    res = run(query)
    start_response("200 OK", [("Content-type", "application/json")])
    return res
