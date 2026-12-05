"""The trees of the city cells that the city's tree cadastre does not list: garden, courtyard and forest trees,
found in the laser scan.

The cadastre (baumkataster_baumstandorte, build_cell.build_trees) holds the city's own trees: streets, parks and
schools, some 80 000. Gardens, private courtyards and the forests have none, so most of the green city stood bare.
This adds them from two sources:
  height   swissSURFACE3D (first return, 0.5 m) less swissALTI3D (bare ground): a tree top is the highest point
           within 2.75 m, at least TOP_MIN over the ground
  not a building, pole or roof edge
           city: off the survey's buildings (av_bo_boflaeche_a, Gebaeude*) and water, grown by 1 m; belt: off the
           swissBUILDINGS3D roofs. The canopy round the top must be rough (leaves, not a roof plane: ROUGH_MIN) and
           fill at least half the ring 1.5 m round it (a crown, not a mast or a lamp)
  new      no cadastre tree within CADASTRE_REACH, not on the route build's own ground (its street has its trees)
Crown: the largest ring round the top still at least half covered by canopy over 55 % of the tree's height.
Kind (build_street.tree_kind numbers): a sharp top (much higher than the ring 1.5 m round it) is a conifer (1),
otherwise the kind most cadastre trees within 120 m have, else a broadleaf mix by place (beech-like 0, maple 7,
birch 5, ornamental 6, hornbeam 9). The orthophoto was tried as a third witness (green crowns): the national
flight over Zürich is leaf-off, so a tree top is brown or grey there and it cannot tell.

    blender-python cell_trees.py --all            every cell: adds the trees to RawData/zurich/cells/<id>/trees.json
    blender-python cell_trees.py C_4_m8 C_14_8    these cells
    ... --report-only                             count, write nothing
Do not run it while build_cells.py runs: both write RawData/zurich/cells/manifest.json (this one the new size of
each trees.json, so the next build does not rebuild the cells).
trees.json keeps its rows [x, y, z, crown, height, kind]; "cadastre" says how many come first from the cadastre,
"lidar" how many follow. Running it again replaces the laser trees. build_cell.py rewrites trees.json, so run this
after build_cells.py (which now runs it itself for each cell it builds) and before Tools/import-cells.py (any run of it, -ListOnly too, copies the trees to the game).
"""
import argparse
import functools
import json
import math
import os
import sys
import time
from collections import Counter

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cell_data  # noqa: E402
import geo_utils  # noqa: E402
from frame import E0, N0, Z0, LN02_TO_LOCAL  # noqa: E402

PX = 0.5                 # m, the rasters' spacing
TOP_MIN = 4.0            # m over the ground for a tree top
CANOPY_MIN = 3.0         # m over the ground for canopy
TOP_RADIUS = 5           # px: a top is the highest point within this many pixels (2.75 m window half-width)
ROUGH_MIN = 0.30         # m, mean deviation from the 3 x 3 mean over 3.5 m: leaves
CADASTRE_REACH = 5.0     # m: a laser top this near a cadastre tree is that tree
KIND_REACH = 120.0       # m: cadastre trees whose kind a garden tree takes
CELLS_DIR = os.path.join(cell_data.RAW_DIR, "cells")
ROUTE_BUILD = os.path.join(cell_data.RAW_DIR, "build", "city.json")     # as build_cell.py
BROADLEAF_MIX = (0, 0, 0, 7, 7, 5, 6, 9)


@functools.lru_cache(maxsize=12)
def _tile(path):
    import fetch_terrain
    return fetch_terrain.read_tif(path)[::-1].copy()          # row 0 at the south edge


LATTICE = 2.0             # m, the cell ground mesh's lattice (build_cell.STEP), anchored at the local origin


def mesh_height(grid, box, x, y, e0, n0):
    """Height of the cell's ground mesh at local (x, y) from a raster over box (LV95, no nan): bilinear between the
    2 m lattice points, each the mean of the 2 m square round it, as build_cell.py builds the mesh. (The nearest
    0.5 m pixel lies up to a metre off it on steep ground.)"""
    n, per = grid.shape[0], int(round(LATTICE / PX))
    fx, fy = float(x) / LATTICE, float(y) / LATTICE
    i, j = int(np.floor(fx)), int(np.floor(fy))
    tx, ty = fx - i, fy - j

    def point(a, b):
        c0 = min(max(int(round((a * LATTICE - LATTICE / 2 + e0 - box[0]) / PX)), 0), n - per)
        r0 = min(max(int(round((b * LATTICE - LATTICE / 2 + n0 - box[1]) / PX)), 0), n - per)
        return float(grid[r0:r0 + per, c0:c0 + per].mean())

    return ((point(i, j) * (1 - tx) + point(i + 1, j) * tx) * (1 - ty)
            + (point(i, j + 1) * (1 - tx) + point(i + 1, j + 1) * tx) * ty)


