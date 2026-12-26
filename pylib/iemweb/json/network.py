""".. title:: Network(s) Metadata Service

Return to `API Services </api/#json>`_

Changelog
---------

- 2026-12-22: Added `networkclass` string parameter allowing you to retrieve
  station info for all stations within the specified network class.
- 2026-12-17: A significant rewrite of this service was done as to support
  downstream library usage.  The response structure was preserved, but a lot of
  additional metadata was included.  This remains outside of IEM `/api/`
  namespace as the JSON response is very opinionated.  You can also specify
  up to 10 network(s) at a time.
- 2024-07-26: Initial documentation release

Example Requests
----------------

Return metadata for the SCAN network:

https://mesonet.agron.iastate.edu/json/network.py?network=SCAN

Return IA_ASOS sites, but only those currently reporting data

https://mesonet.agron.iastate.edu/json/network.py?\
network=IA_ASOS&only_online=true

Return IA_ASOS and IA_DCP sites

https://mesonet.agron.iastate.edu/json/network.py?\
network=IA_ASOS,IA_DCP

Provide the IEM Long Term Climate sites for Iowa

https://mesonet.agron.iastate.edu/json/network.py?network=IACLIMATE

Provide all stations within the IEM network classes containing COOP

https://mesonet.agron.iastate.edu/json/network.py?networkclass=COOP

"""

import json
import re
from collections.abc import Callable
from typing import Annotated

from pydantic import Field, model_validator
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.web.fields import CALLBACK_FIELD
from pyiem.webutil import CGIModel, ListOrCSVType, iemapp

from iemweb.util import json_response_dict

# OT is presently the shortest/valid IEM identifier
NETWORK_RE = re.compile(r"^[A-Z0-9_]{2,32}$")


class Schema(CGIModel):
    """See how we are called."""

    callback: CALLBACK_FIELD = None
    networkclass: Annotated[
        str | None,
        Field(
            description=(
                "This is generally a wildcard match against a class of "
                "IEM network identifiers."
            ),
            pattern=r"^(ASOS|CLIMATE|RWIS|COCRAHS|COOP|DCP)$",
        ),
    ] = None
    network: Annotated[
        ListOrCSVType,
        Field(
            default_factory=lambda: ["IA_ASOS"],
            description=(
                "IEM network identifiers(s) to query, up to 10 at a time"
            ),
        ),
    ]
    only_online: Annotated[
        bool,
        Field(description="Only return stations that are currently online"),
    ] = False

    @model_validator(mode="after")
    def network_validator(self):
        """Ensure we don't have too many network(s)"""
        if len(self.network) > 10:
            raise ValueError("You can specify up to 10 network(s) at a time")
        if any(not NETWORK_RE.match(x) for x in self.network):
            raise ValueError(
                "Network identifiers must be 2-32 characters: "
                "(uppercase letters, numbers, or underscores)."
            )
        return self


def get_mckey(environ: dict) -> str:
    """Return the memcache key for this request."""
    query: Schema = environ["_cgimodel_schema"]
    nstr = (
        query.networkclass
        if query.networkclass is not None
        else ",".join(query.network)
    )
    return f"json/network/{nstr}/{query.only_online}"


@iemapp(
    memcachekey=get_mckey,
    content_type="application/json",
    help=__doc__,
    schema=Schema,
    memcacheexpire=3600,
    cache_control=3600,
)
def application(environ: dict, start_response: Callable):
    """Answer request."""
    query: Schema = environ["_cgimodel_schema"]
    data = json_response_dict(
        {
            "networks": query.network,
            "networkclass": query.networkclass,
            "only_online": query.only_online,
            "stations": [],
        }
    )
    online_extra = ""
    if query.only_online:
        online_extra = "AND online = true"
    netfilter = "network = ANY(:networks)"
    if query.networkclass is not None:
        netfilter = "network ~* :networkclass"
    with get_sqlalchemy_conn("mesosite", rw=False) as conn:
        res = conn.execute(
            sql_helper(
                """
    WITH myattrs as (
        SELECT a.iemid, array_agg(attr) as attrs,
        array_agg(value) as attr_values from stations s JOIN
        station_attributes a on (s.iemid = a.iemid) WHERE
        s.network = any(:networks) GROUP by a.iemid
    ), mythreading as (
        SELECT a.iemid,
        array_agg(source_iemid ORDER by begin_date ASC)
            as threading_sources,
        array_agg(to_char(begin_date, 'YYYY-MM-DD')
            ORDER by begin_date ASC) as threading_begin_dates,
        array_agg(coalesce(to_char(end_date, 'YYYY-MM-DD'),
            to_char('TOMORROW'::date, 'YYYY-MM-DD'))
            ORDER by begin_date ASC)
            as threading_end_dates
        from stations s JOIN
        station_threading a on (s.iemid = a.iemid) WHERE
        {netfilter} GROUP by a.iemid
    )
    SELECT s.id, s.synop, s.name, s.state, s.country, s.elevation,
    s.network, s.online, s.params, s.county, s.plot_name, s.climate_site,
    s.remote_id, s.wfo,
    to_char(s.archive_begin at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SSZ')
        as archive_begin,
    to_char(s.archive_end at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SSZ')
        as archive_end,
    to_char(s.modified at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SSZ')
        as modified,
    s.tzname, s.iemid, s.metasite, s.sigstage_action, s.sigstage_minor,
    s.sigstage_moderate, s.sigstage_major, s.ugc_county, s.ugc_zone,
    s.ncdc81, s.temp24_hour, s.precip24_hour, s.ncei91, s.wigos,
    ST_x(geom) as lon, ST_y(geom) as lat,
    a.attrs, a.attr_values, m.threading_sources,
    m.threading_begin_dates, m.threading_end_dates
    from stations s
    LEFT JOIN myattrs a on (s.iemid = a.iemid)
    LEFT JOIN mythreading m on (s.iemid = m.iemid)
    WHERE {netfilter} {online_extra} ORDER by name ASC

        """,
                online_extra=online_extra,
                netfilter=netfilter,
            ),
            {
                "networks": query.network,
                "networkclass": query.networkclass,
            },
        )
        for row in res.mappings():
            # Default verbatim copy of what database says
            entry = dict(row)
            # Lame removal of geom column due to a.* in query
            entry.pop("geom", None)
            # Legacy one-off what may have downstream users
            entry["combo"] = f"[{row['id']}] {row['name']}"
            entry["attributes"] = dict(
                zip(row["attrs"] or [], row["attr_values"] or [], strict=False)
            )
            td = entry.setdefault("threading", [])
            for i, s, e in zip(
                row["threading_sources"] or [],
                row["threading_begin_dates"] or [],
                row["threading_end_dates"] or [],
                strict=False,
            ):
                td.append({"iemid": i, "begin_date": s, "end_date": e})

            data["stations"].append(entry)
    payload = json.dumps(data)
    start_response("200 OK", [("Content-type", "application/json")])
    return payload
