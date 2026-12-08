# M3 flow preview (dev tool)

Builds one offline HTML file that shows the M3 terrain and water flow outputs together with M4's indicators:

- **Terrain:** a lit 3D terrain block with a 4K (6 m) shaded texture, with public green and water tinted in, and the stream network drawn with width by Strahler order and animated drops.
- **H3 cells:** coloured by any M4 indicator (all 19, plus the livability score, flood screening score and risk class) or by ground elevation. Cell height follows the terrain or the selected value.
- **Click a place:** the water from there is traced to its outlet, and a side panel shows the cell's full profile: every indicator with its value, its position within the tile, its completeness and its missing_reason.
- **Ground photo:** PDOK Luchtfoto 2025 (CC BY 4.0) at 3 m as the terrain texture, lit by the relief; the
  `Ground` button switches back to the elevation colours (`--aerial`, desktop default).
- **Follow the water:** a click on the terrain, on a cell (H3 view) or on a stream flies the camera along the traced path
  to its outlet (`Follow` button, 3D on a desktop; Esc or any drag stops it; off with reduced-motion). The side panel sums
  the residents, buildings and risk classes of the cells the water crosses.
- **Roofs and spikes:** with `--aerial` each building takes its roof colour from the photo; compact bumps shorter
  than 150 m in every direction are cut from the drawn surface (display only).
- **Buildings:** 3D BAG footprints (≥ 30 m²) at their real height on the exaggerated ground (`--buildings`, desktop).
- **Overlays:** water flow paths, outlets, 3D buildings and services (hospitals, pharmacies, schools, groceries, green spaces), each a
  toggle that works on the terrain and on the H3 cells. Services are drawn as icons, the same drawing in the list and on
  the map (one canvas atlas, no image files); they are sized in metres between 15 and 36 px, so they grow as you zoom in.
- **Ground and buildings:** on `Ground: elevation` the 3D buildings are hidden, since they bury the relief; `Ground: photo`
  brings them back. A build without a photo keeps its buildings.
- **Map furniture:** a legend driven by M4's colour rules, a scale bar, a north arrow, and the sources with their run ids.
- **Also:** 3D / 2D views and a relief ×1–40 slider. It works on a phone, where the panels become bottom sheets.

This is a check of M3's data, not the product. M5 builds the real app; see `docs/m3_m5_handoff.md`.

## Inputs

| What | From |
|---|---|
| `flow_paths.parquet`, `terrain_columns.parquet`, `qa_report.json`, `product_flow_paths.json` | `python -m src.m3_fusion.run_terrain_flow ... --out <run-dir>` |
| DTM GeoTIFF (EPSG:28992, 5 m) | the one `run_terrain_flow` ran on (`silver/rasters/dtm`) |
| waterbodies (optional, tints water surfaces) | the one `run_terrain_flow` burned (`silver/water/waterbodies`) |
| `final_livability_table.parquet` + its `product.json` (optional, `--livability`, `--livability-run-id`) | M4 `gold/risk/final_livability_table` |
| `master_table.parquet` (optional, `--master-table`): missing_reason per cell | the master_table run the M4 table was built from |
| services, green_public (optional, `--services`, `--green`); run ids read from `_source.json` beside them | M1 `silver/vector/*` |
| deck.gl 8.9.36 `dist.min.js` | `npm pack deck.gl@8.9.36 && tar xzf deck.gl-8.9.36.tgz` → `package/dist.min.js` |

Extra Python dependency: Pillow (PNG texture).

## Build

```bash
python tools/preview/build_preview.py \
  --dtm data/m3/preview/data/dtm_golden_5m.tif \
  --run-dir data/m3/preview/out/golden_lake \
  --waterbodies data/m3/preview/data/top10/waterbodies.parquet \
  --deck data/m3/preview/npm/package/dist.min.js \
  --out data/m3/preview/m3_flow_preview.html \
  --livability <m4 run>/final_livability_table.parquet --livability-run-id <m4 run_id> \
  --master-table <master_table.parquet> --services <services.parquet> --green <green_public.parquet> \
  --buildings <buildings.parquet> --aerial <luchtfoto.tif>
```

Risk colours and thresholds come from the M4 `product.json` (`risk_class_colors`), not from this tool.

Keep the data, `node_modules` and the built HTML under `data/` (gitignored). The HTML is ~10 MB and makes no network
requests.

## Screenshots

```bash
cd data/m3/preview/node && npm i playwright
node tools/preview/shot.js "$PWD/data/m3/preview/m3_flow_preview.html" desktop.png 1440 900
node tools/preview/shot.js "$PWD/data/m3/preview/m3_flow_preview.html" phone.png 390 844 2 1
node tools/preview/shot.js "$PWD/data/m3/preview/m3_flow_preview.html" drop.png 1440 900 1 0 '@760:430'
```

`@x:y` clicks (or taps, on a phone) the map; the script then prints the drop summary.

Run `node` with `NODE_PATH=data/m3/preview/node/node_modules`. The script prints the frame rate, console errors and
any non-`file:` request; the last should be 0.

