# The buildings of every city cell as they are shown from far away (Docs/citywide-pipeline.md, section 4e).
#
#   "C:\Program Files\Blender Foundation\Blender 5.3\5.3\python\bin\python.exe" Tools/zurich/build_far.py
#   ... C_1_2 C_16_14        only these cells (prints their counts, writes nothing unless --out is given)
#   ... --workers 8          processes (default: the cores less two)
#
# Plain Python with numpy; no Blender, no Unreal. Reads the shells CB_<id>.fbx of each cell (build_cell.py) and
# writes Content/Data/CellBuildings_<route>.far, which UTrampilotCityCells turns into one mesh per 4 x 4 cells
# for all the city that is not loaded as full cells.
#
# A building becomes one or a few upright prisms:
#   - The roof triangles are taken building by building (the shells come in that order; a change of the wall or
#     roof colour starts the next; neighbours of the same colours stay together) and drawn into a height picture
#     of 0.5 m.
#   - Where the heights of a building fall into levels (a tower on a hall, a high-rise on its base: a gap of
#     2.5 m in the sorted heights) each level is a prism of its own, standing in the one below; a level that
#     spans more than 7 m (a steep church roof, a spire) is cut into steps. A pitched roof of a house is one
#     prism up to its mean height.
#   - The outline of each level is followed along the pixel edges and straightened (Douglas-Peucker, 1 m);
#     small light wells are closed, courtyards are kept (the outline runs in and out through a slit).
#   - Foot: the lowest wall point of the shells within the prism's box (the walls reach into the ground); a roof
#     with no wall under it (canopy) is a slab. Colours: the building's roof colour on top, its wall colour round.
#   - Woods, parks and rows of trees (the cell's trees.json, so run after Tools/zurich/cell_trees.py) become dark
#     green prisms of their crown mass (canopy_prisms), so the far hills are wooded as they are.
#
# File (little endian): "TPFB", version 1, number of cells, 0; per cell int16 ix, iy (its place in the 256 m grid
# of the game's frame), uint32 offset, uint32 prisms; then the prisms: uint8 n, uint8 flags (1: slab, 2: stands on another prism), int16 foot,
# int16 top (decimetres, local z), wall rgb, roof rgb (sRGB bytes), n x int16 x, y (decimetres from the cell's
# south-west corner, anticlockwise seen from above, x east, y north), (n - 2) x 3 uint8: the triangles of the top.
import argparse
import json
import math
import multiprocessing
import os
import struct
import sys
import time
import zlib

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(os.path.dirname(HERE))
RAW_DIR = os.path.join(PROJECT_DIR, "RawData", "zurich")
CELLS_DIR = os.path.join(RAW_DIR, "cells")

PIXEL = 0.5              # m, the height picture
LEVEL_GAP = 2.5          # m between sorted heights: a new level
LEVEL_SPAN = 7.0         # m, a level higher than this is cut into steps
MIN_LEVEL = 4.0          # m2, a level smaller than this joins the one below
MIN_AREA = 10.0          # m2, smallest prism on the ground
MIN_UPPER = 6.0          # m2, smallest prism on another
SMALL_HOLE = 30.0        # m2, holes below this are closed
STRAIGHTEN = 1.0         # m, Douglas-Peucker on the middles of the pixel edges (half a pixel of the picture at 1.5 km)


# ---- reading the FBX of build_cell.py -------------------------------------------------------------------------

