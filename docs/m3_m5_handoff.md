# M3 → M5 handoff: terrain and water flow for the 3D view

**For:** M5 (map / 3D view). **Owner of the content:** M3. The products are SCHEMA v1.2 (§3.4, §3.5, ADR-020).
They are published for the **Golden Tile** (runs in §1). M0 pins approved runs in `release.json`, and `release.json`
wins over anything written here.

**Full Randstad:** `gold/hydro/*` does not exist yet. The routing cannot run on the whole area in one piece, and a
coarser grid gives a different network (ADR-020 has the numbers). For the full Randstad, show flow from cell to cell
with `master_table.downstream_h3_id` (prod run `20261207T002132383Z-38b2`).

> Screening only. The lines show where water would go by gravity over the AHN terrain, with waterways burned in.
> Pumping stations, weirs, culverts and sewers are not modelled. Most of the Randstad is polder, where water is
> pumped, so a line there shows the ditch network's gravity direction, not what the water board does. Say this in the
> UI next to the layer (one line is enough), as `product.json` `notes` does.

## 1. What to read

| Product | File | Use |
|---|---|---|
| `gold/hydro/flow_paths` | `flow_paths_4326.geojson` (EPSG:4326, for the web) and `flow_paths.parquet` (EPSG:28992) | animated stream lines |
| `gold/hydro/outlets` | `outlets.parquet` (EPSG:28992, Point) | where each network leaves the area |
| `gold/master/master_table` | terrain columns, join on `h3_id` | hex height, hex flow, tooltips |
| `silver/tiles/terrain_rgb` (M2) | `terrain_rgb.pmtiles` (Mapbox Terrain-RGB) | the smooth terrain surface |

The terrain columns are part of `master_table` (SCHEMA §3.1, built by `build_master.py`). There is no separate terrain
product.

Golden Tile runs (`gold/samples/`, published 7 Dec 2026):

| Product | run_id | Content |
|---|---|---|
| `hydro/flow_paths` | `20261207T004256447Z-e6dd` | 616 reaches, 770 km, Strahler 1 – 5; `flow_paths.parquet` + `flow_paths_4326.geojson` |
| `hydro/outlets` | `20261207T004300703Z-5b4c` | 39 outlets, all on the edge of the tile |
| `master/master_table` | `20261206T004924396Z-89a9` | terrain columns and `downstream_h3_id` |

Inputs of the hydro runs: `silver/rasters/dtm` `20261205T205900180Z-7ee8` cut to the tile, and M1's
`silver/samples/water/waterways` `20261206T025647742Z-d385` and `waterbodies` `20261206T025802690Z-d9ca` (TOP10NL).

## 2. Fields

### `flow_paths` (one row per reach between confluences)

| Field | Meaning |
|---|---|
| `segment_id` | key |
| `downstream_segment_id` | the reach this one flows into; NULL = this reach ends at an outlet |
| `outlet_id` | `segment_id` of the terminal reach this one drains to (use it to colour or filter one network) |
| `strahler_order` | 1 = headwater … 4 on the Golden Tile. Use it for line width and for hiding small streams when zoomed out |
| `flow_acc_m2` | upstream contributing area at the downstream end, m² (÷1e6 for km²) |
| `length_m` | reach length, m |
| `z_start_m`, `z_end_m` | conditioned DTM height at both ends (m NAP); `z_end_m ≤ z_start_m` |
| geometry | LineString **digitised in flow direction**: the first vertex is upstream, the last vertex is the first vertex of the downstream reach |

QA guarantees for every run: no cycles, no uphill reach, every `downstream_segment_id` exists, reaches connect head to
tail, and every network ends at the edge of the processing area (`outlets_inside_area == 0`).

### `outlets`

`outlet_id` (= terminal `segment_id`), `flow_acc_m2`, `strahler_order`, Point geometry.

### `master_table` terrain columns

| Column | Meaning |
|---|---|
| `dem_mean_m`, `dem_min_m` | mean and minimum DTM height in the cell, m NAP (coverage-weighted) |
| `valid_pixel_frac_dem`, `n_contrib_dem`, `missing_reason_dem` | coverage of both dem columns |
| `downstream_h3_id` | res-9 neighbour with the lowest `dem_min_m`, only if strictly lower; NULL with `missing_reason_downstream_h3_id` = `local_sink` / `dem_not_available` |

On dead-flat polders `downstream_h3_id` converges on hex-level sinks (about 9 % of the Golden Tile cells) and draws
"star" patterns if you draw every link. For the animated hex flow, follow the `flow_paths` reaches through the res-9
cells they cross instead, and keep `downstream_h3_id` for the tooltip. `tools/preview/build_preview.py` does this.

## 3. Animating the flow ("drops")

Give every vertex a timestamp equal to its distance **still to go** to the outlet, then run time forward:

1. `below(s)` = 0 if `downstream_segment_id` is NULL, else `length_m(down) + below(down)` (memoise; the graph is
   acyclic).
2. For each vertex of reach `s` at distance `a` along the line: `to_go = (length − a) + below(s)`.
3. `t = max_to_go − to_go`, so every drop arrives at its outlet at the same time and trunks look continuous.
4. deck.gl `TripsLayer` with `getTimestamps = t`, `trailLength` ≈ 400–700 m, and `currentTime` looping. For a steady
   stream of drops, draw 6–10 copies of the layer, each offset by `max_to_go / n`.

Width by order: about 0.7 / 1.1 / 1.8 / 2.8 px for Strahler 1–4, plus a faint wide copy with additive blending for the
glow.

## 4. Suggested layers

| Layer | Library | Notes |
|---|---|---|
| Terrain | MapLibre `raster-dem` source from `terrain_rgb.pmtiles` (`encoding: "mapbox"`) + `hillshade` layer | `map.setTerrain({source, exaggeration})` |
| Stream lines | deck.gl `PathLayer` (MapboxOverlay, interleaved) | width by `strahler_order`, `pickable` for the tooltip |
| Drops | deck.gl `TripsLayer` | timestamps from §3 |
| Outlets | `ScatterplotLayer` | optional |
| H3 hexes | deck.gl `H3HexagonLayer` on `h3_id`, extruded by `dem_mean_m` | colour by elevation; join any master/M4 column |
| Buildings (later) | `fill-extrusion` from `silver/vector/buildings` PMTiles, `height_m`, zoom ≥ 13 | not part of M3 |

**Vertical exaggeration:** the Randstad is flat (about −7 to +60 m NAP, the Golden Tile about −3 to +37 m). Use about
×20 by default, with a slider from ×1 to ×40; at ×1 the terrain looks flat. Lines need the same exaggeration as the
surface, or they float or sink. In MapLibre with `setTerrain` this is automatic for draped layers. With deck.gl paths,
multiply the z values yourself.

## 5. Reference preview

`tools/preview/` builds one offline HTML file from the M3 outputs, with the same layers in deck.gl and a phone layout.
See its README. It's a check of the data, not a product: copy ideas, not code.
