"""Unit tests for M2 prod raster scripts on small synthetic rasters (no network/GEE/Azure)."""
import json
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rio_cogeo.cogeo import cog_validate
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m2_raster"))
import export_air_prod as eap  # noqa: E402
import export_imperviousness_prod as eip  # noqa: E402
import export_lst_prod as elp  # noqa: E402
import export_rain_prod as erp  # noqa: E402
import export_water_mask_prod as ewmp  # noqa: E402
import hydro_tiles as ht  # noqa: E402
import make_dtm_product as mdp  # noqa: E402
import make_terrain_rgb as mtr  # noqa: E402
import mask_hydro_prod as mhp  # noqa: E402
import prod_common as pc  # noqa: E402
import qa_summary_prod as qsp  # noqa: E402
import site_sheet as ss  # noqa: E402
from config import CRS, NODATA  # noqa: E402
from raster_utils import sha256  # noqa: E402

SCHEMA_SIDECAR_KEYS = {
    "source_resolution_m", "output_resolution_m", "resampling_method", "pixel_grid_origin",
    "nodata", "crs", "acquisition_period", "processing_steps", "effective_resolution_note", "checksum_sha256",
}


def _write_tif(path, arr, left=126000.0, top=456000.0, res=5.0, crs=CRS, nodata=NODATA):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        path, "w", driver="GTiff", width=arr.shape[1], height=arr.shape[0], count=1,
        dtype=str(arr.dtype), crs=crs, transform=from_origin(left, top, res, res), nodata=nodata,
    ) as dst:
        dst.write(arr, 1)
    return path


def test_mask_hydro_prod_and_sidecar_only(tmp_path):
    aoi = box(126020, 455920, 126080, 455980)
    buffered = aoi.buffer(10)
    tiles = tmp_path / "tiles"
    (tiles / "_mosaic").mkdir(parents=True)
    (tiles / "85196b0ffffffff").mkdir()
    (tiles / "85196b0ffffffff" / "_done.json").write_text(
        json.dumps({"h3_id": "85196b0ffffffff", "status": "outside_mosaic"}), encoding="utf-8"
    )

    dtm = _write_tif(tmp_path / "dtm.tif", np.full((20, 20), 1.5, dtype="float32"))
    _write_tif(tiles / "_mosaic" / "flow_acc.tif", np.full((20, 20), 25.0, dtype="float32"))
    bs = np.full((20, 20), 0.1, dtype="float32")
    bs[10, 10] = 6.2
    _write_tif(tiles / "_mosaic" / "bluespot_depth.tif", bs)

    masked_root = tmp_path / "masked"
    empty = mhp.outside_tiles(tiles)
    assert [e["h3_id"] for e in empty] == ["85196b0ffffffff"]
    for name in ("flow_acc", "bluespot_depth"):
        rep = mhp.process(name, aoi, buffered, empty, tiles, dtm, masked_root, "2024")
        assert rep["checks"]["cog_valid"] is True
        assert rep["checks"]["sidecar_present"] is True
        side = json.loads((masked_root / name / f"{name}.json").read_text(encoding="utf-8"))
        assert set(side) == SCHEMA_SIDECAR_KEYS
        assert side["checksum_sha256"] == sha256(masked_root / name / f"{name}.tif")

    # --sidecars-only updates sidecar_present and refreshes sidecar
    qa_p = masked_root / "flow_acc" / "qa_report.json"
    qa = json.loads(qa_p.read_text(encoding="utf-8"))
    qa["checks"]["sidecar_present"] = False
    qa_p.write_text(json.dumps(qa), encoding="utf-8")
    (masked_root / "flow_acc" / "flow_acc.json").unlink()
    mhp.write_sidecars_only(masked_root, tiles, tmp_path / "missing_dtm.json")
    assert (masked_root / "flow_acc" / "flow_acc.json").exists()
    assert json.loads(qa_p.read_text(encoding="utf-8"))["checks"]["sidecar_present"] is True


