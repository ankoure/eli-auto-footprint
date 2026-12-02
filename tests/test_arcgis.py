import io
import urllib.error

import pytest
from conftest import SERVICE, esri_square
from shapely.geometry import Polygon, box

from eli_auto_footprint import arcgis
from eli_auto_footprint.arcgis import ArcGISError, Service, esri_polygon, rest_base


@pytest.mark.parametrize(
    "url, expected",
    [
        (SERVICE, SERVICE),
        (SERVICE + "/", SERVICE),
        (SERVICE + "?f=json", SERVICE),
        # WMS URLs from ELI sources use the SOAP-style /arcgis/services/ path
        (
            "https://gis.maine.gov/arcgis/services/imageryBaseMapsEarthCover/orthoMunicipalWindham2022/ImageServer"
            "/WMSServer?FORMAT=image/jpeg&LAYERS=orthoMunicipalWindham2022&CRS={proj}&BBOX={bbox}",
            "https://gis.maine.gov/arcgis/rest/services/imageryBaseMapsEarthCover/orthoMunicipalWindham2022/ImageServer",
        ),
        (
            "https://gis.losalamosnm.us/securegis/rest/services/imagery/Ortho_2025/ImageServer"
            "/exportImage?f=image&format=jpg&imageSR={wkid}&bbox={bbox}&size={width},{height}",
            "https://gis.losalamosnm.us/securegis/rest/services/imagery/Ortho_2025/ImageServer",
        ),
        (
            "https://egis.pinellas.gov/gis/rest/services/Aerials2025/ImageServer/tile/{zoom}/{y}/{x}",
            "https://egis.pinellas.gov/gis/rest/services/Aerials2025/ImageServer",
        ),
        # web-adaptor names other than "arcgis"
        (
            "https://gis.maine.gov/image/services/Regional/orthoRegional2021/ImageServer/WMSServer"
            "?request=GetCapabilities&service=WMS",
            "https://gis.maine.gov/image/rest/services/Regional/orthoRegional2021/ImageServer",
        ),
        (
            "https://example.com/server/services/Ortho/ImageServer/WMSServer?",
            "https://example.com/server/rest/services/Ortho/ImageServer",
        ),
        (
            "https://example.com/arcgis/rest/services/Basemap/MapServer/tile/{zoom}/{y}/{x}",
            "https://example.com/arcgis/rest/services/Basemap/MapServer",
        ),
    ],
)
def test_rest_base(url, expected):
    assert rest_base(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://tile.example.org/{zoom}/{x}/{y}.png",
        "https://example.com/arcgis/rest/services/Parcels/FeatureServer/0",
        "https://example.com/ImageServer",  # no /services/ path
    ],
)
def test_rest_base_rejects_non_arcgis(url):
    with pytest.raises(ValueError):
        rest_base(url)


def test_esri_polygon_single_ring():
    assert esri_polygon(esri_square(0, 0)).equals(box(0, 0, 1, 1))


def test_esri_polygon_assigns_holes_to_smallest_containing_shell():
    outer = esri_square(0, 0, 10)["rings"][0]
    hole = [[2, 2], [8, 2], [8, 8], [2, 8], [2, 2]]  # counter-clockwise = hole
    island = esri_square(4, 4, 2)["rings"][0]  # shell inside the hole
    geom = esri_polygon({"rings": [outer, hole, island]})
    assert geom.area == pytest.approx(100 - 36 + 4)
    assert geom.contains(box(4.5, 4.5, 5.5, 5.5).centroid)
    assert not geom.contains(box(2.5, 2.5, 3, 3).centroid)


def test_esri_polygon_treats_wrongly_wound_rings_as_shells():
    ccw = [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]
    assert esri_polygon({"rings": [ccw]}).equals(box(0, 0, 1, 1))


@pytest.mark.parametrize("geometry", [None, {}, {"rings": []}, {"rings": [[[0, 0], [1, 1], [0, 0]]]}])
def test_esri_polygon_empty(geometry):
    assert esri_polygon(geometry) is None


