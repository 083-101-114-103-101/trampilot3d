"""Reads every building's wall and roof colour off the city's photo-textured 3D mesh. Colour only: the photos are
measured, never shown (the cells keep their clean tiling materials and take one colour per building).

    blender --background --factory-startup --python Tools/zurich/measure_colours.py -- C_3_2 C_3_3
    ... --                      all cells of cells.json that have no measurement yet
    ... -- --slice 2/6          the third of six shares of them (six processes side by side)
    ... -- --route-tiles        the tiles of the route in RawData/zurich/mesh instead of the 35 GB archive
    ... -- --route-buildings    measure the buildings the route build shows as well (for the comparison with what
                                build_facades.py measured and with the mappers' colours; written to raw/_route.json)
    ... -- --zone belt          only the belt's cells (the mesh ends at the city border: there only the orthophoto
                                over the roofs is read)
    ... -- --force              measure again

Runs in Blender only because build_cell.py does (the cell's buildings are asked from it, so both mean the same
buildings); the measuring is numpy. Per cell:

  * the buildings of the cell (build_cell.cell_buildings): LoD2 walls and roofs, swissBUILDINGS3D, fresh blocks;
  * the roofs drawn into a 0.5 m raster: which roof face lies over each point, and how high;
  * the leaf tiles of the mesh that touch those buildings, read straight out of the ZIP (mesh_tiles.py);
  * a mesh triangle is a ROOF sample when it faces up, lies over a roof face and within ROOF_NEAR of its plane;
    a WALL sample when it is upright, lies within WALL_NEAR of a wall's plane, between the wall's ends, and faces
    the way the wall does. Each triangle's texture is read at a few points, by its area;
  * the samples of a building are sorted by the direction their face looks (24 directions for walls; flat, and 12
    directions in two pitches for roofs), because the light of the flight day differs by direction. For each
    direction: plants are left out of walls (green), the ground floor of a tall house too, and the colours are
    sorted into three kinds (wall, glass, trim or shadow; roof, shadow, skylights): the largest is the surface,
    its median the raw colour.

Output: RawData/zurich/colours/raw/<cell>.json, {id: {"w": [[direction, r, g, b, m2, share of the largest kind,
share of green, median height above the foot], ...], "r": [[nx, ny, nz, r, g, b, m2, share, green, and the plain median r, g, b of all samples], ...],
"roof_m2": the model's roof area seen from above, "c": [x, y] its centre, "o": [r, g, b, pixels, share, plain median
r, g, b] the roof in swisstopo's orthophoto (the largest kind of surface there, and the median of all)}}:
linear RGB as photographed. colour_table.py takes the light out and makes the table the cells use.
"""
import argparse
import json
import math
import os
import sys
import time
import zlib

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cell_data  # noqa: E402
import lod2  # noqa: E402
import mesh_tiles  # noqa: E402
from frame import E0, N0  # noqa: E402
from geo_utils import rasterize_polygon  # noqa: E402

COLOUR_DIR = os.path.join(cell_data.RAW_DIR, "colours")
RAW_OUT = os.path.join(COLOUR_DIR, "raw")
ROUTE_MESH = os.path.join(cell_data.RAW_DIR, "mesh")
ORTHO_DIR = os.path.join(cell_data.RAW_DIR, "ortho", "city")
LEVEL = 14
PIXEL = 0.5             # roof raster (m)
ROOF_NEAR = 1.2         # a roof sample lies this near the model's roof plane (m)
WALL_NEAR = 0.7         # a wall sample lies this near the model's wall plane (m)
WALL_ENDS = 0.15        # and this far inside the wall's ends
PER_SAMPLE = 0.06       # one texture sample per this much triangle (m2), at most MAX_SAMPLES a triangle
MAX_SAMPLES = 12
WALL_BINS = 24
MIN_BIN = 3.0           # a direction with less than this much seen surface (m2) is not reported
GROUND_FLOOR = 4.2      # on a house taller than TALL the lowest metres are left out (shops, plinths)
TALL = 8.5
KEEP_TILES = 260        # tiles kept decoded between neighbouring cells

