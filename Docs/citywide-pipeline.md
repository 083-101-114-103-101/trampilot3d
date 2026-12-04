# City-wide pipeline: Zürich plus 1 km, cell by cell

State: 3 December 2026, branch `digital-twin`. Design, plus the first implemented steps: the cell grid (`Tools/zurich/city_cells.py`), the open-data inputs by
block and by cell (`fetch_city.py --blocks`, `fetch_terrain.py --tiles`, `cell_data.py`; section 3a), a first cell
builder that needs no photo mesh (`build_cell.py`, level C0; section 4a), its driver over all cells with a manifest
(`build_cells.py`; section 4b) and the way of a C0 cell into Unreal and into the game (`Tools/import-cells.py`,
`UTrampilotCityCells`: cells loaded round the camera, far ground elsewhere; section 4c), the belt's buildings
(section 4d) and the buildings the roof model lacks or still shows (`fresh_buildings.py`, section 4f).
Companion to `Docs/zurich-twin-blueprint.md` (section 4 "World Partition", section 5 points 5 and 8).

## 1. Why the present pipeline cannot grow

Today everything is built for one corridor, about 300 m round the 4.63 km of tram 17:

| Measured today | Value |
| --- | --- |
| Area built | 138 ground tiles of 128 m = 2.26 km², 371 building groups: the equivalent of **35 cells of 256 m** |
| City step (`build_city.py`) | ~60 min, peak **~45 GB** of 64 GB (all 185 photo chunks stay loaded) |
| Facade step (`build_facades.py`) | ~20 min, peak ~32 GB |
| Downloads | photo mesh 774 MB (8167 tiles), WFS layers 189 MB, terrain 567 MB |
| Results | `RawData/zurich/build` 579 MB, `Content/City` 562 MB (1532 assets, in Git LFS), `Content/Data` 41 MB |
| Game | one actor (`ATrampilotRoute`) reads all JSON at start and creates every mesh and instance |

The target is the whole city plus a 1 km belt: **150 km², 66 times the area built today**. Memory, build time,
the size of single JSON files (Facades 10 MB, Pavement 26 MB already) and the start-up time of the game all
grow with the area. The answer to all four is the same: cut the city into cells, build each cell on its own,
load each cell on its own.

## 2. The cell grid (implemented)

`Tools/zurich/city_cells.py` writes `RawData/zurich/cells.json` (and `cells.png`, an overview picture).

- **Cell size 256 m**, as the blueprint already planned. Reasons: it is a sensible World Partition cell
  (25 600 cm; streaming two rings of cells gives 640-900 m of view, the rest is HLOD); it holds exactly
  2 x 2 of today's 128 m ground tiles, so the ground builder keeps its tile size and 4096 px atlas (3 cm per
  pixel); a dense inner-city cell holds 30-60 buildings, which keeps one build process at a few GB. 512 m
  would quadruple the memory per cell and make incremental rebuilds coarse; 128 m would double the number of
  files and cut most blocks of houses in two.
- **Anchor: the game's local origin** (LV95 E 2 682 250, N 1 249 050, `frame.py`), not the LV95 kilometre
  grid. Cell boundaries then lie on multiples of 256 m in game coordinates, so a pipeline cell *is* a World
  Partition cell, and the existing ground tiles nest. Cell `(ix, iy)` covers east `E0 + ix*256 .. +256`,
  north `N0 + iy*256 .. +256`. Its id is `C_<ix>_<iy>`, minus written as `m` (`C_m3_12`), as for `CB_`/`GR_`.
- **City border:** Stadt Zürich open data, WFS dataset `Stadtkreise`, layer `adm_stadtkreise_a` (CC0), found
  through the service's GetCapabilities; the union of the twelve districts is the city. Fallback and
  cross-check: swisstopo swissBOUNDARIES3D, municipality 261, through `api3.geo.admin.ch` (`--source swisstopo`).
  Both give the same cells. The raw boundary is cached in `RawData/zurich/boundary/` (645 kB / 51 kB).
- **The 1 km belt** is made without a polygon library: the boundary is walked in 5 m steps, and a cell belongs
  to the belt when the nearest boundary point is at most 1000 m from the cell's square (error under 1 cm).
  "Inside the city" is sampled on a 16 m raster (256 samples per cell) and backed by the same boundary points,
  so no sliver is missed.