## Open it on a phone

iOS does not run a local HTML file from Files. Serve it on the LAN and open the address on the phone:

```bash
python -m http.server 8000 --directory data/m3/preview --bind 0.0.0.0
```

## What the hex view shows

Hex height is `dem_mean_m` from the master table; colour is `dem_mean_m` or the M4 `risk_class`. Suppressed
population (`pop_total_value` NULL) is counted apart in the drop summary, not as 0. The animated hex flow follows the D8 reaches through
the res-9 cells they cross. `downstream_h3_id` (lowest neighbour by `dem_min_m`, the master_table contract) is shown
in the tooltip. It isn't drawn, because on dead-flat polders it converges on hex-level sinks and draws "stars".

## Aerial photo

```bash
python tools/preview/fetch_luchtfoto.py --like <dtm.tif> --out data/m3/preview/data/luchtfoto [--res 2]
```

Downloads the PDOK Luchtfoto WMS (`2025_ortho25`, open data, CC BY 4.0) over the DTM bounds into one GeoTIFF with a
`_source_<res>m.json`, written tile by tile. 2 m is ~47 MB (42 requests); 0.75 m is 272 requests. `data/` is
gitignored. There are two ways to use it:

- **One file (`--aerial`):** the photo is embedded at 3 m. The preview is ~44 MB and opens with a double click.
- **Served, sharp (`--aerial <0.75 m tif> --tiles-out <folder next to --out>`):** the photo is written as 8 x 8 chunk
  textures in four sizes (512 to 4096 px, 0.75 m at the largest) and the page loads, per chunk, the size its place on
  screen needs. The HTML stays ~23 MB. It needs http, because a page opened from `file://` may not load other local
  files into WebGL textures (there it falls back to the elevation colours):

```bash
python tools/preview/serve.py data/m3/preview --open m3_flow_served.html
```

  The server binds to 127.0.0.1 only. Any browser works.

## A whole study area (Randstad)

The Golden Tile preview needs the 5 m DTM and a flow-path run. For the full Randstad neither is practical (the DTM is
1.6 GB and `gold/hydro/*` does not exist there), so `aoi_run.py` makes the same inputs from two published gold tables:

```bash
python tools/preview/aoi_run.py --master master_table.parquet --cells h3_cells.parquet --out run_dir \
    --master-run-id <run_id> --threshold-km2 0.4
python tools/preview/build_preview.py --dtm run_dir/dtm_cells.tif --run-dir run_dir --deck dist.min.js \
    --out georisk_randstad.html --title "Randstad" --livability final_livability_table.parquet \
    --livability-run-id <run_id> --master-table master_table.parquet --services services.parquet \
    --outline randstad_land.parquet --dim-outside
```

- **Terrain:** a 150 m grid where each pixel takes the `dem_mean_m` of its res 9 cell. Good for the overview, not for
  streets.
- **Lines:** cell-to-cell drainage from `downstream_h3_id` (a cell drains to its lowest neighbour), drawn where at least
  `--threshold-km2` drains through. They are short and end at local low points. They are **not** the 5 m stream
  network, and the page says so in its footer, its legend and its overlay name.
- **The 5 m network where it exists:** `--streams-dir <run_terrain_flow output> --streams-run-id <run_id>
  --streams-outlets-run-id <run_id>` draws the stream network and outlets of a part of the area (the Golden Tile) on
  top, in brighter blue, as two overlays of their own with a "Go to" link. `--streams-name` names that part.
  Its outlets lie on the edge of that part, in the middle of the page, so they are shown as open rings named
  "Tile edge": the water goes on, the network is not computed beyond it.
  With `--streams-whole` the folder holds a network for the whole area (`src/m3_fusion/run_flow_tiled.py`, routed in
  windows and joined): the page then calls its ends "Network ends" (sea, large water or the edge of the study area)
  and drops the "Go to" button.
- **Not in it:** the raw rasters. The aerial photo comes with the served build below.

### Buildings and waterways, loaded by view

Millions of buildings do not fit in a page, so `aoi_chunks.py` cuts them into squares, one file per square, and the
page loads the squares in view once the camera is close enough:

```bash
python tools/preview/aoi_chunks.py --out chunks --buildings buildings.parquet --waterways waterways.parquet \
    --clip-run-dir run_dir      # waterways cut to the cells, buildings outside them left out
python tools/preview/build_preview.py ... --chunks chunks/index.json --waterbodies waterbodies.parquet
python tools/preview/serve.py <folder with the html and chunks/> --port 8766 --open georisk_randstad.html
```

- **Buildings:** 4 km squares, drawn from zoom 12.6, at most 28 squares at a time, each with the size-ordered level of
  detail of the Golden Tile build. Footprints under 30 m² or without a height are left out, as before.
