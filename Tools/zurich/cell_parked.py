"""The parked cars of the city cells: one car on most of the city's public street parking spaces.

Source: Stadt Zürich, "Öffentlich zugängliche Strassenparkplätze OGD" (view_pp_ogd, CC0), one point per marked
space, fetched per block by fetch_city.py --blocks (some 46 000 spaces). Coach and taxi spaces stay empty; the rest
hold a car with the same chance as along the route (build_traffic.OCCUPANCY), decided by the space's id, so the same
spaces are taken on every run.
Heading as build_traffic.py: spaces closer together than a car is long stand side by side (the car across the row),
spaces further apart in a row along it, a lone space along the nearest street axis (tbl_routennetz). Cars face the
way the traffic drives on their side of the street; a few the other way.
The route's own traffic (build_traffic.py) already parks cars within RANGE of the track: those spaces are left out.
z: swissALTI3D at the space (as the cell's laser trees).

    blender-python cell_parked.py --all             every built cell: RawData/zurich/cells/<id>/parked.json
    blender-python cell_parked.py C_4_m8            these cells
parked.json: {"parked": [[x, y, z, heading], ...]} local metres, heading in degrees (0 east, 90 north).
Tools/import-cells.py (any run, -ListOnly too) copies them to Content/Data/Cells/<id>.json for the game.
build_cells.py runs it for each cell it builds, after the laser trees. Do not run --all while build_cells.py runs (both
write the manifest).
"""
import argparse
import json
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cell_data  # noqa: E402
import cell_trees  # noqa: E402
from build_traffic import OCCUPANCY, RANGE, ROUTE_FILE, stable  # noqa: E402
from frame import E0, N0, Z0, LN02_TO_LOCAL  # noqa: E402

CELLS_DIR = os.path.join(cell_data.RAW_DIR, "cells")
EMPTY_KINDS = ("Reisecar", "Taxi")     # coach and taxi spaces: no parked private car
SIDE_BY_SIDE = 3.4                     # m: spaces closer than this are side by side
ROW_REACH = 8.5                        # m: the next space of a row
TRUNK_CLEAR = 1.4                      # m: a space whose middle is this near a tree is left empty (the tree stands there)


def row_direction(point, positions, reach):
    """Unit direction of the row through point: the main axis of the spaces within reach (point included), or None."""
    near = positions[np.hypot(*(positions - point).T) < reach]
    if len(near) < 2:
        return None
    centred = near - near.mean(axis=0)
    _, _, axes = np.linalg.svd(centred, full_matrices=False)
    return axes[0]


def route_track():
    with open(ROUTE_FILE, encoding="utf-8-sig") as handle:
        route = json.load(handle)
    return np.vstack([np.array(t["points"])[:, :2] for t in route["tracks"]])


def street_lines(cell):
    """Street axes (local metres) round the cell: tbl_routennetz without the footpaths."""
    lines = []
    for feature in cell_data.cell_features(cell, "tbl_routennetz", margin=40.0):
        props = feature.get("properties") or {}
        if props.get("fuss") == 1 and props.get("velo") != 1:
            continue
        geometry = feature.get("geometry") or {}
        parts = geometry.get("coordinates") or []
        if geometry.get("type") == "LineString":
            parts = [parts]
        for part in parts:
            if len(part) > 1:
                lines.append(np.asarray(part, dtype=np.float64)[:, :2] - (E0, N0))
    return lines


def nearest_on(point, lines):
    """(direction, vector to the nearest point) of the nearest street axis, or (None, None)."""
    best, direction, toward = 1e18, None, None
    for line in lines:
        a, b = line[:-1], line[1:]
        ab = b - a
        length2 = np.maximum((ab ** 2).sum(axis=1), 1e-9)
        t = np.clip(((point - a) * ab).sum(axis=1) / length2, 0.0, 1.0)
        foot = a + ab * t[:, None]
        distance = np.hypot(*(foot - point).T)
        index = int(distance.argmin())
        if distance[index] < best:
            best = float(distance[index])
            direction = ab[index] / math.sqrt(length2[index])
            toward = foot[index] - point
    return direction, toward