def raster(bounds, product):
    """(n, n) float32 of a product over bounds (LV95, a whole number of pixels), row 0 south; nan where missing."""
    x0, y0, x1, y1 = bounds
    n = int(round((x1 - x0) / PX))
    out = np.full((n, n), np.nan, np.float32)
    for (e, north), path in cell_data.terrain_tiles(bounds, product):
        if path is None:
            continue
        tile = _tile(path)
        tx0, ty0 = e * 1000.0, north * 1000.0
        c0, c1 = int(round((max(x0, tx0) - x0) / PX)), int(round((min(x1, tx0 + 1000.0) - x0) / PX))
        r0, r1 = int(round((max(y0, ty0) - y0) / PX)), int(round((min(y1, ty0 + 1000.0) - y0) / PX))
        if c1 <= c0 or r1 <= r0:
            continue
        sc0, sr0 = int(round((x0 + c0 * PX - tx0) / PX)), int(round((y0 + r0 * PX - ty0) / PX))
        out[r0:r1, c0:c1] = tile[sr0:sr0 + r1 - r0, sc0:sc0 + c1 - c0]
    return out


def _box_mean(a, r):
    padded = np.pad(a, r, mode="edge")
    total = np.zeros_like(a)
    for dy in range(2 * r + 1):
        for dx in range(2 * r + 1):
            total += padded[dy:dy + a.shape[0], dx:dx + a.shape[1]]
    return total / (2 * r + 1) ** 2


def _box_max(a, r):
    padded = np.pad(a, r, mode="constant", constant_values=-1e9)
    out = np.full_like(a, -1e9)
    for dy in range(2 * r + 1):
        for dx in range(2 * r + 1):
            np.maximum(out, padded[dy:dy + a.shape[0], dx:dx + a.shape[1]], out=out)
    return out


def _rings_of(feature):
    geometry = feature.get("geometry") or {}
    polygons = geometry["coordinates"] if geometry.get("type") == "MultiPolygon" else (
        [geometry["coordinates"]] if geometry.get("type") == "Polygon" else [])
    return [[np.asarray(ring, dtype=np.float64)[:, :2] - (E0, N0) for ring in polygon] for polygon in polygons]


def masks(cell, lx0, ly0, n, margin):
    """(not a tree here, forest) boolean rasters over the cell grown by margin."""
    blocked = np.zeros((n, n), bool)
    forest = np.zeros((n, n), bool)
    for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=margin):
        art = str(feature["properties"].get("art_txt") or "")
        target = blocked if art.startswith(("Gebaeude", "Gewaesser")) else forest if "bestockt" in art or "Wald" in art else None
        if target is not None:
            for rings in _rings_of(feature):
                geo_utils.rasterize_polygon(target, rings, lx0, ly0, PX)
    for feature in cell_data.cell_features(cell, "swissbuildings3d", margin=margin):
        for rings in _rings_of(feature):
            geo_utils.rasterize_polygon(blocked, rings[:1], lx0, ly0, PX)
    for feature in cell_data.cell_features(cell, "av_ei_flaechenelement_a", margin=margin):
        if feature["properties"].get("art_txt") == "Bruecke_Passerelle":
            for rings in _rings_of(feature):
                geo_utils.rasterize_polygon(blocked, rings, lx0, ly0, PX)
    return geo_utils.dilate(blocked, 2), forest


PATH_COVER = ("befestigt.Strasse_Weg", "befestigt.Bahn")
TRUNK_SHIFT = 4.0        # m: a laser tree whose top is over a road or path moves its trunk this far at most