TO_LINEAR = np.power(np.arange(256) / 255.0, 2.2)


def log(message):
    print(f"measure-colours: {message}", flush=True)


def luminance(rgb):
    return rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722


# ---- the tiles ------------------------------------------------------------------------------------------------

class RouteTiles:
    """The leaf tiles fetch_mesh.py put into RawData/zurich/mesh (those within 260 m of the track)."""

    def __init__(self):
        with open(os.path.join(ROUTE_MESH, "tiles.json"), encoding="utf-8") as handle:
            tiles = json.load(handle)["tiles"]
        self.tiles = [{"path": tile["file"], "box": mesh_tiles.region_box(tile["region"])} for tile in tiles]

    def index(self, level=LEVEL):
        return self.tiles

    def read(self, name):
        with open(os.path.join(ROUTE_MESH, name), "rb") as handle:
            return handle.read()


class Tiles:
    """Decoded tiles, the last KEEP_TILES of them: per triangle centre, unit normal, area, uv; the texture."""

    def __init__(self, source, level=LEVEL):
        self.source = source
        self.grid = mesh_tiles.TileGrid(source.index(level))
        self.kept = {}
        self.read = 0

    def get(self, tile):
        name = tile["path"]
        if name in self.kept:
            self.kept[name] = self.kept.pop(name)
            return self.kept[name]
        patches = []
        for geocentric, uv, triangles, jpeg in mesh_tiles.read_b3dm(self.source.read(name)):
            if not len(triangles):
                continue
            corners = mesh_tiles.to_local(geocentric)[triangles]
            cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
            length = np.linalg.norm(cross, axis=1)
            fine = length > 1e-6
            if not fine.any():
                continue
            patches.append({"centre": corners[fine].mean(axis=1), "normal": cross[fine] / length[fine, None],
                            "area": length[fine] / 2.0, "uv": uv[triangles[fine]],
                            "pixels": mesh_tiles.decode_jpeg(jpeg), "seed": zlib.crc32(name.encode("utf-8"))})
        while len(self.kept) >= KEEP_TILES:
            del self.kept[next(iter(self.kept))]
        self.kept[name] = patches
        self.read += 1
        return patches


def sample_texture(patch, chosen, rng):
    """Texture colours under the triangles `chosen` of a patch: (which of `chosen` each sample belongs to,
    uint8 RGB, the area each sample stands for)."""
    area = patch["area"][chosen]
    count = np.clip(np.ceil(area / PER_SAMPLE), 1, MAX_SAMPLES).astype(np.int64)
    of = np.repeat(np.arange(len(chosen)), count)
    r1, r2 = np.sqrt(rng.random(len(of))), rng.random(len(of))
    weights = np.column_stack([1.0 - r1, r1 * (1.0 - r2), r1 * r2])
    uv = (patch["uv"][chosen][of] * weights[:, :, None]).sum(axis=1)
    height, width = patch["pixels"].shape[:2]
    column = np.clip((uv[:, 0] * width).astype(np.int64), 0, width - 1)
    row = np.clip((uv[:, 1] * height).astype(np.int64), 0, height - 1)       # glTF: v runs down from the top row
    return of, patch["pixels"][row, column], (area / count)[of]


# ---- the orthophoto -------------------------------------------------------------------------------------------

