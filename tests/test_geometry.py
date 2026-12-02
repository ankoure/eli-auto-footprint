import pytest
from shapely.geometry import MultiPolygon, Polygon, box

from eli_auto_footprint.geometry import clean_geometry, describe, dissolve, geometry_to_geojson


def test_dissolve_closes_slivers_between_tiles():
    tiles = [box(0, 0, 0.01, 0.01), box(0.01005, 0, 0.02, 0.01)]  # 0.00005 deg gap
    merged = dissolve(tiles, gap_buffer=0.0002)
    assert isinstance(merged, Polygon)
    assert merged.bounds == pytest.approx((0, 0, 0.02, 0.01))


def test_dissolve_keeps_real_gaps():
    tiles = [box(0, 0, 0.01, 0.01), box(0.02, 0, 0.03, 0.01)]
    assert isinstance(dissolve(tiles, gap_buffer=0.0002), MultiPolygon)


def test_dissolve_drops_tiny_parts():
    merged = dissolve([box(0, 0, 1, 1), box(5, 5, 5.01, 5.01)], gap_buffer=0, min_part_ratio=0.001)
    assert merged.equals(box(0, 0, 1, 1))


def test_dissolve_requires_input():
    with pytest.raises(ValueError):
        dissolve([])


def test_clean_geometry_rounds_and_keeps_vertex_order():
    poly = Polygon([(1.123456, 2.123456), (3.000004, 2.0), (3.0, 4.0), (1.0, 4.0)])
    cleaned = clean_geometry(poly, precision=5)
    assert list(cleaned.exterior.coords) == [(1.12346, 2.12346), (3.0, 2.0), (3.0, 4.0), (1.0, 4.0), (1.12346, 2.12346)]


def test_clean_geometry_orients_per_rfc7946():
    clockwise_shell = [(0, 0), (0, 10), (10, 10), (10, 0)]
    ccw_hole = [(2, 2), (8, 2), (8, 8), (2, 8)]
    cleaned = clean_geometry(Polygon(clockwise_shell, [ccw_hole]))
    assert cleaned.exterior.is_ccw
    assert not cleaned.interiors[0].is_ccw


def test_clean_geometry_repairs_parts_that_touch_after_rounding():
    # 0.000002 apart: valid as given, overlapping edges once rounded to 5 decimals
    parts = MultiPolygon([box(0, 0, 1, 1), box(1.000002, 0, 2, 1)])
    assert parts.is_valid
    cleaned = clean_geometry(parts, precision=5)
    assert cleaned.is_valid
    assert cleaned.area == pytest.approx(2)


def test_clean_geometry_drops_collapsed_parts():
    parts = MultiPolygon([box(0, 0, 1, 1), box(5, 5, 5.000001, 5.000001)])
    assert clean_geometry(parts, precision=5).equals(box(0, 0, 1, 1))


def test_clean_geometry_raises_when_everything_collapses():
    with pytest.raises(ValueError, match="collapsed"):
        clean_geometry(box(0, 0, 0.000001, 0.000001), precision=5)


def test_clean_geometry_simplifies():
    wiggly = Polygon([(0, 0), (0.5, 0.00001), (1, 0), (1, 1), (0, 1)])
    assert len(clean_geometry(wiggly, simplify=0.0001).exterior.coords) == 5


def test_geometry_to_geojson():
    out = geometry_to_geojson(clean_geometry(box(0, 0, 1, 1)))
    assert list(out) == ["type", "coordinates"]
    assert out["type"] == "Polygon"
    assert out["coordinates"] == [[[1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0], [1.0, 0.0]]]

    multi = geometry_to_geojson(MultiPolygon([box(0, 0, 1, 1), box(2, 2, 3, 3)]))
    assert multi["type"] == "MultiPolygon"
    assert len(multi["coordinates"]) == 2


def test_describe():
    assert describe(None) == "no geometry"
    assert describe(geometry_to_geojson(box(0, 0, 1, 1))) == "Polygon, 1 part, 4 vertices"
    multi = geometry_to_geojson(MultiPolygon([box(0, 0, 1, 1), box(2, 2, 3, 3)]))
    assert describe(multi) == "MultiPolygon, 2 parts, 8 vertices"
