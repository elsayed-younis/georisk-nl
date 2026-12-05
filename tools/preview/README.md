# M3 flow preview (dev tool)

Builds one offline HTML file that shows the M3 terrain and water flow outputs in 3D: a smooth lit terrain block,
glowing stream lines (width by Strahler order) with drops moving toward the outlets, and an H3 res-9 hex view.
Controls: Terrain / H3 hexes, 3D / 2D, height ×1–40 (default ×20), Flow / Pause. It works on a phone.

This is a check of M3's data, not the product. M5 builds the real app; see `docs/m3_m5_handoff.md`.

## Inputs

| What | From |
|---|---|
| `flow_paths.parquet`, `terrain_columns.parquet`, `qa_report.json`, `product_flow_paths.json` | `python -m src.m3_fusion.run_terrain_flow ... --out <run-dir>` |
| DTM GeoTIFF (EPSG:28992, 5 m) | the one `run_terrain_flow` ran on (`silver/rasters/dtm`) |
| waterbodies (optional, tints water surfaces) | the one `run_terrain_flow` burned (`silver/water/waterbodies`) |
| deck.gl 8.9.36 `dist.min.js` | `npm pack deck.gl@8.9.36 && tar xzf deck.gl-8.9.36.tgz` → `package/dist.min.js` |

Extra Python dependency: Pillow (PNG texture).

## Build

```bash
python tools/preview/build_preview.py \
  --dtm data/m3/preview/data/dtm_golden_5m.tif \
  --run-dir data/m3/preview/out/golden_lake \
  --waterbodies data/m3/preview/data/top10/waterbodies.parquet \
  --deck data/m3/preview/npm/package/dist.min.js \
  --out data/m3/preview/m3_flow_preview.html
```

Keep the data, `node_modules` and the built HTML under `data/` (gitignored). The HTML is ~10 MB and makes no network
requests.

## Screenshots

```bash
cd data/m3/preview/node && npm i playwright
node tools/preview/shot.js "$PWD/data/m3/preview/m3_flow_preview.html" desktop.png 1440 900
node tools/preview/shot.js "$PWD/data/m3/preview/m3_flow_preview.html" phone.png 390 844 2 1
```

Run `node` with `NODE_PATH=data/m3/preview/node/node_modules`. The script prints the frame rate, console errors and
any non-`file:` request; the last should be 0.

## Open it on a phone

iOS does not run a local HTML file from Files. Serve it on the LAN and open the address on the phone:

```bash
python -m http.server 8000 --directory data/m3/preview --bind 0.0.0.0
```

## What the hex view shows

Hex colour and height are `dem_mean_m` from the master table. The animated hex flow follows the D8 reaches through
the res-9 cells they cross. `downstream_h3_id` (lowest neighbour by `dem_min_m`, the master_table contract) is shown
in the tooltip. It isn't drawn, because on dead-flat polders it converges on hex-level sinks and draws "stars".
