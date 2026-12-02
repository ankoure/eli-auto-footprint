import re

import pytest

from eli_auto_footprint import arcgis

SERVICE = "https://example.com/arcgis/rest/services/Ortho/ImageServer"


def esri_square(x, y, size=1.0):
    """Clockwise (Esri shell) square with its lower-left corner at x, y."""
    return {"rings": [[[x, y], [x, y + size], [x + size, y + size], [x + size, y], [x, y]]]}


class FakeServer:
    """Stands in for arcgis.get_json: serves service info and catalog queries."""

    def __init__(self, items, info=None):
        self.items = items  # {objectid: esri geometry}
        self.info = {
            "capabilities": "Image,Metadata,Catalog",
            "maxRecordCount": 1000,
            "fields": [{"name": "OBJECTID"}, {"name": "Category"}],
            "extent": {
                "xmin": 0,
                "ymin": 0,
                "xmax": 1,
                "ymax": 1,
                "spatialReference": {"wkid": 4326},
            },
            **(info or {}),
        }
        self.calls = []

    def __call__(self, url, params, timeout=None):
        self.calls.append((url, dict(params)))
        if not url.endswith("/query"):
            return self.info
        if params.get("returnIdsOnly"):
            return {"objectIdFieldName": "OBJECTID", "objectIds": list(self.items)}
        lo, hi = map(int, re.search(r"OBJECTID >= (\d+) AND OBJECTID <= (\d+)", params["where"]).groups())
        return {
            "features": [
                {"attributes": {"OBJECTID": oid}, "geometry": g} for oid, g in self.items.items() if lo <= oid <= hi
            ]
        }

    def queries(self):
        return [p for url, p in self.calls if url.endswith("/query") and not p.get("returnIdsOnly")]


@pytest.fixture
def fake_server(monkeypatch):
    def install(items, info=None):
        server = FakeServer(items, info)
        monkeypatch.setattr(arcgis, "get_json", server)
        return server

    return install
