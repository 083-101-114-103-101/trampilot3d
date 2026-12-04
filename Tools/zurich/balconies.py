"""Balconies for the city cells' blocks of flats (build_cell.py).

No open data source maps balconies. They are placed from what the city's data does say about a building:
  which    blocks of flats (building register: class 1122, three or more flats, or category 1020/1030 with at least
           3 floors filed), built 1930 or later. Older houses and single-family homes get none.
  where    walls with windows (M_CellWall's grid, facade_grid's layout), at least 3 window columns wide, not facing
           north (normal within 45 degrees of north), not a party wall (the space in front is free of other
           buildings). Before 1960 balconies face the courtyard or garden: a wall facing a street axis
           (tbl_routennetz) within 14 m gets none.
  how      on every upper floor under the eave, in front of the window columns: two columns wide with one column
           left between (1930-1975), or as one band along the wall (after 1975, one wall in three by the
           building's id). Depth 1.3-1.8 m by the building. A slab in the wall's plaster, a little lighter, with a
           solid parapet 1 m high or (from 1946, two buildings in three) a dark steel railing.
Every box has its own vertices per side (flat shading); the parts go into the wall slot with no windows.
"""
import hashlib

import numpy as np

FLATS_CLASS = 1122
FLATS_CATEGORIES = (1020, 1030)
FIRST_YEAR = 1930
COURTYARD_UNTIL = 1960          # before this, no balconies on the street side
STREET_REACH = 14.0             # m: a wall whose foot is this near a street axis, facing it, faces the street
SLAB = 0.20                     # m
PARAPET = 1.00                  # m over the slab
PARAPET_THICK = 0.10            # m
RAIL = 0.05                     # m, the railing's bars


def _unit(gid, salt):
    return hashlib.md5(f"{gid}:{salt}".encode()).digest()[0] / 255.0


def qualifies(use, year):
    """True for a block of flats of 1930 or later."""
    if use is None or year is None or year < FIRST_YEAR:
        return False
    floors, gkat, gklas = (tuple(use) + (0, 0, 0))[:3]
    return gklas == FLATS_CLASS or (gkat in FLATS_CATEGORIES and floors >= 3 and gklas != 1110)


def box(centre, along, out, width, depth, height):
    """(24 x 3 positions, 12 x 3 triangles) of a box: centre of its bottom face; along, out: horizontal unit axes."""
    up = np.array([0.0, 0.0, 1.0])
    a, o, h = along * (width / 2.0), out * (depth / 2.0), up * height
    corners = np.array([centre - a - o, centre + a - o, centre + a + o, centre - a + o])
    top = corners + h
    sides = [
        (corners[[0, 3, 2, 1]]),                     # bottom (faces down)
        (top[[0, 1, 2, 3]]),                         # top
        (np.array([corners[0], corners[1], top[1], top[0]])),   # back (towards the wall)
        (np.array([corners[2], corners[3], top[3], top[2]])),   # front
        (np.array([corners[1], corners[2], top[2], top[1]])),   # side +along
        (np.array([corners[3], corners[0], top[0], top[3]])),   # side -along
    ]
    positions, triangles = [], []
    middle = centre + h / 2.0
    for index, quad in enumerate(sides):
        base = index * 4
        normal = np.cross(quad[1] - quad[0], quad[2] - quad[0])
        if normal @ (quad.mean(axis=0) - middle) < 0.0:
            quad = quad[::-1]
        positions.append(quad)
        triangles += [(base, base + 1, base + 2), (base, base + 2, base + 3)]
    return np.vstack(positions), np.array(triangles)


def _inside(point, rings):
    x, y = point
    for ring in rings:
        xs, ys = ring[:, 0], ring[:, 1]
        nx, ny = np.roll(xs, -1), np.roll(ys, -1)
        crossing = ((ys > y) != (ny > y)) & (x < (nx - xs) * (y - ys) / np.where(ny - ys == 0, 1e-12, ny - ys) + xs)
        if np.count_nonzero(crossing) % 2:
            return True
    return False