def test_make_dtm_product_and_terrain_rgb_and_site_sheet(tmp_path):
    aoi = box(126020, 455920, 126080, 455980)
    arr = np.linspace(-8.0, 12.0, 400, dtype="float32").reshape(20, 20)
    dtm_src = _write_tif(tmp_path / "dtm_5m.tif", arr)
    notes = tmp_path / "notes.json"
    notes.write_text(json.dumps({"windows": 1}), encoding="utf-8")

    out_dtm = tmp_path / "dtm_prod"
    rep = mdp.build_dtm_product(dtm_src, notes, out_dtm, aoi=aoi, buffered=aoi.buffer(10))
    assert rep["checks"]["cog_valid"] is True
    assert rep["checks"]["sidecar_present"] is True
    assert (out_dtm / "dtm.json").exists()

    # Terrain-RGB encode/decode + PMTiles build on the small COG
    sample = np.array([[-11.4, 0.0, 69.8, np.nan]], dtype="float32")
    dec = mtr.decode(mtr.encode(sample))
    assert np.max(np.abs(dec - np.array([[-11.4, 0.0, 69.8, 0.0]]))) < 0.06
    trgb_dir = tmp_path / "terrain_rgb"
    tr_rep = mtr.build_terrain_rgb(out_dtm / "dtm.tif", trgb_dir, min_z=11, max_z=12)
    assert (trgb_dir / "terrain_rgb.pmtiles").exists()
    assert tr_rep["tiles"] >= 2
    assert tr_rep["readback_max_error_m"] <= 0.06

    # Site sheet from synthetic bluespot qa_report
    bs_dir = tmp_path / "bs"
    bs_arr = np.full((20, 20), 0.0, dtype="float32")
    bs_arr[10, 10] = 6.5
    _write_tif(bs_dir / "bluespot_depth.tif", bs_arr)
    (bs_dir / "qa_report.json").write_text(
        json.dumps({"depth_review": {"deepest_per_1km_cell": [{"depth_m": 6.5, "x": 126050, "y": 455950}]}}),
        encoding="utf-8",
    )
    png_path = ss.build_sheet(out_dtm / "dtm.tif", bs_dir, half=10, zoom=1, gap=4)
    assert png_path.exists() and png_path.stat().st_size > 0


def test_air_and_rain_coarse_masking(tmp_path):
    aoi = box(127500, 451500, 129500, 453500)
    air_arr = np.array([[10.0, 12.0, -999.0], [14.0, 16.0, 18.0], [20.0, 22.0, 24.0]], dtype="float32")
    raw_air = _write_tif(tmp_path / "air_raw.tif", air_arr, left=126000.0, top=454000.0, res=1000.0, nodata=-999.0)
    out_air, qa_air = eap.build_air_product("air_no2", "gcn__conc_NO2_2025", 100, raw_air, tmp_path / "air_out", aoi)
    assert qa_air["checks"]["cog_valid"] is True
    assert qa_air["checks"]["sidecar_present"] is True
    with rasterio.open(out_air) as ds:
        a = ds.read(1)
        assert a[0, 2] == NODATA
        assert a[1, 1] == 16.0

    rain_arr = np.array([[900.0, np.nan], [920.0, 940.0]], dtype="float32")
    out_rain, qa_rain = erp.finalize_rain_product(
        "rain_annual_mm", rain_arr, from_origin(120000.0, 460000.0, 9000.0, 9000.0),
        4, 3000, ["step"], tmp_path / "rain_out", aoi,
    )
    assert qa_rain["checks"]["cog_valid"] is True
    assert qa_rain["coverage"]["aoi_pixels_without_value"] == 1
    assert any("land-sea mask" in n for n in qa_rain["notes"])


def test_lst_range_filter_and_ndvi_mask(tmp_path):
    arr = np.array([[25.0, -15.0], [75.0, NODATA]], dtype="float32")
    tif = _write_tif(tmp_path / "lst.tif", arr, res=30.0)
    notes = elp.filter_valid_range_in_place(tif, -10.0, 70.0)
    assert notes["pixels_out_of_range_set_to_nodata"] == 2
    assert notes["out_of_range_min"] == -15.0 and notes["out_of_range_max"] == 75.0
    with rasterio.open(tif) as ds:
        got = ds.read(1)
    assert got[0, 0] == 25.0 and got[0, 1] == NODATA and got[1, 0] == NODATA

    aoi = box(126010, 455970, 126030, 455990)
    ndvi_src = _write_tif(tmp_path / "ndvi_src.tif", np.full((6, 6), 0.5, dtype="float32"), res=10.0)
    ndvi_out = tmp_path / "ndvi_cog.tif"
    cov = pc.mask_tif_to_cog(ndvi_src, ndvi_out, aoi=aoi, buffered=aoi, coarse=False)
    assert cog_validate(str(ndvi_out), quiet=True)[0]
    assert cov["valid_pixels"] < 36


def test_imperviousness_prod_reproject_and_mask(tmp_path):
    # Create a tiny EPSG:3035 uint8 tile covering RD bbox (126000, 455800, 126200, 456000)
    bbox_rd = (126000, 455800, 126200, 456000)
    from pyproj import Transformer
    tr = Transformer.from_crs(CRS, "EPSG:3035", always_xy=True)
    x0, y0 = tr.transform(bbox_rd[0] - 500, bbox_rd[1] - 500)
    x1, y1 = tr.transform(bbox_rd[2] + 500, bbox_rd[3] + 500)
    w = int(np.ceil((x1 - x0) / 10.0))
    h = int(np.ceil((y1 - y0) / 10.0))
    u8 = np.full((h, w), 42, dtype="uint8")
    u8[0:10, 0:10] = 255
    u8[10:20, 10:20] = 150
    src_3035 = _write_tif(tmp_path / "tile_3035.tif", u8, left=x0, top=y0 + h * 10.0, res=10.0,
                          crs="EPSG:3035", nodata=None)
    aoi = box(126040, 455840, 126160, 455960)
    out = tmp_path / "imp.tif"
    stats = eip.reproject_mask_to_cog([src_3035], bbox_rd, out, aoi=aoi, buffered=aoi, do_mask=True)
    assert cog_validate(str(out), quiet=True)[0]
    assert stats["min"] == 42.0 and stats["max"] == 42.0
    assert stats["valid_pixels"] < 400