class Ortho:
    """swisstopo's orthophoto by km square (fetch_ortho.py --city), 0.5 m; the last four squares in memory."""

    def __init__(self):
        self.kept = {}

    def square(self, ke, kn):
        key = (ke, kn)
        if key not in self.kept:
            path = os.path.join(ORTHO_DIR, f"block_{ke * 1000}_{kn * 1000 + 1000}.jpg")
            pixels = None
            if os.path.isfile(path):
                import OpenImageIO as oiio
                image = oiio.ImageInput.open(path)
                if image is not None:
                    pixels = np.asarray(image.read_image(format="uint8"))
                    image.close()
                    pixels = pixels.reshape(pixels.shape[0], pixels.shape[1], -1)[:, :, :3]
            while len(self.kept) >= 4:
                del self.kept[next(iter(self.kept))]
            self.kept[key] = pixels
        return self.kept[key]

    def at(self, x, y):
        """uint8 RGB at local points, and which of them have a photo."""
        east, north = np.asarray(x) + E0, np.asarray(y) + N0
        out = np.zeros((len(east), 3), dtype=np.uint8)
        have = np.zeros(len(east), dtype=bool)
        ke, kn = np.floor(east / 1000.0).astype(np.int64), np.floor(north / 1000.0).astype(np.int64)
        for key in {(int(a), int(b)) for a, b in zip(ke, kn)}:
            pixels = self.square(*key)
            if pixels is None:
                continue
            member = (ke == key[0]) & (kn == key[1])
            per = pixels.shape[0] / 1000.0
            column = np.clip(((east[member] - key[0] * 1000.0) * per).astype(np.int64), 0, pixels.shape[1] - 1)
            row = np.clip(((key[1] * 1000.0 + 1000.0 - north[member]) * per).astype(np.int64), 0, pixels.shape[0] - 1)
            out[member] = pixels[row, column]
            have[member] = True
        return out, have


# ---- one colour out of many samples ---------------------------------------------------------------------------

def is_green(linear):
    """Plants: clearly green and not grey (as build_facades.py sorts out the trees before a wall)."""
    r, g, b = linear[:, 0], linear[:, 1], linear[:, 2]
    return ((g > r * 1.08) & (g > b * 1.12) & (luminance(linear) > 0.03)
            & ((linear.max(axis=1) - linear.min(axis=1)) > 0.24 * linear.max(axis=1) + 0.01))


