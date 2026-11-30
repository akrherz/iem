"""Compare the REST service with our current database."""

from datetime import timedelta

import pandas as pd
import requests
from ingest_roads_rest import LOG, URI  # type: ignore
from pyiem.database import get_dbconn, get_sqlalchemy_conn, sql_helper
from pyiem.util import utc
from shapely.geometry import LineString, MultiLineString


def main():
    """Go Main, please"""
    pgconn = get_dbconn("postgis", rw=True)
    cursor = pgconn.cursor()
    with get_sqlalchemy_conn("postgis", rw=True) as conn:
        current_roads = pd.read_sql(
            sql_helper("""
    SELECT idot_id, longname from roads_base
    where (archive_end is null or archive_end > now())
            """),
            conn,
            index_col="idot_id",
        )
    current_roads["covered"] = False
    LOG.info("found %s rows from roads_base", len(current_roads.index))
    resp = requests.get(URI, timeout=30)
    jobj = resp.json()
    archive_begin = utc()
    for feat in jobj["features"]:
        props = feat["attributes"]
        idot_id = props["SEGMENT_ID"]
        if idot_id in current_roads.index:
            current_roads.loc[idot_id, "covered"] = True
            continue
        # Geometry is [[pt]] and we only have single segments
        path = MultiLineString([LineString(feat["geometry"]["paths"][0])])
        # segid is defined by the database insert
        major = props["ROUTE_NAME"].replace("US 61 Business", "US 61")
        minor = props["NAMEID"].split("--", 1)[1]
        (typ, num) = major.replace("-", " ").split()
        int1 = num if typ == "I" else None
        us1 = num if typ == "US" else None
        st1 = num if typ == "IA" else None
        if major == "Airline Highway":
            num = 0
        sys_id = props["ROUTE_RANK"]
        longname = props["LONG_NAME"]
        LOG.info("idot_id %s [%s] is new", idot_id, major)
        cursor.execute(
            """
            INSERT into roads_base (major, minor, us1, st1, int1, type,
            longname, geom, idot_id, archive_begin, archive_end)
            VALUES (%s, %s, %s, %s, %s, %s, %s,
            ST_Transform(ST_SetSrid(ST_GeomFromText(%s), 3857), 26915),
            %s, %s, %s) RETURNING segid
        """,
            (
                major[:10],
                minor,
                us1,
                st1,
                int1,
                sys_id,
                longname,
                path.wkt,
                idot_id,
                archive_begin,
                archive_begin + timedelta(days=365),
            ),
        )
        insrow = cursor.fetchone()
        if insrow is None:
            raise ValueError("Failed to insert new road segment")
        segid = insrow[0]
        cursor.execute(
            """
            UPDATE roads_base
            SET simple_geom = ST_Simplify(geom, 0.01) WHERE segid = %s
        """,
            (segid,),
        )
        # Figure out which WFO this segment is in...
        cursor.execute(
            """
            SELECT u.wfo,
            ST_Distance(u.geom, ST_Transform(b.geom, 4326))
            from ugcs u, roads_base b WHERE
            substr(ugc, 1, 2) = 'IA' and b.segid = %s
            and u.end_ts is null ORDER by ST_Distance ASC
        """,
            (segid,),
        )
        wforow = cursor.fetchone()
        if wforow is None:
            raise ValueError("Failed to determine WFO for road segment")
        wfo = wforow[0]
        cursor.execute(
            "UPDATE roads_base SET wfo = %s WHERE segid = %s", (wfo, segid)
        )
        # Add a roads_current entry, 85 is a hack
        cursor.execute(
            """
            INSERT into roads_current(segid, valid, cond_code)
            VALUES (%s, %s, 0)
        """,
            (segid, archive_begin),
        )
    LOG.info(
        "Covered %s of %s roads",
        current_roads["covered"].sum(),
        len(current_roads.index),
    )
    for idot_id, row in current_roads[~current_roads["covered"]].iterrows():
        LOG.warning(
            "Road with idot_id %s %s was not covered", idot_id, row["longname"]
        )
        cursor.execute(
            "UPDATE roads_base SET archive_end = %s WHERE idot_id = %s",
            (archive_begin, idot_id),
        )
    cursor.close()
    pgconn.commit()


if __name__ == "__main__":
    main()
