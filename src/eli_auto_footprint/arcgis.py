"""Reading raster catalog footprints and extents from ArcGIS REST services."""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from functools import cached_property

import shapely
from pyproj import CRS, Transformer
from pyproj.exceptions import CRSError
from shapely.geometry import LinearRing, Polygon, box
from shapely.ops import unary_union

from .geometry import Polygonal, polygonal

log = logging.getLogger(__name__)

USER_AGENT = "eli-auto-footprint (+https://github.com/osmlab/editor-layer-index)"
DEFAULT_TIMEOUT = 60
RETRIES = 2
TOKEN_ERROR_CODES = {498, 499}

_SERVICE_RE = re.compile(r"^(https?://.+?/(?:ImageServer|MapServer))(?:/|$)", re.IGNORECASE)


class ArcGISError(RuntimeError):
    """The server could not be reached, or answered with an error."""


def rest_base(url: str) -> str:
    """Reduce any ArcGIS service URL to its REST endpoint.

    Accepts the URL forms found in ELI sources, e.g. ``.../ImageServer/WMSServer?...``,
    ``.../ImageServer/exportImage?...``, ``.../ImageServer/tile/{zoom}/{y}/{x}`` and
    SOAP-style ``.../arcgis/services/...`` paths.
    """
    path = url.split("?", 1)[0].split("#", 1)[0]
    m = _SERVICE_RE.match(path)
    if not m:
        raise ValueError(f"not an ArcGIS ImageServer/MapServer URL: {url}")
    base = m.group(1)
    if "/rest/services/" not in base.lower():
        i = base.lower().rfind("/services/")
        if i == -1:
            raise ValueError(f"cannot find /services/ in ArcGIS URL: {url}")
        base = f"{base[:i]}/rest{base[i:]}"
    return base


