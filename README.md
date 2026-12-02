# eli-auto-footprint

Build [editor-layer-index](https://github.com/osmlab/editor-layer-index) (ELI) coverage
geometries from the raster footprints of an ArcGIS ImageServer, instead of tracing them by hand.

```console
$ eli-footprint update sources/north-america/us/nm/Los_Alamos_2025.geojson
…/ImageServer: 4736 catalog item(s) match 'Category = 1'
…/ImageServer: dissolving 4736 footprint(s)
sources/north-america/us/nm/Los_Alamos_2025.geojson: updated, Polygon, 1 part, 4 vertices -> Polygon, 1 part, 6 vertices
```

## Install

```sh
uv tool install .          # or: pipx install .
```

For development, `uv sync` and run it as `uv run eli-footprint`.

## Usage

**Print a geometry** for any ArcGIS service URL. Every URL form used in ELI sources works:
`…/ImageServer`, `…/ImageServer/WMSServer?…`, `…/ImageServer/exportImage?…`,
`…/ImageServer/tile/{zoom}/{y}/{x}`, and SOAP-style `…/arcgis/services/…` paths.

```sh
eli-footprint fetch https://example.com/arcgis/rest/services/Ortho2024/ImageServer
eli-footprint fetch '<url from a source file>' -o geometry.geojson
```

**Update source files in place.** Each file's own `properties.url` is used. Only the
`geometry` member is rewritten, and the file's formatting is kept as it was (4-space
indent, non-ASCII left unescaped, trailing newline only if the file already had one),
so the diff touches only the geometry.

```sh
eli-footprint update sources/north-america/us/fl/Pinellas_Ortho_*.geojson
eli-footprint update --dry-run sources/north-america/us/me/*.geojson   # report only
eli-footprint update Some_Source.geojson --url <different service URL>
```

When a file fails (server down, token required, not an ArcGIS URL), `update` reports it,
moves on to the next file, and exits with status 1.

### Options

| Option | Default | |
|---|---|---|
| `--where SQL` | `Category = 1` if the catalog has a `Category` field, else `1=1` | Which catalog items to use. The default skips overview rasters. |
| `--simplify DEG` | `0.0001` (~10 m) | Douglas–Peucker tolerance. Use `0` to keep every vertex. |
| `--gap-buffer DEG` | `0.0002` | Closes gaps between neighbouring tiles up to about twice this wide. |
| `--precision N` | `5` (~1 m) | Decimal places in the output. |
| `--min-part-ratio R` | `0.001` | Drops parts smaller than this fraction of the largest part. |
| `--allow-extent` | off | Uses the service's bounding box when footprints can't be queried. |
| `--timeout SEC` | `60` | Timeout for each request. |
| `-v` / `-q` | | Show more output, or only warnings and errors. |

The bounding-box fallback is off by default. Without it, a MapServer, an ImageServer
without the Catalog capability, or a failing footprint query raises an error instead of
quietly replacing a traced polygon with a rectangle.

## How it works

1. Reduce the URL to the service's REST endpoint and read the service info.
2. Ask the catalog for the object IDs of the primary rasters (`returnIdsOnly`).
   Overviews are left out: they are derived from the primary rasters and can cover more
   ground than the full-resolution imagery.
3. Fetch the footprints in EPSG:4326, `maxRecordCount` at a time, selecting each page
   by object ID range. This works even on servers without `resultOffset` pagination.
   Requests use Esri JSON, because ImageServer queries don't support `f=geojson`.
4. Dissolve the footprints. Each tile is buffered out and back in by `--gap-buffer` to
   close slivers between tiles, and leftover fragments are dropped.
5. Simplify, round vertices to `--precision`, and repair the shape if rounding left it
   invalid. Then orient the rings per RFC 7946 (outer rings counter-clockwise).

## As a library

```python
from eli_auto_footprint import build_footprint, update_geometry

fp = build_footprint(url, simplify=0.0001)
print(fp.method, fp.parts)  # "footprints", 4736
update_geometry("Some_Source.geojson", fp.to_geojson())
```

[`examples/split_maine_2022.py`](examples/split_maine_2022.py) is a one-off bulk import
that uses the library. It turns a FeatureCollection of traced Maine town polygons into
one ELI source file per town.

## Development

```sh
uv sync
uv run pytest          # offline; ArcGIS is faked
uv run ruff check . && uv run ruff format .
```
