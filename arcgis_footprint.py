#!/usr/bin/env python
"""Build an ELI coverage geometry from an ArcGIS ImageServer.

Queries the image service's raster catalog footprints (falls back to the
service extent if footprints are not queryable), dissolves them into one
shape, simplifies it and writes it in the formatting ELI expects.

Examples:

    # Print the geometry for a service
    python scripts/arcgis_footprint.py \\
        https://gis.maine.gov/arcgis/rest/services/imageryBaseMapsEarthCover/orthoMunicipalWindham2022/ImageServer

    # Replace the geometry of an existing source file in place
    python scripts/arcgis_footprint.py <ImageServer URL> \\
        --update sources/north-america/us/me/Maine_Windham_2022.geojson

The URL may also be the ".../ImageServer/WMSServer?..." URL from a source file;
it is trimmed back to the ImageServer REST endpoint automatically.
"""

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict

from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

USER_AGENT = "editor-layer-index arcgis_footprint.py"
PAGE_SIZE = 1000

# Defaults are in degrees (EPSG:4326). 0.00005 deg is roughly 4-5 m.
DEFAULT_SIMPLIFY = 0.0001
DEFAULT_GAP_BUFFER = 0.0002
DEFAULT_PRECISION = 5


# --------------------------------------------------------------------------- #
# Geometry helpers (also used by split_featurecollection.py)
# --------------------------------------------------------------------------- #


def _round_ring(ring, precision):
    out = []
    for x, y, *_ in ring:
        pt = (round(x, precision), round(y, precision))
        if not out or out[-1] != pt:
            out.append(pt)
    if out[0] != out[-1]:
        out.append(out[0])
    return out


def _round_polygon(poly, precision):
    exterior = _round_ring(poly.exterior.coords, precision)
    if len(exterior) < 4:
        return None
    interiors = [r for r in (_round_ring(i.coords, precision) for i in poly.interiors) if len(r) >= 4]
    return Polygon(exterior, interiors)


def clean_geometry(geom, simplify=0.0, precision=DEFAULT_PRECISION):
    """Simplify, round, fix validity and orient (RFC 7946) a (Multi)Polygon."""
    if simplify:
        geom = geom.simplify(simplify, preserve_topology=True)
    geom = _round(geom, precision)
    if not geom.is_valid:
        # rounding can create self-touching rings; repair, then re-round the repaired vertices
        geom = _round(geom.buffer(0), precision)
        if not geom.is_valid:
            raise ValueError("could not produce a valid geometry; try a different --precision/--simplify")
    return _orient(geom)


def _round(geom, precision):
    polys = list(geom.geoms) if isinstance(geom, MultiPolygon) else [geom]
    rounded = [p for p in (_round_polygon(p, precision) for p in polys) if p is not None and not p.is_empty]
    if not rounded:
        raise ValueError("geometry collapsed to nothing after simplification/rounding")
    return rounded[0] if len(rounded) == 1 else MultiPolygon(rounded)


def _orient(geom):
    # RFC 7946: exterior rings counter-clockwise, holes clockwise
    if isinstance(geom, MultiPolygon):
        return MultiPolygon([orient(p, 1.0) for p in geom.geoms])
    return orient(geom, 1.0)


def geometry_to_geojson(geom):
    """Plain-list GeoJSON dict with `type` before `coordinates`."""
    m = mapping(geom)

    def lists(v):
        return [lists(i) for i in v] if isinstance(v, (list, tuple)) else v

    return OrderedDict([("type", m["type"]), ("coordinates", lists(m["coordinates"]))])


def dump_source(source):
    """Serialise a source the way files in sources/ are formatted."""
    return json.dumps(source, indent=4, ensure_ascii=False) + "\n"


# --------------------------------------------------------------------------- #
# ArcGIS access
# --------------------------------------------------------------------------- #


def rest_base(url):
    """Turn a WMSServer/ImageServer/services URL into the ImageServer REST URL."""
    url = url.split("?")[0].rstrip("/")
    url = re.sub(r"/WMSServer$", "", url, flags=re.I)
    url = re.sub(r"/arcgis/services/", "/arcgis/rest/services/", url, flags=re.I)
    if not re.search(r"/(ImageServer|MapServer)$", url):
        raise ValueError(f"not an ArcGIS ImageServer/MapServer URL: {url}")
    return url


def get_json(url, params):
    full = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(full, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read().decode("utf-8")
    except (urllib.error.URLError, TimeoutError) as e:
        raise RuntimeError(f"request to {url} failed: {e}") from e
    try:
        data = json.loads(body)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"non-JSON response from {full} (server down?): {body[:200]!r}") from e
    if isinstance(data, dict) and "error" in data:
        raise RuntimeError(f"ArcGIS error from {full}: {data['error']}")
    return data


