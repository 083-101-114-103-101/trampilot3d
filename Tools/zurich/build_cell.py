"""Builds city cells without the photo mesh: level "C0", the lowest finish of the city-wide build.

    blender --background --factory-startup --python Tools/zurich/build_cell.py -- C_2_0 C_2_1
    blender --background --factory-startup --python Tools/zurich/build_cell.py -- --pilot 4 --render

Arguments after `--`: cell ids, or `--pilot N` = the N cells nearest today's route that the route build does
not cover (grown as one patch of neighbours, so their seams can be looked at). `--render` also writes check
pictures of the built cells to RawData/zurich/cells/_check/.

Open data only (Docs/citywide-pipeline.md, section 3a: block files, read per cell through cell_data.py):
  * ground: swissALTI3D on the city-wide 2 m lattice (anchored at the game's origin, so neighbouring cells
    compute the same heights along their shared edge), cut exactly at the cell edge. Vertex colour = the land
    survey's ground cover in the convention of build_city.GroundCover: red carriageway, green pavement, blue
    lawn and planting, all three water, none other paved ground. Where a ground tile of the route build lies
    (RawData/zurich/build/city.json, 128 m squares on the same lattice) the cell's ground is left out, so a cell
    that is only partly under the route's ground fills the rest; a cell wholly under it gets no ground file.
  * buildings: the LoD2 model (bauten_dachmodell_3d) of every building whose footprint centre lies in the cell,
    whole and never cut, except those the route build shows already (Content/Data/Facades_<route>.json). No photos
    on them: the walls carry one colour per building in the vertex colour, the roofs one roof colour. Both are the
    building's real colours where the city's 3D mesh showed them (RawData/zurich/colours/index.json: measured by
    measure_colours.py, light taken out and checked by colour_table.py; only the colour is taken, the photos are
    not shown). Where it did not, or not surely enough, the wall takes a plaster colour chosen from the year of
    construction (gwr_stzh_gebaeude, gbauj) and a hash of the building's id, the roof a tile, sheet or gravel
    colour by its pitch. Material slots "Wall_Plaster" and "Roof".
    Beyond the city border, where that model ends: swisstopo's swissBUILDINGS3D 3.0 (block layer
    "swissbuildings3d", written by fetch_buildings3d.py: only buildings whose centre lies outside the city, each
    with the one cell that owns it), in the same file, slots and colours. A building the LoD2 model has as well
    (it stands across the border) is left out: LoD2 wins.
    The roof model is older than the land survey (fresh_buildings.py, RawData/zurich/fresh/index.json): a
    building the register calls demolished and the survey no longer shows is left out, and a survey building the
    model has no roof for is added: as swissBUILDINGS3D has it where it has it, else as a flat-roofed block of the
    register's floors on the survey polygon.
  * trees: the Baumkataster trees standing in the cell, for instancing (not those on the route build's ground:
    the route's street has them).
  * far.bin: the cell from far away, for the game's far ground: 17 x 17 heights of the 16 m lattice (every 8th
    point of the ground lattice, int16 decimetres of local z, row 0 south) and 17 x 17 x 3 bytes of the cover
    (the mean of the vertex colours round each point).

Output in RawData/zurich/cells/<id>/: GR_<id>.fbx, CB_<id>.fbx, trees.json, far.bin, cell.json (counts, bounds, seconds
per stage, peak memory). Memory stays small: only the block features and terrain tiles in reach are read.
"""
import argparse
import ctypes
import glob
import hashlib
import json
import math
import os
import re
import sys
import time

import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import tessellate_polygon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import balconies  # noqa: E402
import cell_bridges  # noqa: E402
import cell_data  # noqa: E402
import fresh_buildings  # noqa: E402
import lod2  # noqa: E402
from build_street import number, points_of, tree_kind  # noqa: E402
from frame import E0, N0, Z0, LN02_TO_LOCAL  # noqa: E402
from geo_utils import polygons_of, rasterize_polygon  # noqa: E402

LEVEL = "C0"
OUT_DIR = os.path.join(cell_data.RAW_DIR, "cells")
ROUTE_BUILD = os.path.join(cell_data.RAW_DIR, "build", "city.json")
ROUTE_BUILDINGS = os.path.join(cell_data.RAW_DIR, "..", "..", "Content", "Data", "Buildings_*.json")
ROUTE_FACADES = os.path.join(cell_data.RAW_DIR, "..", "..", "Content", "Data", "Facades_*.json")
ROUTE_STREETS = os.path.join(cell_data.RAW_DIR, "..", "..", "Content", "Data", "Street_*.json")
SHELTER_REACH = 14.0    # the model's shelter roof this near a stop shelter the game draws is left out (as build_facades.py)
CANOPY_SPAN = 2.5       # a building of the model no taller than this whose foot floats 1.5 m or more above all the ground along it: a canopy
STEP = 2.0              # the ground lattice (m), anchored at the local origin
FAR_EVERY = 8           # far.bin: every 8th lattice point (16 m)
PIXEL = 0.5             # swissALTI3D
TILE_PIXELS = 2000      # a 1 km tile
BUILDING_MARGIN = 192.0  # LoD2 is read this far beyond the cell, so buildings on the edge are whole
MAX_BUILDING_MARGIN = 6144.0   # how far the rest of a single long building is looked for
LOD2_LAYER = "bauten_dachmodell_3d"
B3D_LAYER = "swissbuildings3d"   # swissBUILDINGS3D 3.0 beyond the city border (fetch_buildings3d.py)
B3D_BRIDGES = ("Verbindungsbruecke", "Bruecke gedeckt")    # OBJEKTART of what hangs between houses: not pulled down
BRIDGE_REACH = 150.0    # m beyond the cell where the ground under a bridge is read (a bridge whose middle is in it)
LOD2_WINS = 0.25        # a swissBUILDINGS3D building is left out when LoD2 roofs cover this share of its footprint
WALL_SLOT, ROOF_SLOT = "Wall_Plaster", "Roof"
COLOUR_TABLE = os.path.join(cell_data.RAW_DIR, "colours", "index.json")   # measured colours (colour_table.py)

# ground cover -> vertex colour, as build_city.GroundCover.KINDS
COVER = (("befestigt.Strasse_Weg.Strasse", (1, 0, 0)), ("befestigt.Bahn", (1, 0, 0)),
         ("befestigt.uebrige_befestigte.Parkplatz", (1, 0, 0)),
         ("befestigt.Trottoir", (0, 1, 0)), ("befestigt.Verkehrsinsel", (0, 1, 0)),
         ("befestigt.Strasse_Weg.Velo_Fussweg", (0, 1, 0)),
         ("humusiert", (0, 0, 1)), ("bestockt", (0, 0, 1)), ("Gewaesser", (1, 1, 1)))

# Plaster colours (sRGB) by the time a house was built; one is picked per building by a hash of its id.
PLASTER = (
    (1919, ((0.83, 0.77, 0.63), (0.79, 0.72, 0.60), (0.86, 0.82, 0.72), (0.74, 0.70, 0.62), (0.80, 0.68, 0.55),
            (0.70, 0.69, 0.64), (0.85, 0.79, 0.68))),                      # sandstone, ochre and cream of the Gründerzeit
    (1946, ((0.82, 0.78, 0.66), (0.76, 0.76, 0.68), (0.84, 0.80, 0.70), (0.78, 0.72, 0.60), (0.72, 0.74, 0.68),
            (0.86, 0.84, 0.76))),                                          # muted ochre and grey-green
    (1971, ((0.86, 0.85, 0.80), (0.82, 0.82, 0.78), (0.88, 0.85, 0.74), (0.78, 0.78, 0.75), (0.84, 0.80, 0.72),
            (0.90, 0.89, 0.85))),                                          # light post-war plaster
    (1991, ((0.70, 0.69, 0.66), (0.76, 0.74, 0.70), (0.66, 0.62, 0.56), (0.80, 0.78, 0.72), (0.72, 0.66, 0.58),
            (0.62, 0.62, 0.61))),                                          # concrete and brown of the seventies
    (9999, ((0.90, 0.90, 0.88), (0.84, 0.84, 0.83), (0.78, 0.79, 0.80), (0.88, 0.86, 0.80), (0.60, 0.61, 0.62),
            (0.93, 0.92, 0.90))),                                          # white, light grey, some dark
)
PLASTER_UNKNOWN = ((0.82, 0.80, 0.74), (0.78, 0.76, 0.70), (0.86, 0.84, 0.78), (0.74, 0.73, 0.70))
ROOF_TILE = ((0.50, 0.30, 0.23), (0.45, 0.28, 0.22), (0.54, 0.34, 0.26), (0.40, 0.27, 0.23), (0.36, 0.30, 0.28))
ROOF_FLAT = ((0.46, 0.46, 0.45), (0.52, 0.51, 0.49), (0.40, 0.41, 0.42), (0.47, 0.50, 0.42))
ROOF_SHEET = ((0.42, 0.44, 0.46), (0.36, 0.37, 0.39), (0.50, 0.52, 0.50))


def log(message):
    print(f"build-cell: {message}", flush=True)


# ---- memory ---------------------------------------------------------------------------------------------------