def fbx_nodes(path):
    """The node tree of a binary FBX: (name, properties, children)."""
    with open(path, "rb") as handle:
        data = handle.read()
    if data[:20] != b"Kaydara FBX Binary  ":
        raise ValueError(f"{path} is not a binary FBX")
    version = struct.unpack_from("<I", data, 23)[0]
    head = "<QQQ" if version >= 7500 else "<III"
    head_size = struct.calcsize(head)
    scalars = {"Y": "<h", "C": "<b", "I": "<i", "F": "<f", "D": "<d", "L": "<q"}
    arrays = {"f": "<f4", "d": "<f8", "i": "<i4", "l": "<i8", "b": "i1"}

    def node(at):
        end, count, _ = struct.unpack_from(head, data, at)
        if end == 0:
            return None, at + head_size + 1
        at += head_size
        length = data[at]
        name = data[at + 1:at + 1 + length].decode()
        at += 1 + length
        properties = []
        for _ in range(count):
            kind = chr(data[at])
            at += 1
            if kind in scalars:
                properties.append(struct.unpack_from(scalars[kind], data, at)[0])
                at += struct.calcsize(scalars[kind])
            elif kind in "SR":
                size = struct.unpack_from("<I", data, at)[0]
                properties.append(data[at + 4:at + 4 + size])
                at += 4 + size
            else:
                size, packed, stored = struct.unpack_from("<III", data, at)
                raw = data[at + 12:at + 12 + stored]
                at += 12 + stored
                properties.append(np.frombuffer(zlib.decompress(raw) if packed else raw, dtype=arrays[kind], count=size))
        children = []
        while at < end:
            child, at = node(at)
            if child:
                children.append(child)
        return (name, properties, children), end

    found, at = [], 27
    while at < len(data) - 160:
        entry, at = node(at)
        if entry is None:
            break
        found.append(entry)
    return found


def child(entry, name):
    return next(c for c in entry[2] if c[0] == name)


def read_shells(path):
    """Triangles of CB_<id>.fbx: corners (t, 3, 3) in local metres, slot (0 wall, 1 roof), colour (t, 3) sRGB bytes."""
    objects = next(n for n in fbx_nodes(path) if n[0] == "Objects")
    geometry = next(c for c in objects[2] if c[0] == "Geometry")
    vertices = child(geometry, "Vertices")[1][0].reshape(-1, 3)
    index = child(geometry, "PolygonVertexIndex")[1][0]
    if len(index) % 3 or (index[2::3] >= 0).any() or (index[0::3] < 0).any() or (index[1::3] < 0).any():
        raise ValueError(f"{path}: not all triangles")
    index = np.where(index < 0, ~index, index).reshape(-1, 3)
    colours = child(geometry, "LayerElementColor")
    table = child(colours, "Colors")[1][0].reshape(-1, 4)[:, :3]
    colour = table[child(colours, "ColorIndex")[1][0][0::3]]
    slots = child(child(geometry, "LayerElementMaterial"), "Materials")[1][0]
    if len(slots) != len(index):
        slots = np.full(len(index), slots[0])
    # which slot is the roof: the materials in the order the mesh uses them (build_cell.py: Wall_Plaster, Roof)
    return vertices[index], np.asarray(slots), np.clip(np.rint(colour * 255.0), 0, 255).astype(np.uint8)


# ---- geometry ---------------------------------------------------------------------------------------------------

def height_picture(corners):
    """Highest roof at each pixel centre: (picture, x0, y0); pixels without roof are -inf. One empty pixel all round."""
    low = np.floor(corners[:, :, :2].min(axis=(0, 1)) / PIXEL).astype(int) - 1
    high = np.ceil(corners[:, :, :2].max(axis=(0, 1)) / PIXEL).astype(int) + 1
    width, rows = int(high[0] - low[0]), int(high[1] - low[1])
    picture = np.full((rows, width), -np.inf)
    x0, y0 = low[0] * PIXEL, low[1] * PIXEL
    local = corners - (x0, y0, 0.0)
    for a, b, c in local:
        ix0 = max(0, math.ceil(min(a[0], b[0], c[0]) / PIXEL - 0.5))
        ix1 = min(width - 1, math.floor(max(a[0], b[0], c[0]) / PIXEL - 0.5))
        iy0 = max(0, math.ceil(min(a[1], b[1], c[1]) / PIXEL - 0.5))
        iy1 = min(rows - 1, math.floor(max(a[1], b[1], c[1]) / PIXEL - 0.5))
        if ix1 < ix0 or iy1 < iy0:
            continue
        d = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(d) < 1e-6:
            continue
        x = ((np.arange(ix0, ix1 + 1) + 0.5) * PIXEL - c[0])[None, :]
        y = ((np.arange(iy0, iy1 + 1) + 0.5) * PIXEL - c[1])[:, None]
        u = ((b[1] - c[1]) * x + (c[0] - b[0]) * y) / d
        v = ((c[1] - a[1]) * x + (a[0] - c[0]) * y) / d
        w = 1.0 - u - v
        z = np.where((u >= -1e-6) & (v >= -1e-6) & (w >= -1e-6), u * a[2] + v * b[2] + w * c[2], -np.inf)
        part = picture[iy0:iy1 + 1, ix0:ix1 + 1]
        np.maximum(part, z, out=part)
    return picture, x0, y0