def path_mask(cell, lx0, ly0, n, margin):
    """Where no trunk stands: the survey's roads, paths and track beds, and a band along the walking and cycling
    network (3 m wide, footpaths 1.6 m: the survey files forest roads as wood). A crown may hang over them; the
    scan's top is often right above the road (trees on paths, Paradeplatz trees in the street)."""
    paths = np.zeros((n, n), bool)
    for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=margin):
        if str(feature["properties"].get("art_txt") or "").startswith(PATH_COVER):
            for rings in _rings_of(feature):
                geo_utils.rasterize_polygon(paths, rings, lx0, ly0, PX)
    mask = np.zeros((n, n), bool)
    for feature in cell_data.cell_features(cell, "tbl_routennetz", margin=margin):
        props = feature.get("properties") or {}
        half = 0.8 if props.get("fuss") == 1 and props.get("velo") != 1 else 1.5
        geometry = feature.get("geometry") or {}
        parts = geometry.get("coordinates") or []
        for part in ([parts] if geometry.get("type") == "LineString" else parts):
            line = np.asarray(part, dtype=np.float64)[:, :2] - (E0, N0)
            for a, b in zip(line[:-1], line[1:]):
                along = b - a
                length = float(np.hypot(*along))
                if length < 0.1:
                    continue
                side = np.array([-along[1], along[0]]) / length * half
                ahead = along / length * half
                mask[:] = False
                geo_utils.rasterize_polygon(mask, [np.array([a - ahead - side, b + ahead - side, b + ahead + side,
                                                             a - ahead + side, a - ahead - side])], lx0, ly0, PX)
                paths |= mask
    return paths


def _off_path(paths, blocked, row, col):
    """(row, col) of the nearest pixel within TRUNK_SHIFT that is neither path nor blocked, or None."""
    n = paths.shape[0]
    r = int(round(TRUNK_SHIFT / PX))
    r0, r1, c0, c1 = max(row - r, 0), min(row + r + 1, n), max(col - r, 0), min(col + r + 1, n)
    free = ~(paths[r0:r1, c0:c1] | blocked[r0:r1, c0:c1])
    if not free.any():
        return None
    rr, cc = np.nonzero(free)
    d = np.hypot(rr + r0 - row, cc + c0 - col)
    k = int(d.argmin())
    if d[k] > r:
        return None
    return int(rr[k] + r0), int(cc[k] + c0)


def cadastre_trees(cell, margin):
    from build_street import points_of, tree_kind
    found = []
    for feature in cell_data.cell_features(cell, "baumkataster_baumstandorte", margin=margin):
        properties = feature["properties"]
        kind = tree_kind(str(properties.get("baumgattunglat") or ""), str(properties.get("baumnamelat") or ""))
        for point in points_of(feature):
            found.append((point[0] - E0, point[1] - N0, kind))
    return np.array(found, dtype=np.float64).reshape(-1, 3)


def _ring_offsets(radius_m):
    r = radius_m / PX
    span = int(math.ceil(r)) + 1
    dy, dx = np.mgrid[-span:span + 1, -span:span + 1]
    d = np.hypot(dx, dy)
    keep = (d >= r - 0.5) & (d < r + 0.5)
    return dy[keep], dx[keep]


RINGS = {r: _ring_offsets(r) for r in (1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0, 7.0, 8.0)}


