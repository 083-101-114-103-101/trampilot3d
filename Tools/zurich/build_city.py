"""Builds the real city around the route: clean building shapes and street surface with real photo textures.

    blender --background --factory-startup --python Tools/zurich/build_city.py

Sources (all Stadt Zürich, CC0; see fetch_mesh.py and fetch_city.py):
  * 3D-Mesh 2025: photo-textured mesh from a flight. Real colours, but melted shapes at street level.
  * Bauten - Dachmodell (LoD2): clean wall and roof polygons of every building.
  * Amtliche Vermessung, Baumkataster: footprints, bridges and tree positions (to find the bare ground).

What it does:
  1. Loads the mesh tiles near the route and moves them into the game's local frame.
  2. Derives a bare-ground height model from them (buildings, bridges, trees and vehicles removed).
  3. Builds the LoD2 buildings in groups and projects the photo mesh onto their walls and roofs
     (a texture bake), so the game shows straight walls with the real facade photos.
  4. Builds the ground as a smooth surface and projects the street photos onto it (real markings and
     tracks; parked cars become flat pictures instead of lumps).

Output in RawData/zurich/build: CB_*.fbx/.jpg (buildings), GR_*.fbx/.jpg (ground), city.json, ground.npz.
Import into Unreal with Tools/import-city.py. Set TRAMPILOT_CITY_TEST=1 for a small test area.
"""
import json
import math
import os
import re
import shutil
import struct
import sys
import time

import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import tessellate_polygon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lod2  # noqa: E402
import lv95  # noqa: E402
from lod2 import newell_normal  # noqa: E402
from fetch_mesh import load_route_wgs84  # noqa: E402
from frame import E0, N0, Z0  # noqa: E402
from geo_utils import (Terrain, blur, dilate, fill_holes, load_features, opening, polygons_of,  # noqa: E402
                       rasterize_polygon)

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
MESH_DIR = os.path.join(PROJECT, "RawData", "zurich", "mesh")
CITY_DIR = os.path.join(PROJECT, "RawData", "zurich", "city")
OUT_DIR = os.path.join(PROJECT, "RawData", "zurich", "build")
PHOTO_DIR = os.path.join(OUT_DIR, "_photo")

TEST = os.environ.get("TRAMPILOT_CITY_TEST") == "1"
GROUND_ONLY = os.environ.get("TRAMPILOT_CITY_ONLY") == "ground"   # keep the baked buildings, redo terrain and ground
BUILDING_RANGE = 90.0 if TEST else 230.0   # buildings within this distance of the track (m)
GROUND_RANGE = 70.0 if TEST else 150.0     # ground within this distance of the track (m)
TILE_RANGE = 130.0 if TEST else 1e9
TEST_TRACK_FRACTION = 0.78                 # test area: around this point of the route
GROUND_TILE = 128.0     # size of a ground tile (m)
GROUND_STEP = 2.0       # ground mesh resolution (m)
ATLAS = 4096            # ground textures; the building atlases are laid out in lod2.py
CHUNK = 4               # mesh tiles per bake-source chunk side
PAD = 2
RASTER_CELL = 0.5

COMPONENT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def log(message):
    print("build-city: " + message, flush=True)


# --------------------------------------------------------------------------- photo mesh tiles

def read_b3dm(path):
    """Patches of one tile: (geocentric positions Nx3 float64, uv Nx2, triangles Mx3, jpeg bytes)."""
    with open(path, "rb") as handle:
        data = handle.read()
    magic, _, _, ftj, ftb, btj, btb = struct.unpack("<4sIIIIII", data[:28])
    if magic != b"b3dm":
        raise RuntimeError(f"{path} is not a b3dm tile")
    feature_table = json.loads(data[28:28 + ftj].decode("utf-8").strip() or "{}")
    rtc = np.array(feature_table.get("RTC_CENTER", [0.0, 0.0, 0.0]), dtype=np.float64)
    glb = memoryview(data)[28 + ftj + ftb + btj + btb:]
    json_length = struct.unpack("<I", glb[12:16])[0]
    gltf = json.loads(bytes(glb[20:20 + json_length]).decode("utf-8"))
    binary = glb[20 + json_length + 8:]

    def accessor(index):
        spec = gltf["accessors"][index]
        view = gltf["bufferViews"][spec["bufferView"]]
        dtype = np.dtype(COMPONENT[spec["componentType"]])
        width = WIDTH[spec["type"]]
        offset = view.get("byteOffset", 0) + spec.get("byteOffset", 0)
        stride = view.get("byteStride") or dtype.itemsize * width
        if stride == dtype.itemsize * width:
            array = np.frombuffer(binary, dtype=dtype, count=spec["count"] * width, offset=offset)
        else:
            raw = np.frombuffer(binary, dtype=np.uint8, count=stride * spec["count"], offset=offset)
            array = raw.reshape(spec["count"], stride)[:, :dtype.itemsize * width].copy().view(dtype)
        array = array.reshape(spec["count"], width)
        if spec.get("normalized") and dtype.kind == "u":
            array = array.astype(np.float32) / np.iinfo(dtype).max
        return array

    patches = []

    def visit(node_index, parent):
        node = gltf["nodes"][node_index]
        local = np.eye(4)
        if "matrix" in node:
            local = np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T
        elif "translation" in node:
            local[:3, 3] = node["translation"]
        if "rotation" in node or "scale" in node:
            raise RuntimeError("Tile nodes with rotation/scale are not supported")
        world = parent @ local
        if "mesh" in node:
            for primitive in gltf["meshes"][node["mesh"]]["primitives"]:
                if primitive.get("mode", 4) != 4:
                    continue
                positions = accessor(primitive["attributes"]["POSITION"]).astype(np.float64)
                uv = accessor(primitive["attributes"]["TEXCOORD_0"]).astype(np.float32)
                triangles = accessor(primitive["indices"]).astype(np.int64).reshape(-1, 3)
                y_up = positions @ world[:3, :3].T + world[:3, 3]
                # glTF is y-up, 3D Tiles content is z-up: (x, y, z) -> (x, -z, y)
                geocentric = np.column_stack([y_up[:, 0], -y_up[:, 2], y_up[:, 1]]) + rtc
                material = gltf["materials"][primitive["material"]]
                texture = gltf["textures"][material["pbrMetallicRoughness"]["baseColorTexture"]["index"]]
                view = gltf["bufferViews"][gltf["images"][texture["source"]]["bufferView"]]
                start = view.get("byteOffset", 0)
                patches.append((geocentric, uv, triangles, bytes(binary[start:start + view["byteLength"]])))
        for child in node.get("children", []):
            visit(child, world)

    for root in gltf["scenes"][gltf.get("scene", 0)]["nodes"]:
        visit(root, np.eye(4))
    return patches


