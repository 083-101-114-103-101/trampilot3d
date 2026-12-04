"""Places the trees of Zürich's tree cadastre (Baumkataster) in Blender, one instance per tree, at its surveyed
position, as the species model that fits it and scaled to its crown, height and age.

    blender --background --python Tools/zurich/place_trees_bpy.py -- [cadastre.geojson] [--library trees.blend]
            [--bbox E0 N0 E1 N1] [--save out.blend]

Input: the cadastre as GeoJSON in LV95 (EPSG:2056), as served by the city's WFS
(https://www.ogd.stadt-zuerich.ch/wfs/geoportal/Baumkataster, layer baumkataster_baumstandorte; CC0) or as a
CSV export with the columns E, N plus the same attribute names. Attributes used:
  baumgattunglat (genus), baumnamelat (botanical name with cultivar), kronendurchmesser (crown diameter, m),
  baumtyptext (height class, e.g. "Höhe:10-20m, Breite:<10m"), pflanzjahr (planting year).

Models: a library .blend with one collection or object per archetype (TREE_ARCHETYPES below, e.g.
"SM_Tree_Plane"), each modelled 10 m tall with a 6 m crown and its origin at the foot of the trunk. Without a
library, simple placeholder models are made so the placement can be checked. The scene uses local metres
around ORIGIN (Blender keeps full precision only near 0): x = E - ORIGIN_E, y = N - ORIGIN_N; the terrain height
comes from an optional DTM raster (swissALTI3D, 0.5 m; --dtm file.tif needs GDAL's Python bindings) or 0.

The game itself does the same in Tools/zurich/build_street.py (trees into Content/Data/Street_*.json) and draws
them as instances (ATrampilotRoute); this script is the Blender side of the pipeline (Docs/zurich-twin-blueprint.md).
"""
import csv
import json
import math
import os
import re
import sys

import bpy

ORIGIN_E, ORIGIN_N = 2682250.0, 1249050.0      # the game's local origin (Tools/zurich/frame.py), LV95
THIS_YEAR = 2026

# Genus (or cultivar keyword) -> archetype model. Names follow the game's meshes (Tools/build-trees.py).
TREE_ARCHETYPES = {
    "columnar": "SM_Tree_Columnar",     # fastigiate cultivars: 'Fastigiata', 'Italica', 'Frans Fontaine' ...
    "conifer": "SM_Tree_Conifer",       # Pinus, Picea, Abies, Taxus, Larix, Thuja, Cedrus, Metasequoia ...
    "plane": "SM_Tree_Plane",           # Platanus: broad flattened domes
    "lime": "SM_Tree_Lime",             # Tilia, Fagus: tall dense egg shapes
    "maple": "SM_Tree_Maple",           # Acer: dense round crowns
    "chestnut": "SM_Tree_Chestnut",     # Aesculus: big heavy domes on stout trunks
    "hornbeam": "SM_Tree_Hornbeam",     # Carpinus: oval upright crowns
    "robinia": "SM_Tree_Robinia",       # Robinia, Sophora, Gleditsia: light open crowns
    "oak": "SM_Tree_Oak",               # Quercus: broad spreading crowns, thick trunks
    "birch": "SM_Tree_Birch",           # Betula: slender, light crown, white bark
    "ornamental": "SM_Tree_Ornamental", # Prunus, Malus, Koelreuteria, Crataegus, Sorbus: small wide crowns
    "broadleaf": "SM_Tree_Broadleaf",   # everything else: Fraxinus, Ulmus ...
}
CONIFERS = {"Pinus", "Picea", "Abies", "Taxus", "Larix", "Thuja", "Cedrus", "Metasequoia", "Sequoiadendron",
            "Pseudotsuga", "Chamaecyparis", "Juniperus", "Ginkgo"}
COLUMNAR = ("fastigiat", "italica", "erecta", "columnar", "frans fontaine", "lucas", "pyramidal")
ORNAMENTAL = {"Prunus", "Malus", "Pyrus", "Koelreuteria", "Crataegus", "Sorbus", "Cercis", "Magnolia", "Amelanchier"}


def archetype(genus, name):
    lower = name.lower()
    if any(word in lower for word in COLUMNAR):
        return "columnar"
    if genus in CONIFERS:
        return "conifer"
    if genus == "Acer":
        return "maple"
    if genus == "Aesculus":
        return "chestnut"
    if genus == "Carpinus":
        return "hornbeam"
    if genus in ("Robinia", "Sophora", "Styphnolobium", "Gleditsia"):
        return "robinia"
    if genus == "Quercus":
        return "oak"
    if genus == "Platanus":
        return "plane"
    if genus in ("Tilia", "Fagus"):
        return "lime"
    if genus == "Betula":
        return "birch"
    if genus in ORNAMENTAL:
        return "ornamental"
    return "broadleaf"


