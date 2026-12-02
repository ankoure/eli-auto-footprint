#!/usr/bin/env python
"""Split the Maine 2022 municipal imagery FeatureCollection into ELI source files.

Reads a FeatureCollection whose features carry `Name` (e.g. "SouthPortland2022")
and `url` properties, and writes one ELI-formatted source per feature, e.g.
sources/north-america/us/me/Maine_SouthPortland_2022.geojson. The traced
polygons are kept but rounded, validated and oriented per RFC 7946.

    python scripts/split_maine_2022.py sources/north-america/us/me/Maine_2022.geojson

To refresh a geometry from the server later, run arcgis_footprint.py --update
on the generated file.
"""

import argparse
import json
import os
import re
import sys
import urllib.parse
from collections import OrderedDict

from shapely.geometry import shape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from arcgis_footprint import DEFAULT_PRECISION, clean_geometry, dump_source, geometry_to_geojson  # noqa: E402

SERVICE_ROOT = "https://gis.maine.gov/arcgis/services/imageryBaseMapsEarthCover"
REST_ROOT = "https://gis.maine.gov/arcgis/rest/services/imageryBaseMapsEarthCover"

# Same as Maine_2021.geojson; same server and state plane CRS.
AVAILABLE_PROJECTIONS = ["CRS:84", "EPSG:3857", "EPSG:4326", "EPSG:6348"]


def parse_name(name):
    """'SouthPortland2022' -> ('SouthPortland', 'South Portland', '2022')."""
    m = re.fullmatch(r"([A-Za-z]+)(\d{4})", name)
    if not m:
        raise ValueError(f"unexpected Name {name!r}; expected <Town><Year>")
    key, year = m.groups()
    return key, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", key), year


def layer_name(url):
    """Pull LAYERS= out of the (possibly percent-encoded) WMS URL."""
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    return query["LAYERS"][0]


def build_source(feature, precision):
    props = feature["properties"]
    key, town, year = parse_name(props["Name"])
    layer = layer_name(props["url"])
    service = f"{SERVICE_ROOT}/{layer}/ImageServer/WMSServer"

    properties = OrderedDict(
        [
            ("id", f"Maine_{key}_{year}"),
            (
                "attribution",
                OrderedDict(
                    [
                        ("url", "https://www.maine.gov/geolib/programs/ortho/index.html"),
                        ("text", "Maine Orthoimagery Program"),
                        ("required", False),
                    ]
                ),
            ),
            ("name", f"Maine Orthoimagery Program: {town} ({year})"),
            ("icon", "https://www.maine.gov/geolib/images/GeoPortal_GlobewBlue.jpg"),
            (
                "url",
                f"{service}?FORMAT=image/jpeg&VERSION=1.3.0&SERVICE=WMS&REQUEST=GetMap&LAYERS={layer}"
                "&STYLES=&CRS={proj}&WIDTH={width}&HEIGHT={height}&BBOX={bbox}",
            ),
            ("max_zoom", 21),
            ("license_url", f"{REST_ROOT}/{layer}/ImageServer/info/iteminfo"),
            ("country_code", "US"),
            ("type", "wms"),
            ("available_projections", AVAILABLE_PROJECTIONS),
            ("start_date", year),
            ("end_date", year),
            ("description", f"High-resolution aerial imagery for {town}, Maine, municipal capture of year {year}"),
            ("category", "photo"),
            ("valid-georeference", True),
            ("privacy_policy_url", "https://www.maine.gov/portal/policies/privacy.html"),
        ]
    )
    geometry = geometry_to_geojson(clean_geometry(shape(feature["geometry"]), 0.0, precision))
    source = OrderedDict([("type", "Feature"), ("properties", properties), ("geometry", geometry)])
    return f"Maine_{key}_{year}.geojson", source


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("collection", help="input FeatureCollection")
    ap.add_argument("-d", "--outdir", help="output directory (default: same as input)")
    ap.add_argument("--precision", type=int, default=DEFAULT_PRECISION, help="decimal places (default %(default)s)")
    args = ap.parse_args()

    with open(args.collection, encoding="utf-8") as f:
        collection = json.load(f)
    outdir = args.outdir or os.path.dirname(os.path.abspath(args.collection))

    for feature in collection["features"]:
        filename, source = build_source(feature, args.precision)
        path = os.path.join(outdir, filename)
        with open(path, "w", encoding="utf-8") as f:
            f.write(dump_source(source))
        print(path)


if __name__ == "__main__":
    main()