def lidar_trees(cell, skip=None):
    """([[x, y, z, crown, height, kind]], stats) of the laser trees of a cell (local metres, z = ground).
    skip(x, y) -> True where the route build shows its own ground."""
    margin = 10.0
    b = cell["bounds"]
    box = (b[0] - margin, b[1] - margin, b[2] + margin, b[3] + margin)
    ground = raster(box, "swissalti3d")
    surface = raster(box, "swisssurface3d")
    stats = {"tops": 0, "rough": 0, "crown": 0, "cadastre": 0, "route": 0, "blocked": 0, "added": 0, "forest": 0,
             "conifers": 0, "off_path": 0, "path_dropped": 0}
    if np.isnan(ground).all() or np.isnan(surface).all():
        stats["no_scan"] = True
        return [], stats
    height = np.nan_to_num(surface - ground, nan=0.0)
    ground = np.nan_to_num(ground, nan=float(np.nanmedian(ground)))
    n = height.shape[0]
    lx0, ly0 = box[0] - E0, box[1] - N0
    blocked, forest = masks(cell, lx0, ly0, n, margin)
    paths = path_mask(cell, lx0, ly0, n, margin)
    global _LAST_SCAN
    _LAST_SCAN = (height, blocked, lx0, ly0, n)
    rough = _box_mean(np.abs(height - _box_mean(height, 1)), 3)
    canopy = height >= CANOPY_MIN
    tops = (height >= TOP_MIN) & (height >= _box_max(height, TOP_RADIUS))
    inner = int(round(margin / PX))
    tops[:inner], tops[-inner:], tops[:, :inner], tops[:, -inner:] = False, False, False, False
    rows, cols = np.nonzero(tops)
    stats["tops"] = int(len(rows))
    cadastre = cadastre_trees(cell, KIND_REACH)
    x0, y0, x1, y1 = b[0] - E0, b[1] - N0, b[2] - E0, b[3] - N0
    found, taken = [], []
    for row, col in zip(rows, cols):
        x, y = lx0 + (col + 0.5) * PX, ly0 + (row + 0.5) * PX
        if not (x0 <= x < x1 and y0 <= y < y1):
            continue
        if blocked[row, col]:
            stats["blocked"] += 1
            continue
        if rough[row, col] < ROUGH_MIN:
            stats["rough"] += 1
            continue
        top = float(height[row, col])
        dy, dx = RINGS[1.5]
        rr, cc = np.clip(row + dy, 0, n - 1), np.clip(col + dx, 0, n - 1)
        if canopy[rr, cc].mean() < 0.5:
            stats["crown"] += 1
            continue
        if len(cadastre) and np.hypot(cadastre[:, 0] - x, cadastre[:, 1] - y).min() < CADASTRE_REACH:
            stats["cadastre"] += 1
            continue
        if skip is not None and skip(x, y):
            stats["route"] += 1
            continue
        # two tops of one crown (a plateau): keep the first
        if taken and min(math.hypot(x - tx, y - ty) for tx, ty in taken[-60:]) < 2.0:
            continue
        crown_radius = 1.5
        for radius in (2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0, 7.0, 8.0):
            dy, dx = RINGS[radius]
            rr, cc = np.clip(row + dy, 0, n - 1), np.clip(col + dx, 0, n - 1)
            if (height[rr, cc] >= max(CANOPY_MIN, 0.55 * top)).mean() < 0.5:
                break
            crown_radius = radius
        dy, dx = RINGS[1.5]
        shoulder = float(np.median(height[np.clip(row + dy, 0, n - 1), np.clip(col + dx, 0, n - 1)]))
        conifer = top - shoulder > max(2.0, 0.18 * top) and crown_radius <= 0.25 * top + 1.0
        if conifer:
            kind = 1
            stats["conifers"] += 1
        else:
            near = cadastre[np.hypot(cadastre[:, 0] - x, cadastre[:, 1] - y) < KIND_REACH] if len(cadastre) else cadastre
            kinds = Counter(int(k) for k in near[:, 2] if int(k) != 1) if len(near) else Counter()
            hashed = int(abs(math.sin(x * 12.9898 + y * 78.233)) * 43758.5453) % 1000
            if kinds and not forest[row, col] and hashed < 600:
                kind = kinds.most_common(1)[0][0]
            else:
                kind = BROADLEAF_MIX[hashed % len(BROADLEAF_MIX)]
        stats["forest"] += int(forest[row, col])
        if paths[row, col]:
            moved = _off_path(paths, blocked, row, col)
            if moved is None:
                stats["path_dropped"] += 1
                continue
            row, col = moved
            x, y = lx0 + (col + 0.5) * PX, ly0 + (row + 0.5) * PX
            if not (x0 <= x < x1 and y0 <= y < y1):
                continue
            stats["off_path"] += 1
        z = mesh_height(ground, box, x, y, E0, N0) - Z0 + LN02_TO_LOCAL      # swissALTI3D is LN02; on the ground mesh
        found.append([round(x, 2), round(y, 2), round(z, 2), round(2.0 * crown_radius, 1), round(top, 1), int(kind)])
        taken.append((x, y))
    stats["added"] = len(found)
    return found, stats


_LAST_SCAN = None
FIT_REACH = 2.5          # m round a cadastre tree where the scan's top is taken as that tree's height


def fit_cadastre_heights(trees):
    """Heights of the cadastre's trees from the laser scan of the last lidar_trees() call: the highest canopy point
    within FIT_REACH m, off buildings, where it is 3-45 m and half to twice the cadastre's. The cadastre gives only a height class (10-20 m ...);
    qc_trees.py found the scan above 5 m at 84 % of them. A young or felled tree (scan below 3 m) keeps the cadastre's
    size. Crowns are kept. -> number of trees changed."""
    if _LAST_SCAN is None:
        return 0
    height, blocked, lx0, ly0, n = _LAST_SCAN
    r = int(round(FIT_REACH / PX))
    changed = 0
    for tree in trees:
        col, row = int((tree[0] - lx0) / PX), int((tree[1] - ly0) / PX)
        if not (0 <= col < n and 0 <= row < n):
            continue
        r0, r1, c0, c1 = max(0, row - r), min(n, row + r + 1), max(0, col - r), min(n, col + r + 1)
        patch = np.where(blocked[r0:r1, c0:c1], 0.0, height[r0:r1, c0:c1])
        top = float(patch.max()) if patch.size else 0.0
        # within half to twice the cadastre's height: further off, the top is more likely a neighbour's crown, or a
        # bare crown the leaf-off scan saw thin (a 23 m class tree read 9 m)
        if 3.0 <= top <= 45.0 and 0.5 * tree[4] <= top <= 2.0 * tree[4] and abs(top - tree[4]) > 0.5:
            tree[4] = round(top, 1)
            changed += 1
    return changed


