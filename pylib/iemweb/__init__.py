"""IEM Website Python Library."""

from enum import StrEnum

__version__ = "0.1.0"


class CONTENT_TYPES(StrEnum):
    GEOJSON = "application/geo+json"  # Believed that charset needs not set
