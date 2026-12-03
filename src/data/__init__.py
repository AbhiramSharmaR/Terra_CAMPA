"""GeoSpectra data acquisition and inspection package.

The modules in this package keep heavy, optional dependencies imported lazily
inside the functions that need them.  The pure helper functions can therefore
be imported with only ``numpy`` and ``rasterio`` available.
"""