- Per cell: `id, ix, iy, bounds` (LV95), `zone` (`city` or `belt`), `city_fraction`, `kreis`, `city_dist`,
  `route_dist` (distance to today's tram route). Cells are listed nearest to the route first: the build order.

**Counts (3 Dec 2026):**

| | Cells | Area |
| --- | --- | --- |
| City (touching the city area; the city itself is 91.9 km²) | 1535 (1284 entirely inside, 251 on the border) | 100.6 km² |
| Belt (outside, within 1 km) | 758 | 49.7 km² |
| **Total** | **2293** | **150.3 km²** |
| Crossed by today's route / within 300 m of it | 24 / 68 | |

## 3. Data per cell

The belt is the hard part of the data question: **the city's own data stops at the city border.** So there are
two data regimes, chosen by `zone`.

| Need | City cells (Stadt Zürich, CC0) | Belt cells (swisstopo OGD, canton, OSM) |
| --- | --- | --- |
| Building geometry | WFS `bauten_dachmodell_3d` (LoD2); where it is older than the land survey, the survey decides (section 4f) | swissBUILDINGS3D 3.0 (STAC `ch.swisstopo.swissbuildings3d_3_0`): fetched and built at level C0, section 4d |
| Building facts | `gwr_stzh_gebaeude` | federal GWR (`ch.bfs.gebaeude_wohnungs_register`) |
| Facade measurement, roof photo | 3D-Mesh 2025 tiles | none: facades by rule from year and use; roofs from SWISSIMAGE 10 cm |
| Ground cover | Amtliche Vermessung `av_bo_boflaeche_a`, `av_ei_flaechenelement_a` | AV of the canton (geodienste.ch, open) where published, else swissTLM3D + OSM |
| Terrain | swissALTI3D 0.5 m | same |
| Canopy heights | swissSURFACE3D raster 0.5 m | same |
| Ground photo | 3D-Mesh 2025 from above (as today) | SWISSIMAGE 10 cm |
| Trees | Baumkataster + LiDAR trees | LiDAR trees only (DSM − DTM on green ground, wood from swissTLM3D) |
| Lamps, fountains, parking, speed limits, foot and cycle network | the city layers used today | OSM (`highway=street_lamp`, `amenity=fountain`, `maxspeed`, `sidewalk`) |
| Tram network | VBZ-Infrastruktur (city-wide, also beyond the border where VBZ runs) | same, else OSM |
| Lanes, signals, addresses, shop names | OSM | OSM |

Checked in the first fetch run (section 3a): the LoD2 model ends at the city border, no roof lies in a belt cell.
Still to check when the archive is there: how far the 3D mesh reaches past the border.

**Fetching is done in blocks, not per cell**, because 2293 cells x 25 layers would be 57 000 WFS requests:

- **WFS layers:** one request series per layer and per *fetch block* of 8 x 8 cells (2048 m; 52 blocks cover
  the area), written to `RawData/zurich/blocks/B_<bx>_<by>/<layer>.geojson`. A cell reads the one to four
  blocks its square plus margin touches and filters by bounding box. Each block file stores the request box,
  the date and a digest of its features.
- **Photo mesh:** the whole archive is 35 GB. For the corridor, range requests were right; for the city the
  archive is downloaded once (resumable, needs the owner's go-ahead) and kept zipped. Tiles are read
  straight from the local ZIP with the index that already exists (`mesh_zip_index.pkl`); nothing is unpacked.
  A side table `RawData/zurich/mesh_tiles.npz` (tile path, LV95 box, size) is built once from the tilesets, so
  "the tiles of this cell" is a lookup and not a walk through the tree.
- **swisstopo rasters:** 1 km tiles through the STAC API as today, kept as the original GeoTIFFs in
  `RawData/zurich/terrain/` (about 190 tiles each for DTM and DSM). The merged `dtm.npz`/`dsm.npz` of the whole
  area is dropped: a cell opens only the one to four tiles it touches.
- **OSM:** Overpass per fetch block, cached as `blocks/B_*/osm.json`, instead of the hand-listed API boxes in
  `build-real-city.ps1` (a Geofabrik `.pbf` extract would need a reader Blender's Python does not have).

## 3a. Inputs fetched (done, 3 Dec 2026)

Open data only; the photo mesh archive is not touched. All in `RawData/zurich` (not in Git).

```
python Tools/zurich/fetch_city.py --blocks            # all 52 blocks x 25 layers; a stopped run goes on where it was
python Tools/zurich/fetch_city.py --blocks --ring 1   # only the route's blocks and one ring; also --only, --layers, --refresh
python Tools/zurich/fetch_terrain.py --tiles          # swissALTI3D + swissSURFACE3D tiles (--list: sizes only)
python Tools/zurich/cell_data.py C_0_0 bauten_dachmodell_3d --margin 64    # what a cell reads
python Tools/zurich/cell_data.py --stats              # the table below
```
(`python` = Blender's, as everywhere; `fetch_city.py` without `--blocks` and `fetch_terrain.py` without `--tiles`
work for the route as before.)

**WFS blocks.** Block `(bx, by)` holds the cells `ix = 8 bx .. 8 bx + 7`, `iy = 8 by .. 8 by + 7`; 52 blocks hold
cells (36 with city cells, 16 belt only). Per block and layer: one count request (`resultType=hits`), then pages
of 5000 until the count is reached, one request at a time with a pause, five tries with growing waits. The file
is ordinary GeoJSON with one feature per line, the feature's box first, so a reader skips features without
parsing them and never holds a block in memory. `blocks/manifest.json` holds per block the box, its cells and
per layer `status`, `count`, `hits`, `bytes`, `digest` (order-independent) and the time; a layer is fetched again
only if it is not `ok` or its file is missing. Whole run: **11.5 minutes, 1.38 GB**, 52 of 52 blocks complete,
no failure, no retry. The largest file is 79 MB (roofs of `B_0_m1`).

**Reader.** `cell_data.cell_features(cell, layer, margin=64)` reads the one to four blocks in reach, keeps the
features whose box touches the cell plus margin, each once. "The same feature" is decided by geometry and
properties, not by the WFS id: that id is the row number, and the city renumbers rows when it reloads a
dataset (seen on the Amtliche Vermessung between 1 and 3 December). Checked against the route's
`city/*.geojson`: the same features for cells `C_0_0` and `C_3_2`; a cell read takes 0.01-0.05 s.
`cell_data.terrain_tiles(bounds, product)` gives the GeoTIFFs under a box.

Features counted once, by the zone of the cell that holds the middle of the feature's box:

| Layer | Features | in city cells | in belt cells | MB |
| --- | --- | --- | --- | --- |
| `bauten_dachmodell_3d` (224 497 roof and wall surfaces of 59 003 buildings) | 224 497 | 224 497 | 0 | 533 |
| `av_bo_boflaeche_a` | 107 652 | 107 652 | 0 | 499 |
| `av_ei_flaechenelement_a` | 48 708 | 48 708 | 0 | 100 |
| `gwr_stzh_gebaeude` | 61 908 | 61 908 | 0 | 92 |
| `baumkataster_baumstandorte` | 81 440 | 80 638 | 802 (to 488 m) | 51 |
| `ewz_brennstelle_p` | 42 420 | 42 384 | 36 (to 553 m) | 13 |
| `view_pp_ogd` | 46 282 | 46 282 | 0 | 16 |
| `tbl_routennetz` | 40 467 | 40 438 | 29 (to 256 m) | 21 |
| `view_geoserver_tempo_ist` | 5 291 | 5 291 | 0 | 7 |
| `wvz_brunnen` | 1 286 | 1 284 | 2 | 1 |
| `strecke_gleisachse` / `_schienen` / `_tr_weiche` | 873 / 14 053 / 549 | all / 14 045 / all | 0 / 8 / 0 | 16 |
| `fahrleitungen_fahrdraht` / `_mast` / `_mauerbolzen` / `_tragwerk_linie` / `_ausleger` | 24 005 / 4 781 / 8 558 / 23 787 / 1 288 | all | 0 | 26 |
| `haltestellen_haltebalken` / `_wartehalle` / `_sitzgelegenheit` / `_plakatstelle` | 494 / 1 130 / 1 838 / 1 177 | all | 0 | 2 |
| `haltestellen_ticketautomat` / `_dfi_anzeiger` / `_papierkorb` | 706 / 223 / 1 313 | 680 / 210 / 1 290 | 11 / 5 / 12 (+ 15 / 8 / 11 beyond the belt) | 1 |

What this says about the belt:

- **The LoD2 model, the cadastral ground cover, the building register, parking and speed limits stop at the
  border.** Of the roof surfaces, 734 lie in border cells that are less than half inside the city and none in
  a belt cell; the 11 emptiest blocks hold nothing at all. The belt needs swissBUILDINGS3D, the canton's AV and
  OSM, as planned in the table above.
- Trees, lamps and the foot and cycle network reach a few hundred metres over the border here and there
  (city-owned land and streets); too patchy to rely on.
- **VBZ infrastructure in these layers ends at the border too**: no track axis, wire, mast or stop bar lies in a
  belt cell (8 rail pieces within 136 m; only ticket machines, displays and bins are listed at stops outside).
  The tram and trolleybus lines that leave the city (Glattal, Schlieren, Zollikon ...) need OSM in the belt,
  contrary to the hope in the table.

**Terrain.** 184 tiles of 1 km cover every cell plus its 64 m margin, per product. swissALTI3D: 184 tiles,
2.98 GB (all release 2026). swissSURFACE3D raster: 184 tiles, 2.47 GB (183 of 2024, one of 2025). Together
**5.45 GB**, under the 15 GB limit set for this step, so everything was downloaded (4 minutes): 368 GeoTIFFs in
`terrain/tiles/` under their original names, each checked against the SHA-256 the STAC item gives; the 24
tiles the route already had were the same files and were copied. `terrain/tiles/index.json` lists file,
release, bytes and checksum per tile. The route's `dtm.npz`/`dsm.npz` are untouched.

**Not done in this step:** OSM per block (`blocks/B_*/osm.json`), the raster reader per cell (reading the
GeoTIFF windows; today only the list of tiles), SWISSIMAGE for the belt, the mesh tile table (needs the
archive). swissBUILDINGS3D for the belt followed the same day: section 4d.

## 4. Processing a cell, with bounded memory

One driver, `Tools/zurich/build_cells.py` (written for level C0, section 4b; the stages with photos are to
come), walks `cells.json` and runs the stages below for each cell. A cell is built from **its square plus a margin** and writes only what belongs to it.

Rules that make cells independent and seamless:

1. **Ownership.** A building belongs to the cell that holds the centre of its footprint box, whole and never
   cut. Points (trees, lamps, parking spaces) belong to the cell they stand in. Lines (rails, wires, kerbs,
   pavements) are cut at the cell edge. The ground is clipped exactly at the cell edge.
2. **Margin.** Inputs are read for the cell plus 64 m (photo chunks, LoD2 for neighbour tests, AV cover,
   terrain filters); a building that reaches further than that over the edge pulls in the chunks it needs.
   Nothing outside this reach is ever loaded.
3. **Seams.** Ground heights come from one city-wide function, swissALTI3D on a fixed 2 m lattice anchored at
   the origin, with the cuts for bridges and the viaduct. Two neighbouring cells therefore compute the same
   heights along their shared edge without knowing of each other. (Today the ground is derived from the photo
   mesh and filtered over the whole area; the blueprint already notes swissALTI3D agrees within 0.3 m along
   the track. The photo mesh keeps giving the ground *photo*.)
4. **One height datum.** `ln02_to_local` and `building_datum` are fixed constants in `frame.py` from now on,
   not measured per build, or the atlases of two cells would not agree (lesson in the memory notes).
5. **Building groups** become 64 m squares (4 x 4 per cell) instead of 80 m, so a group never spans cells.

Stages per cell (each a function of the present scripts, taking a cell instead of the route):

| Stage | From | Does | Peak memory (estimate) |
| --- | --- | --- | --- |
| `ground` | `build_city.py` (terrain, `build_ground_tile`), `build_pavement.py` | 4 ground tiles with baked photo, cover map, kerbs | 3-4 GB |
| `shells` | `build_city.py` (`build_building_group`), `lod2.py` | wall and roof atlases of the cell's buildings from the photo chunks in reach | 3-5 GB |
| `facades` | `build_facades.py` | measures the walls, writes rules, builds the shells | 1-2 GB |
| `street` | `build_street.py`, `build_traffic.py` | trees, lamps, furniture, fountains, parking, pavements | under 1 GB |
| `import` | `import-city.py` | FBX and textures into `/Game/City/Cells/<id>/` | Unreal's own |

The memory estimate follows from today's run: 45 GB for 185 photo chunks is 0.24 GB per chunk, at 71 chunks
per km². A cell with margin (384 m square, 0.15 km²) needs about 11 chunks: 2.6 GB, plus Blender. The facade
step's 32 GB for 35 cells is about 1 GB per cell. A worker process therefore stays near **5 GB instead of 45**.

The driver starts Blender once per batch of about 8 cells (a fresh process frees what Blender leaks), checks
free memory before starting a worker (Windows `GlobalMemoryStatusEx` through `ctypes`), and can run 2-3
workers side by side. Things that do not belong to a cell stay as they are: the route (`build_route.py`),
SUMO traffic, the facade kit, tree and car models, people, sounds.

**Three levels of finish**, so the whole city exists early and gets better where it matters:

| Level | Where | What |
| --- | --- | --- |
| A, street | cells within 300 m of a tram route (68 today) | everything as now, with recipes and by-eye checks |
| B, block | every other city cell | measured facades without recipes, ground photo, cadastre and LiDAR trees, lamps; no parked cars, people or markings |
| C, belt | belt cells | swisstopo shells with rule facades, orthophoto ground, LiDAR trees |
| C0, bare | any cell, before the photo mesh is there | section 4a: terrain with cover colours, plain LoD2 shells in a plaster colour, cadastre trees |

The level is a field in the manifest; raising a cell's level is a rebuild of that cell only.

## 4a. Level C0: cells without the photo mesh (implemented, 3 Dec 2026)

`Tools/zurich/build_cell.py` builds a cell from the open data alone, so the city can exist before the 35 GB
archive is there. It is the first builder that works by the rules above (ownership, margin, seams, fixed datum).

```
blender --background --factory-startup --python Tools/zurich/build_cell.py -- C_2_0 C_2_1
blender --background --factory-startup --python Tools/zurich/build_cell.py -- --pilot 4 --render
```
`--pilot N`: the N city cells nearest the route that the route build does not cover (no ground tile of
`build/city.json` in them), grown as one patch of neighbours. `--render`: check pictures in `cells/_check/`.

Per cell, in `RawData/zurich/cells/<id>/`:

- **`GR_<id>.fbx`, ground.** swissALTI3D read straight from the 1 km GeoTIFFs (at most four in memory) on the
  city-wide 2 m lattice anchored at the origin; each height is the mean of the 2 m square round its point, so
  it depends on the place only. 129 x 129 vertices, 32 768 triangles, cut exactly at the cell edge. Heights:
  local z = LN02 − 400 + 0.26 (`frame.LN02_TO_LOCAL`, now a constant as rule 4 asks). The vertex colour (`Col`)
  carries the land survey's cover in the convention of `build_city.GroundCover`: red carriageway, green
  pavement, blue lawn and planting, all three water, none other paved ground; each channel is the share of that
  cover in the 2 m square (rasterised at 0.5 m). Material slot `Ground`, UV 0..1 over the cell.
  **Where the route build has a ground tile** (`build/city.json`: 128 m squares on the same lattice, a quarter
  of a cell each) **the cell's ground is left out**, so a cell that is only partly under the route's ground
  fills the rest (27 cells), and a cell wholly under it (20 cells) has no ground file at all
  (`route_ground`, `left_to_route` in `cell.json`).
- **`CB_<id>.fbx`, buildings.** The LoD2 roofs and walls of every building whose footprint centre lies in the
  cell, whole. The model is read 192 m beyond the cell (further if a building still touches the edge of what
  was read). `lod2.py` gave up two functions for this, `buildings_from_features` and `faces_of`, which the route
  build uses as before. Slots `Wall_Plaster` and `Roof`; UV in metres along and up each face, for tiling
  materials. Vertex colour: one plaster colour per building, from a palette for its time (before 1919, to 1945,
  to 1970, to 1990, later) by the year of construction in `gwr_stzh_gebaeude` (`gbauj`, joined by EGID, else
  the nearest register point within 25 m) and a hash of the building's id; roofs tile red-brown when pitched,
  grey when flat, sheet grey on some pitched roofs after 1975. Most walls of the model reach 2-3 m into the
  ground already; where the foot of a building stands above the lowest ground along its walls (3-17 buildings
  per pilot cell), it is pulled down to 0.5 m below.
  Two rules added with the driver: **buildings of the route build are left out** (every building of
  `Content/Data/Facades_<route>.json`, 2147 of them: the route build shows all buildings within 230 m of the
  track; where a cell and the route build are shown side by side each building must stand once;
  `left_to_route` in `cell.json`. At first only the 589 classified buildings of `Buildings_<route>.json` were
  left out, and 1558 buildings in 41 cells stood twice), and **long buildings are completed one by one**: when a
  building still touches the edge of what was read (halls, viaducts and rows under one id reach 1.5 km), only
  the lines of that id are fetched from twice as far, and again, instead of reading everything out there (a cell
  beside such a building took 30 s and 1.5 GB before, 3.5 s after, with the same mesh).
- **`trees.json`.** The Baumkataster trees standing in the cell: `[x, y, z, crown, height, kind]`, sizes and
  `kind` as in `build_street.py` (`tree_kind`), z on the cell's ground mesh. Not the trees on the route build's
  ground tiles: the route's street file has those (3137 trees).
- **`far.bin`, the cell from far away** (1445 bytes): the heights at every 8th point of the ground lattice
  (17 x 17 points 16 m apart, int16 decimetres of local z, row 0 south), then for each of those points the
  cover as 3 bytes (the mean of the vertex colours within 8 m). The game's far ground is made of it (4c).
- **`cell.json`.** Level, bounds, per stage seconds, memory and counts (cover shares, years found, feet
  lowered), output sizes. The input digests are in the driver's manifest (section 4b).

**Measured** (one Blender 5.3 process, another Blender job of 24 GB running beside it):

| Cells | Buildings | Trees | Seconds | Peak RAM | Output |
| --- | --- | --- | --- | --- | --- |
| Pilot `C_1_2` | 135 | 59 | 1.7 | 333 MB | 1.4 MB |
| Pilot `C_1_1` | 113 | 24 | 2.2 | 340 MB | 1.5 MB |
| Pilot `C_1_0` | 67 | 114 | 1.9 | 350 MB | 1.1 MB |
| Pilot `C_0_1` | 71 | 87 | 1.5 | 350 MB | 1.0 MB |
| Sample: every 57th cell of `cells.json`, 26 city cells | 0-126, mean 28 | mean 45 | mean 0.92, max 3.4 | 450 MB after 40 cells | mean 0.9 MB |
| Sample: 14 belt cells (ground only, no cover data) | 0 | | mean 0.15 | | 0.7 MB |

Blender itself is about 300 MB of that; memory grew by 70 MB over the first cells of the sample and then stayed
level. About 0.3 s of a cell is the ground, the rest is 15 ms per building.

**Extrapolation to 2293 cells:** 1535 city cells x 0.92 s + 758 belt cells x 0.15 s = **about 25 minutes in one
process under 0.5 GB** (cross-check: 59 003 buildings x 15 ms + 2293 grounds x 0.3 s = 26 min), **about 2 GB** on
disk. No batching or parallel workers are needed at this level; the estimates of section 7 stay valid for the
levels with photos.

**Checked:** along the three shared edges of the pilot patch the heights and colours of neighbouring cells are
identical (difference 0.0), and the pictures (`cells/_check/pilot_all.png`, `pilot_seam.png`, `pilot_top.png`)
show streets and lawns running through without a gap and the buildings standing in the ground.

**Known limits of C0:**

- Cover in vertex colours has the 2 m of the lattice: kerb lines are soft and step along diagonals. The game's
  ground material (`M_GroundClean`) reads the cover from a texture; it needs a variant that reads the vertex
  colour, or the cell needs a small cover texture (512 px = 0.5 m) beside the mesh.
- The terrain is bare earth: bridges and the viaduct are missing (rule 3's cuts are not made), roads on bridges
  lie on the valley floor or the water. Rivers and the lake are the flat water surface of the terrain model.
- Shells are plain: no windows, no roof texture; buildings owned by a cell reach over its edge (as designed).
- Belt cells have no cover colours (no land survey there, section 3a). Their buildings come from
  swissBUILDINGS3D (section 4d), all in the four plaster colours of "year unknown".
- Trees are the cadastre's only (streets and parks); private gardens and woods need the LiDAR step.
- Where the route build has its ground tiles the cell's ground is cut out (above). The two grounds meet with
  the difference between swissALTI3D and the route's photo-mesh ground (up to 0.3 m), not blended.

## 4b. The driver and its manifest (implemented, 3 Dec 2026)

```
blender --background --factory-startup --python Tools/zurich/build_cells.py --              # all 2293 cells
blender --background --factory-startup --python Tools/zurich/build_cells.py -- C_1_2 --force
... -- --zone city | --near-route 600 | --limit 50 | --dry-run     (says what would be rebuilt and why)
```

One Blender process walks `cells.json` (nearest the route first) and calls `build_cell.build_cell` per cell.
`RawData/zurich/cells/manifest.json` holds per cell:

- `reads`: every feature read the build made, as (layer, box, digest of the features in the box, and the ids
  asked for when only the rest of a long building was fetched). The driver stands between `build_cell.py` and
  `cell_data.py` and notes them, so the digest covers exactly what the cell was made from. It is over geometry
  and properties (`cell_data.feature_key`), not over WFS ids or the order.
- `tiles`, `tile_digests`: the swissALTI3D tiles opened, with their SHA-256 from `terrain/tiles/index.json`.
- `source`: digest of the text of `build_cell.py`, `lod2.py`, `geo_utils.py`, `frame.py`, `cell_data.py` and of the
  three functions used from `build_street.py` (so work on the route's street does not rebuild the city).
- `owned`, `route_buildings`: the buildings whose centre lies in the cell, and those left to the route build.
- `input`: one digest over the source, the cell, the digests of the *block files* behind the reads
  (`blocks/manifest.json`) and the tiles; then `done`, `seconds`, `peak_mb`, `stats`, `outputs` (bytes).

A cell is skipped when `input` is the same and its outputs are on disk with the recorded sizes: nothing is
read. When `input` differs only because a block was fetched again, the recorded reads are made once more and
compared: a cell whose own features are the same is not rebuilt (a block is 64 cells). Reasons for a rebuild,
as logged: `new`, `outputs missing`, `scripts changed`, `terrain changed`, `features changed`,
`route buildings changed`, `route ground changed` (the route build's ground tiles over the cell, kept as
`route_ground`), `belt buildings` (the cell's swissBUILDINGS3D buildings changed, section 4d), `fresh buildings`
(what `fresh_buildings.py` says for the cell changed, section 4f), `forced`.
`--reason "belt buildings"` builds only the cells with that reason. The last runs are kept under `runs`.

**Measured, all cells:** 2293 cells in one Blender 5.3 process in **1743 s (29 minutes), peak 700 MB**, no failure
(a second Blender job, the editor build and five game captures ran beside it). 1535 city cells: mean 1.07 s,
median 0.79 s, longest 8.4 s; 758 belt cells: mean 0.13 s. **58 414 buildings** in 1148 cells (at most 223 in
one) plus the 589 left to the route build are the 59 003 of the model, each once; **81 440 trees**, every tree
of the cadastre once; 128 cells had to fetch the rest of a long building from further away. Output 1.98 GB,
the manifest 3.2 MB. Of the extrapolation in 4a the 2 GB held and the 25 minutes nearly; the 0.5 GB did not (memory
creeps from 350 to 700 MB over the run, still no reason to batch). **A second run with nothing changed: 1.5 s**
including the start of Blender, 2293 cells unchanged.

**Second full run** (after the route-ground cut, `far.bin` and the wider list of route buildings; every cell
again because `build_cell.py` changed): 2293 cells in **1744 s, peak 709 MB**, no failure; **56 856 buildings**
(59 003 less the 2147 of the route build), **78 303 trees** (81 440 less the 3137 on the route's ground),
1.95 GB written.

## 4c. C0 cells in Unreal and in the game (implemented, 3 Dec 2026)

**Import.** `Tools/import-cells.py` (commandlet, like `import-city.py`, which it does not touch; `import-city.py`
only learned not to delete `/Game/City/Cells` when it removes what left the route build):

```
UnrealEditor-Cmd.exe Trampilot.uproject -run=pythonscript -script=Tools\import-cells.py -NearRoute=2500
... -Cells=C_1_2,C_1_1     these cells          ... -CellPilot=16    the 16 nearest outside the route build
... -Materials             build the two materials again          ... -ListOnly   only write the game's files
```

- `/Game/City/Cells/<id>/SM_GR_<id>` and `SM_CB_<id>`, both Nanite; the plain materials the FBX importer makes
  are deleted. Unchanged files are skipped (`RawData/zurich/cells/imported.json`). A cell wholly under the
  route's ground has shells only (those buildings the route build does not show), or nothing.
- **`M_CellGround`** is `M_GroundClean` with the cover read from the vertex colour instead of a picture per
  tile. It uses the same code (`GROUND_CODE` is read out of `setup-graphics.py`), so asphalt, pavement, grass,
  water, autumn, snow and puddles are the route's and follow it. The vertex colour is the share of each cover
  in the 2 m round a vertex; the material steepens it, so a kerb line is about 0.7 m of blend instead of 2 m.
- **`M_CellRoof`**: the roof colour from the vertex colour, the rows of tiles of the route's roofs
  (`ROOF_TILE_CODE`) on pitched roofs, snow and rain. Walls use the route's `M_Wall_Plaster` as it is (it
  takes the building's colour from the vertex colour already).
- What the game reads, written at the end of every run:
  - `Content/Data/Cells_<route>.json`: **every cell of the city** (all 2293 of `cells.json`), one line each: its
    square in local metres, the asset paths where it is imported (`""` where not), the number of its trees,
    its place in the far ground file.
  - `Content/Data/Cells_<route>.far` (3.3 MB, Git LFS): the `far.bin` of every cell one after the other.
  - `Content/Data/Cells/<id>.json`: the trees of an imported cell (its `trees.json`).

Measured: all **601 cells within 2.5 km of the route** are imported: 68 in 354 s, the other 533 in 4472 s
(8.4 s a cell with 11 of 16 cores busy; the first 16 had taken 6-7 s each, so a long run gets slower and
the remaining 1692 cells are better imported in runs of a few hundred). 1127 assets, 542 MB (Git LFS like the
rest of `Content/City`); 487 tree files, 2.5 MB; the list 0.3 MB. The commandlet ends with an access violation
in Python's shutdown after `import-cells: done` (as `import-facades.py` sometimes does); everything is saved
by then.

**All cells imported (3 Dec 2026, later):** the other 1692 cells, and again the 156 imported ones that
`build_cells.py` had rebuilt since (belt buildings, fresh buildings): 1848 imports in ten runs of at most 200
cells (`-Cells=...`, the editor started anew for each), 20 minutes a run, **5.6 s a cell** and no slower at the
end of a run. `/Game/City/Cells` now holds all 2293 cells: 4044 meshes (2273 grounds, 1771 shells), **1.8 GB**;
1055 tree files, 5.1 MB. The far buildings need none of this (section 4e).

**Game: `UTrampilotCityCells`** (`Source/Trampilot/TrampilotCityCells.*`), a component `ATrampilotRoute` makes
when `Cells_<route>.json` is there (`-NoCells` turns it off; `SpawnCityMeshes` does not pick up
`/Game/City/Cells`). It is stretch (b) of section 6 in its simplest form: no actor per cell, only the meshes.

- **Nothing of the cells is loaded at the start.** Ten times a second the component looks where the camera and
  the tram are (and does nothing while all is shown and neither has moved 8 m). Cells nearer than `CellLoadRadius` (1500 m; `-CellRadius=`) to either are loaded in the
  background (`FStreamableManager`, at most 8 at a time, the nearest first); when a cell's meshes have arrived
  it gets its two static mesh components, two cells a tick (in the first seconds all that are ready, so the
  game starts with its surroundings). A cell further away than `CellKeepRadius` (2000 m; `-CellKeep=`) loses
  its components and its handle; the meshes go with the next garbage collection.
- **Trees.** The cell's `Data/Cells/<id>.json` is read when the cell is shown and its trees become instances
  of the route's tree meshes, the 12 kinds and their `_L` variants for trees scaled beyond 1.5, sized and turned
  like the route's trees (the turn is a hash of the place, so a tree looks the same each time). All cells share
  one instanced component per mesh (24 at most, kept out of Lumen's surface cache like the route's trees); a
  cell remembers the ids of its instances and takes them out when it goes.
- **Far ground.** Where a cell is not shown (not near, or not imported) its `far.bin` is: the terrain at 16 m
  (cells within 3 km of the track) or 32 m with the cover as colour (asphalt, paving, green and water tones;
  belt cells, which have no cover, by height like the land ring), in procedural meshes of 4 x 4 cells with
  `M_Hinterland` (so the orthophoto lies on it where there is one). Its points are points of the cells' own
  ground lattice, so shown cells and far ground meet at the same heights. When a cell is shown or removed the
  mesh of its block is made again without or with it (at most two blocks a tick, a few thousand triangles
  each). Quarters under the route build's ground tiles are left out.
- **The land ring starts outside the cells.** `BuildHinterland` keeps the ring 3 m below the lowest far ground
  of the cells in reach of each ring point, so inside the 150 km2 of the cells only cells and far ground show
  and there is no step between a patch of cells and a roughly right ring any more. Beyond the belt the ring
  rises to its modelled hills as before.
- **Cells partly under the route's ground** are shown now: their ground is cut at the route's tiles (4a), so
  the strip beside the route that still showed the land ring is filled.

**Checked** with `Tools\capture-game.ps1` (pictures in `Saved\Screenshots\Checks`; 1600 x 900, off screen,
`-Weather=clear -Season=summer -Time=14:00 -NoDrives -NoParked -NoWaiting`):

| View | Without cells (`-NoCells`) | With cells | Shown |
| --- | --- | --- | --- |
| Driving, `-TramStart=600 -ChaseCam -AutoDrive` (`cells2_drive.png`) | 52.9 a second | 52.8 | 134-141 cells, 10 000 trees |
| From 200 m above Escher-Wyss-Platz, `-TramStart=0 -ViewCam=0,0,20000,-28,-90` (`cells2_air.png`) | 71.7 | 64.3 | 136 cells, 8700 trees |
| From 900 m, `-TramStart=1500 -ViewCam=0,0,90000,-40,-90` (`cells2_air_high.png`) | | 69.3 | 134 cells, 7900 trees |

- The cells in reach are shown 4-5 s after the start (135 cells), and the list of 2293 cells costs nothing
  noticeable at the start.
- `cells2_air.png` against the earlier `cells_air.png`: the pits and the wall of the land ring round the patch
  of 16 cells are gone, the strip beside the route is filled, the city runs on to 1.5 km and the far ground
  with the hills behind it. `cells2_air_high.png` shows the edge of the loaded cells against the far ground:
  the same heights, no step; the buildings end there.
- Loading and removing while driving: `-CellRadius=300 -CellKeep=400 -AutoDrive` over 75 s
  (`cells2_unload.png`): 9 cells at the start, 14 after 270 m, then 13 as the first falls behind; no fault in
  the log.

**Open after this step:**

- ~~HLOD buildings~~ done in section 4e: every building of the city and the belt stands beyond the loaded cells
  as a prism. Far trees are still missing.
- The far ground is plainly coloured outside the orthophoto of the route (4 x 3 km); SWISSIMAGE for the whole
  area, or a cover texture per block, would make it a picture of the city.
- At the outer edge of the belt (7-9 km out) the ring comes up from under the far ground to its modelled
  hills: a trench one ring step wide, far away. The ring should take the real heights there or end.
- Route ground and C0 ground meet with up to 0.3 m of difference (swissALTI3D against the photo mesh) and
  different materials (cover picture against vertex colour); a blend over the last metres is missing.
- Shown cells and far ground meet at every 8th lattice point only: between them the far ground's straight
  edge can leave a sliver of up to a few decimetres open or doubled (the ring's colour shows through).
- Bridges are missing as listed in 4a.
- In the editor (no game running) only the far ground is built; the cells need the running game.

## 4d. Belt buildings from swissBUILDINGS3D 3.0 (implemented, 3 Dec 2026)

The city's LoD2 model ends at the border, so the 758 belt cells had ground only. They now get shells from
swisstopo's swissBUILDINGS3D 3.0, and so do the border cells of the city for what stands beyond the border.

```
python Tools/zurich/fetch_buildings3d.py            # list, measure, download, write the block files (--list, --convert)
blender --background --factory-startup --python Tools/zurich/build_cells.py -- --reason "belt buildings"
```

**Source.** swissBUILDINGS3D 3.0, (c) swisstopo, open government data (source must be named). STAC collection
`ch.swisstopo.swissbuildings3d_3_0` on data.geo.admin.ch: one item per sixteenth of a 1:25 000 map sheet
(4.375 x 3 km, e.g. `1091-13`) and release year, as file geodatabase, DWG and CityGML; LV95 with LN02 heights
(EPSG:2056 + 5728). **CityGML** was taken: zipped XML that the standard library reads as a stream (`zipfile` +
`xml.etree.iterparse`, one building in memory); the other two formats would need GDAL, which Blender's Python
does not have. Nothing was installed.

**Fetched:** the 20 tiles that reach a belt cell or a city cell on the border (1009 cells), all release 2025:
**1.13 GB** zipped (13-258 MB per tile; about ten times that as XML, which is never unpacked), under the 6 GB
limit of this step, in `RawData/zurich/buildings3d/tiles/` with `index.json` (file, year, bytes, SHA-256,
checked against the STAC item). The download took under a minute; a second run downloads nothing.

**Into the fetch blocks.** The tiles hold 89 590 buildings (55 in two tiles, on tile edges). The model is a
triangle mesh: per building a `RoofSurface`, `WallSurface` and `GroundSurface` group of triangles, about 60
roof and wall triangles per building, with `OBJEKTART`, `EGID` (on 95 % of the houses) and `GELAENDEPUNKT`;
canopies and open halls have a roof only. `fetch_buildings3d.py` writes the buildings **whose box centre lies
in a cell and outside the city's polygons** (`boundary/adm_stadtkreise_a.geojson`) to
`blocks/<block>/swissbuildings3d.geojson`, in the format of the other block files, so `cell_data.py` and the
driver's digests work unchanged: two lines per building (roofs, walls; ground surfaces are dropped), each a
MultiPolygon of triangles in centimetres, both lines with the box of the whole building (a reader gets a
building whole or not at all) and with `cell`, the one cell that owns it. 40 441 buildings inside the city and
32 604 beyond the belt are left out, also 31 underground or "invisible" ones. **16 459 buildings** (1.0 million
triangles) in 39 blocks, **141 MB**; 5 minutes for the 20 tiles. `buildings3d/index.json` lists per cell the
count and a digest of the ids; the driver compares it with the manifest (`belt buildings`).

**In `build_cell.py`.** A cell builds its LoD2 buildings as before and adds the swissBUILDINGS3D buildings it
owns to the same `CB_<id>.fbx`: same frame, slots `Wall_Plaster` and `Roof`, UVs in metres, same colour rule
(the year comes from `gwr_stzh_gebaeude`, which ends at the border, so nearly all get the four colours of
"year unknown"; roofs tile red-brown when pitched, grey when flat). Triangles down to 1 cm² are kept (the
0.05 m² limit of `lod2.faces_of`, now a parameter, would leave pinholes); a roof without walls gets both
sides, to be seen from below.

- **One cell per building:** the owner is fixed when the block files are written (box centre), not found again
  per cell, so no rounding can give a building to two cells or to none.
- **Not twice across the border:** the block layer holds only buildings whose centre is outside the city; of
  those, a building is left out when LoD2 roofs (read 192 m round the cell, as for the cell's own buildings)
  cover more than a quarter of its footprint on a 0.5 m raster: LoD2 wins. That happened for **4 buildings**.
- **Heights.** Both models are in LN02, like swissALTI3D, so the same `LN02_TO_LOCAL` applies; no shift
  between height systems is needed. Measured on 2401 buildings of 90 belt cells: roof triangles against
  swissSURFACE3D, median per building **−0.10 m** (quartiles −0.25 / +0.02); the same measure for the city's
  LoD2 model (1611 buildings of 30 cells) gives −0.08 m, so the two models agree to 2 cm. The walls of the
  swisstopo solids reach **2.8 m below** the lowest ground at their corners (quartiles 2.7-2.9; LoD2: 2.7 m),
  so the buildings stand in the ground on slopes too. `GELAENDEPUNKT` lies 0.9 m above that lowest corner (it
  is not the lowest point of the footprint) and is not used. The rule of 4a still pulls a foot down where it
  ends above the ground (56 cells have such a building), except for `Verbindungsbruecke` and `Bruecke gedeckt`
  (8 objects that hang between houses).

**Built:** `build_cells.py -- --reason "belt buildings"`: the 690 cells that own such a building (563 of the 758
belt cells, 127 city cells on the border) in **278 s, peak 517 MB**; belt cells mean 0.39 s (median 0.29, longest
1.4), 15 ms per building as for LoD2. **16 455 swisstopo buildings**: 14 655 in belt cells (at most 127 in one,
`C_20_m2`), 1800 in border cells of the city beside the 1040 LoD2 buildings of those cells; 382 of them roofs
without walls. Output of the 690 cells 591 MB (a belt cell with buildings about 1 MB). The other 195 belt
cells are fields, wood and lake. The cells built are listed in `RawData/zurich/cells/belt_buildings_cells.txt`:
they are to be imported again (`Tools/import-cells.py`; not done here).
The 1603 other cells were **not** rebuilt, although `build_cell.py` changed: their meshes would come out the
same. A run without `--reason` will build them once more (`scripts changed`, half an hour).

**Checked** in the pictures `cells/_check/C_16_14_*.png` (Wallisellen), `C_4_m27_*.png` (Kilchberg),
`C_m21_m13_*.png` (Uitikon) and `C_12_m18_*.png` (Zollikon, across the border: LoD2 inside, swisstopo outside, nothing
twice): houses stand in the ground, roofs have their overhangs and dormers.

**Limits:** no year and no use yet (the federal register `ch.bfs.gebaeude_wohnungs_register` by `EGID`, kept in
the block files, would give both); the release is of 2025, "Im Bau" (86) are blocks without a roof shape.
Buildings inside the city that the roof model lacks are the subject of section 4f.

## 4e. The far city: buildings beyond the loaded cells (implemented, 3 Dec 2026)

Beyond the 1.5-2 km of loaded cells the city was ground only. Now every building of the 2293 cells stands there
as a simple solid, whether its cell is imported or not.

```
"C:\Program Files\Blender Foundation\Blender 5.3\5.3\python\bin\python.exe" Tools/zurich/build_far.py
... C_1_2 C_16_14 --out test.far      some cells only (prints their counts)
```

**Choice.** Three ways were weighed:

- *A simplified Nanite mesh per cell* (`SM_CF_<id>`, imported): 2293 more imports at several seconds each and
  2293 more assets to keep in step, all of which would have to be loaded at once for a view from above.
- *A merged mesh per 1 km block* (imported): few draw calls, but a block cannot leave out the one cell whose full
  shells are loaded, so near the edge of the loaded cells buildings would stand twice or not at all.
- **Prisms in one small file, meshes made by the game** (taken): `build_far.py` reduces every cell's shells to
  upright prisms and writes them all into `Content/Data/CellBuildings_<route>.far` (4.6 MB, Git LFS). The game
  makes one static mesh per block of 4 x 4 cells from it. No Unreal import, no Blender, 36 s for the whole city;
  a cell that is rebuilt needs only this tool run again. The material folds away the prisms of a cell while its
  full shells are shown, so the two never overlap and nothing is rebuilt while driving.

**`Tools/zurich/build_far.py`** (plain Python with numpy, 6 processes, 36 s for all cells). It reads
`CB_<id>.fbx` itself (a 60-line reader of binary FBX: vertices, triangles, slot and colour per triangle), so the
far city is made of exactly what the cell shows near by, with the same colours, the buildings left to the route
build left out, belt buildings included.

- **Building by building.** The shells are written one building after the other, each with one wall and one
  roof colour: a change of either starts the next. Neighbours of the same colours stay together (they are found
  apart again as separate outlines if they do not touch).
- **Height picture.** The roof triangles of a building are drawn into a picture of 0.5 m (highest roof per pixel).
- **Levels.** Where the sorted heights have a gap of 2.5 m the building has levels (a tower on a hall, a
  high-rise on its base, a church and its steeple): each level is a prism of its own, standing in the one below
  (the lower prism runs on under it, so nothing is open). A level that spans more than 7 m (a steep church roof,
  a spire) is cut into steps. The pitched roof of a house is one prism up to its mean height. Levels under
  4 m² join the one below.
- **Outline.** The edge of each level is followed along the pixel edges and straightened with Douglas-Peucker
  at 1 m on the *middles* of the pixel edges (the corners of a slanting wall step in and out by more than a
  pixel and survive any tolerance below 0.75 m; the middles lie within half a pixel of the wall). 1 m is half a
  pixel of a 1600 px picture at 1.5 km, the nearest a far building is ever seen. Light wells under 30 m² are
  closed; courtyards are kept (the outline runs in and out through a slit: 812 of them). Prisms under 10 m² on
  the ground (6 m² on another prism) are dropped.
- **Foot and colours.** The foot is the lowest wall point of the shells within the prism's box (the walls reach
  2-3 m into the ground); a roof with no wall under it is a slab of 0.4 m (340 canopies). The top has the
  building's roof colour, the sides its wall colour.

| | Shells (`CB_*.fbx`) | Far |
| --- | --- | --- |
| Buildings | 73 112 | 90 824 prisms in 1762 cells |
| Triangles | 5 738 863 | **1 548 231** (27 %), 17 per prism |
| Vertices in the game | | 2 883 135 (every wall has its own four, for flat shading) |
| On disk | 1.2 GB of FBX | 4.6 MB |

At 0.35 m of straightening the same city is 3.58 million triangles; at 1 m a house keeps its L or U shape and
loses the bays (compared from above in a drawing of the outlines, cell `C_1_2`).

**File.** Little endian: `TPFB`, version 1, number of cells, 0; per cell `int16 ix, iy` (its place in the 256 m
grid of the game's frame), `uint32` offset, `uint32` prisms; then per prism `uint8 n`, `uint8` flags (1 slab, 2
stands on another prism), `int16` foot and top (decimetres, local z), wall and roof colour (3 sRGB bytes each),
`n` x `int16 x, y` (decimetres from the cell's south-west corner, anticlockwise), `(n - 2) x 3` bytes: the
triangles of the top (ear clipping is done here, not in the game). `RawData/zurich/cells/far_buildings.json` has
the counts per cell.

**In the game** (`UTrampilotCityCells`; `-NoFarCity` leaves it out, `-FarCityShadows` lets the prisms cast shadows):

- The file is read at the start (its table gives each cell its prisms). In the first ticks the blocks of
  4 x 4 cells get their mesh, the nearest first: a `FMeshDescription` of the prisms (top with the roof colour and
  the normal up; each wall four corners with its own normal, the wall colour at the top and 45 % of it at the
  foot, which stands for the sky that the streets do not see) built with `UStaticMesh::BuildFromMeshDescriptions`
  (fast build: straight into the render buffers, no derived data, no collision, no ray tracing). One static
  mesh component per block, no shadows, not in Lumen's scene.
- **A cell's prisms go when its shells come.** The alpha of the vertex colour is the cell's number in its block
  (0..15); the component's custom primitive data 0 is a bit per cell. `M_CellFar` (built by
  `Tools/import-cells.py`, like the other two cell materials) moves every vertex of a cell whose bit is set to
  one point (world position offset), so its triangles have no area and are not drawn. Showing or removing a
  cell sets one float; no mesh is made again. Cells that are not imported keep their prisms at any distance.
- `M_CellFar`: the vertex colour as base colour, snow on the tops, darker when wet, like `M_CellRoof`.

**Measured** (`Tools\capture-game.ps1`, 1600 x 900 off screen, clear summer day 14:00, mean of the last 10 s; one
run each, and two runs of the same view differ by 1-2 frames):

| View | `-NoFarCity` | Far city | Cost |
| --- | --- | --- | --- |
| From the hill above Bucheggplatz, `-TramStart=4400 -ViewCam=0,0,3000,-8,-150` (`far1_hill.png`, `far1_hill_off.png`) | 56.2 a second | 52.8 | 6 % |
| From 1500 m above, `-TramStart=2000 -ViewCam=0,0,150000,-25,-90` (`far1_air.png`, `far1_air_off.png`) | 79.7 | 74.2 | 7 % |
| Driving, `-TramStart=600 -ChaseCam -AutoDrive` (`far1_drive.png`, `far1_drive_off.png`) | 53.9 | 52.7 | 2 % |

Without any cells (`-NoCells`: the route build and the land ring only) the hill view runs at 57.5 a second
(`far1_hill_nocells.png`); cells, trees, far ground and far city together cost 8 % there. With all 2293 cells
imported the numbers are the same (hill 52.8, from above 74.9: `far3_hill.png`, `far3_air.png`).

- 163 blocks, 1 546 928 triangles, 2 880 755 vertices, made in **1.2-1.5 s within the first 1.6 s** of the game (6
  ticks), before the first cells have loaded. Memory by the vertex layout (position, packed normal and tangent,
  one half-float UV, colour: 28 bytes) and 32-bit indices: about 80 MB of vertices and 19 MB of indices on the
  graphics card, nothing kept in main memory (the 4.6 MB of the file are freed when the last block is made). Not
  measured in the game.
- From the hill the city now runs on to the lake and the foot of the Uetliberg, with the high-rises standing out
  of the roofs; from above the red roofs of the districts and the belt's villages stand on the
  far ground, and the edge of the loaded cells is no longer to be seen in the roofs (it still is in the ground:
  the far ground is plainly coloured, the cells' ground has streets).
- The far roofs are flat tops in the roof colour, fully in the sun. Looking towards the sun the near pitched
  roofs show their shaded side and the far ones are brighter (`far1_hill.png`); from above there is no difference.

**Limits.**

- No shadows from the far buildings (`-FarCityShadows` turns them on; its cost was not measured, and a material
  with world position offset may keep the shadow pages from being cached), no windows, no roof shapes.
- No far trees: woods and parks are the green of the far ground only.
- A change from prisms to shells at 1.5-2 km is a change of shape of a few pixels; it was not seen in the
  captures, but no film of a drive was looked at.
- After `build_cells.py` has rebuilt cells, `build_far.py` must be run again (20-40 s); it has no stamps and
  always makes all cells.
- The route build's own buildings (within 230 m of the track) are in no cell and so have no prisms; they are
  always shown in full.


## 4f. The roof model against the survey: fresh and demolished buildings (implemented, 3 Dec 2026)

Found by a like-for-like check at Stampfenbachstrasse 48: a cantonal office block (EGID 302066556, 1061 m²,
eight floors, finished 12/2025) is in the land survey and in the register, but the city's LoD2 roof model has
nothing there, and the game showed the bare ground. The roof model is older than both. The survey
(`av_bo_boflaeche_a`, dated 2026) is the arbiter; `Tools/zurich/fresh_buildings.py` is shared by the route
build and the cells.

```
python Tools/zurich/fresh_buildings.py            # the whole city from the blocks -> RawData/zurich/fresh/ (12 minutes)
python Tools/zurich/fresh_buildings.py --route    # what the route's layers give (nothing written); --no-b3d
blender --background --factory-startup --python Tools/zurich/build_cells.py -- --reason "fresh buildings"
powershell -File Tools/build-real-city.ps1 -Facades                                 # the route
```

**Rules** (area tests on a 0.5 m raster):

- **Fresh:** a survey building polygon (`art_txt` "Gebaeude...", status real, not underground) of 12 m² or more
  with less than 25 % of its area under LoD2 roof or ground surfaces. It becomes a block with a flat roof on the
  polygon, holes kept, outline points within 12 cm of a straight line dropped (a wall per kink; a curved front
  becomes facets wide enough for a window). Height = floors of the register (`gastw`) x 3.1 m + 0.6 m, at
  least 3 m; without floors the register's volume over its area, an outbuilding 3 m. The roof stands that high
  over the lowest ground along the outline, the walls reach 2.8 m below it, as the LoD2 shells do. Id
  `s<egid>`, or `s<survey objid>` without an EGID or where several polygons share one. Year and use come from
  the register through the EGID.
- **Demolished:** a LoD2 building whose register entry has a year of demolition (`gabbj`) **and** under whose
  footprint the survey shows a building on less than half. A replaced house often keeps its footprint: then the
  survey still shows a building and the LoD2 shape stays (256 of the 618 buildings with a demolition year).
- **swissBUILDINGS3D:** where swisstopo's model (release 2025; the tiles of section 4d, read once more for the
  buildings inside the city) has a finished building that covers at least half of the survey polygon with at
  least half of its own footprint, the cells take its shape (a real roof) instead of the block. "Im Bau"
  objects are not taken: they are the building site of the flight day, often a slab 3 m high where the
  register has five floors (41 of them); roofs without walls neither.

**City-wide** (`RawData/zurich/fresh/index.json`, 0.3 MB, and `swissbuildings3d.json`, the shapes): **200 fresh
buildings** in 117 cells (139 houses, 33 outbuildings, 16 offices; 141 over 150 m², 112 built 2025 or 2026, all
with an EGID and floors on record but one), **87 of them in swisstopo's shape** (75 houses, 7 tower blocks; the
three towers of 2020 are 9-11 m taller there than floors x 3.1 m gives), and
**362 demolished** (253 with the year 2026, 92 with 2025). Ten of the twenty swisstopo tiles reach a fresh
building; the two tiles of the inner city (1091-23, 1091-33) were never downloaded (section 4d fetched only what
reaches the border), so the fresh buildings there, the route's among them, are blocks.

**Cells.** `build_cell.py` leaves out the demolished buildings it owns and adds the fresh ones of
`index.json` whose centre lies in the cell to `CB_<id>.fbx`, coloured like the others (plaster by year, flat
roof grey). A fresh building the route build has built (`"fresh": {"added"}` in `Facades_<route>.json`) is left
to it. The manifest keeps a digest of all that per cell (`fresh`), and the driver has the rebuild reason
`fresh buildings`. Run: **220 cells in 327 s**, 193 fresh buildings built (87 swisstopo shapes, 106 blocks),
7 left to the route, 360 demolished buildings gone (the other two were the route's). The 220 cells are listed in
`RawData/zurich/cells/fresh_buildings_cells.txt`: to be imported again (`Tools/import-cells.py -Cells=...`; not
done here).

**Route.** `build_facades.py` runs the same test on `RawData/zurich/city`. The photo atlases were baked with the
roof model's buildings, so their layout stays untouched: a demolished building only loses its walls, its
description and its place in the shell; a fresh one is laid out apart and joins the `CB_` shell of its 80 m
group (the nearest group, should its own not exist). On the route a fresh building is always the block, since
whole walls can carry windows and a triangle mesh cannot. It is described by the rules like a house the flight
did not show (style by year, floors of the register, windows by rule, shop fronts on a street), in the plaster
of its time from the palette of the cells, no brighter than the lightest measured houses. Its roof has no photo:
slot `Roof`, which `import-city.py` gives `M_CellRoof`. Within 230 m of the track: **7 added** (Stampfenbachstrasse
48; an office hall of 1667 m², 2025, with its outbuilding; two blocks of flats, 2024 and 2025; two small
transport buildings), **2 left out**. The route's layers hold 21 fresh and 34 demolished buildings in all; the
others stand outside the range and are the cells'.

**Checked:** `Saved/Compare/stampfenbachstrasse_48.png` (`compare_views.py --run --only stampfenbachstrasse_48`):
the slope left of the corner house is now a building with shop windows and rows of windows.

**Limits:** a block is a guess (flat roof, one height, no setbacks); the ground photo and the route's ground
under a fresh building are those of the flight (the route's ground still has the ramp of the building site
inside the block); street furniture, parked cars and garden trees of the route build were placed before and are
not checked against the new blocks; a LoD2 building that is gone without a demolition year in the register
stays; with the two inner-city swisstopo tiles more of the blocks would get a real roof.

## 4g. Canopies, bridges and the survey's small objects (implemented, 3 Dec 2026)

**Canopies.** The roof model draws a shelter roof (art_txt `Unterstand`) as a slab about a metre thick, 2-7 m up,
without posts. `build_cell.py` pulls the foot of every building's walls down to the lowest ground along them, and
so stood every canopy on a wedge of wall reaching from the slab down to the street (found at the Schaffhauserplatz
stop in a like-for-like render). A building whose foot floats 1.5 m or more above all the ground along its walls
and that is a shelter, or no taller than 2.5 m (`CANOPY_SPAN`), keeps its height and is drawn from both sides. The
model's shelters within 14 m of a stop shelter the game draws (`Street_<route>.json`) are left out, as
`build_facades.py` does for the route. 3119 of the city's 3952 shelters float; their 863 cells were rebuilt.

**Bridges** (`Tools/zurich/cell_bridges.py`). The cells' ground is the bare ground and the roof model has no
bridges, so the Limmat and Sihl bridges, overpasses and footbridges were missing. The land survey's single objects
(`av_ei_flaechenelement_a`, `Bruecke_Passerelle`) give each deck's outline. Its top runs straight along the long
axis (first principal axis of the outline) from the median ground of the outline's first tenth to that of its
last tenth, lifted where that would put it less than 0.4 m over the ground under it. Deck 1 m thick, 1 m parapets
along the long sides, asphalt on top, concrete edges. Bridges whose middle lies on the route build's ground are
left to it. Münsterbrücke (C_4_m8): 690 m2, deck 4.8 m over the river.

**Walls, fountains, landing stages** (`cell_bridges.objects_of`), same layer: `Mauer.Mauer` as solids 0.9 m over
the higher ground along the outline (garden and retaining walls alike: the survey gives no height), `Brunnen` as
0.7 m stone basins with water-coloured tops, `Landungssteg` as 0.5 m timber slabs at quay level.

All of these enter `build_buildings` after `cell_buildings()`, as pseudo-buildings with `properties["source"] =
"bridge"`: they are not pulled down to the ground, get their own colours, and are not measured from the photo mesh.

## 4h. Real wall and roof colours from the photo mesh (implemented, 3 Dec 2026)

Until now a cell's walls took a plaster colour from a palette by the year of construction, and its roofs tile
red, sheet grey or gravel grey by their pitch: every quarter looked the same, and the roofs far too orange. Now
each building carries **its own wall colour and its own roof colour, measured on the city's photo-textured 3D
mesh**. Only the colour is taken. No photo is shown on any building: the shells keep their clean tiling
materials and the one vertex colour per building that those materials already read.

```
python Tools/zurich/fetch_ortho.py --city                                               # the second witness, 182 km squares
blender --background --factory-startup --python Tools/zurich/measure_colours.py -- --slice 0/8   # ... 7/8, side by side
blender --background --factory-startup --python Tools/zurich/measure_colours.py -- --route-buildings
python Tools/zurich/colour_table.py                                                     # -> RawData/zurich/colours/
blender --background --factory-startup --python Tools/zurich/build_cells.py -- --reason colours
```

**The mesh** ("3D-Mesh 2025 Stadt Zürich", CC0, 37.9 GB) lies as one ZIP in `RawData/zurich/mesh_full/` and is
never unpacked. `Tools/zurich/mesh_tiles.py` (numpy only, no bpy: the b3dm reader moved out of `build_city.py`'s
way of doing it) reads single tiles out of it with `zipfile`, decodes their JPEG with OpenImageIO and keeps a
list of the 295 937 leaf tiles (level 14, about 19 m square, 7 cm per texel) with their boxes in local metres
(`index_14.json`, 31 s to make).

**Measuring** (`measure_colours.py`; in Blender only because it asks `build_cell.cell_buildings` for the cell's
buildings, so both mean the same buildings). Per cell:

- The model's roofs are drawn into a 0.5 m raster: which roof face lies over each point, and how high.
- A mesh triangle is a roof sample when it faces up, lies over a roof face and within 1.2 m of its plane; a wall
  sample when it is upright, within 0.7 m of a wall's plane, between the wall's ends and facing the way the
  wall does. Its texture is read at one random point per 0.06 m², at most 12.
- The samples of a building are sorted by the direction their face looks (24 directions for walls; flat, and
  12 directions in two pitches for roofs), because the light differs by direction. On walls the plants (green)
  and the ground floor of a tall house are left out and the colours are sorted into three kinds as
  `build_facades.py` does (wall, glass, trim or shadow): the median of the largest is the wall. On roofs the
  plain median of the slope is kept as well, and that is what is used: against the orthophoto it is the
  steadier of the two (hue agrees for 89 % against 77 %).
- Also read, as a second witness: swisstopo's orthophoto (SWISSIMAGE through the WMS, 0.5 m) over each roof, a
  metre inside its edge.

All 2293 cells in 6 minutes with eight processes (236 million texture samples from 140 000 tile reads; a
process keeps the last 260 tiles decoded, and neighbouring cells are measured one after the other). Raw result:
`colours/raw/<cell>.json`, the colours as photographed.

**The light** (`colour_table.py`). The mesh was flown at several hours and probably on several days: by the
walls' brightness the sun stands anywhere from south-east to west (three zones can be told apart on a map of
the fits), a sunlit wall is between 1.9 and 6 times as bright as a shaded one, and the textures are hard: the
shaded side of a house shows about a fifth of what its sunlit side shows, and anything between a twentieth
and a half from street to street. So:

- The light is fitted **per km square** (alone where it has 600 wall directions, else with its neighbours):
  brightness of a wall = ambient + sun x cos(angle to the sun), the fit of `build_facades.fit_light`.
- **A typical sunlit wall is as bright and has the same tint in every square**, and both are the route
  build's: the buildings both builds measured (2122) give the brightness (0.54 linear) and the tint. Left as
  photographed, 45 % of the sunlit walls came out bluish.
- **A wall's colour is read from its sunlit sides** wherever there are any (29 212 buildings), leaning to the
  brighter ones, since cast shadow only darkens. A side that faces the sun but is no brighter than the shaded
  sides of its own house lies in the shadow of the house across the street and does not count. A house seen in
  the shade only (15 246) gets its colour through the typical shade of its square, kept within a plaster's
  brightness, its tint halved, and counts for less. Bluish walls become a warm off-white and burnt-out white
  ones a light paint, as in `build_facades.py`.
- **Roofs** are divided by the light on their own slope: the sun's azimuth from the walls, its height from the
  pitched roofs round the square. Their exposure is set the same way as the walls': a typical pitched roof is
  as bright in every square (0.10 linear, the value the walls' exposure gives along the route). They keep the
  photographed tint: balanced like the walls they agree less with the orthophoto (77 % against 86 % in hue),
  so the walls' blue is sky light on upright faces and not the camera's.
- **Roofs the mesh did not show** take the orthophoto's colour, brought to the mesh roofs' exposure and tint
  (factor 0.86, 0.81, 0.73 from 42 629 roofs both show). That is the belt above all: the mesh ends at the city
  border.

**Confidence**, 0..1 per building and part: how much surface was seen (40 m² of sunlit wall, or 60 % of the
roof, for full marks), how clearly one kind of surface stood out, times 0.6 for a wall seen in the shade only;
0.3 for a roof from the orthophoto. Below 0.25 `build_cell.py` keeps the old palette.

| Of the cells' 73 118 buildings | Walls | Roofs |
| --- | --- | --- |
| confidence 0.75-1 | 24 015 | 48 509 |
| 0.5-0.75 | 14 175 | 3 000 |
| 0.25-0.5 | 6 380 | 16 352 (14 876 of them from the orthophoto) |
| below 0.25: palette | 5 288 | 1 641 |
| nothing seen: palette | 23 260 | 3 616 |
| **real colour** | **44 570** | **67 861** |

Of the 58 463 buildings in city cells, 76 % have a measured wall and 90 % a roof measured on the mesh; the
14 655 belt buildings have none from the mesh (86 at its rim), their roofs come from the orthophoto and their
walls stay with the palette. The measured city is paler and browner than the palette was: the median wall is
(0.61, 0.55, 0.44) linear, the median roof (0.12, 0.10, 0.07), a weathered brown instead of the palette's orange.

**Second witnesses** (`colours/report.json`; hue compared as `build_facades.py` compares a colour with a
mapper's: both at brightness 1, distance below 0.22 agrees):

| Witness | Compared | Hue agrees | Brightness |
| --- | --- | --- | --- |
| Orthophoto over the roofs, all | 43 927 | 86 % | correlation 0.48, 58 % within 1.5 x |
| ... flat roofs | 14 841 | 90 % | 0.60, 69 % |
| ... pitched roofs (the orthophoto still has its sun and shade sides) | 29 086 | 84 % | 0.39, 53 % |
| Flat roofs as both photographed them, exposure matched per square | 14 712 | 89 % | 0.62, 73 % |
| The route build's walls (`Facades_<route>.json`, same mesh, other reading) | 2 042 | 95 % | 0.28, 70 % |
| OpenStreetMap `building:colour` | 29 | 76 % | - |
| OpenStreetMap `roof:colour` | 10 | 80 % | - |

The fourth line is the test of the measuring itself (the right texture under the right roof) and the ceiling
for the others: two photographs of the same roof from different flights do not agree better than that. The
finished roof colours come close to it, which says the light per square is taken out about right. The walls'
brightness agrees poorly with the route build's (0.28): that build lifts every plaster it measured dark to a
plaster's brightness, this one believes a sunlit dark wall. `colours/disagree.json` lists the 2995 buildings
where a witness contradicts the colour (hue distance above 0.40, or brightness off by more than 4 x): 2922
roofs against the orthophoto, many of them planted roofs that are green in the mesh's summer and grey in the
orthophoto's spring, 70 walls against the route build, 3 against a mapper.

**In the cells.** `build_cell.measured_colour(id, "wall" | "roof")` returns the table's colour (sRGB, as the
vertex colours are) or nothing; the palette pick stays as the fallback. The driver's manifest got `shown` (the
buildings a cell shows) and `colours` (a digest of their table entries); a cell whose digest differs is rebuilt
with the reason `colours`, and `cells/colours_cells.txt` lists the cells with measured colours for the import.
`build_far.py` reads the shells' vertex colours, so the far city follows.

**Limits.**

- One colour per building: a house with a painted front and a bare yard side, or a roof half tile, half
  terrace, gets the colour of the larger or the better-lit part.
- Walls seen in the shade only (a third of the measured ones) are the weak ones: brightness within a factor of
  two at best, tint halved. North-facing terraces and narrow streets fall here.
- The light is one fit per km square. Where two flights meet inside a square, both halves are a little off;
  the flights' borders are not known and could be found from the tiles' own statistics.
- Glass and dark cladding come out as dark plaster of their measured colour: the cells have one wall material.
- The belt's walls keep the four colours of "year unknown"; its roofs carry the orthophoto's light.
- The orthophoto is laid over the ground model, not the roofs: a tall building's roof lies a few metres off in
  it, which costs agreement and, for the belt's roofs, lets a neighbour's colour in.
- OpenStreetMap was only read where it lay on disk (the route's section): 39 tagged buildings are no test of a
  city. An extract of the whole city would give a few hundred.

## 4i. Windows on the plain walls (implemented, 3 Dec 2026)

The cells' LoD2 walls were blank plaster. Rebuilding every facade from measured features (as the route build does)
needs the photo mesh per wall; until then the windows are drawn by the wall material from a grid that the cell build
writes per wall, all from open data:

| What | Where it comes from | Carried as |
| --- | --- | --- |
| Window pitch along the wall, window width, ground floor height | building year (register gbauj): before 1919 2.6 m, 1919-45 2.4 m, 1946-75 2.3 m, after 1975 2.0 m | style code 1-5 |
| Floor height | register floors (gastw), which count cellar and attic too (Tools/zurich/qc_floors.py: of 50 000 buildings the roof model fits only so): upper floors under the eave = gastw less 1, 2 or 3, whichever gives a storey nearest 2.9 m (2.5-4.5 m); a house's ground floor = storey + 0.3 m; else the style's | UV2.y, ground floor in UV2.x's fraction |
| Rows of windows | as many as fit under the wall's eave (its lowest top corner), so no gable or roof edge cuts a window | alpha bits 3-7 |
| Shopfront ground floor | register gkat 1030/1040 (housing with other use), gklas 1230/1231/1211 (shops, restaurants, hotels) | UV2.y + 10 |
| No windows | sheds, halls, farm and industrial buildings, canopies, bridges, survey walls, anything under 4 m | code 0 |

UV1 "Facade" = (pitches from the start of the window columns, floors above the ground floor), both straight across
the wall so they interpolate; UV2 "FacadeSize" = (columns, floor height); vertex alpha = (code + 8 x rows) / 255.
M_CellWall (Tools/import-cells.py, rebuilt alone with -WallMaterial -ListOnly) draws frames, sills, reveals, curtains
and half-drawn blinds, folding shutters (green, brown, grey) on houses before 1946, shop windows nearly the whole
pitch, and fades all of it to its average where a window is smaller than a pixel. The plaster detail tiles in world
space.

Two Unreal defaults broke the grid and are now turned off per cell mesh in import_mesh: generated lightmap UVs
(written into UV channel 1, over the grid) and half-precision UVs.

Open: balconies, bay windows and dormer windows (need the photo mesh's depth); church and hall windows; doors.

## 4j. Garden, courtyard and forest trees (implemented, 3 Dec 2026)

The tree cadastre lists the city's own trees only (streets, parks, schools). Tools/zurich/cell_trees.py adds the
others from the laser scan: a top is the highest point of swissSURFACE3D less swissALTI3D within 2.75 m, at least
4 m high; it must lie off the survey's buildings and water (city) or the swissBUILDINGS3D roofs (belt) and the
bridges, sit in rough canopy (leaves, not a roof plane), have canopy round at least half the ring 1.5 m round it
(a crown, not a mast), and be more than 5 m from a cadastre tree and off the route build's ground. Height = the
top; crown = the widest ring still half covered over 55 % of the height; a sharp top is a conifer; other kinds
follow the nearby cadastre trees, in forests a broadleaf mix. The national orthophoto was tried as a second witness
(green crowns) and rejected: Zürich's flight is leaf-off. The trees are appended to each cell's trees.json, so run
it after build_cells.py and before import-cells.py.

## 5. Outputs

```
RawData/zurich/cells.json                     the grid (city_cells.py)
RawData/zurich/manifest.json                  state of every cell (written by the driver)
RawData/zurich/blocks/B_<bx>_<by>/<layer>.geojson, osm.json      fetched inputs
RawData/zurich/cells/<id>/
    cell.json                                 the cell's manifest entry (below)
    GR_<id>_<q>.fbx, .jpg                     ground, q = 0..3 (the four 128 m tiles)
    CB_<id>_<g>.fbx, .jpg                     building shells and roof photo, g = 00..33 (64 m group)
    _atlas/CB_<id>_<g>.npz                    wall images for the facade stage (float16; deleted after it)
    ground.npz                                heights and cover of the cell, 0.5 m
    _check/*.png                              facade check sheets
Content/Data/Cells/<id>.json                  what the game reads: facades, street, traffic, pavement of the cell
Content/City/Cells/<id>/                      imported meshes and textures
```

One JSON per cell for the game (sections `facades`, `street`, `traffic`, `pavement`, `meshes`) rather than four
files: a cell is loaded and dropped as a whole. At today's density that is about 1.2 MB per cell.

**Manifest.** `cell.json`, and the same record under the cell's id in `manifest.json`:

```json
{"id": "C_0_0", "level": "A", "zone": "city", "bounds": [2682250, 1249050, 2682506, 1249306],
 "stages": {
   "ground":  {"input": "9f2c…", "done": "2026-12-05T21:14:03", "seconds": 41, "peak_mb": 3350},
   "shells":  {"input": "…", "done": "…", "seconds": 62, "peak_mb": 4810},
   "facades": {"input": "…", "done": "…", "seconds": 33, "peak_mb": 1420},
   "street":  {"input": "…", "done": "…", "seconds": 4,  "peak_mb": 310},
   "import":  {"input": "…", "done": "…"}},
 "outputs": {"GR_C_0_0_0.fbx": {"bytes": 81234, "sha": "…"}},
 "stats": {"buildings": 41, "walls": 318, "facade_parts": 1790, "trees": 96, "lamps": 22}}
```

**Incremental rebuilds.** Each stage has an input digest (SHA-256) over: the cell's bounds and level; the
digests of the features in reach, per layer the stage reads; the list of photo-mesh tiles (path and size) and
raster tiles in reach; the stage's parameters; the source text of the stage's scripts (so a change to
`build_facades.py` reruns the facade stage everywhere, and nothing else, like `-Facades` today); the digests of
the earlier stages it depends on; and the recipes and overrides (`Landmarks_*`, `Facades_*.overrides`) of
buildings in the cell. A stage whose digest equals the recorded one and whose outputs exist is skipped.
`build_cells.py --cells C_0_0,C_1_0`, `--near-route 300`, `--kreis 5`, `--level A`, `--all`, `--force <stage>`,
`--dry-run` (prints what would be rebuilt and why).

## 6. Loading in the game

Two ways:

- **(a) World Partition, baked actors.** One actor per cell is saved into a World Partition level (one file
  per actor); Unreal streams cells round the camera and shows HLODs beyond.
- **(b) Own streaming of per-cell JSON.** The game keeps building everything at run time and a home-made
  streamer creates and destroys cells by distance.

**Recommendation: (a), reached through a short stretch of (b) with the same code.**

Reasons for World Partition as the target:

1. **The far city.** From Bucheggplatz, the Uetliberg or the lake, most of the city is in view. That needs
   HLODs (merged, simplified proxies per cell). World Partition builds and streams them; with (b) that whole
   system would have to be written by hand.
2. **Hitches.** Creating a cell at run time means parsing JSON and registering tens of instanced components
   on the game thread while the tram drives. Baked cells are loaded asynchronously by the engine with their
   meshes and textures.
3. **Start-up and memory.** Only the cells round the camera are in memory; the game starts in the time of
   nine cells, whatever the size of the city.
4. **The twin is an asset.** With baked cells the city can be opened, flown through and checked in the
   editor, which the like-for-like QC and any later use of the twin outside the game need.
5. **Engine features that expect placed actors:** PCG per cell (blueprint section 4), Lumen and Nanite
   streaming, navigation, later data layers (seasons, night).

How, keeping the JSON as the source of truth and the present C++:

- A new actor class `ATrampilotCityCell` takes over what `ATrampilotRoute::SpawnCityMeshes`, `BuildFacades`
  and the static part of `BuildRealStreet` do, for **one cell** from `Content/Data/Cells/<id>.json`: ground
  and shell meshes, one instanced static mesh component per facade part, trees, lamps, furniture.
- **Stretch (b), first** (exists for the C0 meshes and trees as `UTrampilotCityCells`, section 4c; the per-cell
  facades and street furniture are still to come)**:** `ATrampilotRoute` spawns the cell actors within reach
  of the tram at run time and removes them behind it (`-LiveCells`). No baking, quick to iterate, and it proves the per-cell data and the
  seams. It stays as the development mode after the bake exists.
- **Bake:** a commandlet script `Tools/bake-cells.py` opens the World Partition level, and for every cell whose
  `import` digest changed spawns or replaces its `ATrampilotCityCell`, calls the same build function in the
  editor so the components are saved with the actor, marks it spatially loaded, and saves that actor's file
  only. Then the HLOD builder runs for the changed cells.
- **Stays at run time**, fed by the cells that are loaded: tram, route, overhead wire logic, traffic and
  signals (SUMO), people, weather, night lights.
- **Coordinates:** one origin for the whole city. The area reaches about 9.5 km from it; Unreal 5 works in
  double precision, so no rebasing is needed.
- **Generated content leaves Git.** At city scale `Content/City/Cells` is 15-25 GB in tens of thousands of
  files: it is build output and should be ignored like `RawData`, rebuilt by the pipeline (the corridor's
  present `Content/City` can stay until the cells replace it).

## 7. Estimates

All from the measured corridor (35 cell equivalents); to be replaced by measurements from the pilot (step 4 below).
Level C0 is measured (section 4a): about 25 minutes and 2 GB for all 2293 cells.

**Build time.** 80 min for 35 dense inner-city cells is **2.3 min per cell** at level A. The ground alone took
363 s for 39 tiles in the last ground-only run, about 40-60 s per cell including loading.

| | Cells | Per cell | One worker | Three workers |
| --- | --- | --- | --- | --- |
| Built-up city cells (about two thirds) | ~1000 | 2.3 min | 38 h | |
| Forest, lake, fields in the city | ~535 | 0.8 min | 7 h | |
| Belt, level C | 758 | 0.5 min | 6 h | |
| **Blender total** | 2293 | | **~50 h** (upper bound 65 h) | **~17-22 h** |

The Unreal import and the bake per cell are not measured yet. An incremental rebuild of one cell is 1-3 minutes
plus its import; a facade-code change reruns only the facade stage: 20 min / 35 = 0.6 min per cell, about 10 h
for the city on one worker, 3-4 h on three.

**Disk** (168 GB free on C: today).

| Item | Basis | Size |
| --- | --- | --- |
| Photo mesh archive | published size | 35 GB |
| WFS layers | measured: 52 blocks, 25 layers | 1.4 GB |
| swissALTI3D + swissSURFACE3D GeoTIFFs | measured: 184 tiles each | 5.5 GB |
| swissBUILDINGS3D 3.0 CityGML | measured: 20 tiles, plus 141 MB in the blocks | 1.3 GB |
| SWISSIMAGE 10 cm for the belt | ~80 tiles; size per tile to be measured | ~5-10 GB |
| `RawData/zurich/cells` | 579 MB / 2.26 km² = 256 MB/km²; built-up ~65 km², belt lighter | ~18-25 GB (wall atlases deleted after the facade stage) |
| `Content/City/Cells` | 562 MB / 2.26 km² = 249 MB/km² | ~15-25 GB |
| `Content/Data/Cells` | 41 MB / 35 cells | ~2 GB |
| HLODs, derived data cache | not measured | allow 15 GB |
| **Total** | | **~100-120 GB** |

That fits, but not with much room: the wall atlases must not be kept, and the 35 GB archive can be deleted
once every city cell has passed the `shells` stage (kept if facades are to be re-measured).

**Objects.** Today 371 building groups and 138 ground tiles for 35 cells; the city will have on the order of
15 000-20 000 meshes with textures and a few million facade part instances, which is why instances must live
in per-cell components and why the far city must be HLOD.

## 8. Order of implementation

1. **Cell grid** — done: `Tools/zurich/city_cells.py`, 2293 cells.
2. **Inputs by block and by cell** — open data done (section 3a): `fetch_city.py --blocks` (all 52 blocks,
   1.38 GB), `fetch_terrain.py --tiles` (368 GeoTIFFs, 5.45 GB), the per-cell reader `cell_data.py`. Open: the
   raster window reader per cell, OSM per block, the belt's sources, and the mesh tile table; the 35 GB archive
   waits for the owner's go-ahead.
   **Level C0 without the photo mesh — done (section 4a):** `build_cell.py` builds ground, plain LoD2 shells and
   the tree list of a cell from the open data; pilot of 4 neighbouring cells and a sample of 40 measured (about
   1 s and under 0.5 GB per cell, 25 minutes for all 2293).
   **Driver, import and game for C0 — done (sections 4b, 4c):** `build_cells.py` with the manifest and input
   digests, run over all 2293 cells; `Tools/import-cells.py` with `M_CellGround` and `M_CellRoof`; 16 test cells
   in `/Game/City/Cells`, placed by `ATrampilotRoute` round the route build.
   **Streaming, trees, far ground — done (section 4c):** `UTrampilotCityCells` loads the cells round the camera
   (1.5 km, kept to 2 km) with their trees and shows a far ground of all 2293 cells elsewhere; the 601 cells
   within 2.5 km of the route are imported; cells are cut at the route build's ground tiles.
   **Far city — done (section 4e):** `build_far.py` turns every cell's shells into prisms (1.55 million
   triangles for 73 000 buildings, one 4.6 MB file); `UTrampilotCityCells` shows them beyond the loaded cells in
   163 meshes at 2-7 % of the frame rate. **All 2293 cells are imported** (4044 meshes, 1.8 GB).
3. **Cell-aware builders, no change in results:** give `build_city.py` and `build_facades.py` a cell argument
   (bounds + margin, ownership rule, 64 m groups, fixed datum, terrain from the city-wide function), and write
   extend `build_cells.py` (manifest and digests exist for C0) to their stages. Acceptance: the 68 cells round the route, built cell by
   cell, give the same facades as today's build (compare the rule counts and `compare_views.py` renders), with
   a peak under 8 GB.
4. **Pilot and measurement:** build those 68 cells plus one ring outwards; record seconds, peak memory and
   bytes per cell in the manifest; replace the estimates above.
5. **Game, live cells:** `ATrampilotCityCell` + `-LiveCells`; per-cell JSON replaces the big
   `Facades_/Street_/Pavement_` files; frame rate and seams checked along the route.
6. **World Partition bake:** convert the level, `Tools/bake-cells.py`, HLOD layer; `Content/City/Cells` out of Git.
7. **Level B outwards:** district by district from the route (`--kreis`), nights of unattended building;
   QC per district with `qc_heights.py` and view comparisons.
8. **Belt, level C:** swissBUILDINGS3D is there at level C0 (section 4d: `fetch_buildings3d.py`, 16 455
   buildings in 690 cells); open: SWISSIMAGE and OSM readers, the federal building register for years; the present `Hinterland` ring then starts
   outside the belt.
9. **Roof model against the survey** — done (section 4f): `fresh_buildings.py`; to be run again whenever the
   blocks are fetched again (`python Tools/zurich/fresh_buildings.py`, then `build_cells.py -- --reason "fresh buildings"`).