def get_json(url: str, params: dict, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """GET ``url`` and decode the JSON body, raising :class:`ArcGISError` on any failure.

    Network errors and HTTP 5xx are retried with backoff; ArcGIS error payloads are not.
    """
    full = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(full, headers={"User-Agent": USER_AGENT})
    for attempt in range(RETRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
            break
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == RETRIES:
                raise ArcGISError(f"HTTP {e.code} from {url}") from e
            reason = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == RETRIES:
                raise ArcGISError(f"request to {url} failed: {e}") from e
            reason = str(e)
        delay = 2**attempt
        log.debug("%s: %s, retrying in %ss", url, reason, delay)
        time.sleep(delay)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise ArcGISError(f"non-JSON response from {full}: {body[:200]!r}") from None
    _raise_for_error(data, url)
    return data


def _raise_for_error(data, url: str) -> None:
    if not isinstance(data, dict):
        return
    err = data.get("error")
    if err:
        code = err.get("code")
        if code in TOKEN_ERROR_CODES:
            raise ArcGISError(f"{url} requires a token (error {code}): the service is not public")
        details = "; ".join(d for d in err.get("details") or [] if d)
        message = f"ArcGIS error {code} from {url}: {err.get('message', 'unknown error')}"
        raise ArcGISError(f"{message} ({details})" if details else message)
    # Some servers (e.g. when the GIS server is down) answer {"status": "error", "messages": [...]}
    if data.get("status") == "error":
        messages = "; ".join(data.get("messages") or ["unknown error"])
        raise ArcGISError(f"ArcGIS error from {url}: {messages}")


def esri_polygon(geometry: dict | None) -> Polygonal | None:
    """Convert an Esri JSON polygon to shapely.

    Esri JSON lists rings flat: clockwise rings are shells, counter-clockwise
    rings are holes belonging to the smallest shell that contains them.
    """
    if not geometry:
        return None
    rings = [LinearRing([(x, y) for x, y, *_ in r]) for r in geometry.get("rings") or [] if len(r) >= 4]
    if not rings:
        return None
    shells = [r for r in rings if not r.is_ccw]
    holes = [r for r in rings if r.is_ccw]
    if not shells:  # wound the wrong way round; treat every ring as a shell
        shells, holes = holes, []
    shell_polys = [Polygon(s) for s in shells]
    owned: list[list[LinearRing]] = [[] for _ in shells]
    for hole in holes:
        hole_poly = Polygon(hole)
        # `covers`, not a point test: an island shell inside the hole contains points of the hole too
        owners = [i for i, p in enumerate(shell_polys) if p.covers(hole_poly)]
        if owners:
            owned[min(owners, key=lambda i: shell_polys[i].area)].append(hole)
    parts = [Polygon(s, h) for s, h in zip(shells, owned, strict=True)]
    # make_valid rather than buffer(0), which drops a lobe of self-intersecting rings
    parts = [p if p.is_valid else polygonal(shapely.make_valid(p)) for p in parts]
    geom = parts[0] if len(parts) == 1 else polygonal(unary_union(parts))
    return None if geom.is_empty else geom


def _crs(spatial_reference: dict) -> CRS:
    candidates = []
    if spatial_reference.get("wkt"):
        candidates.append(spatial_reference["wkt"])
    for key in ("latestWkid", "wkid"):
        if wkid := spatial_reference.get(key):
            candidates += [f"EPSG:{wkid}", f"ESRI:{wkid}"]
    for candidate in candidates:
        try:
            return CRS.from_user_input(candidate)
        except CRSError:
            continue
    raise ArcGISError(f"unrecognised spatial reference: {spatial_reference}")


class Service:
    """An ArcGIS ImageServer (or MapServer) identified by any of its URLs."""

    def __init__(self, url: str, timeout: float = DEFAULT_TIMEOUT):
        self.base = rest_base(url)
        self.timeout = timeout

    def __repr__(self) -> str:
        return f"Service({self.base!r})"

    def get(self, path: str, params: dict) -> dict:
        return get_json(self.base + path, params, timeout=self.timeout)

    @cached_property
    def info(self) -> dict:
        return self.get("", {"f": "json"})

    @property
    def has_catalog(self) -> bool:
        """Whether raster footprints can be queried (ImageServer with the Catalog capability)."""
        return self.base.lower().endswith("/imageserver") and "catalog" in self.info.get("capabilities", "").lower()

    def default_where(self) -> str:
        """Primary rasters only when the catalog has a Category field: overviews
        (Category 2) usually cover far more than the actual imagery."""
        fields = {f.get("name", "").lower() for f in self.info.get("fields") or []}
        return "Category = 1" if "category" in fields else "1=1"

    def footprints(self, where: str | None = None) -> list[Polygonal]:
        """Raster catalog footprints in EPSG:4326.

        Pages by object ID ranges rather than ``resultOffset``, so it works on
        servers that do not support pagination.
        """
        where = where or self.default_where()
        ids_resp = self.get("/query", {"where": where, "returnIdsOnly": "true", "f": "json"})
        oid = ids_resp.get("objectIdFieldName") or self.info.get("objectIdField") or "OBJECTID"
        ids = sorted(ids_resp.get("objectIds") or [])
        log.info("%s: %d catalog item(s) match %r", self.base, len(ids), where)
        page = max(1, int(self.info.get("maxRecordCount") or 1000))
        geoms: list[Polygonal] = []
        for start in range(0, len(ids), page):
            chunk = ids[start : start + page]
            data = self.get(
                "/query",
                {
                    # consecutive slice of the sorted matching IDs, so the range selects exactly `chunk`
                    "where": f"({where}) AND {oid} >= {chunk[0]} AND {oid} <= {chunk[-1]}",
                    "outFields": oid,
                    "returnGeometry": "true",
                    "outSR": "4326",
                    "f": "json",
                },
            )
            for feature in data.get("features") or []:
                if (geom := esri_polygon(feature.get("geometry"))) is not None and not geom.is_empty:
                    geoms.append(geom)
            log.debug("%s: fetched %d/%d", self.base, min(start + page, len(ids)), len(ids))
        return geoms

    def extent(self) -> Polygon:
        """The service's full extent as a rectangle in EPSG:4326."""
        ext = self.info.get("fullExtent") or self.info.get("extent")
        if not ext:
            raise ArcGISError(f"{self.base} reports no extent")
        crs = _crs(ext.get("spatialReference") or self.info.get("spatialReference") or {})
        to_wgs84 = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        # densify so edges that curve in lon/lat are not cut off
        return box(*to_wgs84.transform_bounds(ext["xmin"], ext["ymin"], ext["xmax"], ext["ymax"], densify_pts=21))