def levels_of(heights):
    """Lower bounds of the height levels of a building (ascending; the first is -inf)."""
    ordered = np.sort(heights)
    cuts = np.nonzero(np.diff(ordered) > LEVEL_GAP)[0] + 1
    parts = np.split(ordered, cuts)
    # a level too small to show joins the one below it (the lowest joins the next)
    least = MIN_LEVEL / (PIXEL * PIXEL)
    merged = []
    for part in parts:
        if merged and (len(part) < least or len(merged[-1]) < least):
            merged[-1] = np.concatenate([merged[-1], part])
        else:
            merged.append(part)
    bounds = []
    for number, part in enumerate(merged):
        low, high = part[0], part[-1]
        steps = max(1, math.ceil((high - low) / LEVEL_SPAN)) if high - low > LEVEL_SPAN else 1
        for step in range(steps):
            bounds.append(-np.inf if number == 0 and step == 0 else
                          (low - LEVEL_GAP / 2 if step == 0 else low + (high - low) * step / steps))
    return bounds


def outlines(mask):
    """The loops round a mask along the pixel edges, in pixel corners (x, y): anticlockwise round what is filled,
    clockwise round holes. Pixels that touch at a corner only are apart."""
    filled = np.pad(mask, 1)
    rows, columns = np.nonzero(filled[1:-1, 1:-1])
    edges = {}

    def add(keep, sx, sy, ex, ey):
        for r, c in zip(rows[keep].tolist(), columns[keep].tolist()):
            edges.setdefault((c + sx, r + sy), []).append((c + ex, r + ey))

    add(~filled[rows, columns + 1], 0, 0, 1, 0)          # nothing below: along the bottom, east
    add(~filled[rows + 2, columns + 1], 1, 1, 0, 1)      # nothing above: along the top, west
    add(~filled[rows + 1, columns + 2], 1, 0, 1, 1)      # nothing east: up the right side
    add(~filled[rows + 1, columns], 0, 1, 0, 0)          # nothing west: down the left side
    loops = []
    while edges:
        start = next(iter(edges))
        loop, at, heading = [start], start, None
        while True:
            ways = edges[at]
            if len(ways) == 1 or heading is None:
                following = ways.pop(0)
            else:      # two pixels touching at this corner: keep to the left, round the same pixel
                left = (at[0] - heading[1], at[1] + heading[0])
                following = ways.pop(ways.index(left) if left in ways else 0)
            if not ways:
                del edges[at]
            heading = (following[0] - at[0], following[1] - at[1])
            at = following
            if at == start:
                break
            loop.append(at)
        loops.append(np.array(loop, dtype=float))
    return loops


def area_of(loop):
    x, y = loop[:, 0], loop[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))


def straighten(loop, tolerance):
    """Douglas-Peucker on a closed loop of pixel edges. The middles of the edges are taken, not the corners: along
    a slanting wall the corners step in and out by more than a pixel, the middles stay within half a pixel of it."""
    loop = (loop + np.roll(loop, -1, axis=0)) / 2
    if len(loop) < 4:
        return loop
    first = 0
    second = int(np.argmax(np.hypot(*(loop - loop[first]).T)))
    first = int(np.argmax(np.hypot(*(loop - loop[second]).T)))
    loop = np.roll(loop, -first, axis=0)
    second = (second - first) % len(loop)

    def reduce(points):
        keep = [0, len(points) - 1]
        stack = [(0, len(points) - 1)]
        while stack:
            a, b = stack.pop()
            if b - a < 2:
                continue
            p, q = points[a], points[b]
            along = q - p
            length = math.hypot(*along)
            between = points[a + 1:b] - p
            off = (np.abs(between[:, 0] * along[1] - between[:, 1] * along[0]) / length if length > 1e-9
                   else np.hypot(*between.T))
            worst = int(np.argmax(off))
            if off[worst] > tolerance:
                keep.append(a + 1 + worst)
                stack += [(a, a + 1 + worst), (a + 1 + worst, b)]
        return points[sorted(keep)]

    one = reduce(loop[:second + 1])
    two = reduce(np.vstack([loop[second:], loop[:1]]))
    return np.vstack([one[:-1], two[:-1]])