def test_hydro_stitch_skips_outside_mosaic_and_snaps_grid_bounds(tmp_path):
    root = tmp_path / "tiles"
    (root / "A").mkdir(parents=True)
    (root / "EMPTY").mkdir(parents=True)
    (root / "EMPTY" / "_done.json").write_text(json.dumps({"h3_id": "EMPTY", "status": "outside_mosaic"}), encoding="utf-8")
    arr = np.full((10, 10), 25.0, dtype="float32")
    for p in ht.PRODUCTS:
        _write_tif(root / "A" / f"{p}.tif", arr, left=100030.0, top=400050.0, res=5.0)
    (root / "A" / "_done.json").write_text(json.dumps({"h3_id": "A"}), encoding="utf-8")

    mosaic = tmp_path / "mosaic"
    ht.stitch(["A", "EMPTY"], root, mosaic, grid_bounds=(100000.0, 400000.0, 100100.0, 400080.0))
    with rasterio.open(mosaic / "flow_acc.tif") as ds:
        assert ds.width == 20 and ds.height == 16
        assert tuple(ds.bounds) == (100000.0, 400000.0, 100100.0, 400080.0)


def test_qa_summary_prod(tmp_path):
    ready_dir = tmp_path / "air_no2"
    ready_dir.mkdir()
    _write_tif(ready_dir / "air_no2.tif", np.ones((2, 2), dtype="float32"), res=1000.0)
    (ready_dir / "air_no2.json").write_text("{}", encoding="utf-8")
    (ready_dir / "qa_report.json").write_text(
        json.dumps({"checks": {"cog_valid": True, "min": 1.0, "max": 1.0}, "coverage": {"valid_pct_of_aoi": 100.0}}),
        encoding="utf-8",
    )
    summary = qsp.build_summary({"air_no2": ready_dir, "ndvi": tmp_path / "missing_ndvi"})
    assert summary["ready"] == ["air_no2"]
    assert summary["pending"] == ["ndvi"]
    assert summary["products"]["air_no2"]["valid_pct_of_aoi"] == 100.0


def test_water_mask_prod_u8(tmp_path):
    tile = _write_tif(tmp_path / "t.tif", np.array([[0, 1], [1, 255]], dtype="uint8"), res=10.0, nodata=255)
    tmp = tmp_path / "assembled.tif"
    ewmp.assemble_u8([((0, 0, 2, 2), tile)], [126000, 455980, 126020, 456000], 2, 2, tmp)
    aoi = box(126000, 455990, 126020, 456000)
    out = tmp_path / "water_mask.tif"
    pc.mask_tif_to_cog(tmp, out, aoi=aoi, buffered=aoi, nodata=255, overview_resampling="nearest")
    with rasterio.open(out) as ds:
        assert ds.dtypes[0] == "uint8" and ds.nodata == 255
        arr = ds.read(1)
        assert arr[0, 0] == 0 and arr[0, 1] == 1 and (arr[1, :] == 255).all()


def test_vm_pipeline_and_bronze_gate():
    from argparse import Namespace
    import pytest
    import aoi_fetch  # noqa: F401  (import must not execute Azure calls)
    import bronze_upload as bu
    import run_prod_pipeline as rpp

    assert hasattr(aoi_fetch, "fetch_aoi")
    bu.check_bronze_gate(Namespace(upload=False, prod=True, confirm_prod=False), "sample")
    bu.check_bronze_gate(Namespace(upload=True, prod=True, confirm_prod=True), "prod")
    with pytest.raises(SystemExit):
        bu.check_bronze_gate(Namespace(upload=True, prod=True, confirm_prod=False), "prod")
    with pytest.raises(SystemExit):
        bu.check_bronze_gate(Namespace(upload=True, prod=True, confirm_prod=True), "sample")

    m3_steps = [name for name, _ in rpp.build_commands(include_p2=False)]
    assert "aoi_fetch" in m3_steps and "ndvi" in m3_steps and "water_mask" not in m3_steps
    p2_steps = [name for name, _ in rpp.build_commands(include_p2=True)]
    assert "water_mask" in p2_steps
    pub_steps = [name for name, _ in rpp.build_publish_commands(include_p2=True, upload=True)]
    assert "bronze:ahn" in pub_steps and "silver:terrain_rgb" in pub_steps and "silver:water_mask" in pub_steps