def dominant(srgb):
    """(linear RGB of the largest of three kinds of surface among the samples, its share). `srgb`: (n, 3) in 0..1.
    The kinds are found by colour, starting from a dark, a middle and a light tone (as build_facades.py reads a
    wall): on a wall they are plaster, glass and trim or shadow."""
    if len(srgb) > 6000:
        srgb = srgb[:: len(srgb) // 6000 + 1]
    tone = luminance(srgb)
    centres = np.array([np.median(srgb[np.abs(tone - q) <= np.abs(tone - q).min() + 0.02], axis=0)
                        for q in np.percentile(tone, [15, 50, 85])])
    kind = np.zeros(len(srgb), dtype=np.int64)
    for _ in range(8):
        kind = np.linalg.norm(srgb[:, None, :] - centres[None], axis=2).argmin(axis=1)
        for k in range(3):
            if (kind == k).any():
                centres[k] = srgb[kind == k].mean(axis=0)
    counts = np.bincount(kind, minlength=3)
    members = kind == int(counts.argmax())
    return np.power(np.median(srgb[members], axis=0), 2.2), float(counts.max()) / len(srgb)


# ---- a cell ---------------------------------------------------------------------------------------------------

def roof_bin(normal):
    """0 = flat; else 1 + direction (12) + 12 for the steeper ones."""
    if normal[2] > 0.985:
        return 0
    direction = int((math.atan2(normal[1], normal[0]) % (2 * math.pi)) / (2 * math.pi) * 12) % 12
    return 1 + direction + (12 if normal[2] < 0.8 else 0)


def measure(buildings, tiles, ortho=None):
    """{id: record} for `buildings` {id: polygons}; see the top of the file."""
    gids = list(buildings)
    if not gids:
        return {}, {"tiles": 0, "samples": 0}
    # --- the model's faces
    wall_rows, roof_faces = [], []
    low, high = np.full(2, np.inf), np.full(2, -np.inf)
    centres = []
    for number, gid in enumerate(gids):
        everything = np.vstack([ring for _, rings in buildings[gid] for ring in rings])
        centres.append((everything[:, :2].min(axis=0) + everything[:, :2].max(axis=0)) / 2)
        for face in lod2.faces_of([(gid, buildings[gid])], 1e-3):
            points = np.vstack(face["rings"])
            low, high = np.minimum(low, points[:, :2].min(axis=0)), np.maximum(high, points[:, :2].max(axis=0))
            normal = face["normal"]
            if face["kind"] == "WallSurface" and abs(normal[2]) < 0.3 and face["size"][0] > 2 * WALL_ENDS + 0.3:
                direction = int((math.atan2(normal[1], normal[0]) % (2 * math.pi)) / (2 * math.pi) * WALL_BINS) % WALL_BINS
                wall_rows.append((number, direction, points[0], normal, face["u_axis"], face["v_axis"],
                                  face["low"][0] + WALL_ENDS, face["low"][0] + face["size"][0] - WALL_ENDS,
                                  face["low"][1], face["low"][1] + face["size"][1],
                                  points[:, 0].min() - 1.0, points[:, 1].min() - 1.0,
                                  points[:, 0].max() + 1.0, points[:, 1].max() + 1.0))
            elif face["kind"] == "RoofSurface" and abs(normal[2]) > 0.2:
                roof_faces.append((number, face["rings"], points, normal if normal[2] > 0 else -normal))
    gx0, gy0 = math.floor(low[0]) - 2.0, math.floor(low[1]) - 2.0
    shape = (int(math.ceil((high[1] - gy0 + 2.0) / PIXEL)), int(math.ceil((high[0] - gx0 + 2.0) / PIXEL)))
    face_at = np.full(shape, -1, dtype=np.int32)
    z_at = np.full(shape, -1e9, dtype=np.float32)
    roof_owner = np.array([face[0] for face in roof_faces], dtype=np.int64)
    roof_normal = np.array([face[3] for face in roof_faces], dtype=np.float64).reshape(-1, 3)
    roof_kind = np.array([roof_bin(normal) for normal in roof_normal], dtype=np.int64)
    for index, (number, rings, points, normal) in enumerate(roof_faces):
        c0 = max(0, int((points[:, 0].min() - gx0) / PIXEL) - 1)
        r0 = max(0, int((points[:, 1].min() - gy0) / PIXEL) - 1)
        c1 = min(shape[1], int((points[:, 0].max() - gx0) / PIXEL) + 2)
        r1 = min(shape[0], int((points[:, 1].max() - gy0) / PIXEL) + 2)
        if c1 <= c0 or r1 <= r0:
            continue
        mask = np.zeros((r1 - r0, c1 - c0), dtype=bool)
        rasterize_polygon(mask, rings, gx0 + c0 * PIXEL, gy0 + r0 * PIXEL, PIXEL)
        if not mask.any():
            continue
        rows, columns = np.nonzero(mask)
        x, y = gx0 + (c0 + columns + 0.5) * PIXEL, gy0 + (r0 + rows + 0.5) * PIXEL
        z = points[0, 2] - (normal[0] * (x - points[0, 0]) + normal[1] * (y - points[0, 1])) / normal[2]
        higher = z > z_at[r0 + rows, c0 + columns]
        face_at[r0 + rows[higher], c0 + columns[higher]] = index
        z_at[r0 + rows[higher], c0 + columns[higher]] = z[higher]
    roof_m2 = np.zeros(len(gids))
    covered = face_at >= 0
    if covered.any():
        roof_m2 = np.bincount(roof_owner[face_at[covered]], minlength=len(gids)) * PIXEL * PIXEL

    walls = None
    if wall_rows:
        walls = {"owner": np.array([w[0] for w in wall_rows]), "bin": np.array([w[1] for w in wall_rows]),
                 "point": np.array([w[2] for w in wall_rows]), "normal": np.array([w[3] for w in wall_rows]),
                 "u": np.array([w[4] for w in wall_rows]), "v": np.array([w[5] for w in wall_rows]),
                 "limits": np.array([w[6:10] for w in wall_rows]), "box": np.array([w[10:14] for w in wall_rows])}

    # --- the samples
    got = {"owner": [], "key": [], "rgb": [], "weight": [], "z": [], "face": []}
    used = 0
    for tile in tiles.grid.touching(low[0] - 1.0, low[1] - 1.0, high[0] + 1.0, high[1] + 1.0):
        box = tile["box"]
        # only tiles over a building: its roof raster, or a wall's box
        c0, c1 = max(0, int((box[0] - gx0) / PIXEL)), min(shape[1], int((box[2] - gx0) / PIXEL) + 1)
        r0, r1 = max(0, int((box[1] - gy0) / PIXEL)), min(shape[0], int((box[3] - gy0) / PIXEL) + 1)
        over_roof = c1 > c0 and r1 > r0 and bool(covered[r0:r1, c0:c1].any())
        near = None
        if walls is not None:
            near = np.nonzero((walls["box"][:, 0] < box[2]) & (walls["box"][:, 2] > box[0])
                              & (walls["box"][:, 1] < box[3]) & (walls["box"][:, 3] > box[1]))[0]
        if not over_roof and (near is None or not len(near)):
            continue
        used += 1
        for patch in tiles.get(tile):
            centre, normal = patch["centre"], patch["normal"]
            rng = np.random.default_rng(patch["seed"])
            # roofs
            if over_roof:
                column = ((centre[:, 0] - gx0) / PIXEL).astype(np.int64)
                row = ((centre[:, 1] - gy0) / PIXEL).astype(np.int64)
                inside = (normal[:, 2] > 0.35) & (column >= 0) & (column < shape[1]) & (row >= 0) & (row < shape[0])
                chosen = np.nonzero(inside)[0]
                face = face_at[row[chosen], column[chosen]]
                fits = (face >= 0) & (np.abs(centre[chosen, 2] - z_at[row[chosen], column[chosen]]) < ROOF_NEAR)
                chosen, face = chosen[fits], face[fits]
                if len(chosen):
                    of, rgb, weight = sample_texture(patch, chosen, rng)
                    got["owner"].append(roof_owner[face][of])
                    got["key"].append(100 + roof_kind[face][of])
                    got["face"].append(face[of])
                    got["rgb"].append(rgb)
                    got["weight"].append(weight)
                    got["z"].append(centre[chosen, 2][of])
            # walls
            if near is not None and len(near):
                upright = np.nonzero(np.abs(normal[:, 2]) < 0.5)[0]
                if len(upright):
                    offset = centre[upright][:, None, :] - walls["point"][near][None]
                    distance = np.einsum("twk,wk->tw", offset, walls["normal"][near])
                    along = centre[upright] @ walls["u"][near].T
                    up = centre[upright] @ walls["v"][near].T
                    limits = walls["limits"][near]
                    fits = ((np.abs(distance) < WALL_NEAR) & (normal[upright] @ walls["normal"][near].T > 0.5)
                            & (along > limits[:, 0]) & (along < limits[:, 1]) & (up > limits[:, 2]) & (up < limits[:, 3]))
                    best = np.where(fits, np.abs(distance), 9.0).argmin(axis=1)
                    hit = fits[np.arange(len(upright)), best]
                    chosen, wall = upright[hit], near[best[hit]]
                    if len(chosen):
                        of, rgb, weight = sample_texture(patch, chosen, rng)
                        got["owner"].append(walls["owner"][wall][of])
                        got["key"].append(walls["bin"][wall][of])
                        got["face"].append(np.full(len(of), -1))
                        got["rgb"].append(rgb)
                        got["weight"].append(weight)
                        got["z"].append(centre[chosen, 2][of])
    stats = {"tiles": used, "samples": 0}
    records = {str(gid): {"w": [], "r": [], "roof_m2": round(float(roof_m2[number]), 1),
                          "c": [round(float(v), 1) for v in centres[number]]} for number, gid in enumerate(gids)}

    # --- the orthophoto over each roof, a metre inside its edge
    if ortho is not None and covered.any():
        inner = covered.copy()
        inner[:, 2:] &= covered[:, :-2]
        inner[:, :-2] &= covered[:, 2:]
        inner[2:, :] &= covered[:-2, :]
        inner[:-2, :] &= covered[2:, :]
        rows, columns = np.nonzero(inner)
        if len(rows):
            rgb, have = ortho.at(gx0 + (columns + 0.5) * PIXEL, gy0 + (rows + 0.5) * PIXEL)
            owner = roof_owner[face_at[rows, columns]][have]
            rgb = rgb[have]
            order = np.argsort(owner, kind="stable")
            owner, rgb = owner[order], rgb[order]
            starts = np.nonzero(np.diff(owner, prepend=-1))[0]
            for start, end in zip(starts, list(starts[1:]) + [len(owner)]):
                if end - start >= 40:
                    colour, share = dominant(rgb[start:end] / 255.0)
                    middle = np.power(np.median(rgb[start:end] / 255.0, axis=0), 2.2)
                    records[str(gids[owner[start]])]["o"] = ([round(float(v), 4) for v in colour] + [int(end - start), round(share, 2)]
                                                             + [round(float(v), 4) for v in middle])

    if not got["owner"]:
        return records, stats
    owner = np.concatenate(got["owner"])
    key = np.concatenate(got["key"])
    rgb = np.concatenate(got["rgb"])
    weight = np.concatenate(got["weight"])
    z = np.concatenate(got["z"])
    face = np.concatenate(got["face"])
    stats["samples"] = len(owner)
    order = np.lexsort((key, owner))
    owner, key, rgb, weight, z, face = owner[order], key[order], rgb[order], weight[order], z[order], face[order]
    starts = np.nonzero(np.diff(owner, prepend=-1))[0]
    for start, end in zip(starts, list(starts[1:]) + [len(owner)]):
        record = records[str(gids[owner[start]])]
        part = slice(start, end)
        keys, colours, weights, heights, faces = key[part], rgb[part], weight[part], z[part], face[part]
        on_wall = keys < 100
        foot = top = None
        if on_wall.sum() >= 20:
            foot, top = np.percentile(heights[on_wall], [3, 97])
        for value in np.unique(keys):
            member = keys == value
            if weights[member].sum() < MIN_BIN:
                continue
            srgb = colours[member] / 255.0
            linear = TO_LINEAR[colours[member]]
            share_of = weights[member]
            if value < 100:
                above = heights[member] - foot if foot is not None else np.zeros(member.sum())
                keep = np.ones(member.sum(), dtype=bool)
                if foot is not None and top - foot > TALL and (above >= GROUND_FLOOR).sum() >= 150:
                    keep = above >= GROUND_FLOOR
                green = is_green(linear)
                green_share = float(share_of[green & keep].sum() / max(share_of[keep].sum(), 1e-6))
                keep &= ~green
                if keep.sum() < 30:
                    continue
                colour, share = dominant(srgb[keep])
                direction = (value + 0.5) * 360.0 / WALL_BINS
                record["w"].append([round(direction, 1)] + [round(float(v), 4) for v in colour]
                                   + [round(float(share_of[keep].sum()), 1), round(share, 2), round(green_share, 2),
                                      round(float(np.median(above[keep])), 1)])
            else:
                if member.sum() < 30:
                    continue
                green_share = float(share_of[is_green(linear)].sum() / share_of.sum())
                colour, share = dominant(srgb)
                normal = (roof_normal[faces[member]] * share_of[:, None]).sum(axis=0)
                normal /= max(float(np.linalg.norm(normal)), 1e-9)
                record["r"].append([round(float(v), 3) for v in normal] + [round(float(v), 4) for v in colour]
                                   + [round(float(share_of.sum()), 1), round(share, 2), round(green_share, 2)]
                                   + [round(float(v), 4) for v in np.power(np.median(srgb, axis=0), 2.2)])
    return records, stats


# ---- main -----------------------------------------------------------------------------------------------------

def route_buildings(terrain):
    """{id: polygons} of the buildings the route build shows (the cells leave them out), from the cells they
    would stand in."""
    import build_cell
    wanted = build_cell.route_building_ids()
    document = cell_data.load_cells()
    found = {}
    for cell in document["cells"]:
        if not 0.0 <= cell["route_dist"] <= 500.0:
            continue
        owned, *_ = build_cell.owned_buildings(cell)
        found.update({gid: polygons for gid, (polygons, _) in owned.items() if str(gid) in wanted})
    return found


def main():
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(prog="measure_colours.py", description="Wall and roof colours off the 3D mesh.")
    parser.add_argument("cells", nargs="*", help="cell ids; none = all cells")
    parser.add_argument("--slice", default="0/1", help="i/n: every n-th cell, starting at the i-th")
    parser.add_argument("--route-tiles", action="store_true", help="read the route's tiles in RawData/zurich/mesh")
    parser.add_argument("--route-buildings", action="store_true", help="measure the route build's buildings -> raw/_route.json")
    parser.add_argument("--zone", choices=("city", "belt"), help="only the cells of this zone")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(arguments)

    import build_cell
    os.makedirs(RAW_OUT, exist_ok=True)
    source = RouteTiles() if args.route_tiles else mesh_tiles.MeshArchive()
    tiles = Tiles(source)
    ortho = Ortho() if os.path.isdir(ORTHO_DIR) else None
    terrain = build_cell.CityTerrain()
    log(f"{len(tiles.grid.tiles)} tiles of level {LEVEL} from {'the route folder' if args.route_tiles else source.path}")

    if args.route_buildings:
        started = time.perf_counter()
        buildings = route_buildings(terrain)
        records, stats = measure(buildings, tiles, ortho)
        with open(os.path.join(RAW_OUT, "_route.json"), "w", encoding="utf-8") as handle:
            json.dump({"buildings": records, "stats": stats}, handle, separators=(",", ":"))
        log(f"route buildings: {len(records)}, {stats['tiles']} tiles, {stats['samples']} samples, "
            f"{time.perf_counter() - started:.0f} s")
        return

    document = cell_data.load_cells()
    # neighbours one after the other, so that the tiles on their shared edge are decoded once
    cells = [document["by_id"][name] for name in args.cells] or sorted(document["cells"], key=lambda c: (c["ix"] // 4, c["iy"] // 4, c["ix"], c["iy"]))
    if args.zone:
        cells = [c for c in cells if c["zone"] == args.zone]
    index, count = (int(v) for v in args.slice.split("/"))
    if not args.cells:
        blocks = sorted({(c["ix"] // 4, c["iy"] // 4) for c in cells})
        mine = set(blocks[index::count])
        cells = [c for c in cells if (c["ix"] // 4, c["iy"] // 4) in mine]
    started = time.perf_counter()
    done = measured = 0
    for cell in cells:
        path = os.path.join(RAW_OUT, cell["id"] + ".json")
        if os.path.isfile(path) and not args.force:
            continue
        t = time.perf_counter()
        owned, _, _ = build_cell.cell_buildings(cell, terrain)
        records, stats = measure({gid: polygons for gid, (polygons, _) in owned.items()}, tiles, ortho)
        seen = sum(1 for record in records.values() if record["w"] or record["r"])
        with open(path + ".tmp", "w", encoding="utf-8") as handle:
            json.dump({"cell": cell["id"], "level": LEVEL, "buildings": records, "stats": stats}, handle, separators=(",", ":"))
        os.replace(path + ".tmp", path)
        done += 1
        measured += seen
        if done % 20 == 0 or len(cells) <= 8:
            log(f"{cell['id']}: {len(records)} buildings, {seen} seen, {stats['tiles']} tiles, {stats['samples']} samples, "
                f"{time.perf_counter() - t:.1f} s; {done} cells, {measured} buildings seen, {tiles.read} tiles read, "
                f"{time.perf_counter() - started:.0f} s")
    log(f"done: {done} cells, {measured} buildings seen, {tiles.read} tiles read, {time.perf_counter() - started:.0f} s")


if __name__ == "__main__":
    main()