def crosses(p, q, a, b):
    """Do the segments p-q and a-b cross (sharing an end does not count)?"""
    def side(u, v, w):
        return (v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0])
    d1, d2, d3, d4 = side(a, b, p), side(a, b, q), side(p, q, a), side(p, q, b)
    return (d1 * d2 < -1e-12) and (d3 * d4 < -1e-12)


def with_holes(outer, holes):
    """One loop that runs in to each hole and out again along a slit (holes are clockwise)."""
    outer = [tuple(p) for p in outer]
    for hole in sorted(holes, key=lambda h: -h[:, 0].max()):
        hole = [tuple(p) for p in hole]
        everything = [outer] + [[tuple(p) for p in other] for other in holes]
        best = None
        pairs = sorted(((o[0] - h[0]) ** 2 + (o[1] - h[1]) ** 2, i, j) for i, o in enumerate(outer) for j, h in enumerate(hole))
        for _, i, j in pairs[:400]:
            p, q = outer[i], hole[j]
            if not any(crosses(p, q, ring[k], ring[(k + 1) % len(ring)]) for ring in everything for k in range(len(ring))):
                best = (i, j)
                break
        if best is None:
            return None
        i, j = best
        outer = outer[:i + 1] + hole[j:] + hole[:j + 1] + outer[i:]
    return np.array(outer)


def triangulate(points):
    """Ear clipping of an anticlockwise loop (it may touch itself along slits). Triangles as indices, or None."""
    order = list(range(len(points)))
    found = []
    px, py = points[:, 0].tolist(), points[:, 1].tolist()
    guard = 0
    while len(order) > 3:
        cut = False
        count = len(order)
        for at in range(count):
            a, b, c = order[at - 1], order[at], order[(at + 1) % count]
            ax, ay, bx, by, cx, cy = px[a], py[a], px[b], py[b], px[c], py[c]
            turn = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
            if turn <= 1e-9:
                continue
            inside = False
            for other in order:
                ox, oy = px[other], py[other]
                if (ox == ax and oy == ay) or (ox == bx and oy == by) or (ox == cx and oy == cy):
                    continue
                if ((bx - ax) * (oy - ay) - (by - ay) * (ox - ax) >= -1e-9 and (cx - bx) * (oy - by) - (cy - by) * (ox - bx) >= -1e-9
                        and (ax - cx) * (oy - cy) - (ay - cy) * (ox - cx) >= -1e-9):
                    inside = True
                    break
            if not inside:
                found.append((a, b, c))
                del order[at]
                cut = True
                break
        if not cut:
            # a straight or doubled-back corner can be dropped without a triangle
            flat = next((at for at in range(count) if abs((px[order[at]] - px[order[at - 1]]) * (py[order[(at + 1) % count]] - py[order[at - 1]])
                                                           - (py[order[at]] - py[order[at - 1]]) * (px[order[(at + 1) % count]] - px[order[at - 1]])) <= 1e-9), None)
            if flat is None:
                return None
            del order[flat]
        guard += 1
        if guard > 4 * len(points) + 16:
            return None
    if len(order) == 3:
        found.append(tuple(order))
    # The file gives a prism of n corners n - 2 triangles: a dropped flat corner leaves one short, which shifted every
    # later prism of the cell (the game read corners as heights: long dark slabs across the sky). Empty triangles
    # (0, 0, 0) fill the count; the game skips them.
    found.extend([(0, 0, 0)] * (len(points) - 2 - len(found)))
    return found


