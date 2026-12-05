import sys
from argparse import Namespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m2_raster"))
from publish_m2 import check_upload_gate  # noqa: E402


def args(**kw):
    base = dict(upload=False, only=None, prod=False, src_root=None, confirm_prod=False)
    base.update(kw)
    return Namespace(**base)


PROD_OK = dict(upload=True, prod=True, src_root="x", confirm_prod=True, only="ndsm")


@pytest.mark.parametrize("kw, mode", [
    ({}, "sample"),
    ({"upload": True}, "sample"),
    ({"prod": True, "src_root": "x"}, "sample"),
    (PROD_OK, "prod"),
    ({**PROD_OK, "only": "lst_c"}, "prod"),
    ({**PROD_OK, "only": "imperviousness"}, "prod"),
])
def test_allowed(kw, mode):
    check_upload_gate(args(**kw), mode)


@pytest.mark.parametrize("kw, mode", [
    ({"upload": True}, "prod"),
    ({"prod": True}, "prod"),
    ({"src_root": "x"}, "sample"),
    ({"confirm_prod": True}, "prod"),
    ({**PROD_OK, "confirm_prod": False}, "prod"),
    (PROD_OK, "sample"),
    ({**PROD_OK, "only": None}, "prod"),
])
def test_refused(kw, mode):
    with pytest.raises(SystemExit):
        check_upload_gate(args(**kw), mode)


def test_build_terrain_rgb_and_prod_qa_merge(tmp_path, monkeypatch):
    import json
    import hashlib
    from pmtiles.tile import Compression, TileType
    from pmtiles.writer import Writer
    import publish_m2 as pm

    monkeypatch.setattr(pm, "WORK", tmp_path / "work")
    tr_dir = tmp_path / "src" / "terrain_rgb"
    tr_dir.mkdir(parents=True)
    pm_path = tr_dir / "terrain_rgb.pmtiles"
    with open(pm_path, "wb") as f:
        w = Writer(f)
        w.write_tile(0, b"png")
        w.finalize(
            {"tile_type": TileType.PNG, "tile_compression": Compression.NONE,
             "min_zoom": 8, "max_zoom": 13, "min_lon_e7": 0, "min_lat_e7": 0,
             "max_lon_e7": 1, "max_lat_e7": 1, "center_zoom": 9, "center_lon_e7": 0, "center_lat_e7": 0},
            {"name": "terrain_rgb"},
        )
    (tr_dir / "qa_report.json").write_text(
        json.dumps({"zoom": [8, 13], "tiles": 1, "checksum_sha256": hashlib.sha256(pm_path.read_bytes()).hexdigest()}),
        encoding="utf-8",
    )
    files, prod, _, _ = pm.build("terrain_rgb", src_root=tmp_path / "src", prod=True)
    assert prod["dataset_id"] == "silver/tiles/terrain_rgb"
    assert len(files) == 3

