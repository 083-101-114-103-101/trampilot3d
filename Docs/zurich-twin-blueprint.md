# Zürich synthetic twin: execution blueprint

The asset this project builds, alongside the tram game, is a 1:1 model of the city of Zürich that looks real:
measured geometry from the city's own data, clean modular facades, real trees, real terrain, and Unreal Engine 5
(Nanite, Lumen, Substrate-ready materials) for rendering and simulation. This document is the plan and the
working manual. It says what each stage does, which script does it, and what is already done
(state: 3 December 2026, branch `digital-twin`, tram 17 Escher-Wyss-Platz to Bucheggplatz, 4.63 km, 12 stops, both directions driven end to end).

## 0. Ground rules

**Data that ships comes from open sources only.** Everything that ends up in the model or the game is built
from data whose licence allows it: Stadt Zürich open data (CC0), swisstopo open data (OGD, source named),
OpenStreetMap (ODbL, credited), and textures we make ourselves or take from CC0 libraries (ambientCG).

**Google Street View, Google Earth and Google Maps are for reference, measurement and checking only.**
Their terms of service do not allow extracting, caching or reusing the imagery, so no Google pixel is
projected, traced into a texture or stored in the repository. We look at them to read colours, window types,
storey heights, shop fronts and signs, and then rebuild those from clean parts. This is also the better way
technically: photo projection was tried on this project (the city's own 2025 photo mesh) and gave smeared,
shadow-baked, parked-car-covered facades that do not hold up at street level. Measured features rebuilt as
modular, PBR-shaded parts do.

Where photo texture is wanted (roofs from above, distant blocks), it comes from open photography:
the city's **3D-Mesh 2025** (CC0, already used for roofs and distant buildings) and swisstopo **SWISSIMAGE 10 cm**
orthophotos (open, source named).

**Coordinates:** everything is in LV95 (EPSG:2056) until the last step. Heights are in LN02; the game uses
local metres around an origin in the middle of the section (x = E − 2682250, y = N − 1249050, z = LN02 − 400 + 0.26; `Tools/zurich/frame.py`), because
single-precision engines lose detail far from 0. `Tools/zurich/lv95.py` converts WGS84 to LV95 with the
rigorous swisstopo formulas (checked against REFRAME to the millimetre).

## 1. Data sources and how they are fused

| Source | Licence | Gives | Used for | Script | State |
| --- | --- | --- | --- | --- | --- |
| Stadt Zürich **Dachmodell / LoD2** (WFS `bauten_dachmodell_3d`) | CC0 | wall, roof, ground surfaces per building, EGID | building shells (source of truth for geometry) | `fetch_city.py`, `build_facades.py` | done |
| Stadt Zürich **3D-Mesh 2025** (3D Tiles) | CC0 | photo-textured mesh, ~4 cm/texel | roofs, distant blocks, terrain shape, measuring facades (window grid, colour) | `fetch_mesh.py`, `build_city.py` | done |
| **Amtliche Vermessung** (`av_bo_boflaeche_a`, `av_ei_*`) | CC0 | carriageway, pavement, islands, green, water polygons; building outlines with EGID, newer than the roof model | ground material layout, kerbs; which buildings stand today (`fresh_buildings.py`) | `build_city.py`, `build_pavement.py`, `fresh_buildings.py` | done |
| **Baumkataster** (`baumkataster_baumstandorte`) | CC0 | 2568 trees in the section (≈80 000 city-wide): genus, species, cultivar, crown, height class, planting year | trees: species archetype, size, age | `build_street.py`, `place_trees_bpy.py` | done, extended this round |
| **swissALTI3D** (0.5 m DTM) | swisstopo OGD | bare-earth terrain | checks the city ground (agrees within 0.3 m along the track); the land round the city on a 5 m grid | `fetch_terrain.py` | done |
| **swissSURFACE3D** raster (DSM, 0.5 m) | swisstopo OGD | canopy and roof heights | 455 garden and courtyard trees not in the cadastre (DSM − DTM, 3–35 m, on AV garden/wooded ground) | `fetch_terrain.py`, `build_street.py` | done |
| **SWISSIMAGE** (WMS, 1 m) | swisstopo OGD | orthophoto | draped over the land round the modelled streets | `fetch_ortho.py`, `import-hinterland.py` | done |
| **Brunneninventar** (`wvz_brunnen`) | CC0 | every public fountain, type | fountains | `build_street.py` | done |
| **Öffentliche Beleuchtung** (`ewz_brennstelle_p`) | CC0 | every street light | lamps and their lights | `build_street.py` | done |
| **VBZ-Infrastruktur** | CC0 | tracks, switches, masts, wires, stop furniture | the tram network | `build_route.py`, `build_street.py` | done |
| **GWZ / GWR** | CC0 / open | storeys, year of construction and of demolition, use per EGID | facade style, storey grid; height of buildings the roof model lacks, demolished ones | `build_facades.py`, `fresh_buildings.py` | done |
| **OpenStreetMap** (Overpass) | ODbL | lanes, signals, addresses, shop names, colours, embankments | traffic, signs, house numbers, shop signs | `build_street.py`, `build_sumo.py` | done |
| Google Street View / Earth | reference only | what a place looks like | checking colours, window types, details by eye; recipes in `Content/Data/Landmarks_*.json` note what was looked at | none | ongoing |

Fusion rules: the LoD2 model wins for geometry, except where it is out of date: a survey building without a
LoD2 roof is built as a block of the register's floors, and a LoD2 building the register calls demolished and
the survey no longer shows is left out (`Tools/zurich/fresh_buildings.py`; `Docs/citywide-pipeline.md` section 4f); the 3D mesh measures what LoD2 lacks (window positions,
colours, roof photo); AV wins for anything on the ground; the cadastres win for their objects; OSM fills gaps
(addresses, shop names, lanes) and is snapped onto AV and LoD2, never the other way round.

## 2. Python automation: the tree cadastre in Blender

`Tools/zurich/place_trees_bpy.py` reads the cadastre (GeoJSON from the WFS, or CSV with E/N columns), maps every
tree to a species archetype, sizes it and places it as a linked duplicate of the archetype mesh:

```
blender --background --python Tools/zurich/place_trees_bpy.py -- RawData/zurich/city/baumkataster_baumstandorte.geojson \
        --library RawData/street/trees.blend --dtm RawData/zurich/terrain/swissalti3d.tif --save Saved/trees.blend
```

- **Species → archetype:** cultivar names with *Fastigiata, Italica, Frans Fontaine…* → columnar; conifers
  (*Pinus, Taxus, Picea…*) → conifer; *Platanus, Aesculus* → broad dome; *Tilia, Carpinus, Fagus* → dense egg;
  *Betula* → birch; *Prunus, Malus, Koelreuteria…* → small ornamental; the rest (*Acer, Fraxinus, Quercus,
  Robinia, Sophora, Ulmus…*) → round broadleaf. In this section that gives 1028 broadleaf, 498 ornamental,
  392 lime, 242 conifer, 215 plane, 129 birch, 64 columnar.
- **Size:** height from the height class (“Höhe:10–20m” → 15 m), capped for young trees at 3 m + 0.5 m per
  year since planting; crown from `kronendurchmesser` (or 55 % of the height when missing). Archetypes are
  modelled 10 m tall with a 6 m crown, so scale = (crown/6, crown/6, height/10).
- **Placement:** exact LV95 position minus the local origin, ground height from the DTM, a yaw from the tree
  number so rows do not look stamped; the cadastre attributes are kept as custom properties.

The game does the same at build time (`build_street.py` → `Content/Data/Street_*.json` → instanced static
meshes in `ATrampilotRoute`), with seasons (leaf colour, leaf fall, bare winter crowns) in the leaf material.

Next steps for trees: a mesh per frequent genus (Acer, Tilia, Platanus, Betula, Prunus, Carpinus, Aesculus,
Pinus) built procedurally in `Tools/build-trees.py`, or from a licensed library (SpeedTree, Quixel) where
licences allow; private trees from DSM − DTM (see Stage 2.3).

## 3. GIS and Blender workflow checklist

**Download and clean-up**
1. `python Tools/zurich/fetch_city.py` — all Stadt Zürich WFS layers for the section bounding box (GeoJSON, LV95).
2. `python Tools/zurich/fetch_mesh.py` — the 3D-Mesh 2025 tiles along the route (HTTP range requests into the
   35 GB archive, ~240 MB).
3. `python Tools/zurich/fetch_terrain.py` — swissALTI3D and swissSURFACE3D 0.5 m tiles (STAC API of
   data.geo.admin.ch), merged into `dtm.npz` / `dsm.npz`, and the 5 m land grid for the game; then
   `python Tools/zurich/fetch_ortho.py` (SWISSIMAGE 1 m) and `Tools/import-hinterland.py` in Unreal.
4. Check: every layer non-empty, all in EPSG:2056, heights in LN02; drop features outside the bounding box.

**Terrain and footprints**
5. Terrain grid from swissALTI3D (bare earth), with the photo mesh's ground where it is finer; viaduct and
   bridge decks cut out (`viaduct.json`, `bridges.json`).
6. Footprints from LoD2, snapped to AV building polygons; AV ground cover rasterised per ground tile into the
   cover map the ground material reads (carriageway / pavement / green / water).

**Buildings and facades (no projection of third-party imagery)**
7. Shells from LoD2 wall and roof surfaces (`build_facades.py`), openings cut where windows, doors and shop
   fronts go (reveals 18 cm).
8. Measure each wall in the city's own photo mesh: window columns and rows, wall colour, shop front height,
   blank walls (`build_facades.py`, measurement only — the photo is not used as the wall texture).
9. Rebuild: a modular kit (windows of several periods, shop fronts, doors, cornices, plinths, shutters,
   balconies; `build-facade-kit.py`) placed on the measured grid; walls in PBR materials (plaster, brick,
   stone, concrete, tile, panel).
10. Landmarks and every stop building: a recipe in `Content/Data/Landmarks_*.json` from open photos and
    by-eye checks of Street View (window type, colours, details). Each recipe lists what was looked at.
11. QC: render each street front and compare side by side with the reference; fix the recipe, not the texture.
11a. QC of geometry against the LiDAR: `python Tools/zurich/qc_heights.py` samples swissSURFACE3D inside every
     LoD2 roof (Saved/QC/heights.csv). First run (1 Dec 2026): 2349 roofs, median offset +0.14 m, 78 % within
     0.5 m, 85 % within 1 m; of 1691 real buildings over 50 m², 68 are off by more than 2 m (built or rebuilt
     since the model, or overhung by trees and taller neighbours) and are the list to check by eye.

**Like-for-like comparison**

`Tools/zurich/compare_views.py` renders the game from real-world viewpoints, so that each render can be put next
to the street panorama of the same spot and what is off shows at a glance.

- Checkpoints: `Content/Data/Checkpoints_EscherWyss_Limmatplatz.json`, a list of
  `{"name", "lat", "lon", "heading", "pitch", "fov", "note"}` (WGS84 degrees; heading = compass direction to look,
  0 north, 90 east; pitch up from the horizon; fov horizontal; optional `"height"`, eye height above the ground,
  default 2.5 m as on a panorama car). Seeded with ten car-panorama positions along the route.
- Run (with a Python that has numpy, e.g. Blender's):
  `python Tools/zurich/compare_views.py` prints one `capture-game.ps1` command per checkpoint;
  `--run` runs them (about 1.5 minutes each, off screen) and writes `Saved/Compare/<name>.png`;
  `--only a,b` picks checkpoints; `--args "-Season=winter -Time=9 -Weather=overcast"` changes the look
  (default: summer, 14:00, clear, no HUD, no traffic).
- What it does: lat/lon → LV95 → local metres, ground height from `ground.npz` plus the eye height; Unreal
  camera = (100·east, −100·north, 100·up) cm, yaw = heading − 90. The game's `-ViewCam` is relative to the
  tram, so the script parks the tram out of the picture on level track nearby (`-TramTrack`, `-TramStart`),
  rebuilds the tram's pose there as the game does, and expresses the camera in it. No C++ change is needed.
  Limits: the game camera is 90° wide (a smaller fov is cut from the middle of the picture, a larger one is
  not possible); `-ViewCam` has no roll, so with the tram on a gradient the horizon tilts by up to that
  gradient (printed per checkpoint, 0.0–0.3° on the flat, up to ~1.7° on Schaffhauserstrasse).
- Rule: the panorama is **only looked at**, side by side on screen. It is never downloaded, screenshotted
  into the repository, stored under `Saved/` or used as a texture (ground rules, section 0). Only our own
  renders are saved, and `Saved/` is not committed. What the comparison shows goes into the recipe
  (`Landmarks_*.json`) or the builder as words and numbers.

**UV and export**
12. Kit parts: unwrapped once in Blender (0–1 per part); walls and ground: world-space UVs in the material,
    so no per-building unwrapping is needed and textures never stretch.
13. Export FBX per tile with the pivot at the tile's local origin; the facade parts as one instance list
    (`Content/Data/Facades_*.json`) read by the game.

## 4. UE5: PCG, Nanite and Lumen

**Trees and props with PCG**
1. Import the tree list (`Street_*.json` or the cadastre as a CSV) into a PCG graph: *Load Data Table / Load
   PCG Data Asset* → points with attributes (archetype, height, crown, planting year).
2. *Attribute Partition* by archetype → one *Static Mesh Spawner* per archetype mesh; *Transform Points* with
   scale from height/10 and crown/6; yaw from a hash of the tree number.
3. Season and age as per-instance custom data (the leaf material reads Autumn and LeafAmount from
   MPC_Weather today; per-tree variation from the instance random).
4. Today the game spawns the same instances in C++ (`ATrampilotRoute::BuildRealStreet`, one
   InstancedStaticMeshComponent per archetype); PCG becomes worthwhile when the whole city is loaded in
   World Partition cells — then the graph runs per cell.

**Nanite**
5. Building shells, facade kit parts and street furniture: Nanite on (they are opaque and instanced).
6. Not Nanite: anything translucent (tram glass, rain), and meshes whose material moves vertices
   (car wheels). Leaves: Nanite foliage in UE 5.8 with masked materials is acceptable at street density.
7. Keep the 4K photo textures of the mesh tiles streamable (`r.Streaming.PoolSize=3000`).

**Lumen and lighting**
8. Sun position from Zürich's coordinates (47.3769 N, 8.5417 E) and the time and date
   (`ATrampilotWeather::SolarPosition`); sky atmosphere and volumetric clouds; live weather from MeteoSwiss.
9. Performance measured with `-ProfileGPU`: cloud shadow map off (4.3 ms), Lumen surface cache captures
   halved — 51–60 fps on the test laptop with the full street.
10. Materials: PBR with wetness (darker, smoother; puddles in the road's dips), snow on up-facing surfaces,
    autumn tint, all driven from one material parameter collection (MPC_Weather). A move to Substrate is a
    material-graph change only; the parameters stay the same.

**Measured on the 1.73 km route (1 Dec 2026)**
10a. Driving at 25.6 fps: Lumen's surface-cache card captures took 19 of 41 ms, each capture redrawing the tree
    instances (220k triangles of leaf cards). Trees are now kept out of the Lumen scene
    (`bAffectDynamicIndirectLighting = false` on the tree instances): 1.2 ms, 42.3 fps, no visible change. Rule for
    everything that follows: foliage and other cut-out cards never enter the surface cache.
10b. At 3.34 km (2 Dec): 34.7 fps, the leaf cards of ~2900 trees cost 6.2 ms in the virtual shadow maps as
    ordinary meshes. Trees are now Nanite with their masked leaf material (MATUSAGE_NANITE): 43.0 fps, same look.
10c. At 4.63 km (3 Dec): driving 44.9 fps by day, 32.8 fps at night in rain. GPU frame ~21 ms: shadow depths
    5.4 ms (of which non-Nanite virtual shadow maps 3.2 ms: cars, people, street furniture), base pass 3.6 ms,
    lighting 2.0 ms. Next lever if needed: Nanite for the street furniture meshes, and fewer shadow-casting
    people beyond 60 m.

**World Partition for the whole city**
11. Cells of 256 m; each tile's buildings, facade instances, trees and ground as one data layer per cell;
    HLODs from the same shells. This section is ~1 km²; the city is ~90 km².

**Flexity exterior: findings (3 Dec, Blender render of SM_Tram_Cab from three-quarter front)**
- The livery is right in colour (white upper body, VBZ blue skirt with white sill line, black window band),
  but every part is a sharp-edged box: the front hood with the destination display, the roof fairings and the
  nose all read as blocks from outside. Next: bevel the hood and fairing edges (rounded profiles in
  `build-tram.py`, `add_roof_box` and the hood boxes near "The tall front of the Flexity"), give the nose a
  curved plan, and model the bogie skirts. Check against Commons photos of the Be 6/8 (looked at only).
  (A bevel modifier at export does nothing: the box builder writes every face as a separate quad, so the
  rounding has to be modelled, or the builder must share vertices along body edges.)
- From the cab nothing of this shows; from the chase camera and from the pavement it is the weakest object.

## 5. Order of work from here

1. ~~Trees: genus archetypes (birch, ornamental added), age-correct sizes, white birch bark.~~ done
2. ~~Terrain: swissALTI3D DTM and SWISSIMAGE round the city.~~ done
3. ~~Private trees from swissSURFACE3D − swissALTI3D on AV green; hedges and bushes from the low canopy.~~ done
4. ~~More recipes between the stops; next street sections~~ done: route extended Limmatplatz - Museum für Gestaltung - Sihlquai/HB (1.73 km), 32 more street-front recipes. A new section is now: add the OSM extract in `build-real-city.ps1`, the stop node ids in `build_route.py`, run `build_route.py`, then the full build (layers are refetched when the route outgrows them).
5. World Partition: decided to wait (1 Dec 2026). The city is generated at play time by one actor from the JSON
   files; World Partition streams placed actors, so it means baking the generated city into actors per 256 m cell.
   At 1.73 km the whole route loads in seconds and Nanite/GPU culling already skips what is off screen, so the
   cost would buy nothing yet. Trigger: a route over ~5 km, or memory over 70 % of the laptop's 64 GB (shared with the integrated GPU).
6a. Foliage (3 Dec): 6x the leaf cards at 0.26-0.44 m (LeafSet024 does not tile, so the leaf size follows the
   card); no frame-rate cost with Nanite trees. Big trees still show big leaves, because the game scales one
   10 m mesh to the measured crown (up to 2.3x): done the same night, <mesh>_L variants with half-size cards
   for trees scaled over 1.5x (no frame-rate cost). Measured against the view, the leaves are now of realistic
   size; what still reads as "dots" is the flat, uniform shading of each card. Next: per-card colour and
   brightness variation and some self-shadowing inside the crown.
6. ~~A mesh per frequent genus~~ maple, horse chestnut, hornbeam, robinia/sophora, oak done (kinds 7-11). LiDAR trees of unknown genus now take a species from the nearest 15 cadastre trees (1048 -> 497 on the round fallback; left there: Fraxinus, Ulmus and neighbourhoods of them).
7. ~~Sections to the terminus~~ done (2 Dec): tram 17 from Escher-Wyss-Platz to Bucheggplatz, 4.63 km, 12 stops, all on
   surveyed track; five OSM extracts merged; drive 42.6 fps (Nanite trees). Rails on bridge decks from the city
   model's Bruecke_Passerelle roofs; grade cap 8 %.
7a. Walchebrücke deck: the rails run on the city model's bridge roof (Bruecke_Passerelle), but the deck surface
   is still that roof's photo texture. Next: in build_facades.py give the roof of a Bruecke_Passerelle the track
   crosses at deck level a road slot (asphalt with lane markings) instead of the "Photo" slot.
8. Build memory: the Blender facade step peaked at ~52 GB of the laptop's 64 GB for the 4.6 km city, the trigger
   in point 5 at build time. Before the route grows further, build_city.py and build_facades.py must work tile by
   tile (the same 256 m cells World Partition would use) and write per-cell outputs; that is also the first step
   towards World Partition.
   First relief (2 Dec): the photo atlases are held as float16 RGB and each wall keeps its own slice, so the
   atlases are freed after reading: peak 52 -> 32 GB, results unchanged (median colour change 0.001).
   The city step (build_city.py) peaks at ~45 GB: every photo-mesh chunk stays loaded (image plus packed copy)
   because each building group bakes from the chunks near it. It fits in 64 GB, so with the route complete to the
   terminus the tile-by-tile build waits until the route grows again; then process building groups cell by cell
   and load only the chunks within reach of that cell.