def inside_loop(point, loop):
    x, y = point
    a, b = loop, np.roll(loop, -1, axis=0)
    hit = ((a[:, 1] > y) != (b[:, 1] > y)) & (x < (b[:, 0] - a[:, 0]) * (y - a[:, 1]) / (b[:, 1] - a[:, 1] + 1e-30) + a[:, 0])
    return bool(hit.sum() % 2)


def rectangles(mask, loop, holes):
    """The pixels of mask inside loop and outside holes as rectangles: [(4 corners in pixels, triangles)].
    Row runs, each grown upwards while the rows above have the same run."""
    low = np.floor(loop.min(axis=0)).astype(int)
    high = np.ceil(loop.max(axis=0)).astype(int)
    xs, ys = np.meshgrid(np.arange(low[0], high[0]) + 0.5, np.arange(low[1], high[1]) + 0.5)

    def inside(polygon):
        a, b = polygon, np.roll(polygon, -1, axis=0)
        hit = np.zeros(xs.shape, dtype=bool)
        for (ax, ay), (bx, by) in zip(a, b):
            if ay == by:
                continue
            crosses = (ay > ys) != (by > ys)
            hit ^= crosses & (xs < (bx - ax) * (ys - ay) / (by - ay) + ax)
        return hit

    region = mask[low[1]:high[1], low[0]:high[0]] & inside(loop)
    for hole in holes:
        region &= ~inside(hole)
    shapes, used = [], np.zeros(region.shape, dtype=bool)
    for row in range(region.shape[0]):
        column = 0
        while column < region.shape[1]:
            if not region[row, column] or used[row, column]:
                column += 1
                continue
            end = column
            while end < region.shape[1] and region[row, end] and not used[row, end]:
                end += 1
            top = row + 1
            while (top < region.shape[0] and region[top, column:end].all() and not used[top, column:end].any()
                   and (column == 0 or not region[top, column - 1] or used[top, column - 1])
                   and (end == region.shape[1] or not region[top, end] or used[top, end])):
                top += 1
            used[row:top, column:end] = True
            x0, y0, x1, y1 = low[0] + column, low[1] + row, low[0] + end, low[1] + top
            if (x1 - x0) * (y1 - y0) * PIXEL * PIXEL >= 2.0:
                shapes.append((np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=float), [(0, 1, 2), (0, 2, 3)]))
            column = end
    return shapes


# ---- a cell -----------------------------------------------------------------------------------------------------

