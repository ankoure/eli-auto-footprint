import json

import pytest
from shapely.geometry import box

from eli_auto_footprint import Footprint, FootprintUnavailable, cli

GOOD_URL = "https://example.com/arcgis/rest/services/Ortho/ImageServer/tile/{zoom}/{y}/{x}"
DOWN_URL = "https://example.com/arcgis/rest/services/Down/ImageServer"


@pytest.fixture(autouse=True)
def fake_build(monkeypatch):
    calls = []

    def build(url, **options):
        calls.append((url, options))
        if "Down" in url:
            raise FootprintUnavailable("service has no queryable raster catalog")
        return Footprint(box(-70.5, 43.5, -70.25, 43.75), "footprints", 4, url)

    monkeypatch.setattr(cli, "build_footprint", build)
    return calls


def write_source(path, url, trailing_newline=True):
    source = {
        "type": "Feature",
        "properties": {"id": "Test_2024", "name": "Tést ortho", "url": url, "type": "tms"},
        "geometry": {"type": "Polygon", "coordinates": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]]},
    }
    path.write_text(json.dumps(source, indent=4, ensure_ascii=False) + ("\n" if trailing_newline else ""))
    return source


def test_fetch_stdout(capsys):
    assert cli.main(["fetch", GOOD_URL]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["type"] == "Polygon"
    assert out["coordinates"][0][0] == [-70.25, 43.5]


def test_fetch_output_file(tmp_path):
    target = tmp_path / "geom.geojson"
    assert cli.main(["fetch", GOOD_URL, "-o", str(target), "-q"]) == 0
    assert json.loads(target.read_text())["type"] == "Polygon"


def test_fetch_passes_options(fake_build):
    cli.main(["fetch", GOOD_URL, "--simplify", "0", "--precision", "6", "--where", "Tag = 'x'", "--allow-extent"])
    _, options = fake_build[0]
    assert options["simplify"] == 0
    assert options["precision"] == 6
    assert options["where"] == "Tag = 'x'"
    assert options["allow_extent"] is True


def test_fetch_error(capsys):
    assert cli.main(["fetch", DOWN_URL]) == 1
    assert "error: service has no queryable raster catalog" in capsys.readouterr().err


def test_update_replaces_only_geometry(tmp_path):
    path = tmp_path / "Test_2024.geojson"
    original = write_source(path, GOOD_URL)
    assert cli.main(["update", str(path)]) == 0

    text = path.read_text(encoding="utf-8")
    updated = json.loads(text)
    assert updated["properties"] == original["properties"]
    assert list(updated) == ["type", "properties", "geometry"]
    assert updated["geometry"]["coordinates"][0][0] == [-70.25, 43.5]
    assert '"name": "Tést ortho"' in text  # not \u-escaped
    assert text.endswith("}\n")


def test_update_preserves_missing_trailing_newline(tmp_path):
    path = tmp_path / "Test_2024.geojson"
    write_source(path, GOOD_URL, trailing_newline=False)
    cli.main(["update", str(path)])
    assert path.read_text().endswith("}")


def test_update_dry_run_writes_nothing(tmp_path, capsys):
    path = tmp_path / "Test_2024.geojson"
    write_source(path, GOOD_URL)
    before = path.read_text()
    assert cli.main(["update", "--dry-run", str(path)]) == 0
    assert path.read_text() == before
    assert "would update, Polygon, 1 part, 3 vertices -> Polygon, 1 part, 4 vertices" in capsys.readouterr().err


def test_update_unchanged(tmp_path, capsys):
    path = tmp_path / "Test_2024.geojson"
    write_source(path, GOOD_URL)
    cli.main(["update", str(path)])
    capsys.readouterr()
    cli.main(["update", str(path)])
    assert "unchanged" in capsys.readouterr().err


def test_update_continues_past_failures(tmp_path, capsys):
    good, down, missing = tmp_path / "good.geojson", tmp_path / "down.geojson", tmp_path / "missing.geojson"
    write_source(good, GOOD_URL)
    write_source(down, DOWN_URL)
    down_before = down.read_text()

    assert cli.main(["update", str(down), str(missing), str(good)]) == 1
    assert json.loads(good.read_text())["geometry"]["coordinates"][0][0] == [-70.25, 43.5]
    assert down.read_text() == down_before
    err = capsys.readouterr().err
    assert "1 updated, 0 unchanged, 2 failed" in err


def test_update_url_override(tmp_path, fake_build):
    path = tmp_path / "Test_2024.geojson"
    write_source(path, DOWN_URL)
    assert cli.main(["update", str(path), "--url", GOOD_URL]) == 0
    assert fake_build[0][0] == GOOD_URL


def test_update_url_override_needs_single_file(tmp_path):
    with pytest.raises(SystemExit) as exc:
        cli.main(["update", "a.geojson", "b.geojson", "--url", GOOD_URL])
    assert exc.value.code == 2
