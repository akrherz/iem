"""Archive the NWS WaWA map.

https://mesonet.agron.iastate.edu/timemachine/?product=59
"""

import os
import pathlib
import subprocess
import tempfile

import requests
from pyiem.util import logger, utc

LOG = logger()
SRC = "https://forecast.weather.gov/wwamap/png/US.png"


def main():
    """Go Main Go."""
    utcnow = utc()
    payload = None
    imgsrc = SRC
    for i in range(2):
        try:
            resp = requests.get(imgsrc, timeout=15)
            resp.raise_for_status()
            payload = resp.content
            break
        except requests.RequestException as e:
            LOG.info("Attempt %s fetching %s failed: %s", i + 1, imgsrc, e)
            imgsrc = imgsrc.replace("forecast.", "")  # backup

    if payload is None or len(payload) == 0:
        LOG.info("Failed to fetch %s", SRC)
        return
    tmpfd = tempfile.NamedTemporaryFile(delete=False)
    pathlib.Path(tmpfd.name).write_bytes(resp.content)
    dstamp = utcnow.strftime("%Y%m%d%H%M")
    pqstr = f"plot a {dstamp} bogus wwa/wwa_{dstamp}.png png"
    LOG.info(pqstr)
    subprocess.call(["pqinsert", "-i", "-p", pqstr, tmpfd.name])
    os.unlink(tmpfd.name)


if __name__ == "__main__":
    main()