def prisms_of_cell(name, corner):
    """The prisms of a cell: list of (n, flags, foot, top, wall rgb, roof rgb, points dm, triangles), and counts."""
    path = os.path.join(CELLS_DIR, name, f"CB_{name}.fbx")
    counts = {"cell": name, "shell_triangles": 0, "buildings": 0, "prisms": 0, "triangles": 0, "vertices": 0,
              "slabs": 0, "courtyards": 0, "failed": 0, "bytes": 0}
    if not os.path.isfile(path):
        trees, counts["prisms"] = canopy_prisms(name, corner)
        return b"".join(trees), counts
    corners, slots, colours = read_shells(path)
    counts["shell_triangles"] = len(corners)
    roof = slots == 1
    wall_points = corners[~roof].reshape(-1, 3)
    wall_colours = np.repeat(colours[~roof], 3, axis=0)
    # building by building: the shells are written one building after the other, each with one wall and one roof
    # colour; the next begins where either changes
    key = colours[:, 0].astype(np.int64) << 16 | colours[:, 1].astype(np.int64) << 8 | colours[:, 2]
    group = np.zeros(len(key), dtype=np.int64)
    current, wall_key, roof_key = 0, None, None
    for number, (is_roof, k) in enumerate(zip(roof.tolist(), key.tolist())):
        if is_roof:
            if roof_key is None:
                roof_key = k
            elif k != roof_key:
                current, roof_key, wall_key = current + 1, k, None
        else:
            if wall_key is None:
                wall_key = k
            elif k != wall_key:
                current, wall_key, roof_key = current + 1, k, None
        group[number] = current
    out = []
    for g in np.unique(group[roof]):
        chosen = roof & (group == g)
        picture, x0, y0 = height_picture(corners[chosen])
        covered = np.isfinite(picture)
        if not covered.any():
            continue
        counts["buildings"] += 1
        roof_colour = colours[chosen][0]
        bounds = levels_of(picture[covered])
        below_top = None
        for number, bound in enumerate(bounds):
            mask = picture >= bound if number else covered
            own = mask & (picture < bounds[number + 1]) if number + 1 < len(bounds) else mask
            if not own.any():
                continue
            top = float(picture[own].mean())
            loops = [(area_of(loop) * PIXEL * PIXEL, loop) for loop in outlines(mask)]
            outers = [(area, loop) for area, loop in loops if area > 0]
            holes = [(area, loop) for area, loop in loops if area < -SMALL_HOLE]
            for area, loop in outers:
                if area < (MIN_AREA if number == 0 else MIN_UPPER):
                    continue
                mine = []
                for _, hole in holes:
                    middle = (hole[0] + hole[1]) / 2
                    if inside_loop(middle, loop) and not any(a < area and inside_loop(middle, other) for a, other in outers if other is not loop):
                        mine.append(hole)
                tolerance = STRAIGHTEN / PIXEL
                while True:
                    line = straighten(loop, tolerance)
                    inner = [h for h in (straighten(hole, tolerance) for hole in mine) if len(h) >= 3 and area_of(h) < -1e-6]
                    if len(line) + sum(len(h) + 2 for h in inner) <= 255:
                        break
                    tolerance *= 1.5
                if len(line) < 3 or area_of(line) <= 1e-6:
                    continue
                triangles = None
                if inner:
                    joined = with_holes(line, inner)
                    triangles = triangulate(joined) if joined is not None else None
                    if triangles is not None:
                        line = joined
                        counts["courtyards"] += len(inner)
                elif not mine:
                    triangles = triangulate(line)
                if triangles is not None:
                    shapes = [(line, triangles)]
                else:
                    # The straightened outline crosses itself, or its courtyards could not be joined to it. Its box,
                    # or the outline without its courtyards, covered whole squares (Paradeplatz, ringed by houses of
                    # one colour): the region is laid out in rectangles of the picture instead.
                    counts["failed"] += 1
                    shapes = rectangles(mask, loop, mine)
                for line, triangles in shapes:
                    points = line * PIXEL + (x0, y0)
                    low, high = points.min(axis=0) - 1.0, points.max(axis=0) + 1.0
                    flags, wall_colour = 0, roof_colour
                    near = ((wall_points[:, 0] >= low[0]) & (wall_points[:, 0] <= high[0])
                            & (wall_points[:, 1] >= low[1]) & (wall_points[:, 1] <= high[1])) if len(wall_points) else np.zeros(0, bool)
                    if near.any():
                        foot = float(wall_points[near, 2].min())
                        shades, times = np.unique(wall_colours[near], axis=0, return_counts=True)
                        wall_colour = shades[times.argmax()]
                    else:
                        foot, flags = top - 0.4, 1
                        counts["slabs"] += 1
                    if number and below_top is not None:
                        foot, flags = max(foot, below_top - 0.3), flags | 2
                    foot = min(foot, top - 0.4)
                    dm = np.clip(np.rint((points - corner) * 10.0), -32768, 32767).astype("<i2")
                    out.append(struct.pack("<BBhh3B3B", len(dm), flags, int(round(foot * 10)), int(round(top * 10)),
                                           *wall_colour.tolist(), *roof_colour.tolist())
                               + dm.tobytes() + bytes(i for triangle in triangles for i in triangle))
                    counts["prisms"] += 1
                    counts["triangles"] += 2 * len(dm) + len(triangles)
                    counts["vertices"] += 5 * len(dm)
            below_top = top
    trees, counts["canopy_prisms"] = canopy_prisms(name, corner)
    out.extend(trees)
    counts["prisms"] += counts["canopy_prisms"]
    blob = b"".join(out)
    counts["bytes"] = len(blob)
    return blob, counts