_route_ground = None


def route_ground_in(cell):
    """The route build's ground squares [x0, y0, x1, y1] (local) over the cell, as build_cell.route_ground_in."""
    global _route_ground
    if _route_ground is None:
        _route_ground = []
        if os.path.isfile(ROUTE_BUILD):
            with open(ROUTE_BUILD, encoding="utf-8") as handle:
                _route_ground = [[m["min"][0], m["min"][1], m["max"][0], m["max"][1]]
                                 for m in json.load(handle)["meshes"] if m.get("kind") == "ground"]
    x0, y0, x1, y1 = (cell["bounds"][0] - E0, cell["bounds"][1] - N0, cell["bounds"][2] - E0, cell["bounds"][3] - N0)
    return [t for t in _route_ground if t[0] < x1 and t[2] > x0 and t[1] < y1 and t[3] > y0]


def add_to_cell(cell, write=True):
    """Adds the laser trees to the cell's trees.json (replacing earlier ones). -> stats."""
    path = os.path.join(CELLS_DIR, cell["id"], "trees.json")
    if not os.path.isfile(path):
        return {"cell": cell["id"], "skipped": "no trees.json (cell not built)"}
    with open(path, encoding="utf-8") as handle:
        document = json.load(handle)
    own = document.get("cadastre", len(document["trees"]) - document.get("lidar", 0))
    tiles = route_ground_in(cell)
    skip = (lambda x, y: any(t[0] <= x < t[2] and t[1] <= y < t[3] for t in tiles)) if tiles else None
    trees, stats = lidar_trees(cell, skip)
    cadastre = [list(t) for t in document["trees"][:own]]
    stats["cadastre_heights_fitted"] = fit_cadastre_heights(cadastre)
    if write:
        document["trees"] = cadastre + trees
        document["cadastre"], document["lidar"] = own, len(trees)
        document["source"] = "baumkataster_baumstandorte, then swissSURFACE3D - swissALTI3D (cell_trees.py)"
        with open(path + ".part", "w", encoding="utf-8") as handle:
            json.dump(document, handle, separators=(",", ":"))
        os.replace(path + ".part", path)
    stats.update({"cell": cell["id"], "cadastre_trees": own})
    return stats


def record_sizes(cell_ids):
    """build_cells.py checks each output's size against its manifest: put the new size of trees.json there, so the
    next build does not take the cells for damaged and rebuild them (which would drop the laser trees again)."""
    path = os.path.join(CELLS_DIR, "manifest.json")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as handle:
        manifest = json.load(handle)
    entries = manifest.get("cells", manifest)
    changed = 0
    for cell_id in cell_ids:
        entry = entries.get(cell_id) if isinstance(entries, dict) else None
        trees = os.path.join(CELLS_DIR, cell_id, "trees.json")
        if entry and "trees.json" in (entry.get("outputs") or {}) and os.path.isfile(trees):
            entry["outputs"]["trees.json"]["bytes"] = os.path.getsize(trees)
            changed += 1
    with open(path + ".tmp", "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, separators=(",", ":"))
    os.replace(path + ".tmp", path)
    print(f"cell-trees: manifest sizes of trees.json updated for {changed} cells")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cells", nargs="*")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    document = cell_data.load_cells()
    cells = document["cells"] if args.all else [c for c in document["cells"] if c["id"] in set(args.cells)]
    cells.sort(key=lambda c: (math.floor(c["bounds"][1] / 1000), math.floor(c["bounds"][0] / 1000), c["id"]))  # tile order
    started, totals, report = time.time(), Counter(), []
    for count, cell in enumerate(cells, 1):
        stats = add_to_cell(cell, write=not args.report_only)
        report.append(stats)
        totals.update({k: v for k, v in stats.items() if isinstance(v, (int, float)) and not isinstance(v, bool)})
        if count % 100 == 0 or count == len(cells) or len(cells) < 20:
            print(f"cell-trees: {count}/{len(cells)} cells, {int(totals['added'])} trees added "
                  f"({int(totals['forest'])} in forest, {int(totals['conifers'])} conifers), {time.time() - started:.0f} s", flush=True)
    if not args.report_only:
        record_sizes([c["id"] for c in cells])
    out = os.path.join(CELLS_DIR, "_trees_report.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump({"totals": dict(totals), "cells": report}, handle, indent=0)
    print(f"cell-trees: done -> {out}")


if __name__ == "__main__":
    main()
