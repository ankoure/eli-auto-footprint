import pytest
from conftest import SERVICE, esri_square

from eli_auto_footprint import FootprintUnavailable, build_footprint


def test_dissolves_catalog_footprints(fake_server):
    # two adjacent 0.01 deg tiles with a hairline gap
    fake_server({1: esri_square(0, 0, 0.01), 2: esri_square(0.01001, 0, 0.01)})
    fp = build_footprint(SERVICE)
    assert fp.method == "footprints"
    assert fp.parts == 2
    assert fp.to_geojson()["type"] == "Polygon"
    assert fp.geometry.bounds == pytest.approx((0, 0, 0.02001, 0.01))


def test_no_catalog_requires_allow_extent(fake_server):
    fake_server({}, {"capabilities": "Image,Metadata"})
    with pytest.raises(FootprintUnavailable, match="no queryable raster catalog.*--allow-extent"):
        build_footprint(SERVICE)

    fp = build_footprint(SERVICE, allow_extent=True)
    assert fp.method == "extent"
    assert fp.geometry.bounds == (0, 0, 1, 1)


def test_empty_catalog_requires_allow_extent(fake_server):
    fake_server({})
    with pytest.raises(FootprintUnavailable, match="returned no footprints"):
        build_footprint(SERVICE)


def test_failed_query_falls_back_only_when_allowed(fake_server, monkeypatch):
    server = fake_server({1: esri_square(0, 0)})

    def failing(url, params, timeout=None):
        if url.endswith("/query"):
            from eli_auto_footprint.arcgis import ArcGISError

            raise ArcGISError("Output format not supported")
        return server(url, params, timeout)

    from eli_auto_footprint import arcgis

    monkeypatch.setattr(arcgis, "get_json", failing)
    with pytest.raises(FootprintUnavailable, match="Output format not supported"):
        build_footprint(SERVICE)
    assert build_footprint(SERVICE, allow_extent=True).method == "extent"