def test_esri_polygon_repairs_bowtie():
    bowtie = {"rings": [[[0, 0], [0, 1], [1, 0], [1, 1], [0, 0]]]}
    geom = esri_polygon(bowtie)
    assert geom.is_valid and geom.area == pytest.approx(0.5)


def test_token_error_is_explained():
    with pytest.raises(ArcGISError, match="requires a token.*not public"):
        arcgis._raise_for_error({"error": {"code": 499, "message": "Token Required", "details": []}}, SERVICE)


def test_status_error_format():
    with pytest.raises(ArcGISError, match="Could not access any server machines"):
        arcgis._raise_for_error({"status": "error", "messages": ["Could not access any server machines."]}, SERVICE)


def test_footprints_skip_overviews_and_page_by_object_id(fake_server):
    items = {oid: esri_square(oid, 0) for oid in (9, 1, 5, 3, 7)}
    server = fake_server(items, {"maxRecordCount": 2})
    geoms = Service(SERVICE).footprints()

    assert len(geoms) == 5
    ids_query = next(p for url, p in server.calls if p.get("returnIdsOnly"))
    assert ids_query["where"] == "Category = 1"
    wheres = [q["where"] for q in server.queries()]
    assert wheres == [
        "(Category = 1) AND OBJECTID >= 1 AND OBJECTID <= 3",
        "(Category = 1) AND OBJECTID >= 5 AND OBJECTID <= 7",
        "(Category = 1) AND OBJECTID >= 9 AND OBJECTID <= 9",
    ]
    assert all(q["outSR"] == "4326" and q["f"] == "json" for q in server.queries())


def test_footprints_without_category_field_query_everything(fake_server):
    server = fake_server({1: esri_square(0, 0)}, {"fields": [{"name": "OBJECTID"}]})
    Service(SERVICE).footprints()
    assert server.queries()[0]["where"].startswith("(1=1)")


def test_footprints_custom_where(fake_server):
    server = fake_server({1: esri_square(0, 0)})
    Service(SERVICE).footprints("Name LIKE 'tile%'")
    assert server.queries()[0]["where"].startswith("(Name LIKE 'tile%')")


def test_has_catalog(fake_server):
    fake_server({}, {"capabilities": "Image,Metadata"})
    assert not Service(SERVICE).has_catalog
    fake_server({})
    assert Service(SERVICE).has_catalog
    assert not Service("https://example.com/arcgis/rest/services/Base/MapServer").has_catalog


def test_extent_is_reprojected(fake_server):
    # Web Mercator box around 0..10 deg E, 0..10 deg N
    fake_server(
        {},
        {
            "extent": {
                "xmin": 0,
                "ymin": 0,
                "xmax": 1113194.9079327357,
                "ymax": 1118889.9748579597,
                "spatialReference": {"wkid": 102100, "latestWkid": 3857},
            }
        },
    )
    extent = Service(SERVICE).extent()
    assert isinstance(extent, Polygon)
    assert extent.bounds == pytest.approx((0, 0, 10, 10), abs=1e-6)


def test_get_json_retries_network_errors(monkeypatch):
    attempts = []

    def urlopen(req, timeout):
        attempts.append(req.full_url)
        if len(attempts) < 3:
            raise urllib.error.URLError("connection reset")
        return io.BytesIO(b'{"ok": true}')

    monkeypatch.setattr(arcgis.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(arcgis.time, "sleep", lambda s: None)
    assert arcgis.get_json(SERVICE, {"f": "json"}) == {"ok": True}
    assert len(attempts) == 3
    assert attempts[0] == SERVICE + "?f=json"


def test_get_json_does_not_retry_client_errors(monkeypatch):
    attempts = []

    def urlopen(req, timeout):
        attempts.append(req)
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(arcgis.urllib.request, "urlopen", urlopen)
    with pytest.raises(ArcGISError, match="HTTP 404"):
        arcgis.get_json(SERVICE, {"f": "json"})
    assert len(attempts) == 1


def test_get_json_rejects_html(monkeypatch):
    monkeypatch.setattr(arcgis.urllib.request, "urlopen", lambda req, timeout: io.BytesIO(b"<html>Error</html>"))
    with pytest.raises(ArcGISError, match="non-JSON"):
        arcgis.get_json(SERVICE, {"f": "json"})