# ---- tree canopy ----------------------------------------------------------------------------------------------

CANOPY_PIXEL = 4.0       # m, the canopy picture (coarse: seen from 1.5 km and more)
CANOPY_BAND = 12.0       # m of crown height per terrace
CANOPY_MIN_AREA = 150.0  # m2: a wood, a park, a row of trees; single garden trees are not seen from afar
CANOPY_WALL = (44, 60, 33)     # sRGB, the shaded side of a crown mass
CANOPY_TOP = (58, 78, 40)      # sRGB, crowns seen from above


def canopy_prisms(name, corner):
    """Prisms of the cell's tree canopy from its trees.json (cadastre and laser trees, cell_trees.py): the crowns
    are stamped into a picture of 4 m, the masses of at least CANOPY_MIN_AREA become prisms up to 85 % of the trees'
    height, in terraces of CANOPY_BAND m (a wood on a slope steps down the hill). [bytes], count."""
    path = os.path.join(CELLS_DIR, name, "trees.json")
    if not os.path.isfile(path):
        return [], 0
    with open(path, encoding="utf-8") as handle:
        trees = np.asarray(json.load(handle)["trees"], dtype=np.float64).reshape(-1, 6)
    if len(trees) < 3:
        return [], 0
    radius = np.maximum(trees[:, 3] * 0.45, 1.0)
    low = np.floor((trees[:, :2] - radius[:, None]).min(axis=0) / CANOPY_PIXEL) - 1
    high = np.ceil((trees[:, :2] + radius[:, None]).max(axis=0) / CANOPY_PIXEL) + 1
    width, rows = int(high[0] - low[0]), int(high[1] - low[1])
    top = np.full((rows, width), -np.inf)
    ground = np.full((rows, width), np.inf)
    x0, y0 = low[0] * CANOPY_PIXEL, low[1] * CANOPY_PIXEL
    for (x, y, z, crown, height, _), r in zip(trees, radius):
        cx, cy = (x - x0) / CANOPY_PIXEL, (y - y0) / CANOPY_PIXEL
        rr = r / CANOPY_PIXEL
        c0, c1 = max(0, int(cx - rr)), min(width - 1, int(cx + rr) + 1)
        r0, r1 = max(0, int(cy - rr)), min(rows - 1, int(cy + rr) + 1)
        ys, xs = np.mgrid[r0:r1 + 1, c0:c1 + 1]
        disk = np.hypot(xs + 0.5 - cx, ys + 0.5 - cy) <= rr + 0.5
        part = top[r0:r1 + 1, c0:c1 + 1]
        part[disk] = np.maximum(part[disk], z + 0.85 * height)
        gpart = ground[r0:r1 + 1, c0:c1 + 1]
        gpart[disk] = np.minimum(gpart[disk], z)
    covered = np.isfinite(top)
    out = []
    for area, loop in [(area_of(l) * CANOPY_PIXEL ** 2, l) for l in outlines(covered)]:
        if area < CANOPY_MIN_AREA:
            continue
        # the pixels of this mass only
        lo, hi = np.floor(loop.min(axis=0)).astype(int), np.ceil(loop.max(axis=0)).astype(int)
        mass = np.zeros_like(covered)
        mass[lo[1]:hi[1], lo[0]:hi[0]] = covered[lo[1]:hi[1], lo[0]:hi[0]]
        # bands of CANOPY_BAND m of crown height: a wood on a slope steps down the hill in a few terraces
        tops = top[mass]
        bounds = [-np.inf] + [float(tops.min()) + CANOPY_BAND * k for k in range(1, int((tops.max() - tops.min()) // CANOPY_BAND) + 1)]
        below_top = None
        for number, bound in enumerate(bounds):
            mask = mass & (top >= bound) if number else mass
            own = mask & (top < bounds[number + 1]) if number + 1 < len(bounds) else mask
            if not own.any():
                continue
            level_top = float(top[own].mean())
            for sub_area, sub in [(area_of(l) * CANOPY_PIXEL ** 2, l) for l in outlines(mask)]:
                if sub_area < CANOPY_MIN_AREA:
                    continue
                tolerance = 1.0
                while True:
                    line = straighten(sub, tolerance)
                    if len(line) <= 255:
                        break
                    tolerance *= 1.5
                if len(line) < 3 or area_of(line) <= 1e-6:
                    continue
                triangles = triangulate(line)
                shapes = [(line, triangles)] if triangles is not None else rectangles(mask, sub, [])
                for shape, tris in shapes:
                    points = shape * CANOPY_PIXEL + (x0, y0)
                    inside = mask & own if number else mask
                    foot = float(ground[inside].min()) - 0.5 if inside.any() else level_top - 8.0
                    flags = 0
                    if number and below_top is not None:
                        foot, flags = max(foot, below_top - 0.3), 2
                    foot = min(foot, level_top - 2.0)
                    dm = np.clip(np.rint((points - corner) * 10.0), -32768, 32767).astype("<i2")
                    out.append(struct.pack("<BBhh3B3B", len(dm), flags, int(round(foot * 10)), int(round(level_top * 10)),
                                           *CANOPY_WALL, *CANOPY_TOP) + dm.tobytes() + bytes(i for t in tris for i in t))
            below_top = level_top
    return out, len(out)


def work(job):
    name, corner = job
    try:
        return name, *prisms_of_cell(name, np.array(corner))
    except Exception as error:  # noqa: BLE001
        return name, None, {"cell": name, "error": repr(error)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cells", nargs="*")
    parser.add_argument("--route", default="EscherWyss_Limmatplatz")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) - 2))
    parser.add_argument("--out", default="")
    options = parser.parse_args()
    with open(os.path.join(RAW_DIR, "cells.json"), encoding="utf-8") as handle:
        document = json.load(handle)
    origin, size = document["grid"]["origin"], document["grid"]["cell"]
    cells = [c for c in document["cells"] if not options.cells or c["id"] in options.cells]
    jobs = [(c["id"], (c["bounds"][0] - origin[0], c["bounds"][1] - origin[1])) for c in cells]
    started = time.time()
    if options.workers > 1 and len(jobs) > 8:
        with multiprocessing.Pool(options.workers) as pool:
            results = pool.map(work, jobs, chunksize=8)
    else:
        results = [work(job) for job in jobs]
    table, body, total, errors = [], [], {}, []
    offset = 16 + 12 * len(results)
    for (name, corner), (_, blob, counts) in zip(jobs, results):
        if blob is None:
            errors.append(counts)
            blob, counts = b"", {"prisms": 0}
        table.append(struct.pack("<hhII", round(corner[0] / size), round(corner[1] / size), offset, counts["prisms"]))
        body.append(blob)
        offset += len(blob)
        for field, value in counts.items():
            if isinstance(value, int):
                total[field] = total.get(field, 0) + value
        if options.cells:
            print(counts)
    total["cells"] = len(results)
    total["cells_with_prisms"] = sum(1 for _, _, counts in results if counts.get("prisms"))
    total["seconds"] = round(time.time() - started, 1)
    total["errors"] = errors
    print(json.dumps(total, indent=1))
    out = options.out or (not options.cells and os.path.join(PROJECT_DIR, "Content", "Data", f"CellBuildings_{options.route}.far"))
    if out:
        with open(out, "wb") as handle:
            handle.write(b"TPFB" + struct.pack("<III", 1, len(results), 0) + b"".join(table) + b"".join(body))
        print(f"build-far: {out}: {offset} bytes")
        if not options.cells:
            per_cell = {counts["cell"]: [counts.get("prisms", 0), counts.get("triangles", 0)] for _, _, counts in results}
            with open(os.path.join(CELLS_DIR, "far_buildings.json"), "w", encoding="utf-8") as handle:
                json.dump({"about": "Tools/zurich/build_far.py: the far buildings of every cell, [prisms, triangles]",
                           "total": total, "cells": per_cell}, handle, separators=(",", ":"))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