RECYCLING_REACH = 6.0


def parked_in(cell, track, bays=None):
    """-> (cars, stats); bays, a list, gets the painted outline of every space off the route and out of the houses,
    taken or free: [x, y, z, heading, blue, across] (blue 1 for the blue zone, across 1 where the cars stand side by side)."""
    b = cell["bounds"]
    spaces, seen = [], set()
    for feature in cell_data.cell_features(cell, "view_pp_ogd", margin=12.0):
        geometry = feature.get("geometry") or {}
        props = feature.get("properties") or {}
        identity = props.get("id1") or props.get("objectid")
        if geometry.get("type") != "Point" or identity in seen:
            continue
        seen.add(identity)
        point = np.asarray(geometry["coordinates"][:2], dtype=np.float64)
        spaces.append((point - (E0, N0), identity, str(props.get("art") or "")))
    stats = {"spaces": 0, "empty_kind": 0, "route": 0, "free": 0, "tree": 0, "building": 0, "cars": 0}
    if not spaces:
        return [], stats
    positions = np.array([s[0] for s in spaces])
    lines = None
    inside = [(p, i, k) for p, i, k in spaces if b[0] - E0 <= p[0] < b[2] - E0 and b[1] - N0 <= p[1] < b[3] - N0]
    stats["spaces"] = len(inside)
    if not inside:
        return [], stats
    margin = 5.0
    box = (b[0] - margin, b[1] - margin, b[2] + margin, b[3] + margin)
    ground = cell_trees.raster(box, "swissalti3d")
    if np.isnan(ground).all():
        return [], dict(stats, no_terrain=True)
    ground = np.nan_to_num(ground, nan=float(np.nanmedian(ground)))
    n = ground.shape[0]
    trees = np.zeros((0, 2))
    trees_file = os.path.join(CELLS_DIR, cell["id"], "trees.json")
    if os.path.isfile(trees_file):
        with open(trees_file, encoding="utf-8") as handle:
            rows = json.load(handle)["trees"]
        if rows:
            trees = np.asarray([r[:2] for r in rows], dtype=np.float64)
    import balconies
    import cell_lamps
    rings = cell_lamps.building_rings(cell)
    boxes = (np.array([[r[:, 0].min(), r[:, 1].min(), r[:, 0].max(), r[:, 1].max()] for r in rings])
             if rings else np.zeros((0, 4)))
    # the recycling points' containers often stand in parking spaces (cell_tram.py kind 23): no car there
    recycling = np.asarray([np.asarray(f["geometry"]["coordinates"][:2], dtype=np.float64) - (E0, N0)
                            for f in cell_data.cell_features(cell, "poi_sammelstelle_view", margin=10.0)
                            if (f.get("geometry") or {}).get("type") == "Point"]).reshape(-1, 2)
    cars = []
    for point, identity, kind in inside:
        if len(recycling) and np.hypot(*(recycling - point).T).min() < RECYCLING_REACH:
            stats["recycling"] = stats.get("recycling", 0) + 1
            continue
        if any(word in kind for word in EMPTY_KINDS):
            stats["empty_kind"] += 1
            continue
        if np.hypot(track[:, 0] - point[0], track[:, 1] - point[1]).min() <= RANGE:
            stats["route"] += 1
            continue
        near = np.nonzero((boxes[:, 0] <= point[0]) & (boxes[:, 2] >= point[0]) & (boxes[:, 1] <= point[1])
                          & (boxes[:, 3] >= point[1]))[0] if len(boxes) else []
        if len(near) and balconies._inside(point, [rings[i] for i in near]):
            stats["building"] += 1      # a space in a passage or under an arcade: the car would stand in the walls
            continue
        if lines is None:
            lines = street_lines(cell)
        others = np.hypot(*(positions - point).T)
        others[others < 0.3] = 1e9
        neighbour = int(others.argmin())
        road_direction, toward = nearest_on(point, lines) if lines else (None, None)
        side = row_direction(point, positions, SIDE_BY_SIDE) if others[neighbour] < SIDE_BY_SIDE else None
        if side is not None:
            along = np.array([-side[1], side[0]])     # side by side: the car stands across its row
        elif others[neighbour] < ROW_REACH:
            row = row_direction(point, positions, others[neighbour] + 0.5)
            along = row if row is not None else (positions[neighbour] - point) / others[neighbour]
        elif road_direction is not None:
            along = road_direction
        else:
            along = np.array([1.0, 0.0])
        # drive on the right: the middle of the street is on the car's left
        if toward is not None and (along[0] * toward[1] - along[1] * toward[0]) < 0.0:
            along = -along
        if stable(f"turn{identity}") < 0.12:
            along = -along
        z = cell_trees.mesh_height(ground, box, point[0], point[1], E0, N0) - Z0 + LN02_TO_LOCAL
        if bays is not None:
            bays.append([round(float(point[0]), 2), round(float(point[1]), 2), round(z + 0.01, 2),
                         round(math.degrees(math.atan2(along[1], along[0])), 1), 1 if "Blau" in kind else 0,
                         1 if side is not None else 0])
        if stable(f"car{identity}") > OCCUPANCY:
            stats["free"] += 1
            continue
        if len(trees) and np.hypot(*(trees - point).T).min() < TRUNK_CLEAR:
            stats["tree"] += 1
            continue
        cars.append([round(float(point[0]), 2), round(float(point[1]), 2), round(z, 2),
                     round(math.degrees(math.atan2(along[1], along[0])), 1)])
    stats["cars"] = len(cars)
    return cars, stats


