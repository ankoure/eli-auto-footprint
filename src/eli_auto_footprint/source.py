"""Reading and writing editor-layer-index source files."""

from __future__ import annotations

import json
from pathlib import Path


def load_source(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def dump_source(obj, trailing_newline: bool = True) -> str:
    """Serialise the way files in ELI's ``sources/`` directory are formatted."""
    return json.dumps(obj, indent=4, ensure_ascii=False) + ("\n" if trailing_newline else "")


def write_source(path: str | Path, obj, trailing_newline: bool = True) -> None:
    Path(path).write_text(dump_source(obj, trailing_newline), encoding="utf-8")


def update_geometry(path: str | Path, geometry: dict) -> None:
    """Replace a source file's geometry, keeping everything else byte-for-byte.

    ELI files differ in whether they end with a newline; that is preserved so
    the diff only touches the geometry.
    """
    text = Path(path).read_text(encoding="utf-8")
    source = json.loads(text)
    source["geometry"] = geometry
    write_source(path, source, trailing_newline=text.endswith("\n"))


def source_url(source: dict) -> str:
    try:
        return source["properties"]["url"]
    except (KeyError, TypeError):
        raise ValueError("source has no properties.url") from None
