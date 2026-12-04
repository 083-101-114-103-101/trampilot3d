"""Raised pavements with kerbs, from the land survey's ground cover.

    python build_pavement.py        (after build_city.py; before build_street.py and build_traffic.py)

A street reads as a street because the pavement is a step higher than the carriageway and ends in a kerb stone.
The ground mesh is one smooth surface, so this script builds the pavements, traffic islands and footpaths of the
survey (Amtliche Vermessung, Bodenbedeckung) as slabs lying 12 cm above it:

  Content/Data/Pavement_<section>.json   top surface as triangles, and the edges of the slabs: every edge gets a
                                         side face, and a kerb stone where it borders a carriageway
  RawData/zurich/build/pavement.npz      where the pavement is, as a raster. geo_utils.Surface adds the step to
                                         the terrain height, so that people, lamps and shelters stand on top.

The polygons are cut into trapezoids along horizontal lines (which copes with holes and any outline) and the
trapezoids into pieces of a few metres, so that the slabs follow the ground.
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from frame import E0, N0  # noqa: E402
from geo_utils import Terrain, load_features, polygons_of, rasterize_polygon  # noqa: E402

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SECTION = "EscherWyss_Limmatplatz"
CITY_DIR = os.path.join(PROJECT, "RawData", "zurich", "city")
BUILD_DIR = os.path.join(PROJECT, "RawData", "zurich", "build")
ROUTE_FILE = os.path.join(PROJECT, "Content", "Data", f"Route_{SECTION}.json")
OUT_FILE = os.path.join(PROJECT, "Content", "Data", f"Pavement_{SECTION}.json")

LIFT = 0.12            # metres the pavement lies above the carriageway
RANGE = 170.0          # pavements this close to the track are built
CELL = 0.25            # raster cell
PIECE = 5.0            # longest piece of slab or edge
PAVEMENT = ("befestigt.Trottoir", "befestigt.Verkehrsinsel", "befestigt.Strasse_Weg.Velo_Fussweg")
ROAD = ("befestigt.Strasse_Weg.Strasse", "befestigt.Bahn", "befestigt.uebrige_befestigte.Parkplatz")


def signed_area(ring):
    x, y = ring[:, 0], ring[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def trapezoids(rings):
    """Cuts a polygon (rings of local x, y) into trapezoids with horizontal top and bottom:
    yields (y0, y1, left x at y0, right x at y0, left x at y1, right x at y1)."""
    edges = []
    for ring in rings:
        for a, b in zip(ring, np.roll(ring, -1, axis=0)):
            if abs(a[1] - b[1]) > 1e-9:
                edges.append((a, b) if a[1] < b[1] else (b, a))
    if not edges:
        return
    levels = np.unique(np.round(np.concatenate([ring[:, 1] for ring in rings]), 3))
    for y0, y1 in zip(levels[:-1], levels[1:]):
        if y1 - y0 < 0.01:
            continue
        middle = (y0 + y1) / 2
        spans = []
        for low, high in edges:
            if low[1] <= middle < high[1]:
                slope = (high[0] - low[0]) / (high[1] - low[1])
                spans.append((low[0] + (middle - low[1]) * slope, low[0] + (y0 - low[1]) * slope, low[0] + (y1 - low[1]) * slope))
        spans.sort()
        for left, right in zip(spans[0::2], spans[1::2]):
            if right[0] - left[0] > 0.01:
                yield y0, y1, left[1], right[1], left[2], right[2]


def main():
    with open(ROUTE_FILE, encoding="utf-8-sig") as handle:
        track = np.vstack([np.array(t["points"])[:, :2] for t in json.load(handle)["tracks"]])
    low, high = track.min(axis=0) - RANGE - 10.0, track.max(axis=0) + RANGE + 10.0
    terrain = Terrain.load(os.path.join(BUILD_DIR, "ground.npz"))
    origin = np.array([E0, N0])

    shape = (int(np.ceil((high[1] - low[1]) / CELL)), int(np.ceil((high[0] - low[0]) / CELL)))
    paved = np.zeros(shape, dtype=bool)
    road = np.zeros(shape, dtype=bool)
    polygons = []
    for feature in load_features(CITY_DIR, "av_bo_boflaeche_a"):
        kind = str(feature["properties"].get("art_txt", ""))
        is_pavement, is_road = kind.startswith(PAVEMENT), kind.startswith(ROAD)
        if not (is_pavement or is_road):
            continue
        for rings in polygons_of(feature):
            rings = [np.asarray(r, dtype=np.float64)[:, :2] - origin for r in rings]
            rings = [r[:-1] if np.allclose(r[0], r[-1]) else r for r in rings]
            rings = [r for r in rings if len(r) >= 3]
            if not rings or (rings[0].max(axis=0) < low).any() or (rings[0].min(axis=0) > high).any():
                continue
            rasterize_polygon(road if is_road else paved, rings, low[0], low[1], CELL)
            if is_pavement:
                centre = rings[0].mean(axis=0)
                near = np.hypot(track[:, 0] - centre[0], track[:, 1] - centre[1]).min() <= RANGE
                near = near or min(np.hypot(track[:, 0] - x, track[:, 1] - y).min() for x, y in rings[0][::4]) <= RANGE
                if near:
                    polygons.append(rings)
    road &= ~paved

    def lookup(mask, x, y):
        column, row = int((x - low[0]) / CELL), int((y - low[1]) / CELL)
        return 0 <= row < shape[0] and 0 <= column < shape[1] and bool(mask[row, column])

    vertices, index_of, triangles, edges = [], {}, [], []

    def vertex(x, y):
        key = (round(x * 100), round(y * 100))
        if key not in index_of:
            index_of[key] = len(vertices)
            vertices.append((key[0], key[1], round(float(terrain.sample(x, y)) * 100)))
        return index_of[key]

    for rings in polygons:
        for y0, y1, l0, r0, l1, r1 in trapezoids(rings):
            across = max(1, int(np.ceil(max(r0 - l0, r1 - l1) / PIECE)))
            up = max(1, int(np.ceil((y1 - y0) / PIECE)))
            for row in range(up):
                ya, yb = y0 + (y1 - y0) * row / up, y0 + (y1 - y0) * (row + 1) / up
                la, ra = l0 + (l1 - l0) * row / up, r0 + (r1 - r0) * row / up
                lb, rb = l0 + (l1 - l0) * (row + 1) / up, r0 + (r1 - r0) * (row + 1) / up
                for column in range(across):
                    t0, t1 = column / across, (column + 1) / across
                    quad = [vertex(la + (ra - la) * t0, ya), vertex(la + (ra - la) * t1, ya),
                            vertex(lb + (rb - lb) * t1, yb), vertex(lb + (rb - lb) * t0, yb)]
                    for a, b, c in ((0, 1, 2), (0, 2, 3)):
                        if len({quad[a], quad[b], quad[c]}) == 3:
                            triangles.extend((quad[a], quad[b], quad[c]))
        for number, ring in enumerate(rings):
            # the polygon lies to the left of a counter-clockwise outer ring, and to the right of a
            # counter-clockwise hole
            inside_left = (signed_area(ring) > 0.0) == (number == 0)
            for a, b in zip(ring, np.roll(ring, -1, axis=0)):
                length = float(np.linalg.norm(b - a))
                if length < 0.02:
                    continue
                along = (b - a) / length
                out = np.array([along[1], -along[0]]) if inside_left else np.array([-along[1], along[0]])
                pieces = max(1, int(np.ceil(length / PIECE)))
                for piece in range(pieces):
                    p, q = a + (b - a) * piece / pieces, a + (b - a) * (piece + 1) / pieces
                    middle = (p + q) / 2
                    if lookup(paved, *(middle + out * 0.3)) and lookup(paved, *(middle + out * 0.6)):
                        continue        # the next slab continues here
                    kerb = lookup(road, *(middle + out * 0.3)) or lookup(road, *(middle + out * 0.7))
                    edges.append([round(float(p[0]), 2), round(float(p[1]), 2), round(float(terrain.sample(*p)), 2),
                                  round(float(q[0]), 2), round(float(q[1]), 2), round(float(terrain.sample(*q)), 2),
                                  round(float(out[0]), 3), round(float(out[1]), 3), 1 if kerb else 0])

    np.savez_compressed(os.path.join(BUILD_DIR, "pavement.npz"), paved=paved, x0=low[0], y0=low[1], cell=CELL, lift=LIFT)
    document = {
        "about": "Raised pavements from the land survey. vertices: east, north, up of the ground below, in centimetres, "
                 "three numbers each. triangles: three vertex numbers each. edges: start (east, north, up in metres), end, "
                 "direction away from the slab, 1 if a kerb stone belongs here. lift: metres the slab lies above the ground.",
        "attribution": "Stadt Zürich: Amtliche Vermessung (CC0)",
        "lift": LIFT,
        "vertices": [value for v in vertices for value in v],
        "triangles": triangles,
        "edges": edges,
    }
    with open(OUT_FILE, "w", encoding="utf-8-sig") as handle:
        json.dump(document, handle, ensure_ascii=False, separators=(",", ":"))
    kerbs = sum(e[8] for e in edges)
    print(f"build-pavement: {len(polygons)} pavements, {len(triangles) // 3} triangles, {len(edges)} edge pieces "
          f"({kerbs} with a kerb stone) -> {OUT_FILE} ({os.path.getsize(OUT_FILE) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