_TRACK = None


def write_cell(cell, outputs=None):
    """Writes (or removes) the cell's parked.json -> stats. outputs: the build record's outputs, given the new size."""
    global _TRACK
    if _TRACK is None:
        _TRACK = route_track()
    cars, stats = parked_in(cell, _TRACK)
    path = os.path.join(CELLS_DIR, cell["id"], "parked.json")
    if cars:
        with open(path + ".part", "w", encoding="utf-8") as handle:
            json.dump({"source": "view_pp_ogd (Stadt Zürich, CC0), cell_parked.py", "parked": cars}, handle,
                      separators=(",", ":"))
        os.replace(path + ".part", path)
    elif os.path.isfile(path):
        os.remove(path)
    if outputs is not None:
        if cars:
            outputs["parked.json"] = {"bytes": os.path.getsize(path)}
        else:
            outputs.pop("parked.json", None)
    return stats


def record_sizes(cell_ids, name="parked.json"):
    """As cell_trees.record_sizes: the manifest gets the new size of parked.json, so the next build does not take the
    cells for damaged."""
    path = os.path.join(CELLS_DIR, "manifest.json")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as handle:
        manifest = json.load(handle)
    entries = manifest.get("cells", manifest)
    for cell_id in cell_ids:
        entry = entries.get(cell_id) if isinstance(entries, dict) else None
        if not entry or "outputs" not in entry:
            continue
        parked = os.path.join(CELLS_DIR, cell_id, name)
        if os.path.isfile(parked):
            entry["outputs"][name] = {"bytes": os.path.getsize(parked)}
        else:
            entry["outputs"].pop(name, None)
    with open(path + ".tmp", "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, separators=(",", ":"))
    os.replace(path + ".tmp", path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cells", nargs="*")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    document = cell_data.load_cells()
    cells = document["cells"] if args.all else [c for c in document["cells"] if c["id"] in set(args.cells)]
    cells = [c for c in cells if os.path.isdir(os.path.join(CELLS_DIR, c["id"]))]
    cells.sort(key=lambda c: (math.floor(c["bounds"][1] / 1000), math.floor(c["bounds"][0] / 1000), c["id"]))
    started, totals = time.time(), {}
    for count, cell in enumerate(cells, 1):
        for key, value in write_cell(cell).items():
            totals[key] = totals.get(key, 0) + int(value)
        if count % 200 == 0 or count == len(cells):
            print(f"cell-parked: {count}/{len(cells)} cells, {totals}, {time.time() - started:.0f} s", flush=True)
    record_sizes([c["id"] for c in cells])


if __name__ == "__main__":
    main()
