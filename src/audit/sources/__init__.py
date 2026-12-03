"""Independent audit data source adapters.

Deliberately no eager imports: removing sentinel1, chirps or hansen from the
import path must not affect Sentinel-2, boundary or seasonal code.
"""

SOURCE_NAMES = ("s2", "worldcover", "hansen", "chirps", "s1")

__all__ = ["SOURCE_NAMES"]