def wall_balconies(coords, face, layout, gid, year, others, streets):
    """[(positions, triangles, "plaster" or "metal")] of the balconies on one wall piece. layout: facade_grid's grid of the wall;
    others: footprint rings (2D) of the other buildings near; streets: street axes [(n, 2)] (local metres)."""
    if not layout or layout["columns"] < 3 or layout["rows"] < 1:
        return []
    normal = np.asarray(face["normal"], dtype=np.float64)
    out = np.array([normal[0], normal[1], 0.0])
    if np.linalg.norm(out) < 0.5:
        return []
    out /= np.linalg.norm(out)
    if out[1] > 0.7071:            # facing north
        return []
    axis = np.asarray(layout["axis"], dtype=np.float64)
    along = np.array([axis[0], axis[1], 0.0])
    along /= np.linalg.norm(along)
    u = coords @ axis - layout["u_start"]
    u_lo, u_hi = float(u.min()), float(u.max())
    anchor = coords[int(np.argmin(u))]
    def at(u_value, z_value):
        p = anchor + along * (u_value - (anchor @ axis - layout["u_start"]))
        return np.array([p[0], p[1], z_value])
    middle = at((u_lo + u_hi) / 2.0, layout["ground"])
    # a party wall: another building right in front
    probe = middle[:2] + out[:2] * 1.2
    if others and _inside(probe, others):
        return []
    if year < COURTYARD_UNTIL and streets:
        for line in streets:
            a, b = line[:-1], line[1:]
            ab = b - a
            t = np.clip(((middle[:2] - a) * ab).sum(axis=1) / np.maximum((ab ** 2).sum(axis=1), 1e-9), 0.0, 1.0)
            foot = a + ab * t[:, None]
            gap = foot - middle[:2]
            distance = np.hypot(*gap.T)
            index = int(distance.argmin())
            if distance[index] < STREET_REACH and gap[index] @ out[:2] > 0.0:
                return []
    pitch, start, columns = layout["pitch"], layout["start"], layout["columns"]
    depth = 1.3 + 0.5 * _unit(gid, "depth")
    # the front: a solid parapet (most before 1946, and some later) or a steel railing on the slab's edge (the
    # blocks of the 1950s on: Grabenwies 25, 1951, in Street View)
    railing = year >= 1946 and _unit(gid, "railing") < 0.65
    band = year >= 1976 and _unit(gid, f"band{round(float(out[0]), 2)}") < 0.34
    spans = []
    if band:
        spans.append((start + 0.3, start + columns * pitch - 0.3))
    else:
        for first in range(1, columns - 1, 3):
            spans.append((start + first * pitch, start + min(first + 2, columns) * pitch))
    parts = []
    for lo, hi in spans:
        lo, hi = max(lo, u_lo + 0.2), min(hi, u_hi - 0.2)
        if hi - lo < 1.6:
            continue
        width = hi - lo
        for row in range(layout["rows"]):
            floor_z = layout["ground"] + layout["ground_floor"] + row * layout["floor"]
            if floor_z + PARAPET + 0.3 > layout["eave"]:
                break
            base = at((lo + hi) / 2.0, floor_z - SLAB)
            parts.append(box(base + out * (depth / 2.0), along, out, width, depth, SLAB) + ("plaster",))
            if railing:
                # a steel railing on the slab's edge: top and bottom rail, posts about every metre
                edge = base + out * (depth - RAIL / 2.0) + np.array([0.0, 0.0, SLAB])
                parts.append(box(edge + np.array([0.0, 0.0, PARAPET - RAIL]), along, out, width, RAIL, RAIL) + ("metal",))
                parts.append(box(edge + np.array([0.0, 0.0, 0.10]), along, out, width, RAIL * 0.6, RAIL * 0.6) + ("metal",))
                posts = max(2, int(round(width / 1.0)) + 1)
                for k in range(posts):
                    offset = -width / 2.0 + RAIL / 2.0 + k * (width - RAIL) / (posts - 1)
                    parts.append(box(edge + along * offset, along, out, RAIL, RAIL, PARAPET - RAIL) + ("metal",))
            else:
                front = base + out * (depth - PARAPET_THICK / 2.0)
                parts.append(box(front + np.array([0.0, 0.0, SLAB]), along, out, width, PARAPET_THICK, PARAPET) + ("plaster",))
    return parts