def to_local(geocentric):
    east, north, height = lv95.ecef_to_lv95(geocentric[:, 0], geocentric[:, 1], geocentric[:, 2])
    return np.column_stack([east - E0, north - N0, height - Z0])


def decode_jpeg(jpeg, name):
    """Decodes with Blender's image loader: float32 pixels, top row first, shape (h, w, 4)."""
    path = os.path.join(PHOTO_DIR, name + ".tmp.jpg")
    with open(path, "wb") as handle:
        handle.write(jpeg)
    image = bpy.data.images.load(path, check_existing=False)
    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    bpy.data.images.remove(image)
    os.remove(path)
    return pixels.reshape(height, width, 4)[::-1]


def next_pow2(value):
    return 1 << max(0, math.ceil(math.log2(max(1, value))))


def resize(pixels, height, width):
    """Bilinear resample of an (h, w, 4) image."""
    source_height, source_width = pixels.shape[:2]
    ys = (np.arange(height) + 0.5) * source_height / height - 0.5
    xs = (np.arange(width) + 0.5) * source_width / width - 0.5
    y0 = np.clip(np.floor(ys).astype(np.int32), 0, source_height - 1)
    x0 = np.clip(np.floor(xs).astype(np.int32), 0, source_width - 1)
    y1 = np.clip(y0 + 1, 0, source_height - 1)
    x1 = np.clip(x0 + 1, 0, source_width - 1)
    fy = np.clip(ys - y0, 0.0, 1.0)[:, None, None].astype(np.float32)
    fx = np.clip(xs - x0, 0.0, 1.0)[None, :, None].astype(np.float32)
    top = pixels[y0][:, x0] * (1.0 - fx) + pixels[y0][:, x1] * fx
    bottom = pixels[y1][:, x0] * (1.0 - fx) + pixels[y1][:, x1] * fx
    return top * (1.0 - fy) + bottom * fy


def emission_material(name, image):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    emission = nodes.new("ShaderNodeEmission")
    output = nodes.new("ShaderNodeOutputMaterial")
    material.node_tree.links.new(texture.outputs["Color"], emission.inputs["Color"])
    material.node_tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
    nodes.active = texture
    return material


