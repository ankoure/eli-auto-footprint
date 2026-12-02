#!/usr/bin/env python
"""Split the Maine 2022 municipal imagery FeatureCollection into ELI source files.

An example of using eli_auto_footprint as a library for a one-off bulk import.

Reads a FeatureCollection whose features carry ``Name`` (e.g. "SouthPortland2022")
and ``url`` properties, and writes one ELI-formatted source per feature, e.g.
sources/north-america/us/me/Maine_SouthPortland_2022.geojson. The traced
polygons are kept but snapped to the output precision, validated and oriented
per RFC 7946.

    uv run examples/split_maine_2022.py sources/north-america/us/me/Maine_2022.geojson

To refresh a geometry from the server later, run ``eli-footprint update`` on the
generated file.

In late 2026 Maine moved its imagery from
gis.maine.gov/arcgis/services/imageryBaseMapsEarthCover/ (now token-only) to
gis.maine.gov/image/services/Municipal/. WMS is enabled per service there;
towns without it (see NO_WMS) get an ImageServer exportImage URL instead.
"""

import argparse
import json
import re
import urllib.parse
from pathlib import Path

from shapely.geometry import shape

from eli_auto_footprint import clean_geometry, geometry_to_geojson, write_source
from eli_auto_footprint.geometry import DEFAULT_PRECISION

SERVICE_ROOT = "https://gis.maine.gov/image/services/Municipal"
REST_ROOT = "https://gis.maine.gov/image/rest/services/Municipal"

# Services without the WMS extension (checked December 2026).
NO_WMS = {"orthoMunicipalRangeley2022"}

# Same as Maine_2021.geojson. Not every service advertises EPSG:3857/6348 in its
# capabilities, but GetMap answers in both on all of them.
WMS_PROJECTIONS = ["CRS:84", "EPSG:3857", "EPSG:4326", "EPSG:6348"]
# Matches the other exportImage sources in ELI (e.g. Los_Alamos_2025, Wood_OH_2020).
EXPORT_IMAGE_PROJECTIONS = ["EPSG:3857"]


def parse_name(name: str) -> tuple[str, str, str]:
    """'SouthPortland2022' -> ('SouthPortland', 'South Portland', '2022')."""
    m = re.fullmatch(r"([A-Za-z]+)(\d{4})", name)
    if not m:
        raise ValueError(f"unexpected Name {name!r}; expected <Town><Year>")
    key, year = m.groups()
    return key, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", key), year


def layer_name(url: str) -> str:
    """Pull LAYERS= out of the (possibly percent-encoded) WMS URL."""
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    return query["LAYERS"][0]


def imagery_url(layer: str) -> tuple[str, list[str]]:
    """The ELI url and available_projections for a Maine municipal layer."""
    if layer in NO_WMS:
        url = (
            f"{REST_ROOT}/{layer}/ImageServer/exportImage?f=image&format=jpg"
            "&imageSR={wkid}&bboxSR={wkid}&bbox={bbox}&size={width},{height}"
        )
        return url, EXPORT_IMAGE_PROJECTIONS
    url = (
        f"{SERVICE_ROOT}/{layer}/ImageServer/WMSServer?FORMAT=image/jpeg&VERSION=1.3.0&SERVICE=WMS&REQUEST=GetMap"
        f"&LAYERS={layer}&STYLES=&CRS={{proj}}&WIDTH={{width}}&HEIGHT={{height}}&BBOX={{bbox}}"
    )
    return url, WMS_PROJECTIONS


def build_source(feature: dict, precision: int) -> tuple[str, dict]:
    props = feature["properties"]
    key, town, year = parse_name(props["Name"])
    layer = layer_name(props["url"])
    url, projections = imagery_url(layer)

    properties = {
        "id": f"Maine_{key}_{year}",
        "attribution": {
            "url": "https://www.maine.gov/geolib/programs/ortho/index.html",
            "text": "Maine Orthoimagery Program",
            "required": False,
        },
        "name": f"Maine Orthoimagery Program: {town} ({year})",
        "icon": "https://www.maine.gov/geolib/images/GeoPortal_GlobewBlue.jpg",
        "url": url,
        "max_zoom": 21,
        "license_url": f"{REST_ROOT}/{layer}/ImageServer/info/iteminfo",
        "country_code": "US",
        "type": "wms",
        "available_projections": projections,
        "start_date": year,
        "end_date": year,
        "description": f"High-resolution aerial imagery for {town}, Maine, municipal capture of year {year}",
        "category": "photo",
        "valid-georeference": True,
        "privacy_policy_url": "https://www.maine.gov/portal/policies/privacy.html",
    }
    geometry = geometry_to_geojson(clean_geometry(shape(feature["geometry"]), 0.0, precision))
    return f"Maine_{key}_{year}.geojson", {"type": "Feature", "properties": properties, "geometry": geometry}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("collection", type=Path, help="input FeatureCollection")
    ap.add_argument("-d", "--outdir", type=Path, help="output directory (default: same as input)")
    ap.add_argument("--precision", type=int, default=DEFAULT_PRECISION, help="decimal places (default %(default)s)")
    args = ap.parse_args()

    collection = json.loads(args.collection.read_text(encoding="utf-8"))
    outdir = args.outdir or args.collection.resolve().parent

    for feature in collection["features"]:
        filename, source = build_source(feature, args.precision)
        path = outdir / filename
        write_source(path, source)
        print(path)


if __name__ == "__main__":
    main()
