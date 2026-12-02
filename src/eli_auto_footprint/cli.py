"""Command line interface: ``eli-footprint``."""

from __future__ import annotations

import argparse
import logging
import sys

from . import __version__
from .arcgis import DEFAULT_TIMEOUT, ArcGISError
from .footprint import build_footprint
from .geometry import DEFAULT_GAP_BUFFER, DEFAULT_MIN_PART_RATIO, DEFAULT_PRECISION, DEFAULT_SIMPLIFY, describe
from .source import dump_source, load_source, source_url, update_geometry

log = logging.getLogger("eli_auto_footprint")

DESCRIPTION = """\
Build editor-layer-index coverage geometries from ArcGIS ImageServer footprints.

The raster catalog footprints are dissolved into one shape, simplified, snapped
to a fixed precision, validated and oriented per RFC 7946. Any URL form found in
ELI sources works (WMSServer, exportImage, tile/{zoom}/{y}/{x}, /arcgis/services/).
"""

FETCH_EXAMPLES = """\
examples:
  eli-footprint fetch https://example.com/arcgis/rest/services/Ortho2024/ImageServer
  eli-footprint fetch '<WMS URL from a source file>' -o geometry.geojson
"""

UPDATE_EXAMPLES = """\
examples:
  eli-footprint update sources/north-america/us/nm/Los_Alamos_2025.geojson
  eli-footprint update --dry-run sources/north-america/us/me/Maine_*_2022.geojson
"""


class _Formatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        msg = super().format(record)
        return msg if record.levelno < logging.WARNING else f"{record.levelname.lower()}: {msg}"


def _options() -> argparse.ArgumentParser:
    """Options shared by every subcommand (so they can follow the subcommand name)."""
    p = argparse.ArgumentParser(add_help=False)
    g = p.add_argument_group("geometry options")
    g.add_argument(
        "--where",
        metavar="SQL",
        help="filter for catalog items (default: 'Category = 1', i.e. skip overview rasters, "
        "when the catalog has a Category field; otherwise every item)",
    )
    g.add_argument(
        "--simplify",
        type=float,
        default=DEFAULT_SIMPLIFY,
        metavar="DEG",
        help="simplification tolerance in degrees (default: %(default)s, about 10 m)",
    )
    g.add_argument(
        "--gap-buffer",
        type=float,
        default=DEFAULT_GAP_BUFFER,
        metavar="DEG",
        help="close gaps between tiles up to about twice this wide, in degrees (default: %(default)s)",
    )
    g.add_argument(
        "--precision",
        type=int,
        default=DEFAULT_PRECISION,
        metavar="N",
        help="decimal places in the output (default: %(default)s)",
    )
    g.add_argument(
        "--min-part-ratio",
        type=float,
        default=DEFAULT_MIN_PART_RATIO,
        metavar="R",
        help="drop parts smaller than this fraction of the largest part (default: %(default)s)",
    )
    g.add_argument(
        "--allow-extent",
        action="store_true",
        help="fall back to the service's bounding box when footprints cannot be queried",
    )
    g.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        metavar="SEC",
        help="per-request timeout (default: %(default)s)",
    )
    out = p.add_argument_group("output options")
    verbosity = out.add_mutually_exclusive_group()
    verbosity.add_argument("-v", "--verbose", action="store_true", help="show progress detail")
    verbosity.add_argument("-q", "--quiet", action="store_true", help="only show warnings and errors")
    return p


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eli-footprint", description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    common = _options()

    fetch = sub.add_parser(
        "fetch",
        parents=[common],
        help="print the coverage geometry for a service",
        description="Print the coverage geometry for an ArcGIS service as GeoJSON.",
        epilog=FETCH_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    fetch.add_argument("url", help="ImageServer URL, or any ELI-style URL pointing at one")
    fetch.add_argument("-o", "--output", metavar="FILE", help="write to FILE instead of stdout")
    fetch.set_defaults(func=cmd_fetch)

    update = sub.add_parser(
        "update",
        parents=[common],
        help="replace the geometry of ELI source files in place",
        description="Replace the geometry of ELI source files in place, using each file's own properties.url.",
        epilog=UPDATE_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    update.add_argument("files", nargs="+", metavar="FILE", help="ELI source file(s)")
    update.add_argument("--url", help="query this service instead of the file's properties.url (single file only)")
    update.add_argument("-n", "--dry-run", action="store_true", help="report what would change without writing")
    update.set_defaults(func=cmd_update)
    return parser


def _footprint_options(args: argparse.Namespace) -> dict:
    return {
        "where": args.where,
        "simplify": args.simplify,
        "gap_buffer": args.gap_buffer,
        "precision": args.precision,
        "min_part_ratio": args.min_part_ratio,
        "allow_extent": args.allow_extent,
        "timeout": args.timeout,
    }


def cmd_fetch(args: argparse.Namespace) -> int:
    try:
        footprint = build_footprint(args.url, **_footprint_options(args))
    except (ArcGISError, ValueError) as e:
        log.error("%s", e)
        return 1
    geojson = footprint.to_geojson()
    log.info("%s", describe(geojson))
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(dump_source(geojson))
    else:
        sys.stdout.write(dump_source(geojson))
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    counts = {"updated": 0, "unchanged": 0, "failed": 0}
    for path in args.files:
        try:
            source = load_source(path)
            footprint = build_footprint(args.url or source_url(source), **_footprint_options(args))
        except (ArcGISError, ValueError, OSError) as e:
            log.error("%s: %s", path, e)
            counts["failed"] += 1
            continue
        new, old = footprint.to_geojson(), source.get("geometry")
        if new == old:
            log.info("%s: unchanged (%s)", path, describe(new))
            counts["unchanged"] += 1
            continue
        verb = "would update" if args.dry_run else "updated"
        log.info("%s: %s, %s -> %s", path, verb, describe(old), describe(new))
        if not args.dry_run:
            update_geometry(path, new)
        counts["updated"] += 1
    if len(args.files) > 1:
        label = "would update" if args.dry_run else "updated"
        log.info("%d %s, %d unchanged, %d failed", counts["updated"], label, counts["unchanged"], counts["failed"])
    return 1 if counts["failed"] else 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "update" and args.url and len(args.files) > 1:
        parser.error("--url can only be used with a single FILE")

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_Formatter("%(message)s"))
    log.handlers[:] = [handler]
    log.propagate = False
    log.setLevel(logging.DEBUG if args.verbose else logging.WARNING if args.quiet else logging.INFO)

    return args.func(args)
