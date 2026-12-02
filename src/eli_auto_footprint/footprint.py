"""ArcGIS service URL -> finished ELI coverage geometry."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from .arcgis import DEFAULT_TIMEOUT, ArcGISError, Service
from .geometry import (
    DEFAULT_GAP_BUFFER,
    DEFAULT_MIN_PART_RATIO,
    DEFAULT_PRECISION,
    DEFAULT_SIMPLIFY,
    Polygonal,
    clean_geometry,
    dissolve,
    geometry_to_geojson,
)

log = logging.getLogger(__name__)


class FootprintUnavailable(ArcGISError):
    """The service's raster footprints could not be used and extent fallback was not allowed."""


@dataclass
class Footprint:
    geometry: Polygonal
    method: str  # "footprints" or "extent"
    parts: int  # catalog footprints dissolved (0 for "extent")
    service: str  # REST endpoint

    def to_geojson(self) -> dict:
        return geometry_to_geojson(self.geometry)


def build_footprint(
    url: str,
    *,
    where: str | None = None,
    simplify: float = DEFAULT_SIMPLIFY,
    gap_buffer: float = DEFAULT_GAP_BUFFER,
    precision: int = DEFAULT_PRECISION,
    min_part_ratio: float = DEFAULT_MIN_PART_RATIO,
    allow_extent: bool = False,
    timeout: float = DEFAULT_TIMEOUT,
) -> Footprint:
    """Dissolve the raster footprints of the service at ``url`` into one clean geometry.

    If the footprints cannot be queried, the service's bounding box is used
    only when ``allow_extent`` is set; otherwise :class:`FootprintUnavailable`
    is raised, so a carefully traced geometry is never silently replaced by a
    rectangle.
    """
    service = Service(url, timeout=timeout)
    parts: list[Polygonal] = []
    if not service.has_catalog:
        reason = "service has no queryable raster catalog"
    else:
        try:
            parts = service.footprints(where)
        except ArcGISError as e:
            reason = f"footprint query failed ({e})"
        else:
            reason = "catalog query returned no footprints"

    if parts:
        log.info("%s: dissolving %d footprint(s)", service.base, len(parts))
        geom, method = dissolve(parts, gap_buffer, min_part_ratio), "footprints"
    elif allow_extent:
        log.warning("%s: %s; using the service extent (bounding box only)", service.base, reason)
        geom, method = service.extent(), "extent"
    else:
        raise FootprintUnavailable(f"{service.base}: {reason}; use --allow-extent to fall back to the bounding box")

    return Footprint(clean_geometry(geom, simplify, precision), method, len(parts), service.base)