- **Waterways:** every TOP10NL line (ditches, canals, streams) in 8 km squares, drawn from zoom 11.2.
- **Waterbodies** are painted into the ground texture.
- **Real terrain and photo ground:** `aoi_run.py --dtm <silver/rasters/dtm>` also writes `dtm_real.tif`, the 5 m DTM
  averaged to 25 m (gaps inside the land take the cell mean). `fetch_luchtfoto.py --land <polygons> --workers 4`
  fetches the PDOK photo for the land only, and continues a stopped run. With `--aerial ... --tiles-out ...
  --tile-chunks 16` the ground is the photo in 16 x 16 chunks, about 2.3 m per pixel at the finest size for the
  Randstad at 2 m; `--skip-tiles` keeps chunks already written. `aoi_chunks.py --aerial` gives every building part
  its roof colour from the photo.
- **Limits:** the terrain mesh of one page is at most 2048 cells across, about 85 m for the Randstad (12 m for the
  Golden Tile), so relief is smooth close up. The photo is 2 m, against 0.75 m for the Golden Tile.
- The same page works both ways. Opened as a file it shows the cells and says that buildings and waterways need the
  local server; served, it loads them. Nothing leaves the machine: the server binds to 127.0.0.1.
- All 103,065 cells with every M4 indicator are in one file of about 79 MB. In headless Chrome it loads in under 2 s
  and draws at the 60 fps cap. The opening view scales with the size of the area.

## Performance

- **Terrain mesh:** adaptive (RTIN) on a 12 m grid of the 5 m DTM: triangles are split only where the surface is more
  than 0.3 m off their plane, about 470k vertices instead of 3.9M. Built in the browser at load.
- **Buildings by size:** the building mesh is ordered from the largest building to the smallest, and a view draws only
  those that still cover about a pixel (`LodMeshLayer`, in half-zoom steps). The overview of the whole tile draws 8 % of
  the 3.5 million building triangles, zoom 12 about 40 %, zoom 13 and closer all of them. At 4K in headless Chrome the
  overview went from 23 to 60 fps; the close city view is unchanged.
- **Water:** all drops of a stream network are one `DropsLayer` pass (a TripsLayer with a repeating trail) instead of
  one pass per drop.
- **Benchmark:** `NODE_PATH=data/m3/preview/node/node_modules node tools/preview/bench.js <preview.html>` measures
  three phases at 4K (overview, city orbit, follow flight). `BENCH_UNCAPPED=1` lifts the 60 fps cap. Headless numbers
  are for comparing two builds, not for absolute frame rates.
- **In a real browser:** open the file with `#fps` for a frame-rate readout.
- **Idle:** the render loop runs only while something moves (the water flow overlay is on, or a follow flight) and
  the tab is visible. With the overlay off or the tab hidden, nothing is drawn until the camera or a control changes.
  There is no pause button: switching the water flow overlay off is the pause.

## Filters, analytics and sharing

- **One filter state** (`filterState`: risk classes, a value range, an h3_id prefix) is shared by the legend and the
  Analytics drawer. Cells that do not pass are dimmed to 12 %, not removed.
- **Legend:** with the risk class shown, click a class to filter; the pill shows the count and `Clear filter` resets.
- **Analytics drawer (tool bar):** impact of the passing cells (cells, residents, buildings), a histogram with a two-handle
  range for the active indicator (for the risk class: the livability score behind it), the top 10 cells worst first
  (ties: residents, then h3_id, with a tie note), a search by h3_id prefix, and a CSV export of the passing cells.
  A missing value is never 0: a range leaves such cells out and the CSV keeps the field empty.
  `build_preview.py --no-analytics` builds a page without the drawer and its button; the legend filter stays.
- **H3 opacity (Overlays):** below 100 % the cells are a film over the ground photo and the buildings. At 100 %, or
  with `Height: value`, they are the plain columns on the dark backdrop.
- **Colours:** "no value" and the unknown class use one neutral grey (`#3a3f46`). Indicators whose M4 rule asks for a
  grey ramp get a ramp of their domain instead, with a note in the legend; the embedded data is not changed.
- **Keys:** `R` reset the camera, `2` / `3` the view, `Esc` close the inspector and stop a flight, `H` panels on / off.
- **Panels:** on a desktop the `Panels` button (or `H`) hides the side panel and shortens the legend and the cell card
  to their first lines, so the map takes the whole window. The same button brings them back.
- **Link:** the view, indicator, 2D/3D and selected cell are kept in the URL hash
  (`#view=hex&ind=flood_domain_score&dim=2d&cell=<h3_id>`). Dev switches stay bare words in front: `#fps`, `#pdb`,
  `#failbld` (forces the buildings decode to fail).
- **Failures:** without WebGL, or when the context is lost, an overlay explains it and the panels keep working. If the
  buildings fail to decode, the overlay row says so instead of showing a count.
- **Smoke test:** `NODE_PATH=data/m3/preview/node/node_modules node tools/preview/smoke.js <preview.html | url> [shots dir]`
  runs every control in headless Chrome (desktop, phone, live resize, no WebGL, lost context) and exits 1 on a failure.
- Tried and dropped: buildings split into culled tiles were slower than the single mesh.
