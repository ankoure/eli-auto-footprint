"""Turning raw footprints into a tidy ELI coverage geometry.

All functions work in EPSG:4326 degrees.
"""

from __future__ import annotations

from collections.abc import Iterable

import shapely
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

# 0.0001 deg is roughly 10 m; 5 decimals is roughly 1 m.
DEFAULT_SIMPLIFY = 0.0001
DEFAULT_GAP_BUFFER = 0.0002
DEFAULT_PRECISION = 5
# Parts smaller than this fraction of the largest part are dropped after dissolving.
DEFAULT_MIN_PART_RATIO = 0.001

Polygonal = Polygon | MultiPolygon


def polygonal(geom: BaseGeometry) -> Polygonal:
    """Keep only the polygon parts of ``geom`` (e.g. after ``make_valid`` returns a collection)."""
    if isinstance(geom, (Polygon, MultiPolygon)):
        return geom
    polys = []
    for part in getattr(geom, "geoms", []):
        if isinstance(part, Polygon):
            polys.append(part)
        elif isinstance(part, MultiPolygon):
            polys.extend(part.geoms)
    return unary_union(polys) if polys else Polygon()


def dissolve(
    parts: Iterable[BaseGeometry],
    gap_buffer: float = DEFAULT_GAP_BUFFER,
    min_part_ratio: float = DEFAULT_MIN_PART_RATIO,
) -> Polygonal:
    """Union footprints into one shape.

    Buffering out and back in by ``gap_buffer`` closes slivers between adjacent
    tiles without growing the outline. Parts smaller than ``min_part_ratio`` of
    the largest part (sliver leftovers) are dropped.
    """
    parts = list(parts)
    if not parts:
        raise ValueError("no footprints to dissolve")
    if gap_buffer:
        grown = [p.buffer(gap_buffer, join_style="mitre") for p in parts]
        merged = unary_union(grown).buffer(-gap_buffer, join_style="mitre")
    else:
        merged = unary_union(parts)
    merged = polygonal(merged)
    if isinstance(merged, MultiPolygon) and min_part_ratio:
        biggest = max(p.area for p in merged.geoms)
        merged = polygonal(unary_union([p for p in merged.geoms if p.area >= biggest * min_part_ratio]))
    if merged.is_empty:
        raise ValueError("footprints dissolved to an empty geometry")
    return merged


def clean_geometry(geom: BaseGeometry, simplify: float = 0.0, precision: int = DEFAULT_PRECISION) -> Polygonal:
    """Simplify, snap to ``precision`` decimals, make valid and orient per RFC 7946.

    The result's coordinates are already rounded, so it can be serialised
    directly with :func:`geometry_to_geojson`.
    """
    geom = polygonal(geom)
    if simplify:
        geom = geom.simplify(simplify, preserve_topology=True)
    # Rounding vertex by vertex keeps vertex order (and so existing files stable).
    rounded = _round(geom, precision)
    if rounded.is_empty or not rounded.is_valid:
        # Rounding made rings touch or collapse. Snap to the grid with GEOS
        # instead, which repairs as it goes, then strip its float noise
        # (e.g. 44.91848000000001).
        rounded = _round(polygonal(shapely.set_precision(geom, 10.0**-precision)), precision)
    if rounded.is_empty:
        raise ValueError("geometry collapsed to nothing; lower --simplify or raise --precision")
    if not rounded.is_valid:
        raise ValueError(f"could not produce a valid geometry: {shapely.is_valid_reason(rounded)}")
    return _orient(rounded)


def _round(geom: Polygonal, precision: int) -> Polygonal:
    """Round every vertex, dropping repeated points and rings that collapse."""

    def ring(coords):
        out: list[tuple[float, float]] = []
        for x, y, *_ in coords:
            pt = (round(x, precision), round(y, precision))
            if not out or out[-1] != pt:
                out.append(pt)
        if out and out[0] != out[-1]:
            out.append(out[0])
        return out if len(out) >= 4 else None

    polys = []
    for poly in geom.geoms if isinstance(geom, MultiPolygon) else [geom]:
        if poly.is_empty or (shell := ring(poly.exterior.coords)) is None:
            continue
        polys.append(Polygon(shell, [h for h in (ring(r.coords) for r in poly.interiors) if h]))
    if not polys:
        return Polygon()
    return polys[0] if len(polys) == 1 else MultiPolygon(polys)


def _orient(geom: Polygonal) -> Polygonal:
    # RFC 7946: exterior rings counter-clockwise, holes clockwise
    if isinstance(geom, MultiPolygon):
        return MultiPolygon([orient(p, 1.0) for p in geom.geoms])
    return orient(geom, 1.0)


def geometry_to_geojson(geom: Polygonal) -> dict:
    """GeoJSON dict with plain lists and ``type`` before ``coordinates``."""

    def ring(coords):
        return [[x, y] for x, y, *_ in coords]

    def poly(p: Polygon):
        return [ring(p.exterior.coords)] + [ring(r.coords) for r in p.interiors]

    if isinstance(geom, Polygon):
        return {"type": "Polygon", "coordinates": poly(geom)}
    if isinstance(geom, MultiPolygon):
        return {"type": "MultiPolygon", "coordinates": [poly(p) for p in geom.geoms]}
    raise TypeError(f"expected a Polygon or MultiPolygon, got {geom.geom_type}")


def describe(geojson: dict | None) -> str:
    """Short summary of a GeoJSON (Multi)Polygon, e.g. ``Polygon, 1 part, 87 vertices``."""
    if not geojson:
        return "no geometry"
    polys = geojson["coordinates"] if geojson["type"] == "MultiPolygon" else [geojson["coordinates"]]
    vertices = sum(len(r) - 1 for p in polys for r in p)
    return f"{geojson['type']}, {len(polys)} part{'s' * (len(polys) != 1)}, {vertices} vertices"
