"""Build editor-layer-index coverage geometries from ArcGIS ImageServer footprints."""

from .arcgis import ArcGISError, Service, rest_base
from .footprint import Footprint, FootprintUnavailable, build_footprint
from .geometry import clean_geometry, dissolve, geometry_to_geojson
from .source import dump_source, load_source, update_geometry, write_source

__version__ = "0.1.0"

__all__ = [
    "ArcGISError",
    "Footprint",
    "FootprintUnavailable",
    "Service",
    "build_footprint",
    "clean_geometry",
    "dissolve",
    "dump_source",
    "geometry_to_geojson",
    "load_source",
    "rest_base",
    "update_geometry",
    "write_source",
]