class _Counters(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def memory_mb():
    """(working set now, peak working set of this process) in MB; (0, 0) where it cannot be asked (not Windows)."""
    try:
        counters = _Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        get = ctypes.windll.psapi.GetProcessMemoryInfo
        get.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        if not get(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return 0.0, 0.0
        return counters.WorkingSetSize / 1e6, counters.PeakWorkingSetSize / 1e6
    except Exception:  # noqa: BLE001
        return 0.0, 0.0


# ---- terrain --------------------------------------------------------------------------------------------------

class CityTerrain:
    """swissALTI3D straight from the 1 km GeoTIFFs (LN02, 0.5 m), at most four tiles in memory."""

    def __init__(self, keep=4):
        self.keep, self.tiles, self.missing = keep, {}, set()

    def tile(self, key, path):
        if key not in self.tiles:
            import OpenImageIO as oiio
            image = oiio.ImageInput.open(path)
            if image is None:
                raise RuntimeError(f"cannot read {path}: {oiio.geterror()}")
            pixels = np.asarray(image.read_image(format="float"), dtype=np.float32)
            image.close()
            pixels = pixels.reshape(pixels.shape[0], pixels.shape[1], -1)[:, :, 0]
            if pixels.shape != (TILE_PIXELS, TILE_PIXELS):
                raise RuntimeError(f"{path}: {pixels.shape}, expected a 1 km tile of 0.5 m")
            pixels = pixels[::-1].copy()                 # row 0 at the south edge
            pixels[pixels < -1000.0] = np.nan
            while len(self.tiles) >= self.keep:
                del self.tiles[next(iter(self.tiles))]
            self.tiles[key] = pixels
        else:
            self.tiles[key] = self.tiles.pop(key)        # most recently used last
        return self.tiles[key]

    def window(self, east0, north0, east1, north1):
        """LN02 heights of the box (LV95, multiples of 0.5 m), [row, column], row 0 south; NaN where no tile is."""
        c0, r0 = int(round(east0 / PIXEL)), int(round(north0 / PIXEL))
        c1, r1 = int(round(east1 / PIXEL)), int(round(north1 / PIXEL))
        out = np.full((r1 - r0, c1 - c0), np.nan, dtype=np.float32)
        for (ke, kn), path in cell_data.terrain_tiles([east0, north0, east1 - 0.01, north1 - 0.01]):
            if path is None:
                self.missing.add((ke, kn))
                continue
            tile = self.tile((ke, kn), path)
            tc, tr = ke * TILE_PIXELS, kn * TILE_PIXELS
            ca, cb, ra, rb = max(c0, tc), min(c1, tc + TILE_PIXELS), max(r0, tr), min(r1, tr + TILE_PIXELS)
            if ca < cb and ra < rb:
                out[ra - r0:rb - r0, ca - c0:cb - c0] = tile[ra - tr:rb - tr, ca - tc:cb - tc]
        return out

    def lattice(self, x0, y0, x1, y1):
        """Local heights on the 2 m lattice from (x0, y0) to (x1, y1) inclusive (local metres, multiples of 2):
        each the mean of the 2 m square round its point. A function of the place only: the same in every cell."""
        per = int(round(STEP / PIXEL))
        window = self.window(E0 + x0 - STEP / 2, N0 + y0 - STEP / 2, E0 + x1 + STEP / 2, N0 + y1 + STEP / 2)
        rows, columns = window.shape[0] // per, window.shape[1] // per
        blocks = window.reshape(rows, per, columns, per).transpose(0, 2, 1, 3).reshape(rows, columns, per * per)
        valid = ~np.isnan(blocks)
        count = valid.sum(axis=2)
        heights = np.where(valid, blocks, 0.0).sum(axis=2) / np.maximum(count, 1)
        holes = int((count == 0).sum())
        if holes:
            heights[count == 0] = float(heights[count > 0].mean()) if holes < count.size else Z0
        return heights - Z0 + LN02_TO_LOCAL, holes


class Patch:
    """Local ground heights of a box at 0.5 m, for sampling under buildings."""

    def __init__(self, terrain, low, high):
        self.x0, self.y0 = math.floor(low[0]) - 2.0, math.floor(low[1]) - 2.0
        grid = terrain.window(E0 + self.x0, N0 + self.y0, E0 + math.ceil(high[0]) + 2.0, N0 + math.ceil(high[1]) + 2.0)
        if np.isnan(grid).all():
            grid = np.full(grid.shape, Z0, dtype=np.float32)
        grid[np.isnan(grid)] = np.nanmean(grid)
        self.grid = grid - Z0 + LN02_TO_LOCAL

    def sample(self, x, y):
        """Nearest value: for the lowest ground under a wall that is as good as an interpolation."""
        column = np.clip(((np.asarray(x) - self.x0) / PIXEL).astype(np.int64), 0, self.grid.shape[1] - 1)
        row = np.clip(((np.asarray(y) - self.y0) / PIXEL).astype(np.int64), 0, self.grid.shape[0] - 1)
        return self.grid[row, column]


def lattice_sample(heights, x0, y0, x, y):
    """Height of the ground mesh (bilinear on the cell's lattice) at local points."""
    fx = np.clip((np.asarray(x, dtype=np.float64) - x0) / STEP, 0.0, heights.shape[1] - 1.001)
    fy = np.clip((np.asarray(y, dtype=np.float64) - y0) / STEP, 0.0, heights.shape[0] - 1.001)
    c, r = np.floor(fx).astype(np.int64), np.floor(fy).astype(np.int64)
    tx, ty = fx - c, fy - r
    return ((heights[r, c] * (1 - tx) + heights[r, c + 1] * tx) * (1 - ty)
            + (heights[r + 1, c] * (1 - tx) + heights[r + 1, c + 1] * tx) * ty)


# ---- Blender helpers ------------------------------------------------------------------------------------------

def material(name):
    """A material of this name that shows the vertex colour (for the check pictures; Unreal gets only the name).
    The ground's cover code is turned into asphalt, pavement, grass and water, roughly as M_GroundClean does."""
    found = bpy.data.materials.get(name)
    if found is None:
        found = bpy.data.materials.new(name)
        found.use_nodes = True
        nodes, links = found.node_tree.nodes, found.node_tree.links
        shader = next((node for node in nodes if node.type == "BSDF_PRINCIPLED"), None)
        if shader is not None:
            colour = nodes.new("ShaderNodeVertexColor")
            colour.layer_name = "Col"
            result = colour.outputs["Color"]
            if name == "Ground":
                split = nodes.new("ShaderNodeSeparateColor")
                links.new(result, split.inputs[0])
                water = nodes.new("ShaderNodeMath")
                water.operation = "MINIMUM"
                links.new(split.outputs[0], water.inputs[0])
                lowest = nodes.new("ShaderNodeMath")
                lowest.operation = "MINIMUM"
                links.new(split.outputs[1], lowest.inputs[0])
                links.new(split.outputs[2], lowest.inputs[1])
                links.new(lowest.outputs[0], water.inputs[1])
                result = None
                for factor, tint in ((split.outputs[0], (0.10, 0.10, 0.11)), (split.outputs[1], (0.33, 0.32, 0.30)),
                                     (split.outputs[2], (0.10, 0.19, 0.06)), (water.outputs[0], (0.06, 0.13, 0.18))):
                    mix = nodes.new("ShaderNodeMix")
                    mix.data_type = "RGBA"
                    links.new(factor, mix.inputs["Factor"])
                    if result is None:
                        mix.inputs["A"].default_value = (0.22, 0.21, 0.20, 1.0)      # other paved ground
                    else:
                        links.new(result, mix.inputs["A"])
                    mix.inputs["B"].default_value = (*tint, 1.0)
                    result = mix.outputs["Result"]
            links.new(result, shader.inputs["Base Color"])
            shader.inputs["Roughness"].default_value = 0.9
    return found


def mesh_object(name, positions, triangles, uvs, colours, slots=None, slot_names=("Ground",), facade_uvs=None, alpha=None,
                facade_size=None):
    """Triangle mesh with per-vertex UV and sRGB colour (written per corner, attribute "Col"). facade_uvs and
    facade_size: a second and a third UV layer "Facade" and "FacadeSize"; alpha: per-vertex alpha of the colour
    (otherwise 1)."""
    mesh = bpy.data.meshes.new(name)
    triangles = np.asarray(triangles, dtype=np.int32)
    mesh.vertices.add(len(positions))
    mesh.vertices.foreach_set("co", np.asarray(positions, dtype=np.float32).ravel())
    mesh.loops.add(triangles.size)
    mesh.loops.foreach_set("vertex_index", triangles.ravel())
    mesh.polygons.add(len(triangles))
    mesh.polygons.foreach_set("loop_start", np.arange(0, triangles.size, 3, dtype=np.int32))
    mesh.polygons.foreach_set("loop_total", np.full(len(triangles), 3, dtype=np.int32))
    layer = mesh.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv", np.asarray(uvs, dtype=np.float32)[triangles.ravel()].ravel())
    if facade_uvs is not None:
        mesh.uv_layers.new(name="Facade").data.foreach_set(
            "uv", np.asarray(facade_uvs, dtype=np.float32)[triangles.ravel()].ravel())
    if facade_size is not None:
        mesh.uv_layers.new(name="FacadeSize").data.foreach_set(
            "uv", np.asarray(facade_size, dtype=np.float32)[triangles.ravel()].ravel())
    for slot_name in slot_names:
        mesh.materials.append(material(slot_name))
    mesh.update()
    if slots is not None:
        mesh.polygons.foreach_set("material_index", np.asarray(slots, dtype=np.int32))
    rgba = np.ones((triangles.size, 4), dtype=np.float32)
    rgba[:, :3] = np.asarray(colours, dtype=np.float32)[triangles.ravel()]
    if alpha is not None:
        rgba[:, 3] = np.asarray(alpha, dtype=np.float32)[triangles.ravel()]
    attribute = mesh.color_attributes.new(name="Col", type="BYTE_COLOR", domain="CORNER")
    attribute.data.foreach_set("color_srgb", rgba.ravel())
    mesh.color_attributes.render_color_index = 0
    mesh.color_attributes.active_color_index = 0
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def export_fbx(obj, path):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.fbx(
        filepath=path, use_selection=True, object_types={"MESH"},
        mesh_smooth_type="FACE", apply_unit_scale=True, apply_scale_options="FBX_SCALE_NONE",
        axis_forward="-Z", axis_up="Y", bake_space_transform=False, path_mode="STRIP", colors_type="SRGB")


def discard(obj):
    mesh = obj.data
    bpy.data.objects.remove(obj)
    bpy.data.meshes.remove(mesh)


# ---- ground ---------------------------------------------------------------------------------------------------

def cover_colours(cell, x0, y0, size):
    """Ground cover at the lattice points of the cell, (n, n, 3): the share of each kind in the 2 m square
    round the point, from the land survey rasterised at 0.5 m. Like the heights, a function of the place."""
    per = int(round(STEP / PIXEL))
    count = int(round(size / STEP)) + 1
    pixels = count * per
    rx0, ry0 = x0 - STEP / 2, y0 - STEP / 2
    image = np.zeros((pixels, pixels, 3), dtype=np.float32)
    mask = np.zeros((pixels, pixels), dtype=bool)
    origin = np.array([E0, N0])
    kinds = {}
    for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=STEP):
        kind = str(feature["properties"].get("art_txt", ""))
        colour = next((c for prefix, c in COVER if kind.startswith(prefix)), None)
        if colour is None:
            continue
        for rings in polygons_of(feature):
            mask[:] = False
            rasterize_polygon(mask, [np.asarray(r, dtype=np.float64)[:, :2] - origin for r in rings], rx0, ry0, PIXEL)
            image[mask] = colour
            kinds[kind.split(".")[0]] = kinds.get(kind.split(".")[0], 0) + 1
    # Tracks: the survey files forest roads and farm tracks as wood or meadow, so the ground showed none (qc_streets.py:
    # 1 axis point in 10 lies on such cover). Along the street network's axes (tbl_routennetz) the green cover
    # becomes path (as Velo_Fussweg): 3 m wide, footpaths 1.6 m.
    green = (image[:, :, 2] > 0.5) & (image[:, :, 0] < 0.5) & (image[:, :, 1] < 0.5)
    if green.any():
        track = np.zeros((pixels, pixels), dtype=bool)
        for feature in cell_data.cell_features(cell, "tbl_routennetz", margin=STEP):
            props = feature.get("properties") or {}
            half = 0.8 if props.get("fuss") == 1 and props.get("velo") != 1 else 1.5
            geometry = feature.get("geometry") or {}
            parts = geometry.get("coordinates") or []
            for part in ([parts] if geometry.get("type") == "LineString" else parts):
                line = np.asarray(part, dtype=np.float64)[:, :2] - origin
                for a, b in zip(line[:-1], line[1:]):
                    along = b - a
                    length = float(np.hypot(*along))
                    if length < 0.1:
                        continue
                    side = np.array([-along[1], along[0]]) / length * half
                    ahead = along / length * half
                    quad = np.array([a - ahead - side, b + ahead - side, b + ahead + side, a - ahead + side, a - ahead - side])
                    mask[:] = False
                    rasterize_polygon(mask, [quad], rx0, ry0, PIXEL)
                    track |= mask
        paint = track & green
        if paint.any():
            image[paint] = (0, 1, 0)
            kinds["track_pixels"] = int(paint.sum())
    return image.reshape(count, per, count, per, 3).mean(axis=(1, 3)), kinds


_route_ground = None


def route_ground_tiles():
    """Squares [x0, y0, x1, y1] (local metres) of the ground tiles of the route build (build_city.py). There the
    route's own ground lies, and the cells leave theirs out."""
    global _route_ground
    if _route_ground is None:
        _route_ground = []
        if os.path.isfile(ROUTE_BUILD):
            with open(ROUTE_BUILD, encoding="utf-8") as handle:
                _route_ground = [[m["min"][0], m["min"][1], m["max"][0], m["max"][1]]
                                 for m in json.load(handle)["meshes"] if m.get("kind") == "ground"]
    return _route_ground


def route_ground_in(cell):
    """The route build's ground tiles that cover part of the cell, sorted."""
    x0, y0, x1, y1 = (cell["bounds"][0] - E0, cell["bounds"][1] - N0, cell["bounds"][2] - E0, cell["bounds"][3] - N0)
    return sorted([round(v, 2) for v in t] for t in route_ground_tiles()
                  if t[0] < x1 - 0.5 and t[2] > x0 + 0.5 and t[1] < y1 - 0.5 and t[3] > y0 + 0.5)


def on_route_ground(tiles, x, y):
    """True where a point (arrays) lies on one of the tiles."""
    x, y = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
    found = np.zeros(x.shape, dtype=bool)
    for t in tiles:
        found |= (x >= t[0]) & (x < t[2]) & (y >= t[1]) & (y < t[3])
    return found


def write_far(heights, colours, out_dir):
    """far.bin: the heights at every 8th lattice point as int16 decimetres, then the cover round each of those
    points (mean of the lattice colours within 8 m, as far as the cell reaches) as 3 bytes."""
    coarse = heights[::FAR_EVERY, ::FAR_EVERY]
    count = heights.shape[0]
    half = FAR_EVERY // 2
    cover = np.zeros((coarse.shape[0], coarse.shape[1], 3), dtype=np.float64)
    for r in range(coarse.shape[0]):
        for c in range(coarse.shape[1]):
            cover[r, c] = colours[max(r * FAR_EVERY - half, 0):min(r * FAR_EVERY + half, count - 1) + 1,
                                  max(c * FAR_EVERY - half, 0):min(c * FAR_EVERY + half, count - 1) + 1].mean(axis=(0, 1))
    with open(os.path.join(out_dir, "far.bin"), "wb") as handle:
        handle.write(np.clip(np.round(coarse * 10.0), -32768, 32767).astype("<i2").tobytes())
        handle.write(np.clip(np.round(cover * 255.0), 0, 255).astype(np.uint8).tobytes())


def build_ground(cell, terrain, out_dir):
    x0, y0 = cell["bounds"][0] - E0, cell["bounds"][1] - N0
    size = cell["bounds"][2] - cell["bounds"][0]
    heights, holes = terrain.lattice(x0, y0, x0 + size, y0 + size)
    count = heights.shape[0]
    colours, kinds = cover_colours(cell, x0, y0, size)
    gx, gy = np.meshgrid(x0 + np.arange(count) * STEP, y0 + np.arange(count) * STEP)
    positions = np.column_stack([gx.ravel(), gy.ravel(), heights.ravel()])
    uvs = np.column_stack([(gx.ravel() - x0) / size, (gy.ravel() - y0) / size])
    index = np.arange(count * count).reshape(count, count)
    a, b, c, d = index[:-1, :-1].ravel(), index[:-1, 1:].ravel(), index[1:, 1:].ravel(), index[1:, :-1].ravel()
    triangles = np.vstack([np.column_stack([a, b, c]), np.column_stack([a, c, d])])
    write_far(heights, colours, out_dir)
    # Where the route build has a ground tile, its ground lies: those squares of the lattice are left out.
    tiles = route_ground_in(cell)
    whole = len(triangles)
    if tiles:
        centre = positions[triangles][:, :, :2].mean(axis=1)
        triangles = triangles[~on_route_ground(tiles, centre[:, 0], centre[:, 1])]
    name = "GR_" + cell["id"]
    obj = None
    if len(triangles):
        if len(triangles) < whole:                    # only the vertices still used
            used = np.unique(triangles)
            renumber = np.full(len(positions), -1, dtype=np.int64)
            renumber[used] = np.arange(len(used))
            obj = mesh_object(name, positions[used], renumber[triangles], uvs[used], colours.reshape(-1, 3)[used])
        else:
            obj = mesh_object(name, positions, triangles, uvs, colours.reshape(-1, 3))
        export_fbx(obj, os.path.join(out_dir, name + ".fbx"))
    elif os.path.isfile(os.path.join(out_dir, name + ".fbx")):
        os.remove(os.path.join(out_dir, name + ".fbx"))
    share = colours.reshape(-1, 3)
    water = share.min(axis=1)
    stats = {"vertices": len(positions), "triangles": len(triangles), "step": STEP,
             "route_ground": tiles, "left_to_route": whole - len(triangles),
             "z": [round(float(heights.min()), 2), round(float(heights.max()), 2)], "no_terrain_points": holes,
             "cover_polygons": kinds,
             "cover_share": {"road": round(float((share[:, 0] - water).mean()), 3),
                             "pavement": round(float((share[:, 1] - water).mean()), 3),
                             "green": round(float((share[:, 2] - water).mean()), 3),
                             "water": round(float(water.mean()), 3)}}
    return obj, heights, stats


# ---- buildings ------------------------------------------------------------------------------------------------

def pick(palette, gid, salt=""):
    digest = hashlib.md5((str(gid) + salt).encode("utf-8")).digest()
    colour = np.array(palette[digest[0] % len(palette)])
    return np.clip(colour * (0.95 + 0.10 * digest[1] / 255.0), 0.0, 1.0)     # a little lighter or darker per house


_colours = None


def measured_colour(gid, part):
    """The building's real colour (sRGB) of "wall" or "roof" from the table of measured colours, or None where
    the mesh did not show it surely enough (confidence below the table's min_confidence) or there is no table."""
    global _colours
    if _colours is None:
        _colours = {"min_confidence": 2.0, "buildings": {}}
        if os.path.isfile(COLOUR_TABLE):
            with open(COLOUR_TABLE, encoding="utf-8") as handle:
                _colours = json.load(handle)
    entry = _colours["buildings"].get(str(gid))
    if entry is None or part not in entry or entry.get("c" + part[0], 0.0) < _colours["min_confidence"]:
        return None
    return np.array(entry[part], dtype=np.float64)


def colour_state(gids):
    """Digest of the measured colours these buildings would get; "" when none has one. build_cells.py rebuilds
    a cell when it differs."""
    used = []
    for gid in sorted(str(g) for g in gids):
        wall, roof = measured_colour(gid, "wall"), measured_colour(gid, "roof")
        if wall is not None or roof is not None:
            used.append([gid, None if wall is None else wall.tolist(), None if roof is None else roof.tolist()])
    return hashlib.sha256(json.dumps(used, separators=(",", ":")).encode("utf-8")).hexdigest()[:24] if used else ""


_route_buildings = None


def route_building_ids():
    """Ids of the buildings the route build shows: every building of its facade description
    (Content/Data/Facades_<route>.json, written by build_facades.py: all buildings within its range of the
    track) and of Buildings_<route>.json (classify_buildings.py, the classified ones among them; that list alone
    left 1558 buildings standing twice). A cell leaves them out: where both are shown, each must stand once."""
    global _route_buildings
    if _route_buildings is None:
        _route_buildings = set()
        for path in glob.glob(ROUTE_BUILDINGS):
            with open(path, encoding="utf-8-sig") as handle:
                _route_buildings.update(str(gid) for gid in json.load(handle).get("buildings", {}))
        for path in glob.glob(ROUTE_FACADES):
            with open(path, encoding="utf-8-sig") as handle:
                document = json.load(handle)
            _route_buildings.update(str(b["id"]) for b in document.get("buildings", []) if "id" in b)
            # survey buildings the roof model lacks that the route build has built (with facades or without)
            _route_buildings.update(str(gid) for gid in (document.get("fresh") or {}).get("added", []))
    return _route_buildings


_route_shelters = None


def route_shelters():
    """Places (local x, y) of the stop shelters the game draws along the route (Street_<route>.json)."""
    global _route_shelters
    if _route_shelters is None:
        _route_shelters = []
        for path in glob.glob(ROUTE_STREETS):
            with open(path, encoding="utf-8-sig") as handle:
                _route_shelters += [s[:2] for s in json.load(handle).get("shelters", [])]
        _route_shelters = np.array(_route_shelters, dtype=np.float64).reshape(-1, 2)
    return _route_shelters


def owned_buildings(cell):
    """{gid: (polygons, properties)} of the buildings whose footprint centre lies in the cell, each whole.
    The model is read well beyond the cell. A building that still touches the edge of what was read may be
    incomplete (halls, viaducts and rows under one id are hundreds of metres long); if its centre can lie in the
    cell, the rest of that building alone is fetched from twice as far, and again, until it is whole."""
    x0, y0, x1, y1 = (cell["bounds"][0] - E0, cell["bounds"][1] - N0, cell["bounds"][2] - E0, cell["bounds"][3] - N0)
    margin = BUILDING_MARGIN
    features = cell_data.cell_features(cell, LOD2_LAYER, margin=margin)
    keys = None
    while True:
        buildings, properties_of = lod2.buildings_from_features(features, LN02_TO_LOCAL)
        owned, cut = {}, []
        for gid, polygons in buildings.items():
            points = np.vstack([ring for _, rings in polygons for ring in rings])
            low, high = points[:, :2].min(axis=0), points[:, :2].max(axis=0)
            centre = (low + high) / 2
            reaches_out = (low[0] < x0 - margin + 2.0 or low[1] < y0 - margin + 2.0
                           or high[0] > x1 + margin - 2.0 or high[1] > y1 + margin - 2.0)
            # its centre can lie in the cell only if its box covers part of the cell
            if reaches_out and low[0] < x1 and high[0] > x0 and low[1] < y1 and high[1] > y0:
                cut.append(gid)
            if x0 <= centre[0] < x1 and y0 <= centre[1] < y1:
                owned[gid] = (polygons, properties_of[gid])
        if not cut or margin >= MAX_BUILDING_MARGIN:
            return owned, len(features), margin, buildings
        margin *= 2.0
        if keys is None:
            keys = {cell_data.feature_key(feature) for feature in features}
        pieces = sorted('"gid":' + json.dumps(gid, ensure_ascii=False) for gid in cut if isinstance(gid, str))
        for feature in cell_data.features_in(cell_data.cell_bounds(cell, margin), LOD2_LAYER, containing=pieces):
            key = cell_data.feature_key(feature)
            if key not in keys:
                keys.add(key)
                features.append(feature)


def footprint_share(polygons, others):
    """Share of a building's footprint (its roofs seen from above, on a 0.5 m raster) that the roofs of other
    buildings cover. `others`: [(low xy, high xy, roof rings)]."""
    roofs = [rings for kind, rings in polygons if kind == "RoofSurface"] or [rings for _, rings in polygons]
    points = np.vstack([ring for rings in roofs for ring in rings])
    low, high = points[:, :2].min(axis=0), points[:, :2].max(axis=0)
    near = [rings for other_low, other_high, rings in others
            if other_low[0] < high[0] and other_high[0] > low[0] and other_low[1] < high[1] and other_high[1] > low[1]]
    if not near:
        return 0.0
    x0, y0 = math.floor(low[0]) - 1.0, math.floor(low[1]) - 1.0
    shape = (int(math.ceil((high[1] - y0 + 1.0) / PIXEL)), int(math.ceil((high[0] - x0 + 1.0) / PIXEL)))
    own, other = np.zeros(shape, dtype=bool), np.zeros(shape, dtype=bool)
    for rings in roofs:
        rasterize_polygon(own, rings, x0, y0, PIXEL)
    for roof_rings in near:
        for rings in roof_rings:
            rasterize_polygon(other, rings, x0, y0, PIXEL)
    return float((own & other).sum()) / max(int(own.sum()), 1)


def belt_buildings(cell, lod2_read):
    """({gid: (polygons, properties)}, stats) of the swissBUILDINGS3D buildings this cell owns: the block layer
    holds only buildings beyond the city border, each whole (both of its lines carry the building's box) and
    with the id of the one cell its centre lies in. `lod2_read`: the LoD2 buildings in reach of the cell, as
    lod2.buildings_from_features gives them; a building they cover is theirs."""
    features = [feature for feature in cell_data.cell_features(cell, B3D_LAYER, margin=0.0)
                if feature["properties"].get("cell") == cell["id"]]
    stats = {"candidates": 0, "lod2_has": [], "roof_only": 0, "kinds": {}}
    if not features:
        return {}, stats
    buildings, properties_of = lod2.buildings_from_features(features, LN02_TO_LOCAL)
    stats["candidates"] = len(buildings)
    others = []
    for polygons in lod2_read.values():
        roofs = [rings for kind, rings in polygons if kind == "RoofSurface"]
        if roofs:
            points = np.vstack([ring for rings in roofs for ring in rings])
            others.append((points[:, :2].min(axis=0), points[:, :2].max(axis=0), roofs))
    owned = {}
    for gid, polygons in buildings.items():
        if others and footprint_share(polygons, others) > LOD2_WINS:
            stats["lod2_has"].append(gid)
            continue
        owned[gid] = (polygons, dict(properties_of[gid], source=B3D_LAYER))
        kind = str(properties_of[gid].get("objektart"))
        stats["kinds"][kind] = stats["kinds"].get(kind, 0) + 1
        stats["roof_only"] += not any(k == "WallSurface" for k, _ in polygons)
    return owned, stats


def fresh_of(cell, terrain, route):
    """({id: (polygons, properties)}, stats) of the survey buildings the roof model lacks whose centre lies in the
    cell (fresh_buildings.py), except those the route build has built. A building swissBUILDINGS3D has comes in
    its shape and is handled like the belt's buildings; the others are flat-roofed blocks on the survey polygon."""
    index = fresh_buildings.load_index()
    stats = {"buildings": [], "swissbuildings3d": 0, "left_to_route": []}
    owned = {}
    for gid in index["cells"].get(cell["id"]) or []:
        item = index["buildings"][gid]
        if gid in route:
            stats["left_to_route"].append(gid)
            continue
        properties = fresh_buildings.properties_of(item)
        shape = index["shapes"].get(gid)
        if shape is not None:
            polygons = fresh_buildings.b3d_polygons(shape, LN02_TO_LOCAL)
            properties.update({"source": B3D_LAYER, "objektart": shape.get("objektart"), "fresh": True})
            stats["swissbuildings3d"] += 1
        else:
            local = fresh_buildings.local_polygons(item)
            points = np.vstack([ring for rings in local for ring in rings])
            patch = Patch(terrain, points.min(axis=0), points.max(axis=0))
            polygons, _ = fresh_buildings.block_polygons(local, patch.sample, item["height"])
        if polygons:
            owned[gid] = (polygons, properties)
            stats["buildings"].append(gid)
    return owned, stats


_OSM_SHOPS = None


def osm_shops():
    """Register buildings (egid) with an OpenStreetMap shop, restaurant, bank ... (osm_shops.py): a second source for
    shopfronts besides the register's category and class."""
    global _OSM_SHOPS
    if _OSM_SHOPS is None:
        path = os.path.join(cell_data.RAW_DIR, "osm_shops.json")
        _OSM_SHOPS = set()
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as handle:
                _OSM_SHOPS = set(json.load(handle)["egids"])
    return _OSM_SHOPS


def construction_years(cell, margin):
    """({egid: year}, [(x, y, year)], {egid: use}, [(x, y, floors, gkat, gklas, osm shop)]) from the building register in
    reach. use = (floors above ground (gastw), category (gkat), class (gklas)), 0 where not filed."""
    by_egid, points, uses, use_points = {}, [], {}, []
    for feature in cell_data.cell_features(cell, "gwr_stzh_gebaeude", margin=margin):
        properties = feature["properties"]
        use = tuple(int(number(properties.get(key)) or 0) for key in ("gastw", "gkat", "gklas"))
        egid = properties.get("egid")
        use += (1 if egid is not None and int(egid) in osm_shops() else 0,)
        if egid is not None:
            uses[int(egid)] = use
        for point in points_of(feature):
            use_points.append((point[0] - E0, point[1] - N0) + use)
        year = number(properties.get("gbauj"))
        if not year or year < 1000:
            continue
        if egid is not None:
            by_egid[int(egid)] = int(year)
        for point in points_of(feature):
            points.append((point[0] - E0, point[1] - N0, int(year)))
    return (by_egid, np.array(points, dtype=np.float64).reshape(-1, 3), uses,
            np.array(use_points, dtype=np.float64).reshape(-1, 6))


def cell_buildings(cell, terrain):
    """({id: (polygons, properties)}, stats, margin read) of everything the cell shows as a building: the roof
    model's buildings whose centre lies in it, less those of the route build and the demolished ones, plus the
    belt's and the fresh ones, less the shelter roofs at the route's stops. measure_colours.py reads the same."""
    owned, read, margin, lod2_read = owned_buildings(cell)
    ids = sorted(str(gid) for gid in owned)
    route = route_building_ids()
    left = [gid for gid in ids if gid in route]
    demolished = fresh_buildings.load_index()["demolished"]
    gone = [gid for gid in ids if gid in demolished]
    owned = {gid: value for gid, value in owned.items() if str(gid) not in route and str(gid) not in demolished}
    beyond, beyond_stats = belt_buildings(cell, lod2_read)
    owned.update(beyond)
    fresh, fresh_stats = fresh_of(cell, terrain, route)
    owned.update(fresh)
    # The model's shelter roofs at the stops: the game draws its own stop shelters there (build_facades.py does
    # the same for the route's buildings). Left in, the cell's copy stood beside or through the game's shelter.
    shelters = route_shelters()
    at_stops = []
    for gid, (polygons, properties) in list(owned.items()):
        if properties.get("art_txt") == "Unterstand" and len(shelters):
            points = np.vstack([ring for _, rings in polygons for ring in rings])
            centre = (points[:, :2].min(axis=0) + points[:, :2].max(axis=0)) / 2
            if np.hypot(*(shelters - centre).T).min() < SHELTER_REACH:
                del owned[gid]
                at_stops.append(str(gid))
    stats = {"buildings": len(owned), "shelters_at_stops": at_stops, "features_read": read, "read_margin": margin, "ids": ids, "left_to_route": left,
             "swissbuildings3d": dict(beyond_stats, buildings=len(beyond)), "fresh": fresh_stats, "demolished": gone}
    return owned, stats, margin


# Facade grid for the cells' wall material (M_CellWall): the windows are drawn by the material from a second UV
# layer "Facade" and the colour's alpha. Per style (alpha: see facade_grid): window pitch along the wall, floor height,
# the ground floor's height. Code 0: no windows (sheds, halls, bridges, walls, buildings under 4 m).
FACADE_STYLES = {
    1: (2.6, 3.4, 3.8),     # before 1919: tall rooms, narrow windows far apart
    2: (2.4, 3.0, 3.4),     # 1919-1945
    3: (2.3, 2.8, 3.0),     # 1946-1975
    4: (2.0, 3.0, 3.4),     # after 1975: wider windows, closer
    5: (2.4, 3.0, 3.4),     # year unknown
}
NO_WINDOWS = ("Gebaeude_Nebengebaeude", "Unterstand", "Gebaeude_Industrie", "Gebaeude_Landwirtschaft", "Pfeiler")


# Register (gwr) categories and classes whose ground floor is a shop, restaurant or office front: gkat 1030
# (houses with other use, mostly shops below the flats) and 1040 (partly housing); gklas 1230 shops, 1231
# restaurants, 1211 hotels (offices, 1220, mostly sit in ordinary houses in the old town: left out).
SHOP_GKAT = (1030, 1040)
SHOP_GKLAS = (1230, 1231, 1211)
# Buildings with no flats in them: the register's category 1060 (no housing) or 1080 (special building), or a class of
# non-residential buildings (12xx: hotels, offices, shops, schools, hospitals, churches ...). Their windows have no
# folding shutters (the banks and stores of Paradeplatz showed green shutters on every window).
NON_RESIDENTIAL_GKAT = (1060, 1080)


def facade_style(properties, year, points, bridge, use=None):
    """(code, pitch, floor height, ground floor height, floors filed, shopfront, floors, business) of a building's facades; code 0 =
    no windows; business: no flats in it (no shutters). use = (floors, gkat, gklas) of the building register: with the floors filed, the floor height is
    the wall's height over them (the ground floor keeps its share), else the style's."""
    kind = str(properties.get("art_txt") or properties.get("objektart") or "")
    height = points[:, 2].max() - points[:, 2].min()
    if bridge or any(word in kind for word in NO_WINDOWS) or height < 4.0:
        return (0, 1.0, 3.0, 3.0, False, False)
    code = 5 if year is None else 1 if year < 1919 else 2 if year < 1946 else 3 if year < 1976 else 4
    pitch, floor, ground_floor = FACADE_STYLES[code]
    floors, gkat, gklas = (use or (0, 0, 0))[:3]
    shop = gkat in SHOP_GKAT or gklas in SHOP_GKLAS or (use is not None and len(use) > 3 and bool(use[3]))
    if shop:
        ground_floor = max(ground_floor, 3.8)
    business = gkat in NON_RESIDENTIAL_GKAT or 1200 <= gklas < 1300
    return (code, pitch, floor, ground_floor, floors > 0, shop, floors, business)


FIT_COUNT = {"walls_floor_from_register": 0, "walls_floor_from_style": 0}


def wall_planes(faces):
    """{id(face): (u axis, u start, length, eave)} of the walls of one building, grouped into planes: walls whose
    normals are within 3 degrees and that lie within 0.4 m of one plane. swissBUILDINGS3D cuts a wall into
    triangles and slivers; on its own a sliver narrower than a window pitch got no windows (Paradeplatz showed
    long blank walls with seams), and every piece started its own columns. A plane gives one grid to all its pieces."""
    groups = []
    for face in faces:
        if face["kind"] != "WallSurface":
            continue
        normal = np.asarray(face["normal"], dtype=np.float64)
        flat = np.array([normal[0], normal[1], 0.0])
        if np.linalg.norm(flat) < 0.5:
            continue
        flat /= np.linalg.norm(flat)
        coords = np.vstack(face["rings"])
        d = float(coords[:, :2].mean(axis=0) @ flat[:2])
        for group in groups:
            if group["n"] @ flat > 0.9986 and abs(d - group["d"]) < 0.4:
                group["faces"].append((face, coords))
                break
        else:
            groups.append({"n": flat, "d": d, "faces": [(face, coords)]})
    frames = {}
    for group in groups:
        axis = np.asarray(group["faces"][0][0]["u_axis"], dtype=np.float64)
        points = np.vstack([c for _, c in group["faces"]])
        u = points @ axis
        u0, u1 = float(u.min()), float(u.max())
        # The top of the wall along it: at every 0.5 m the highest point of any piece there. A piece's eave is the
        # lowest of that top over the piece's own width. (The lowest top corner of the plane was wrong where a low
        # annex or a step shares the plane: Paradeplatz showed 30 m walls with windows only to 14 m.)
        samples = np.arange(u0, u1 + 0.25, 0.5)
        top = np.full(len(samples), -np.inf)
        for _, coords in group["faces"]:
            for ring in [coords]:
                pu, pz = ring @ axis, ring[:, 2]
                nu, nz = np.roll(pu, -1), np.roll(pz, -1)
                for a_u, a_z, b_u, b_z in zip(pu, pz, nu, nz):
                    lo, hi = min(a_u, b_u), max(a_u, b_u)
                    pick = (samples >= lo - 1e-6) & (samples <= hi + 1e-6)
                    if not pick.any():
                        continue
                    if hi - lo < 1e-6:
                        z_at = np.full(pick.sum(), max(a_z, b_z))
                    else:
                        z_at = a_z + (b_z - a_z) * (samples[pick] - a_u) / (b_u - a_u)
                    top[pick] = np.maximum(top[pick], z_at)
        for face, coords in group["faces"]:
            fu = coords @ axis
            lo, hi = float(fu.min()), float(fu.max())
            inner = (samples >= lo + 0.3) & (samples <= hi - 0.3)
            if not inner.any():
                inner = (samples >= lo - 0.26) & (samples <= hi + 0.26)
            values = top[inner]
            values = values[np.isfinite(values)]
            eave = float(values.min()) if len(values) else float(coords[:, 2].max())
            frames[id(face)] = (axis, u0, u1 - u0, eave)
    return frames


def facade_grid(coords, face, style, ground, frame=None, layout=None):
    """(second UV, colour alpha, third UV) of a wall's vertices. Second UV: x in window pitches from the start of
    the window columns, which are centred on the wall (a window where 0 <= x < columns and frac(x) is near 0.5);
    y = floors above the ground floor (negative in the ground floor). Both run straight across the wall, so they
    can be interpolated. Third UV: (columns + (ground floor height - 2) / 4, floor height + 10 for a shopfront). Alpha = (code + 8 * rows) / 255: the style and the number of
    upper-floor rows of windows that fit under the wall's eave (the lowest of its top corners), so a gable or a
    roof edge cuts no window in half. layout: a dict that gets the grid (for the balconies)."""
    code, pitch, floor, ground_floor = style[:4]
    none = (np.full((len(coords), 2), -1.0), np.zeros(len(coords)), np.zeros((len(coords), 2)))
    if code == 0 or ground is None:
        return none
    if frame is not None:
        axis, u_start, length, eave = frame
        u = coords @ axis - u_start
    else:
        axis = np.asarray(face["u_axis"], dtype=np.float64)
        u_start = float((coords @ axis).min())
        u = coords @ face["u_axis"]
        u = u - u.min()
        length = float(u.max())
        z = coords[:, 2]
        tops = z[z > z.min() + 1.0]
        eave = float(tops.min()) if len(tops) else float(z.max())
    columns = int(length // pitch)
    if columns < 1:
        return none
    z = coords[:, 2]
    # The city's register counts more floors than stand under the eave (qc_floors.py over 50 000 buildings: a
    # one-family house of 1931 has 4, i.e. cellar, ground floor, upper floor, attic): the upper floors under the
    # eave are the filed floors less 1, 2 or 3, whichever gives the likelier storey (nearest 2.9 m, 2.5-4.5 m).
    # A house's ground floor is then a storey + 0.3 m; a shop's keeps its 3.8 m.
    filed = style[6] if len(style) > 6 else 0
    shop = len(style) > 5 and style[5]
    upper = None
    height = eave - ground
    if filed >= 2 and height > 4.0:
        fits = []
        for n in (filed - 1, filed - 2, filed - 3):
            if n < 1:
                continue
            storey = (height - ground_floor - 0.4) / n if shop else (height - 0.9) / (n + 1)
            if 2.5 <= storey <= 4.5:
                fits.append((abs(storey - 2.9), storey, n))
        if fits:
            _, floor, upper = min(fits)
            if not shop:
                ground_floor = floor + 0.3
    FIT_COUNT["walls_floor_from_register" if upper is not None else "walls_floor_from_style"] += 1
    # a window of row r reaches up to 0.8 of its floor; keep 0.3 m below the eave
    rows = int(np.clip(np.floor((eave - 0.3 - ground - ground_floor) / floor - 0.8) + 1, 0, 31))
    if upper is not None:
        rows = min(rows, upper)
    if eave - ground < ground_floor:
        return none
    start = (length - columns * pitch) / 2.0
    if layout is not None:
        layout.update({"axis": axis, "u_start": u_start, "start": start, "pitch": pitch, "columns": columns,
                       "rows": rows, "floor": floor, "ground_floor": ground_floor, "ground": ground, "eave": eave})
    x = (u - start) / pitch
    y = (z - ground - ground_floor) / floor
    # third UV: (columns, floor height in metres + 10 for a shopfront ground floor + 20 for a building with no flats)
    # (the fraction of the columns carries the ground floor's height: 2 m + 4 m x fraction)
    size = np.column_stack([np.full(len(coords), float(columns) + float(np.clip((ground_floor - 2.0) / 4.0, 0.0, 0.99))),
                            np.full(len(coords), floor + (10.0 if len(style) > 5 and style[5] else 0.0)
                            + (20.0 if len(style) > 7 and style[7] else 0.0))])
    return np.column_stack([x, y]), np.full(len(coords), (code + 8 * rows) / 255.0), size


def build_buildings(cell, terrain, out_dir):
    owned, stats, margin = cell_buildings(cell, terrain)
    # bridge decks (cell_bridges.py): after cell_buildings, so their colour is not measured as a building's
    x0, y0, x1, y1 = (cell["bounds"][0] - E0, cell["bounds"][1] - N0, cell["bounds"][2] - E0, cell["bounds"][3] - N0)
    tiles = route_ground_in(cell)
    bridges, stats["bridges"] = cell_bridges.bridges_of(
        cell, Patch(terrain, (x0 - BRIDGE_REACH, y0 - BRIDGE_REACH), (x1 + BRIDGE_REACH, y1 + BRIDGE_REACH)).sample,
        lambda x, y: bool(on_route_ground(tiles, x, y)))
    owned.update(bridges)
    objects, stats["survey_objects"] = cell_bridges.objects_of(
        cell, Patch(terrain, (x0 - 20.0, y0 - 20.0), (x1 + 20.0, y1 + 20.0)).sample,
        lambda x, y: bool(on_route_ground(tiles, x, y)))
    owned.update(objects)
    if not owned:
        return None, stats
    by_egid, year_points, uses, use_points = construction_years(cell, margin)
    # for the balconies: the street axes, and every building's footprint (its roof rings, flat) with its box
    streets = []
    for feature in cell_data.cell_features(cell, "tbl_routennetz", margin=20.0):
        if (feature.get("properties") or {}).get("fuss") == 1 and (feature.get("properties") or {}).get("velo") != 1:
            continue
        geometry = feature.get("geometry") or {}
        parts = geometry.get("coordinates") or []
        for part in ([parts] if geometry.get("type") == "LineString" else parts):
            if len(part) > 1:
                streets.append(np.asarray(part, dtype=np.float64)[:, :2] - (E0, N0))
    footprints = [(gid_, ring[:, :2]) for gid_, (polygons_, _) in owned.items()
                  for kind_, rings_ in polygons_ if kind_ == "RoofSurface" for ring in rings_]
    footprint_boxes = (np.array([[r[:, 0].min(), r[:, 1].min(), r[:, 0].max(), r[:, 1].max()] for _, r in footprints])
                       if footprints else np.zeros((0, 4)))
    balcony_count = 0
    everything = np.vstack([ring for polygons, _ in owned.values() for _, rings in polygons for ring in rings])
    patch = Patch(terrain, everything[:, :2].min(axis=0), everything[:, :2].max(axis=0))

    positions, uvs, colours, triangles, slots, offset = [], [], [], [], [], 0
    years, year_source, lowered, sunk, walls, roofs = [], {"egid": 0, "nearest": 0, "none": 0}, 0, [], 0, 0
    canopies = 0
    facade_uvs, alphas, facade_sizes = [], [], []
    facade_stats = {"floors_from_register": 0, "floors_from_style": 0, "shopfronts": 0}
    for key in FIT_COUNT:
        FIT_COUNT[key] = 0
    measured = {"walls": 0, "roofs": 0}
    beyond_sunk, beyond_ground = [], []      # swissBUILDINGS3D against swissALTI3D: do they stand on the ground?
    for gid, (polygons, properties) in owned.items():
        swisstopo = properties.get("source") == B3D_LAYER
        points = np.vstack([ring for _, rings in polygons for ring in rings])
        centre = (points[:, :2].min(axis=0) + points[:, :2].max(axis=0)) / 2
        # year of construction: the register entry of this building, else the nearest entry within 25 m
        year = None
        try:
            year = by_egid.get(int(properties.get("egid")))
        except (TypeError, ValueError):
            pass
        if year is not None:
            year_source["egid"] += 1
        elif len(year_points):
            distance = np.hypot(year_points[:, 0] - centre[0], year_points[:, 1] - centre[1])
            if distance.min() <= 25.0:
                year = int(year_points[distance.argmin(), 2])
                year_source["nearest"] += 1
        if year is None:
            year_source["none"] += 1
            wall_colour = pick(PLASTER_UNKNOWN, gid)
        else:
            years.append(year)
            wall_colour = pick(next(palette for before, palette in PLASTER if year < before), gid)
        real = measured_colour(gid, "wall")
        if real is not None:
            wall_colour = real
            measured["walls"] += 1
        bridge = properties.get("source") == "bridge"
        if bridge:
            wall_colour = np.array(properties.get("wall", cell_bridges.CONCRETE))

        # The walls must reach into the ground. Most of the model's walls already go a few metres below it; where
        # the foot of a building stands higher than the lowest ground along its walls, the foot is pulled down.
        wall_rings = [ring for kind, rings in polygons if kind == "WallSurface" for ring in rings]
        canopy = False
        use = None
        try:
            use = uses.get(int(properties.get("egid")))
        except (TypeError, ValueError):
            pass
        if use is None and len(use_points):
            distance = np.hypot(use_points[:, 0] - centre[0], use_points[:, 1] - centre[1])
            if distance.min() <= 15.0:
                use = tuple(int(v) for v in use_points[distance.argmin(), 2:])
        style = facade_style(properties, year, points, bridge, use)
        with_balconies = bool(style[0]) and not bridge and balconies.qualifies(use, year)
        extra_positions, extra_triangles, extra_kinds = [], [], []
        if style[0]:
            facade_stats["floors_from_register" if style[4] else "floors_from_style"] += 1
            facade_stats["shopfronts"] += int(style[5])
        building_ground = None
        if wall_rings and not bridge and not (swisstopo and properties.get("objektart") in B3D_BRIDGES):
            wall_points = np.vstack(wall_rings)
            foot = wall_points[:, 2].min()
            along = []
            for ring in wall_rings:
                following = np.roll(ring, -1, axis=0)
                steps = np.maximum(1, np.ceil(np.hypot(*(following - ring)[:, :2].T) / STEP)).astype(int)
                for a, b, n in zip(ring, following, steps):
                    along.append(a[:2] + (b[:2] - a[:2]) * (np.arange(n) / n)[:, None])
            along = np.vstack(along)
            ground_along = patch.sample(along[:, 0], along[:, 1])
            ground_low, ground_high = float(ground_along.min()), float(ground_along.max())
            building_ground = float(np.median(ground_along))
            if swisstopo and not properties.get("fresh"):
                beyond_sunk.append(ground_low - foot)
                if properties.get("ground") is not None:      # GELAENDEPUNKT, LN02 -> local, less the ground here
                    beyond_ground.append(float(properties["ground"]) - Z0 + LN02_TO_LOCAL - ground_low)
            elif not swisstopo and properties.get("source") != "survey":
                sunk.append(ground_low - foot)
            # A canopy (a shelter roof, a covered walk) is a slab on posts: the model has no posts, only the slab's
            # edges, a metre or so high and several metres up. Pulled down, its lowest edge became a wedge of wall
            # from the slab to the street (Schaffhauserplatz). It keeps its height and is seen from below.
            canopy = foot - ground_high >= 1.5 and (properties.get("art_txt") == "Unterstand"
                                                     or points[:, 2].max() - foot <= CANOPY_SPAN)
            if canopy:
                canopies += 1
            elif foot > ground_low - 0.3:
                lowered += 1
                target = ground_low - 0.5
                polygons = [(kind, [np.column_stack([ring[:, :2], np.where(ring[:, 2] < foot + 0.05, target, ring[:, 2])])
                                    if kind == "WallSurface" else ring for ring in rings]) for kind, rings in polygons]

        # swissBUILDINGS3D is a triangle mesh: its slivers are kept, or the mesh would have pinholes. A roof
        # without walls (a canopy, an open hall) is seen from below: it gets both sides.
        faces = lod2.faces_of([(gid, polygons)], 1e-4 if swisstopo else 0.05)
        both_sides = (swisstopo and not wall_rings) or canopy
        roof_faces = [face for face in faces if face["kind"] == "RoofSurface"]
        area = sum(lod2.newell_normal(face["rings"][0])[1] for face in roof_faces)
        steep = sum(lod2.newell_normal(face["rings"][0])[1] for face in roof_faces if abs(face["normal"][2]) < 0.97)
        pitched = area > 0 and steep / area > 0.4
        if not pitched:
            roof_colour = pick(ROOF_FLAT, gid, "roof")
        elif year is not None and year >= 1975:
            roof_colour = pick(ROOF_SHEET if hashlib.md5(str(gid).encode()).digest()[2] % 2 else ROOF_TILE, gid, "roof")
        else:
            roof_colour = pick(ROOF_TILE, gid, "roof")
        real = measured_colour(gid, "roof")
        if real is not None:
            roof_colour = real
            measured["roofs"] += 1
        if bridge:
            roof_colour = np.array(properties.get("top", cell_bridges.ROAD))

        frames = wall_planes(faces)
        for face in faces:
            rings, normal = face["rings"], face["normal"]
            coords = np.vstack(rings)
            wall = face["kind"] == "WallSurface"
            for a, b, c in tessellate_polygon([[Vector(p) for p in ring] for ring in rings]):
                face_normal = np.cross(coords[b] - coords[a], coords[c] - coords[a])
                triangles.append((a + offset, b + offset, c + offset) if face_normal @ normal >= 0.0
                                 else (a + offset, c + offset, b + offset))
                slots.append(0 if wall else 1)
                if both_sides:
                    triangles.append(triangles[-1][::-1])
                    slots.append(slots[-1])
            # UV in metres along and up the face (walls: v = height above local zero), for tiling materials
            v = coords[:, 2] if wall else coords @ face["v_axis"]
            uvs.append(np.column_stack([coords @ face["u_axis"], v]))
            layout = {} if wall and with_balconies else None
            grid, alpha, size = (facade_grid(coords, face, style, building_ground, frames.get(id(face)), layout)
                                 if wall and not canopy
                                 else (np.full((len(coords), 2), -1.0), np.zeros(len(coords)), np.zeros((len(coords), 2))))
            if layout:
                probe_box = coords[:, :2].min(axis=0) - 3.0, coords[:, :2].max(axis=0) + 3.0
                near = np.nonzero((footprint_boxes[:, 0] <= probe_box[1][0]) & (footprint_boxes[:, 2] >= probe_box[0][0])
                                  & (footprint_boxes[:, 1] <= probe_box[1][1]) & (footprint_boxes[:, 3] >= probe_box[0][1]))[0]
                others = [footprints[i][1] for i in near if footprints[i][0] != gid]
                for part_positions, part_triangles, part_kind in balconies.wall_balconies(coords, face, layout, gid, year, others, streets):
                    extra_positions.append(part_positions)
                    extra_triangles.append(part_triangles)
                    extra_kinds.append(part_kind)
                    balcony_count += 1
            facade_uvs.append(grid)
            alphas.append(alpha)
            facade_sizes.append(size)
            colours.append(np.tile(wall_colour if wall else roof_colour, (len(coords), 1)))
            positions.append(coords)
            offset += len(coords)
            walls += wall
            roofs += not wall
        # the balconies of the building: wall slot, no windows, the plaster a little lighter
        light = np.clip(np.asarray(wall_colour, dtype=np.float64) * 1.12 + 0.02, 0.0, 1.0)
        metal = np.array([0.10, 0.105, 0.11])
        for part_positions, part_triangles, part_kind in zip(extra_positions, extra_triangles, extra_kinds):
            count = len(part_positions)
            triangles.extend((part_triangles + offset).tolist())
            slots.extend([0] * len(part_triangles))
            uvs.append(part_positions[:, :2].copy())
            facade_uvs.append(np.full((count, 2), -1.0))
            alphas.append(np.zeros(count))
            facade_sizes.append(np.zeros((count, 2)))
            colours.append(np.tile(metal if part_kind == "metal" else light, (count, 1)))
            positions.append(part_positions)
            offset += count
    if not triangles:
        return None, stats
    positions = np.vstack(positions)
    name = "CB_" + cell["id"]
    obj = mesh_object(name, positions, np.array(triangles), np.vstack(uvs), np.vstack(colours), slots,
                      (WALL_SLOT, ROOF_SLOT), facade_uvs=np.vstack(facade_uvs), alpha=np.concatenate(alphas),
                      facade_size=np.vstack(facade_sizes))
    export_fbx(obj, os.path.join(out_dir, name + ".fbx"))
    sunk = np.array(sunk) if sunk else np.zeros(1)
    if beyond_sunk:
        stats["swissbuildings3d"].update({
            "foot_below_ground_m": {"median": round(float(np.median(beyond_sunk)), 2),
                                    "min": round(float(min(beyond_sunk)), 2), "max": round(float(max(beyond_sunk)), 2)},
            "terrain_point_above_ground_m": {"median": round(float(np.median(beyond_ground)), 2),
                                             "min": round(float(min(beyond_ground)), 2),
                                             "max": round(float(max(beyond_ground)), 2)} if beyond_ground else None})
    stats.update({
        "walls": int(walls), "roofs": int(roofs), "vertices": len(positions), "triangles": len(triangles),
        "slots": [WALL_SLOT, ROOF_SLOT],
        "min": positions.min(axis=0).round(2).tolist(), "max": positions.max(axis=0).round(2).tolist(),
        "year_from": year_source, "year_median": int(np.median(years)) if years else None,
        "year_range": [int(min(years)), int(max(years))] if years else None,
        "foot_below_ground_m": {"median": round(float(np.median(sunk)), 2), "min": round(float(sunk.min()), 2),
                                "max": round(float(sunk.max()), 2)},
        "feet_lowered": lowered, "canopies": canopies, "balcony_parts": balcony_count, "facades": dict(facade_stats, **FIT_COUNT),
        "shown": sorted(str(gid) for gid in owned), "measured_colours": measured,
        "colours": colour_state(owned)})
    return obj, stats


# ---- trees ----------------------------------------------------------------------------------------------------

def build_trees(cell, heights, out_dir):
    """The cadastre's trees standing in the cell: [x, y, z, crown, height, kind], sizes as build_street.py."""
    x0, y0, x1, y1 = (cell["bounds"][0] - E0, cell["bounds"][1] - N0, cell["bounds"][2] - E0, cell["bounds"][3] - N0)
    this_year = time.localtime().tm_year
    trees = []
    tiles, on_route = route_ground_in(cell), 0
    for feature in cell_data.cell_features(cell, "baumkataster_baumstandorte", margin=0.0):
        properties = feature["properties"]
        for point in points_of(feature):
            x, y = point[0] - E0, point[1] - N0
            if not (x0 <= x < x1 and y0 <= y < y1):
                continue
            if tiles and bool(on_route_ground(tiles, x, y)):
                on_route += 1                       # the route's street has the trees on its own ground
                continue
            crown = number(properties.get("kronendurchmesser"), 0.0) or 0.0
            match = re.search(r"H\S*he:\s*(?:(\d+)-(\d+)|[<>]\s*(\d+))", str(properties.get("baumtyptext") or ""))
            if match and match.group(1):
                tall = (float(match.group(1)) + float(match.group(2))) / 2.0
            elif match:
                tall = float(match.group(3)) * (0.7 if "<" in match.group(0) else 1.15)
            else:
                tall = 9.0
            planted = number(properties.get("pflanzjahr"))
            if planted and planted > this_year - 11:
                tall = min(tall, 3.0 + (this_year - planted) * 0.5)      # young trees have not reached their class yet
            if crown <= 0.5:
                crown = max(2.0, tall * 0.55)
            genus = str(properties.get("baumgattunglat") or "")
            z = float(lattice_sample(heights, x0, y0, x, y))
            trees.append([round(x, 2), round(y, 2), round(z, 2), round(crown, 1), round(tall, 1),
                          tree_kind(genus, str(properties.get("baumnamelat") or ""))])
    trees.sort()
    kinds = {}
    for tree in trees:
        kinds[str(tree[5])] = kinds.get(str(tree[5]), 0) + 1
    with open(os.path.join(out_dir, "trees.json"), "w", encoding="utf-8") as handle:
        json.dump({"cell": cell["id"], "source": "baumkataster_baumstandorte",
                   "fields": ["x", "y", "z", "crown", "height", "kind"],
                   "about": "local metres (frame.py); kind as build_street.tree_kind", "trees": trees},
                  handle, separators=(",", ":"))
    return trees, {"trees": len(trees), "left_to_route": on_route, "kinds": dict(sorted(kinds.items()))}


# ---- a cell ---------------------------------------------------------------------------------------------------

def build_cell(cell, terrain, keep_objects=False):
    out_dir = os.path.join(OUT_DIR, cell["id"])
    os.makedirs(out_dir, exist_ok=True)
    started = time.perf_counter()
    stages, objects = {}, []

    def stage(name, since, stats):
        now, peak = memory_mb()
        stages[name] = {"seconds": round(time.perf_counter() - since, 2), "memory_mb": round(now), "peak_mb": round(peak)}
        stages[name].update(stats)

    t = time.perf_counter()
    ground, heights, stats = build_ground(cell, terrain, out_dir)
    stage("ground", t, stats)
    t = time.perf_counter()
    shells, stats = build_buildings(cell, terrain, out_dir)
    stage("shells", t, stats)
    t = time.perf_counter()
    trees, stats = build_trees(cell, heights, out_dir)
    stage("trees", t, stats)

    for obj in (ground, shells):
        if obj is None:
            continue
        if keep_objects:
            objects.append(obj)
        else:
            discard(obj)
    stale = os.path.join(out_dir, "CB_" + cell["id"] + ".fbx")
    if shells is None and os.path.isfile(stale):
        os.remove(stale)
    outputs = {name: {"bytes": os.path.getsize(os.path.join(out_dir, name))}
               for name in sorted(os.listdir(out_dir)) if name != "cell.json"}
    now, peak = memory_mb()
    record = {
        "id": cell["id"], "level": LEVEL, "zone": cell["zone"], "bounds": cell["bounds"],
        "local_bounds": [cell["bounds"][0] - E0, cell["bounds"][1] - N0, cell["bounds"][2] - E0, cell["bounds"][3] - N0],
        "frame": {"e0": E0, "n0": N0, "z0": Z0, "ln02_to_local": LN02_TO_LOCAL},
        "done": time.strftime("%Y-%m-%dT%H:%M:%S"), "seconds": round(time.perf_counter() - started, 2),
        "peak_mb": round(peak), "stages": stages, "outputs": outputs,
        "stats": {"buildings": stages["shells"].get("buildings", 0), "walls": stages["shells"].get("walls", 0),
                  "swissbuildings3d": stages["shells"]["swissbuildings3d"]["buildings"],
                  "fresh": len(stages["shells"]["fresh"]["buildings"]), "demolished": len(stages["shells"]["demolished"]),
                  "left_to_route": len(stages["shells"].get("left_to_route", [])),
                  "measured_walls": stages["shells"].get("measured_colours", {}).get("walls", 0),
                  "measured_roofs": stages["shells"].get("measured_colours", {}).get("roofs", 0),
                  "trees": stages["trees"]["trees"], "ground_triangles": stages["ground"]["triangles"],
                  "route_ground_tiles": len(stages["ground"]["route_ground"]),
                  "building_triangles": stages["shells"].get("triangles", 0)}}
    with open(os.path.join(out_dir, "cell.json"), "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=1)
    log(f"{cell['id']}: {record['seconds']:.1f} s (ground {stages['ground']['seconds']:.1f}, shells "
        f"{stages['shells']['seconds']:.1f}, trees {stages['trees']['seconds']:.1f}), {record['stats']['buildings']} "
        f"buildings, {record['stats']['trees']} trees, {sum(o['bytes'] for o in outputs.values()) / 1e6:.1f} MB, "
        f"memory {now:.0f} MB, peak {peak:.0f} MB")
    return record, objects, trees


# ---- which cells ----------------------------------------------------------------------------------------------

def route_build_cells(document):
    """Cells the route build (build_city.py) already covers: those one of its ground tiles lies in. Without that
    build's list, the cells within its building range of the track."""
    size = document["grid"]["cell"]
    covered = set()
    if os.path.isfile(ROUTE_BUILD):
        with open(ROUTE_BUILD, encoding="utf-8") as handle:
            meshes = json.load(handle)["meshes"]
        for mesh in meshes:
            if mesh.get("kind") == "ground":
                covered.add((math.floor((mesh["min"][0] + 1.0) / size), math.floor((mesh["min"][1] + 1.0) / size)))
    if not covered:
        covered = {(c["ix"], c["iy"]) for c in document["cells"] if 0.0 <= c["route_dist"] <= 230.0}
    return covered


def pilot_cells(document, count):
    """The `count` city cells nearest the route outside the route build, as one patch: the nearest first, then
    always the nearest cell that shares an edge with one already chosen."""
    covered = route_build_cells(document)
    free = [c for c in document["cells"] if c["zone"] == "city" and c["city_fraction"] >= 0.999
            and (c["ix"], c["iy"]) not in covered]
    chosen = free[:1]
    while len(chosen) < count:
        have = {(c["ix"], c["iy"]) for c in chosen}
        following = next((c for c in free if (c["ix"], c["iy"]) not in have and any(
            (c["ix"] + dx, c["iy"] + dy) in have for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))), None)
        if following is None:
            break
        chosen.append(following)
    return chosen


# ---- check pictures -------------------------------------------------------------------------------------------

def tree_markers(trees):
    """All trees as green double cones, one mesh (only for the pictures)."""
    if not trees:
        return None
    ring = np.array([[math.cos(a), math.sin(a)] for a in np.arange(6) * math.pi / 3])
    positions, triangles = [], []
    for index, (x, y, z, crown, tall, _) in enumerate(trees):
        base = index * 8
        middle = z + max(2.0, tall * 0.55)
        positions.append([x, y, z])
        positions.extend([x + r[0] * crown / 2, y + r[1] * crown / 2, middle] for r in ring)
        positions.append([x, y, z + tall])
        for i in range(6):
            j = (i + 1) % 6
            triangles.append((base, base + 1 + j, base + 1 + i))
            triangles.append((base + 7, base + 1 + i, base + 1 + j))
    positions = np.array(positions)
    colours = np.tile([0.16, 0.36, 0.14], (len(positions), 1))
    return mesh_object("Trees", positions, triangles, np.zeros((len(positions), 2)), colours, slot_names=("Trees",))


def render_views(cells, records, name):
    """Oblique pictures of the built cells from the south-west: all of them, and close on the middle of the
    patch, where the cells meet. Returns the paths."""
    check = os.path.join(OUT_DIR, "_check")
    os.makedirs(check, exist_ok=True)
    scene = bpy.context.scene
    low = np.array([min(c["bounds"][0] for c in cells) - E0, min(c["bounds"][1] for c in cells) - N0])
    high = np.array([max(c["bounds"][2] for c in cells) - E0, max(c["bounds"][3] for c in cells) - N0])
    z = float(np.mean([r["stages"]["ground"]["z"] for r in records]))
    centre = Vector(((low[0] + high[0]) / 2, (low[1] + high[1]) / 2, z))
    span = float(max(high - low))

    world = bpy.data.worlds.new("Sky")
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    if background is not None:
        background.inputs[0].default_value = (0.75, 0.83, 0.95, 1.0)
        background.inputs[1].default_value = 0.5
    scene.world = world
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN"))
    sun.data.energy = 2.5
    sun.rotation_euler = (math.radians(50.0), 0.0, math.radians(-35.0))
    scene.collection.objects.link(sun)
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    camera.data.lens = 50.0
    camera.data.clip_start, camera.data.clip_end = 1.0, 20000.0
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.resolution_x, scene.render.resolution_y = 1920, 1200
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"

    # the middle of the shared edge of two cells that lies nearest the middle of the patch
    edges = []
    for a in cells:
        for b in cells:
            if (b["ix"], b["iy"]) == (a["ix"] + 1, a["iy"]):
                edges.append((a["bounds"][2] - E0, (a["bounds"][1] + a["bounds"][3]) / 2 - N0))
            if (b["ix"], b["iy"]) == (a["ix"], a["iy"] + 1):
                edges.append(((a["bounds"][0] + a["bounds"][2]) / 2 - E0, a["bounds"][3] - N0))
    seam = min(edges or [tuple(centre[:2])], key=lambda p: math.hypot(p[0] - centre[0], p[1] - centre[1]))
    views = [("all", centre, Vector((-0.55, -1.0, 0.95)) * span * 1.15),
             ("seam", Vector((seam[0], seam[1], z)), Vector((-0.5, -1.0, 0.8)) * 170.0),
             ("top", centre, Vector((0.0, -0.001, 1.0)) * span * 1.9)]
    paths = []
    for view, target, offset in views:
        camera.location = target + offset
        camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
        path = os.path.join(check, f"{name}_{view}.png")
        scene.render.filepath = path
        for engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "CYCLES"):
            try:
                scene.render.engine = engine
                if engine == "CYCLES":
                    scene.cycles.samples = 24
                bpy.ops.render.render(write_still=True)
                break
            except Exception as error:  # noqa: BLE001
                log(f"render with {engine} failed: {error}")
        if os.path.isfile(path):
            paths.append(path)
            log(f"picture ({scene.render.engine}) -> {path}")
    return paths


# ---- main -----------------------------------------------------------------------------------------------------

def main():
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(prog="build_cell.py", description="City cells without the photo mesh (level C0).")
    parser.add_argument("cells", nargs="*", help="cell ids, e.g. C_2_0")
    parser.add_argument("--pilot", type=int, default=0, metavar="N",
                        help="the N cells nearest the route outside the route build, as one patch")
    parser.add_argument("--render", action="store_true", help="write check pictures of the built cells")
    args = parser.parse_args(arguments)

    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    document = cell_data.load_cells()
    cells = [document["by_id"][name] for name in args.cells]
    if args.pilot:
        cells += [c for c in pilot_cells(document, args.pilot) if c not in cells]
    if not cells:
        parser.error("give cell ids or --pilot N")
    log(f"level {LEVEL}, {len(cells)} cells: {' '.join(c['id'] for c in cells)}")

    terrain = CityTerrain()
    started = time.perf_counter()
    records, objects, trees = [], [], []
    for cell in cells:
        record, kept, cell_trees = build_cell(cell, terrain, keep_objects=args.render)
        records.append(record)
        objects += kept
        trees += cell_trees
    seconds = time.perf_counter() - started
    now, peak = memory_mb()
    if terrain.missing:
        log(f"WARNING: no swissALTI3D tile for {sorted(terrain.missing)}")
    log(f"{len(cells)} cells in {seconds:.1f} s ({seconds / len(cells):.1f} s per cell), peak memory {peak:.0f} MB")
    summary = {"level": LEVEL, "cells": [r["id"] for r in records], "seconds": round(seconds, 2),
               "seconds_per_cell": round(seconds / len(cells), 2), "peak_mb": round(peak),
               "per_cell": {r["id"]: {"seconds": r["seconds"], "peak_mb": r["peak_mb"], "buildings": r["stats"]["buildings"],
                                      "trees": r["stats"]["trees"],
                                      "bytes": sum(o["bytes"] for o in r["outputs"].values())} for r in records}}
    if args.render:
        tree_markers(trees)
        summary["pictures"] = render_views(cells, records, "pilot" if args.pilot else cells[0]["id"])
    with open(os.path.join(OUT_DIR, "last_run.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=1)


if __name__ == "__main__":
    main()