def number(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def tree_size(properties):
    """(height m, crown diameter m) from the height class, the measured crown and the planting year."""
    match = re.search(r"H\S*he:\s*(?:(\d+)-(\d+)|[<>]\s*(\d+))", str(properties.get("baumtyptext") or ""))
    if match and match.group(1):
        height = (float(match.group(1)) + float(match.group(2))) / 2.0
    elif match:
        height = float(match.group(3)) * (0.7 if "<" in match.group(0) else 1.15)
    else:
        height = 9.0
    planted = number(properties.get("pflanzjahr"))
    if planted:
        # a young tree has not reached its class yet: about half a metre a year from a 3 m nursery tree
        height = min(height, 3.0 + max(0.0, THIS_YEAR - planted) * 0.5)
    crown = number(properties.get("kronendurchmesser"), 0.0) or 0.0
    if crown <= 0.5:
        crown = max(2.0, height * 0.55)
    return height, crown


def read_cadastre(path):
    """Yields (E, N, properties) from GeoJSON or CSV."""
    if path.lower().endswith(".csv"):
        with open(path, encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                e, n = number(row.get("E") or row.get("e")), number(row.get("N") or row.get("n"))
                if e is not None and n is not None:
                    yield e, n, row
        return
    with open(path, encoding="utf-8-sig") as handle:
        data = json.load(handle)
    for feature in data.get("features", []):
        geometry = feature.get("geometry") or {}
        coordinates = geometry.get("coordinates")
        points = [coordinates] if geometry.get("type") == "Point" else coordinates if geometry.get("type") == "MultiPoint" else []
        for point in points:
            yield float(point[0]), float(point[1]), feature.get("properties") or {}


class Terrain:
    """Ground height from a DTM GeoTIFF (swissALTI3D), or 0 without one."""

    def __init__(self, path):
        self.band = None
        if path:
            from osgeo import gdal          # only needed with --dtm
            dataset = gdal.Open(path)
            self.transform = dataset.GetGeoTransform()
            self.band = dataset.GetRasterBand(1).ReadAsArray()

    def height(self, e, n):
        if self.band is None:
            return 0.0
        x0, dx, _, y0, _, dy = self.transform
        col, row = int((e - x0) / dx), int((n - y0) / dy)
        if 0 <= row < self.band.shape[0] and 0 <= col < self.band.shape[1]:
            return float(self.band[row, col]) - 400.0     # the game's local datum: LN02 - 400 m
        return 0.0


def library_models(path):
    """The archetype objects: from a library .blend, or simple placeholders (trunk and crown)."""
    models = {}
    if path and os.path.isfile(path):
        with bpy.data.libraries.load(path, link=False) as (source, target):
            target.objects = [name for name in source.objects if name in TREE_ARCHETYPES.values()]
        for obj in target.objects:
            models[obj.name] = obj
    for kind, name in TREE_ARCHETYPES.items():
        if name in models:
            continue
        bpy.ops.mesh.primitive_cylinder_add(radius=0.2, depth=3.0, location=(0.0, 0.0, 1.5))
        trunk = bpy.context.active_object
        if kind == "conifer":
            bpy.ops.mesh.primitive_cone_add(radius1=3.0, depth=8.0, location=(0.0, 0.0, 6.0))
        elif kind == "columnar":
            bpy.ops.mesh.primitive_uv_sphere_add(radius=1.0, location=(0.0, 0.0, 6.0))
            bpy.context.active_object.scale = (1.0, 1.0, 4.0)
        else:
            bpy.ops.mesh.primitive_uv_sphere_add(radius=3.0, location=(0.0, 0.0, 6.5))
            bpy.context.active_object.scale = (1.0, 1.0, 0.75 if kind == "plane" else 1.0)
        crown = bpy.context.active_object
        bpy.ops.object.select_all(action="DESELECT")
        trunk.select_set(True)
        crown.select_set(True)
        bpy.context.view_layer.objects.active = trunk
        bpy.ops.object.join()
        trunk.name = name
        models[name] = trunk
    for obj in models.values():
        obj.hide_render = obj.hide_viewport = True     # the masters stay hidden; instances share their mesh
    return models


def main():
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    source = next((a for a in args if a.lower().endswith((".geojson", ".json", ".csv"))),
                  os.path.join(os.path.dirname(__file__), "..", "..", "RawData", "zurich", "city", "baumkataster_baumstandorte.geojson"))
    option = lambda flag, count=1: args[args.index(flag) + 1:args.index(flag) + 1 + count] if flag in args else None  # noqa: E731
    bbox = [float(v) for v in option("--bbox", 4)] if option("--bbox", 4) else None
    terrain = Terrain(option("--dtm")[0] if option("--dtm") else None)
    models = library_models(option("--library")[0] if option("--library") else None)

    collection = bpy.data.collections.get("Baumkataster") or bpy.data.collections.new("Baumkataster")
    if collection.name not in bpy.context.scene.collection.children:
        bpy.context.scene.collection.children.link(collection)
    counts = {}
    for e, n, properties in read_cadastre(source):
        if bbox and not (bbox[0] <= e <= bbox[2] and bbox[1] <= n <= bbox[3]):
            continue
        genus = str(properties.get("baumgattunglat") or "")
        kind = archetype(genus, str(properties.get("baumnamelat") or ""))
        height, crown = tree_size(properties)
        master = models[TREE_ARCHETYPES[kind]]
        tree = bpy.data.objects.new(f"{properties.get('baumnummer') or 'tree'}_{kind}", master.data)   # linked duplicate
        tree.location = (e - ORIGIN_E, n - ORIGIN_N, terrain.height(e, n))
        # the archetypes are 10 m tall with a 6 m crown: scale the height and the crown separately
        tree.scale = (crown / 6.0, crown / 6.0, height / 10.0)
        # turn each tree a little differently, from its number, so the rows do not look stamped
        tree.rotation_euler[2] = (hash(str(properties.get("baumnummer") or (e, n))) % 360) * math.pi / 180.0
        for key in ("baumnamelat", "baumnamedeu", "pflanzjahr", "kronendurchmesser", "baumtyptext", "kategorie"):
            if properties.get(key) is not None:
                tree[key] = str(properties[key])
        collection.objects.link(tree)
        counts[kind] = counts.get(kind, 0) + 1
    print(f"place_trees_bpy: {sum(counts.values())} trees placed: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    save = option("--save")
    if save:
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(save[0]))


if __name__ == "__main__":
    main()