def fetch_footprints(base):
    """Raster catalog footprints as shapely geometries (EPSG:4326)."""
    geoms, offset = [], 0
    while True:
        data = get_json(
            base + "/query",
            {
                "where": "1=1",
                "outFields": "",
                "returnGeometry": "true",
                "outSR": "4326",
                "resultOffset": offset,
                "resultRecordCount": PAGE_SIZE,
                "f": "geojson",
            },
        )
        features = data.get("features", [])
        geoms += [shape(f["geometry"]) for f in features if f.get("geometry")]
        if not features or not (
            data.get("exceededTransferLimit") or data.get("properties", {}).get("exceededTransferLimit")
        ):
            return geoms
        offset += len(features)


def fetch_extent(base):
    """Service full extent as a rectangle (EPSG:4326)."""
    info = get_json(base, {"f": "json"})
    ext = info.get("fullExtent") or info["extent"]
    wkid = ext.get("spatialReference", {}).get("latestWkid") or ext.get("spatialReference", {}).get("wkid")
    xmin, ymin, xmax, ymax = ext["xmin"], ext["ymin"], ext["xmax"], ext["ymax"]
    if wkid not in (4326, 4269):
        from pyproj import Transformer

        t = Transformer.from_crs(f"EPSG:{wkid}", "EPSG:4326", always_xy=True)
        xs, ys = t.transform([xmin, xmax, xmax, xmin], [ymin, ymin, ymax, ymax])
        return Polygon(zip(xs, ys, strict=True)).envelope
    return Polygon([(xmin, ymin), (xmax, ymin), (xmax, ymax), (xmin, ymax)])


def footprint_geometry(url, simplify=DEFAULT_SIMPLIFY, gap_buffer=DEFAULT_GAP_BUFFER, precision=DEFAULT_PRECISION):
    base = rest_base(url)
    try:
        parts = fetch_footprints(base)
    except RuntimeError as e:
        print(f"warning: footprint query failed ({e}); falling back to service extent", file=sys.stderr)
        parts = []
    if parts:
        print(f"{base}: dissolving {len(parts)} footprint(s)", file=sys.stderr)
        # buffer out/in closes slivers between adjacent tiles without growing the outline
        merged = unary_union([p.buffer(gap_buffer, join_style=2) for p in parts]).buffer(-gap_buffer, join_style=2)
    else:
        print(f"{base}: using service extent (bounding box only)", file=sys.stderr)
        merged = fetch_extent(base)
    # drop tiny islands left over from slivers
    if isinstance(merged, MultiPolygon):
        biggest = max(p.area for p in merged.geoms)
        merged = unary_union([p for p in merged.geoms if p.area > biggest * 0.001])
    return clean_geometry(merged, simplify, precision)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url", nargs="?", help="ImageServer (or its WMSServer) URL; optional with --update")
    ap.add_argument("--update", metavar="FILE", help="replace the geometry of this ELI source file in place")
    ap.add_argument("-o", "--output", metavar="FILE", help="write the geometry to FILE instead of stdout")
    ap.add_argument(
        "--simplify", type=float, default=DEFAULT_SIMPLIFY, help="tolerance in degrees (default %(default)s)"
    )
    ap.add_argument(
        "--gap-buffer",
        type=float,
        default=DEFAULT_GAP_BUFFER,
        help="degrees used to close gaps between tiles (default %(default)s)",
    )
    ap.add_argument("--precision", type=int, default=DEFAULT_PRECISION, help="decimal places (default %(default)s)")
    args = ap.parse_args()

    source = None
    url = args.url
    if args.update:
        with open(args.update, encoding="utf-8") as f:
            source = json.load(f, object_pairs_hook=OrderedDict)
        url = url or source["properties"]["url"]
    if not url:
        ap.error("a URL is required unless --update points at a source file")

    try:
        geom = geometry_to_geojson(footprint_geometry(url, args.simplify, args.gap_buffer, args.precision))
    except (RuntimeError, ValueError) as e:
        sys.exit(f"error: {e}")

    if source is not None:
        source["geometry"] = geom
        with open(args.update, "w", encoding="utf-8") as f:
            f.write(dump_source(source))
        print(f"updated {args.update}", file=sys.stderr)
    elif args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(dump_source(geom))
    else:
        sys.stdout.write(dump_source(geom))


if __name__ == "__main__":
    main()