def mesh_object(name, positions, triangles, uv, material):
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(positions))
    mesh.vertices.foreach_set("co", np.asarray(positions, dtype=np.float32).ravel())
    triangles = np.asarray(triangles, dtype=np.int32)
    mesh.loops.add(triangles.size)
    mesh.loops.foreach_set("vertex_index", triangles.ravel())
    mesh.polygons.add(len(triangles))
    mesh.polygons.foreach_set("loop_start", np.arange(0, triangles.size, 3, dtype=np.int32))
    mesh.polygons.foreach_set("loop_total", np.full(len(triangles), 3, dtype=np.int32))
    layer = mesh.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv", np.asarray(uv, dtype=np.float32)[triangles.ravel()].ravel())
    mesh.update()
    mesh.validate()
    mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def photo_chunk(name, patches):
    """One bake source: several tiles merged, with their textures in one atlas."""
    grid = next_pow2(math.ceil(math.sqrt(len(patches))))
    largest = max(max(p[3].shape[0], p[3].shape[1]) for p in patches)
    cell = 512 if largest <= 640 else next_pow2(largest + 2 * PAD)
    inner = cell - 2 * PAD
    size = grid * cell
    atlas = np.zeros((size, size, 4), dtype=np.float32)
    atlas[:, :, 3] = 1.0
    positions, uvs, triangles, offset = [], [], [], 0
    for index, (local, uv, tris, pixels) in enumerate(patches):
        if max(pixels.shape[0], pixels.shape[1]) > inner:
            pixels = resize(pixels, min(pixels.shape[0], inner), min(pixels.shape[1], inner))
        height, width = pixels.shape[:2]
        row0, col0 = (index // grid) * cell, (index % grid) * cell
        atlas[row0:row0 + cell, col0:col0 + cell] = np.pad(
            pixels, ((PAD, cell - height - PAD), (PAD, cell - width - PAD), (0, 0)), mode="edge")
        u = (col0 + PAD + np.clip(uv[:, 0], 0.0, 1.0) * width) / size
        v = (row0 + PAD + np.clip(uv[:, 1], 0.0, 1.0) * height) / size
        uvs.append(np.column_stack([u, 1.0 - v]))
        positions.append(local)
        triangles.append(tris + offset)
        offset += len(local)
    image = bpy.data.images.new(name, size, size, alpha=False)
    image.pixels.foreach_set(atlas[::-1].ravel())
    image.pack()
    positions = np.vstack(positions)
    obj = mesh_object(name, positions, np.vstack(triangles), np.vstack(uvs), emission_material(name, image))
    obj.hide_render = True
    return obj, positions


# --------------------------------------------------------------------------- terrain

def build_terrain(points, track):
    """Bare-ground heights: lowest mesh point per cell, without buildings, bridges, trees and vehicles."""
    x0, y0 = np.floor(points[:, 0].min()), np.floor(points[:, 1].min())
    columns = ((points[:, 0] - x0) / RASTER_CELL).astype(np.int32)
    rows = ((points[:, 1] - y0) / RASTER_CELL).astype(np.int32)
    grid = np.full((rows.max() + 1, columns.max() + 1), np.inf, dtype=np.float32)
    np.minimum.at(grid, (rows, columns), points[:, 2])

    # Height datum: the LoD2 model is in metres above sea level (LN02), the mesh in ellipsoidal heights.
    # Roofs are the best-reconstructed part of an aerial mesh, so compare both models on larger roofs.
    coarse = 4   # 2 m cells: the mesh has few vertices on flat roofs
    shape = (grid.shape[0] // coarse + 1, grid.shape[1] // coarse + 1)
    total, count = np.zeros(shape), np.zeros(shape)
    np.add.at(total, (rows // coarse, columns // coarse), points[:, 2])
    np.add.at(count, (rows // coarse, columns // coarse), 1.0)
    differences = []
    for feature in load_features(CITY_DIR, "bauten_dachmodell_3d"):
        if feature["properties"].get("type") != "RoofSurface":
            continue
        for rings in polygons_of(feature):
            ring = np.asarray(rings[0], dtype=np.float64)
            normal, area = newell_normal(ring)
            if normal is None or area < 60.0 or abs(normal[2]) < 0.97:
                continue   # only large flat roofs: no slope, no eaves in the comparison
            centre = ring[:-1].mean(axis=0)
            row = int((centre[1] - N0 - y0) / RASTER_CELL) // coarse
            column = int((centre[0] - E0 - x0) / RASTER_CELL) // coarse
            if 0 <= row < shape[0] and 0 <= column < shape[1] and count[row, column] >= 2:
                differences.append(total[row, column] / count[row, column] - (centre[2] - Z0))
    ln02_to_local = float(np.median(differences)) if len(differences) >= 8 else 0.5
    log(f"height datum: local z = LN02 - {Z0:.0f} {ln02_to_local:+.2f} m (median over {len(differences)} roofs, "
        f"spread {np.percentile(differences, 25):+.2f}..{np.percentile(differences, 75):+.2f})" if differences
        else "height datum: no roofs to compare, assuming +0.50 m")

    origin = np.array([E0, N0])
    mask = np.zeros(grid.shape, dtype=bool)
    for feature in load_features(CITY_DIR, "av_bo_boflaeche_a"):
        if str(feature["properties"].get("art_txt", "")).startswith("Gebaeude"):
            for rings in polygons_of(feature):
                rasterize_polygon(mask, [np.asarray(r)[:, :2] - origin for r in rings], x0, y0, RASTER_CELL)
    for feature in load_features(CITY_DIR, "av_ei_flaechenelement_a"):
        if str(feature["properties"].get("art_txt", "")) in ("Bruecke_Passerelle", "Unterstand", "Bahnsteig"):
            for rings in polygons_of(feature):
                rasterize_polygon(mask, [np.asarray(r)[:, :2] - origin for r in rings], x0, y0, RASTER_CELL)
    mask = dilate(mask, 3)
    # trees: a disc as wide as the crown
    for feature in load_features(CITY_DIR, "baumkataster_baumstandorte"):
        geometry = feature["geometry"]
        if not geometry:
            continue
        tx, ty = geometry["coordinates"][0] - E0, geometry["coordinates"][1] - N0
        try:
            radius = float(feature["properties"].get("kronendurchmesser") or 6.0) / 2.0 + 1.0
        except ValueError:
            radius = 4.0
        r = int(math.ceil(radius / RASTER_CELL))
        row, column = int((ty - y0) / RASTER_CELL), int((tx - x0) / RASTER_CELL)
        if 0 <= row < grid.shape[0] and 0 <= column < grid.shape[1]:
            yy, xx = np.ogrid[-r:r + 1, -r:r + 1]
            disc = (yy * yy + xx * xx) <= r * r
            r0, r1 = max(0, row - r), min(grid.shape[0], row + r + 1)
            c0, c1 = max(0, column - r), min(grid.shape[1], column + r + 1)
            mask[r0:r1, c0:c1] |= disc[r0 - row + r:r1 - row + r, c0 - column + r:c1 - column + r]
    grid[mask] = np.inf

    # The street level is read only where the land survey says the ground is paved (streets, pavements, yards),
    # in blocks of 4 m, taking a low value of each block so that vehicles and people do not count. Blocks that
    # stand out above their surroundings (a ramp of the photo mesh under trees, a parked lorry) are dropped,
    # the gaps are closed from their edges and the result is smoothed. The quarter is nearly flat; anything
    # finer than this is noise of the photo mesh, and it showed in the game as humps in the street.
    paved = np.zeros(grid.shape, dtype=bool)
    for feature in load_features(CITY_DIR, "av_bo_boflaeche_a"):
        if str(feature["properties"].get("art_txt", "")).startswith("befestigt"):
            for rings in polygons_of(feature):
                rasterize_polygon(paved, [np.asarray(r)[:, :2] - origin for r in rings], x0, y0, RASTER_CELL)
    # Under the railway viaduct the photo mesh sees only the deck 14 m up: no street there. (The viaduct is
    # rebuilt by build_viaduct.py; its centre line and width are in viaduct.json from an earlier run.)
    viaduct_file = os.path.join(OUT_DIR, "viaduct.json")
    if os.path.isfile(viaduct_file):
        with open(viaduct_file, encoding="utf-8") as handle:
            viaduct = json.load(handle)
        line, reach = np.array(viaduct["line"]), viaduct["half_width"] + 3.0
        cy, cx = np.mgrid[0:grid.shape[0], 0:grid.shape[1]]
        under = np.zeros(grid.shape, dtype=bool)
        for px, py in line[::2]:
            r = int(reach / RASTER_CELL) + 1
            row, column = int((py - y0) / RASTER_CELL), int((px - x0) / RASTER_CELL)
            r0, r1 = max(0, row - r), min(grid.shape[0], row + r + 1)
            c0, c1 = max(0, column - r), min(grid.shape[1], column + r + 1)
            if r0 >= r1 or c0 >= c1:
                continue
            near = np.hypot((cx[r0:r1, c0:c1] + 0.5) * RASTER_CELL + x0 - px, (cy[r0:r1, c0:c1] + 0.5) * RASTER_CELL + y0 - py) < reach
            under[r0:r1, c0:c1] |= near
        # the Lettenviadukt as well: the photo mesh sees its deck, the arches below it are open
        bridges_file = os.path.join(OUT_DIR, "bridges.json")
        if os.path.isfile(bridges_file):
            with open(bridges_file, encoding="utf-8") as handle:
                for deck in json.load(handle)["decks"]:
                    if "Letten" in deck["name"]:
                        rasterize_polygon(under, [np.array(deck["ring"])], x0, y0, RASTER_CELL)
            under = dilate(under, 2)
        paved &= ~under
        grid[under] = np.inf
        log(f"viaduct: {under.sum() * RASTER_CELL ** 2:.0f} m2 of deck taken out of the ground")
    seen = np.where(paved & np.isfinite(grid), grid, np.nan)
    block = 8
    rows_c, columns_c = seen.shape[0] // block, seen.shape[1] // block
    blocks = seen[:rows_c * block, :columns_c * block].reshape(rows_c, block, columns_c, block).transpose(0, 2, 1, 3).reshape(rows_c, columns_c, -1)
    enough = np.isfinite(blocks).sum(axis=2) >= 6
    with np.errstate(all="ignore"):
        coarse = np.where(enough, np.nanpercentile(np.where(enough[:, :, None], blocks, 0.0), 20, axis=2), np.nan)
    for _ in range(2):
        filled = fill_holes(coarse)
        filled = np.nan_to_num(filled, nan=float(np.nanmedian(coarse)))
        padded = np.pad(filled, 5, mode="edge")
        around = np.median(np.stack([padded[dy:dy + rows_c, dx:dx + columns_c] for dy in range(0, 11, 2) for dx in range(0, 11, 2)]), axis=0)
        coarse = np.where(np.abs(coarse - around) > 0.6, np.nan, coarse)
    coarse = fill_holes(coarse)
    coarse = blur(np.nan_to_num(coarse, nan=float(np.nanmedian(coarse))), 8)
    cell_y, cell_x = np.meshgrid(y0 + (np.arange(grid.shape[0]) + 0.5) * RASTER_CELL, x0 + (np.arange(grid.shape[1]) + 0.5) * RASTER_CELL, indexing="ij")
    terrain = Terrain(coarse, x0, y0, RASTER_CELL * block).sample(cell_x, cell_y).astype(np.float32)

    # The tram runs at street level. Where the raster is far above the street along the track, something
    # spans it (road bridge, railway viaduct): cut those cells out and close the gap from both sides.
    inside = ((track[:, 0] > x0 + 1) & (track[:, 0] < x0 + terrain.shape[1] * RASTER_CELL - 1)
              & (track[:, 1] > y0 + 1) & (track[:, 1] < y0 + terrain.shape[0] * RASTER_CELL - 1))
    centre = track[inside]
    profile = Terrain(terrain, x0, y0, RASTER_CELL).sample(centre[:, 0], centre[:, 1])
    # street level near each point: the low end of what the track runs over within 130 m (the tram runs
    # along under the Hardbrücke for a stretch, so most of the nearby samples can be bridge deck)
    street = np.array([np.percentile(profile[np.linalg.norm(centre - p, axis=1) < 130.0], 10.0) for p in centre])
    radius = int(10.0 / RASTER_CELL)
    yy, xx = np.ogrid[-radius:radius + 1, -radius:radius + 1]
    disc = (yy * yy + xx * xx) <= radius * radius
    cut = np.zeros(terrain.shape, dtype=bool)
    for (px, py), level in zip(centre, street):
        row, column = int((py - y0) / RASTER_CELL), int((px - x0) / RASTER_CELL)
        r0, r1 = max(0, row - radius), min(terrain.shape[0], row + radius + 1)
        c0, c1 = max(0, column - radius), min(terrain.shape[1], column + radius + 1)
        window = terrain[r0:r1, c0:c1]
        cut[r0:r1, c0:c1] |= disc[r0 - row + radius:r1 - row + radius, c0 - column + radius:c1 - column + radius] & (window > level + 2.2)
    if cut.any():
        terrain[dilate(cut, 2)] = np.nan
        terrain = fill_holes(terrain)
    terrain = blur(terrain, 3)

    # Track bed: a tram track has an even gradient, the measured ground has small bumps. Smooth the height
    # along the track and press that into the terrain (fully within 2.5 m of the track, fading out to 7 m),
    # so that the rails the game draws lie exactly on the ground it shows.
    profile = Terrain(terrain, x0, y0, RASTER_CELL).sample(centre[:, 0], centre[:, 1])
    breaks = np.flatnonzero(np.linalg.norm(np.diff(centre, axis=0), axis=1) > 50.0) + 1
    stamps, levels = [], []
    for points, part in zip(np.split(centre, breaks), np.split(profile, breaks)):
        if len(points) < 2:
            continue
        even = np.convolve(np.pad(part, 6, mode="edge"), np.ones(13) / 13.0, mode="valid")
        along = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))])
        fine = np.arange(0.0, along[-1], RASTER_CELL)   # one stamp per raster cell, so no steps along the track
        stamps.append(np.column_stack([np.interp(fine, along, points[:, 0]), np.interp(fine, along, points[:, 1])]))
        levels.append(np.interp(fine, along, even))
    centre_fine, smooth_profile = np.vstack(stamps), np.concatenate(levels)
    radius = int(7.0 / RASTER_CELL)
    yy, xx = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    offsets = np.hypot(yy, xx) * RASTER_CELL
    nearest = np.full(terrain.shape, np.inf, dtype=np.float32)
    target = terrain.copy()
    for (px, py), level in zip(centre_fine, smooth_profile):
        row, column = int((py - y0) / RASTER_CELL), int((px - x0) / RASTER_CELL)
        r0, r1 = max(0, row - radius), min(terrain.shape[0], row + radius + 1)
        c0, c1 = max(0, column - radius), min(terrain.shape[1], column + radius + 1)
        local = offsets[r0 - row + radius:r1 - row + radius, c0 - column + radius:c1 - column + radius]
        closer = local < nearest[r0:r1, c0:c1]
        nearest[r0:r1, c0:c1][closer] = local[closer]
        target[r0:r1, c0:c1][closer] = level
    weight = np.clip((7.0 - nearest) / (7.0 - 2.5), 0.0, 1.0)
    terrain = terrain * (1.0 - weight) + target * weight

    result = Terrain(terrain, x0, y0, RASTER_CELL)
    heights = result.sample(centre[:, 0], centre[:, 1])
    log(f"terrain {terrain.shape[1]}x{terrain.shape[0]} cells, along the track {heights.min():.2f}..{heights.max():.2f} m")
    return result, ln02_to_local


# --------------------------------------------------------------------------- baking

def bake(target, image, sources, cage, max_distance):
    """Projects the emission colour of the source objects onto the target's image."""
    scene = bpy.context.scene
    settings = scene.render.bake
    settings.use_selected_to_active = True
    settings.cage_extrusion = cage
    settings.max_ray_distance = max_distance
    settings.margin = 3
    settings.use_clear = True
    if sources:
        # Blender bakes once per selected source object, so merge the nearby chunks into one first.
        copies = []
        for source in sources:
            copy = source.copy()
            copy.data = source.data.copy()
            copy.hide_render = False
            scene.collection.objects.link(copy)
            copies.append(copy)
        bpy.ops.object.select_all(action="DESELECT")
        for copy in copies:
            copy.select_set(True)
        bpy.context.view_layer.objects.active = copies[0]
        if len(copies) > 1:
            bpy.ops.object.join()
        merged = bpy.context.view_layer.objects.active
        bpy.ops.object.select_all(action="DESELECT")
        merged.select_set(True)
        target.select_set(True)
        bpy.context.view_layer.objects.active = target
        bpy.ops.object.bake(type="EMIT")
        merged_mesh = merged.data
        bpy.data.objects.remove(merged)
        bpy.data.meshes.remove(merged_mesh)
    pixels = np.empty(image.size[0] * image.size[1] * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    return pixels.reshape(image.size[1], image.size[0], 4)


def save_and_export(obj, image, pixels, mesh=True):
    image.pixels.foreach_set(pixels.ravel())
    image.filepath_raw = os.path.join(OUT_DIR, obj.name + ".jpg")
    image.file_format = "JPEG"
    image.save(quality=90)
    if not mesh:
        return
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.fbx(
        filepath=os.path.join(OUT_DIR, obj.name + ".fbx"), use_selection=True, object_types={"MESH"},
        mesh_smooth_type="FACE", apply_unit_scale=True, apply_scale_options="FBX_SCALE_NONE",
        axis_forward="-Z", axis_up="Y", bake_space_transform=False, path_mode="STRIP")


def sources_near(chunks, low, high, margin):
    return [obj for obj, cmin, cmax in chunks
            if cmin[0] <= high[0] + margin and cmax[0] >= low[0] - margin
            and cmin[1] <= high[1] + margin and cmax[1] >= low[1] - margin]


def bake_target(name, atlas=ATLAS):
    image = bpy.data.images.new(name, atlas, atlas, alpha=True)
    image.generated_color = (0.0, 0.0, 0.0, 0.0)
    return image, emission_material(name, image)


# --------------------------------------------------------------------------- buildings

def build_building_group(name, members, chunks, fallback):
    """One baked photo texture for the buildings of a grid square.

    The faces and their places in the texture come from lod2.layout_group, so that build_facades.py finds every
    wall again: it reads the walls as rectified facade images and exports the building shells.
    """
    layout, placements, density, atlas = lod2.layout_group(members)
    if not layout:
        return None
    faces = [(f["kind"], f["rings"], f["normal"], f["u_axis"], f["v_axis"], f["low"], f["size"]) for f in layout]

    positions, uvs, triangles, offset = [], [], [], 0
    for (kind, rings, normal, u_axis, v_axis, low, _), (px, py, _, _) in zip(faces, placements):
        coords = np.vstack(rings)
        tessellated = tessellate_polygon([[Vector(p) for p in ring] for ring in rings])
        for a, b, c in tessellated:
            face_normal = np.cross(coords[b] - coords[a], coords[c] - coords[a])
            triangles.append((a + offset, b + offset, c + offset) if face_normal @ normal >= 0.0
                             else (a + offset, c + offset, b + offset))
        u = (px + (coords @ u_axis - low[0]) * density) / atlas
        v = (py + (coords @ v_axis - low[1]) * density) / atlas
        positions.append(coords)
        uvs.append(np.column_stack([u, v]))
        offset += len(coords)
    positions = np.vstack(positions)

    image, material = bake_target(name, atlas)
    obj = mesh_object(name, positions, np.array(triangles), np.vstack(uvs), material)
    low, high = positions.min(axis=0), positions.max(axis=0)
    pixels = bake(obj, image, sources_near(chunks, low, high, 4.0), cage=1.2, max_distance=4.0)

    # Where the projection found nothing (hidden walls, gaps in the photo mesh) use the face's own average
    # colour, or the average of the whole group.
    hit = pixels[:, :, 3] > 0.5
    group_colour = pixels[hit][:, :3].mean(axis=0) if hit.any() else np.array(fallback)
    coverage = []
    for (px, py, w, h) in placements:
        region = pixels[max(0, py - 2):py + h + 2, max(0, px - 2):px + w + 2]
        region_hit = region[:, :, 3] > 0.5
        coverage.append(region_hit.mean())
        colour = region[region_hit][:, :3].mean(axis=0) if region_hit.mean() > 0.08 else group_colour
        region[~region_hit, :3] = colour
        region[:, :, 3] = 1.0
    pixels[:, :, 3] = 1.0
    save_and_export(obj, image, pixels, mesh=False)
    walls = [c for c, f in zip(coverage, faces) if f[0] == "WallSurface"]
    roofs = [c for c, f in zip(coverage, faces) if f[0] == "RoofSurface"]
    stats = {"name": name, "kind": "buildings", "buildings": len(members), "faces": len(faces),
             "triangles": len(triangles), "pixels_per_metre": round(density, 1),
             "photo_coverage": round(float(np.mean(coverage)), 2),
             "wall_coverage": round(float(np.mean(walls)), 2) if walls else None,
             "roof_coverage": round(float(np.mean(roofs)), 2) if roofs else None,
             "min": low.round(2).tolist(), "max": high.round(2).tolist()}
    return obj, image, stats


# --------------------------------------------------------------------------- ground

class GroundCover:
    """The land survey's ground cover as a picture per tile: red = carriageway, green = pavement, blue = lawn
    and planting, all three = water, none = other paved ground (yards, squares). The game's ground material
    turns the picture into clean asphalt, kerbs and grass (Tools/setup-graphics.py, M_GroundClean)."""

    KINDS = (("befestigt.Strasse_Weg.Strasse", (1, 0, 0)), ("befestigt.Bahn", (1, 0, 0)),
             ("befestigt.uebrige_befestigte.Parkplatz", (1, 0, 0)),
             ("befestigt.Trottoir", (0, 1, 0)), ("befestigt.Verkehrsinsel", (0, 1, 0)), ("befestigt.Strasse_Weg.Velo_Fussweg", (0, 1, 0)),
             ("humusiert", (0, 0, 1)), ("bestockt", (0, 0, 1)), ("Gewaesser", (1, 1, 1)))

    def __init__(self):
        origin = np.array([E0, N0])
        self.items = []
        for feature in load_features(CITY_DIR, "av_bo_boflaeche_a"):
            kind = str(feature["properties"].get("art_txt", ""))
            colour = next((c for prefix, c in self.KINDS if kind.startswith(prefix)), None)
            if colour is None:
                continue
            for rings in polygons_of(feature):
                local = [np.asarray(r)[:, :2] - origin for r in rings]
                self.items.append((local, local[0].min(axis=0), local[0].max(axis=0), colour))

    def picture(self, x0, y0, size, pixels):
        cell = size / pixels
        image = np.zeros((pixels, pixels, 3), dtype=np.float32)
        mask = np.zeros((pixels, pixels), dtype=bool)
        for rings, low, high, colour in self.items:
            if high[0] < x0 or low[0] > x0 + size or high[1] < y0 or low[1] > y0 + size:
                continue
            mask[:] = False
            rasterize_polygon(mask, rings, x0, y0, cell)
            image[mask] = colour
        # soften the edges by a pixel or two: the material draws the kerb where road and pavement meet
        for channel in range(3):
            image[:, :, channel] = blur(image[:, :, channel], 2)
        return image


def build_ground_tile(name, x0, y0, terrain, cover, atlas):
    count = int(GROUND_TILE / GROUND_STEP)
    xs = x0 + np.arange(count + 1) * GROUND_STEP
    ys = y0 + np.arange(count + 1) * GROUND_STEP
    gx, gy = np.meshgrid(xs, ys)
    gz = terrain.sample(gx, gy)
    positions = np.column_stack([gx.ravel(), gy.ravel(), gz.ravel()])
    uv = np.column_stack([(gx.ravel() - x0) / GROUND_TILE, (gy.ravel() - y0) / GROUND_TILE])
    index = np.arange((count + 1) * (count + 1)).reshape(count + 1, count + 1)
    a, b, c, d = index[:-1, :-1].ravel(), index[:-1, 1:].ravel(), index[1:, 1:].ravel(), index[1:, :-1].ravel()
    triangles = np.vstack([np.column_stack([a, b, c]), np.column_stack([a, c, d])])
    image, material = bake_target(name, atlas)
    obj = mesh_object(name, positions, triangles, uv, material)
    low, high = positions.min(axis=0), positions.max(axis=0)
    # No photo on the ground: it was blurred and stretched. The texture only says what kind of ground is where.
    pixels = np.ones((atlas, atlas, 4), dtype=np.float32)
    pixels[:, :, :3] = cover.picture(x0, y0, GROUND_TILE, atlas)
    save_and_export(obj, image, pixels)
    return obj, image, {"name": name, "kind": "ground", "triangles": len(triangles), "cover": "survey",
                        "min": low.round(2).tolist(), "max": high.round(2).tolist()}


# --------------------------------------------------------------------------- main

def main():
    started = time.time()
    kept, kept_datum = [], None
    if GROUND_ONLY:
        with open(os.path.join(OUT_DIR, "city.json"), encoding="utf-8") as handle:
            previous = json.load(handle)
        kept = [m for m in previous["meshes"] if m["kind"] == "buildings"]
        kept_datum = previous["frame"].get("building_datum", previous["frame"]["ln02_to_local"])
        for name in os.listdir(OUT_DIR):
            if name.startswith("GR_"):
                os.remove(os.path.join(OUT_DIR, name))
    elif os.path.isdir(OUT_DIR):
        shutil.rmtree(OUT_DIR)
    os.makedirs(PHOTO_DIR, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False

    lon, lat = zip(*load_route_wgs84())
    east, north, _ = lv95.wgs84_to_lv95(np.array(lon), np.array(lat))
    track = lod2.dense_track(np.column_stack([east - E0, north - N0]))
    focus = track[int(len(track) * TEST_TRACK_FRACTION / 2)] if TEST else None

    # 1. photo mesh tiles -> bake sources
    with open(os.path.join(MESH_DIR, "tiles.json"), encoding="utf-8") as handle:
        tiles = json.load(handle)["tiles"]
    groups = {}
    for tile in tiles:
        level, x, y = (int(v) for v in re.search(r"(\d+)-(\d+)-(\d+)\.b3dm$", tile["file"]).groups())
        groups.setdefault((level, x // CHUNK, y // CHUNK), []).append(tile)
    chunks, raster_points = [], []
    for (level, cx, cy), members in sorted(groups.items()):
        patches = []
        for tile in members:
            for index, (geocentric, uv, triangles, jpeg) in enumerate(read_b3dm(os.path.join(MESH_DIR, tile["file"]))):
                local = to_local(geocentric)
                if TEST and np.linalg.norm(local[:, :2].mean(axis=0) - focus) > TILE_RANGE:
                    continue
                patches.append((local, uv, triangles, decode_jpeg(jpeg, f"{tile['file']}_{index}")))
        if not patches:
            continue
        obj, positions = photo_chunk(f"PM_{level}_{cx}_{cy}", patches)
        chunks.append((obj, positions.min(axis=0), positions.max(axis=0)))
        raster_points.append(positions.astype(np.float32))
    points = np.vstack(raster_points)
    log(f"{len(chunks)} photo chunks, {len(points) / 1e6:.2f} M vertices, {time.time() - started:.0f} s")

    # 2. bare-ground terrain
    # For the track bed use the exact track of the route file when there is one (build_route.py has then
    # already snapped it to the surveyed axes); the OpenStreetMap outline is only the first-run fallback.
    exact = track
    route_file = os.path.join(PROJECT, "Content", "Data", "Route_EscherWyss_Limmatplatz.json")
    if os.path.isfile(route_file):
        with open(route_file, encoding="utf-8-sig") as handle:
            route = json.load(handle)
        if route.get("version", 1) >= 2:
            exact = np.vstack([np.array(t["points"])[:, :2] for t in route["tracks"]])
    terrain, ln02_to_local = build_terrain(points, exact)
    terrain.save(os.path.join(OUT_DIR, "ground.npz"))

    # building_datum: the height offset the building atlases were laid out with. build_facades.py needs exactly
    # that value to find the walls in the atlases again; a ground-only run keeps the buildings and their value.
    manifest = {"frame": {"e0": E0, "n0": N0, "z0": Z0, "ln02_to_local": round(ln02_to_local, 3),
                          "building_datum": kept_datum if GROUND_ONLY else ln02_to_local},
                "meshes": list(kept)}

    # 3. buildings: the photo atlases only; build_facades.py reads them and exports the meshes
    buildings = {} if GROUND_ONLY else lod2.load_buildings(
        CITY_DIR, np.column_stack([track, np.zeros(len(track))]), ln02_to_local, BUILDING_RANGE)
    if TEST:
        buildings = {gid: value for gid, value in buildings.items() if np.linalg.norm(value[0] - focus) < BUILDING_RANGE}
    building_groups = lod2.group_buildings(buildings)
    log(f"{len(buildings)} buildings in {len(building_groups)} groups")
    for count, (key, members) in enumerate(sorted(building_groups.items()), 1):
        result = build_building_group(lod2.group_name(key), members, chunks, (0.55, 0.54, 0.52))
        if result:
            obj, image, stats = result
            manifest["meshes"].append(stats)
            if not TEST:
                bpy.data.objects.remove(obj)
                bpy.data.images.remove(image)
        if count % 10 == 0 or count == len(building_groups):
            log(f"buildings {count}/{len(building_groups)} groups, {time.time() - started:.0f} s")

    # 4. ground
    cover = GroundCover()
    tile_keys = set()
    for x, y in track:
        r = GROUND_RANGE
        for tx in range(int((x - r) // GROUND_TILE), int((x + r) // GROUND_TILE) + 1):
            for ty in range(int((y - r) // GROUND_TILE), int((y + r) // GROUND_TILE) + 1):
                cx = min(max(x, tx * GROUND_TILE), (tx + 1) * GROUND_TILE)
                cy = min(max(y, ty * GROUND_TILE), (ty + 1) * GROUND_TILE)
                if math.hypot(cx - x, cy - y) <= r and (not TEST or math.hypot(cx - focus[0], cy - focus[1]) < GROUND_RANGE):
                    tile_keys.add((tx, ty))
    for count, (tx, ty) in enumerate(sorted(tile_keys), 1):
        # full detail (3 cm per pixel) where the tram drives, half of that further away
        nearest = min(math.hypot(min(max(x, tx * GROUND_TILE), (tx + 1) * GROUND_TILE) - x,
                                 min(max(y, ty * GROUND_TILE), (ty + 1) * GROUND_TILE) - y) for x, y in track)
        obj, image, stats = build_ground_tile(f"GR_{tx}_{ty}".replace("-", "m"), tx * GROUND_TILE, ty * GROUND_TILE,
                                              terrain, cover, 2048 if nearest < 45.0 else 1024)
        manifest["meshes"].append(stats)
        if not TEST:
            bpy.data.objects.remove(obj)
            bpy.data.images.remove(image)
        if count % 5 == 0 or count == len(tile_keys):
            log(f"ground {count}/{len(tile_keys)} tiles, {time.time() - started:.0f} s")

    with open(os.path.join(OUT_DIR, "city.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=1)
    shutil.rmtree(PHOTO_DIR, ignore_errors=True)
    coverage = [m["photo_coverage"] for m in manifest["meshes"] if m["kind"] == "buildings" and "photo_coverage" in m]
    log(f"done: {len(manifest['meshes'])} meshes, average photo coverage of buildings "
        f"{np.mean(coverage) if coverage else 0:.0%}, {time.time() - started:.0f} s")

    if TEST:
        # Street-level pictures of the result, to judge it without Unreal.
        for obj, _, _ in chunks:
            obj.hide_render = True
        world = bpy.data.worlds.new("Sky")
        world.use_nodes = True
        world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.5, 0.65, 0.9, 1.0)
        scene.world = world
        scene.cycles.samples = 8
        scene.render.resolution_x, scene.render.resolution_y = 1400, 780
        scene.view_settings.view_transform = "Standard"
        start = int(len(track) * TEST_TRACK_FRACTION / 2)
        for label, shift in (("a", -12), ("b", 4)):
            x, y = track[start + shift]
            nx, ny = track[start + shift + 3]
            camera_data = bpy.data.cameras.new(label)
            camera_data.sensor_fit = "HORIZONTAL"
            camera_data.angle = math.radians(80.0)
            camera_data.clip_start = 0.1
            camera = bpy.data.objects.new(label, camera_data)
            camera.location = (x, y, float(terrain.sample(x, y)) + 2.0)
            camera.rotation_euler = Vector((nx - x, ny - y, 0.0)).to_track_quat("-Z", "Y").to_euler()
            scene.collection.objects.link(camera)
            scene.camera = camera
            scene.render.filepath = os.path.join(OUT_DIR, f"preview-{label}.png")
            bpy.ops.render.render(write_still=True)


main()
