"""The street lights of the city cells: ewz's register of light points (ewz_brennstelle_p, Stadt Zürich, CC0), one
point per luminaire, fetched per block by fetch_city.py --blocks (some 41 000).
Each stands on a pole with a short arm towards the nearest street axis (tbl_routennetz, as cell_parked.py); the
route's street (build_street.py) already has the lights within 110 m of the track: those are left out.
z: swissALTI3D at the pole.

    blender-python cell_lamps.py --all             every built cell: RawData/zurich/cells/<id>/lamps.json
    blender-python cell_lamps.py C_4_m8            these cells
A light within WALL_REACH of a building (av_bo_boflaeche_a) hangs on its wall: a bracket 6 m up, no pole (the
old town's lanes).
A light standing on the carriageway or the tracks (land cover Strasse or Bahn) within SPAN_AXIS of the street axis is
one of Zürich's lights hung over the middle of the street: on a span wire across the street, 7.5 m up, made fast to
the buildings either side, or to a pole where no building is within SPAN_REACH (12% of the lights in a sample stood
within 0.5 m of a street axis, 3 in 4 of those on the carriageway or the tracks).
lamps.json: {"lamps": [[x, y, z, heading degrees (0 east, 90 north), mount (0 pole, 1 wall, 2 span wire, 3 an old-town
wall lantern), ...]]}
local metres. heading: the arm's (mounts 0, 1) or the wire's (2); mount 2 rows go on with the wire's reach either
side (m, -heading first) and whether each end is a pole (1) or a wall (0); a mount 0 row may go on with the arm's
length (m, 1.5 when not given).
Where a light on the carriageway has no building within SPAN_REACH on either side and stands off the tracks, it is
taken for the lamp of a pole at the kerb with a long arm over the road: the pole goes to the nearer edge of the
carriageway (within ARM_MAX).
build_cells.py runs it for each cell it builds; Tools/import-cells.py copies them to Content/Data/Cells/<id>.json.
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
import balconies  # noqa: E402
import cell_trees  # noqa: E402
from cell_parked import CELLS_DIR, nearest_on, record_sizes, route_track, street_lines  # noqa: E402
from frame import E0, N0, Z0, LN02_TO_LOCAL  # noqa: E402

ROUTE_REACH = 110.0      # m: build_street.py's lamps
WALL_REACH = 1.2         # m: a light this near a building (or inside its footprint) hangs on its wall
SPAN_AXIS = 6.0          # m: a light on the carriageway this near the street axis hangs on a span wire
SPAN_REACH = 16.0        # m: the furthest a span wire goes to a building
SPAN_POLE = 7.0          # m: where no building is that near, the wire ends at a pole this far out
ROADWAY = ("Strasse_Weg.Strasse", "Bahn")
ARM_MAX = 4.5            # m: the longest arm of a pole at the kerb


OLD_TOWN = ("Rathaus", "Lindenhof")      # statistical quarters whose lanes have iron lanterns on the walls
_old_town = None


def old_town_rings():
    """The old town (the statistical quarters Rathaus and Lindenhof, adm_statistische_quartiere_map) in local metres."""
    global _old_town
    if _old_town is None:
        _old_town = []
        path = os.path.join(cell_data.RAW_DIR, "boundary", "adm_statistische_quartiere_map.geojson")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as handle:
                for feature in json.load(handle)["features"]:
                    name = str((feature.get("properties") or {}).get("qname") or "")
                    if not any(name.startswith(q) for q in OLD_TOWN):
                        continue
                    g = feature["geometry"]
                    for polygon in ([g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]):
                        _old_town.append(np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0))
    return _old_town


def building_rings(cell):
    """Footprints (local metres) of the land survey's buildings round the cell."""
    rings = []
    for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=5.0):
        props = feature.get("properties") or {}
        if "Gebaeude" not in str(props.get("art_txt") or props.get("art")):
            continue
        geometry = feature.get("geometry") or {}
        polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
        for polygon in polygons:
            if polygon:
                rings.append(np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0))
    return rings


def roadway_rings(cell):
    """Carriageway and track areas of the land cover (local metres) round the cell."""
    rings = []
    for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=5.0):
        props = feature.get("properties") or {}
        if not any(word in str(props.get("art_txt") or "") for word in ROADWAY):
            continue
        geometry = feature.get("geometry") or {}
        polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
        for polygon in polygons:
            if polygon:
                rings.append(np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0))
    return rings


def roadway_arts(cell):
    """The land cover kind of each of roadway_rings' rings, in the same order."""
    arts = []
    for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=5.0):
        art = str((feature.get("properties") or {}).get("art_txt") or "")
        if not any(word in art for word in ROADWAY):
            continue
        geometry = feature.get("geometry") or {}
        polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
        arts += [art for polygon in polygons if polygon]
    return arts


def _in_any(point, rings, boxes, word=None, arts=None):
    """True if point lies in one of rings (with word in its kind, if given)."""
    if not len(boxes):
        return False
    near = np.nonzero((boxes[:, 0] <= point[0]) & (boxes[:, 2] >= point[0]) & (boxes[:, 1] <= point[1])
                      & (boxes[:, 3] >= point[1]))[0]
    if word is not None:
        near = [i for i in near if word in arts[i]]
    return len(near) > 0 and balconies._inside(point, [rings[i] for i in near])


def span_end(point, direction, rings, boxes):
    """(reach, pole) of a span wire from point along direction: to the first building within SPAN_REACH, else a pole."""
    for step in np.arange(0.5, SPAN_REACH + 0.01, 0.5):
        if _in_any(point + direction * step, rings, boxes):
            return round(float(step) - 0.25, 2), 0
    return SPAN_POLE, 1


def wall_of(point, rings, boxes):
    """(distance, unit vector from the nearest wall to the point) of the nearest building, or None beyond WALL_REACH."""
    near = np.nonzero((boxes[:, 0] <= point[0] + WALL_REACH) & (boxes[:, 2] >= point[0] - WALL_REACH)
                      & (boxes[:, 1] <= point[1] + WALL_REACH) & (boxes[:, 3] >= point[1] - WALL_REACH))[0]
    best = None
    for index in near:
        ring = rings[index]
        a, b = ring[:-1], ring[1:]
        ab = b - a
        t = np.clip(((point - a) * ab).sum(axis=1) / np.maximum((ab ** 2).sum(axis=1), 1e-9), 0.0, 1.0)
        foot = a + ab * t[:, None]
        distance = np.hypot(*(point - foot).T)
        i = int(distance.argmin())
        if best is None or distance[i] < best[0]:
            best = (float(distance[i]), foot[i], ab[i])
    if best is None:
        return None
    inside = balconies._inside(point, [rings[i] for i in near])
    if not inside and best[0] > WALL_REACH:
        return None
    return best


def lamps_in(cell, track):
    b = cell["bounds"]
    stats = {"lamps": 0, "route": 0, "placed": 0, "on_walls": 0}
    points, seen = [], set()
    for feature in cell_data.cell_features(cell, "ewz_brennstelle_p", margin=0.0):
        geometry = feature.get("geometry") or {}
        if geometry.get("type") != "Point":
            continue
        point = np.asarray(geometry["coordinates"][:2], dtype=np.float64)
        key = (round(point[0], 1), round(point[1], 1))
        if key in seen or not (b[0] <= point[0] < b[2] and b[1] <= point[1] < b[3]):
            continue
        seen.add(key)
        points.append(point - (E0, N0))
    stats["lamps"] = len(points)
    if not points:
        return [], stats
    margin = 5.0
    box = (b[0] - margin, b[1] - margin, b[2] + margin, b[3] + margin)
    ground = cell_trees.raster(box, "swissalti3d")
    if np.isnan(ground).all():
        return [], dict(stats, no_terrain=True)
    ground = np.nan_to_num(ground, nan=float(np.nanmedian(ground)))
    n = ground.shape[0]
    lines = None
    rings = building_rings(cell)
    boxes = (np.array([[r[:, 0].min(), r[:, 1].min(), r[:, 0].max(), r[:, 1].max()] for r in rings])
             if rings else np.zeros((0, 4)))
    roads = roadway_rings(cell)
    road_boxes = (np.array([[r[:, 0].min(), r[:, 1].min(), r[:, 0].max(), r[:, 1].max()] for r in roads])
                  if roads else np.zeros((0, 4)))
    stats["on_wires"] = stats["long_arms"] = 0
    road_arts = roadway_arts(cell)
    lamps = []
    for point in points:
        if np.hypot(track[:, 0] - point[0], track[:, 1] - point[1]).min() <= ROUTE_REACH:
            stats["route"] += 1
            continue
        if lines is None:
            lines = street_lines(cell)
        road_direction, toward = nearest_on(point, lines) if lines else (None, None)
        heading = math.degrees(math.atan2(toward[1], toward[0])) if toward is not None and np.hypot(*toward) > 0.3 else 0.0
        wall = wall_of(point, rings, boxes) if rings else None
        mount = 0
        if (wall is None and toward is not None and np.hypot(*toward) < SPAN_AXIS
                and _in_any(point, roads, road_boxes)):
            # over the middle of the street on a span wire, across the street
            across = np.array([-road_direction[1], road_direction[0]])
            back, back_pole = span_end(point, -across, rings, boxes) if rings else (SPAN_POLE, 1)
            ahead, ahead_pole = span_end(point, across, rings, boxes) if rings else (SPAN_POLE, 1)
            z = cell_trees.mesh_height(ground, box, point[0], point[1], E0, N0) - Z0 + LN02_TO_LOCAL
            if back_pole and ahead_pole and not _in_any(point, roads, road_boxes, word="Bahn", arts=road_arts):
                # no building on either side and no tracks: the point is the lamp of a pole at the kerb with a long
                # arm over the road (Zürichbergstrasse at the zoo, Street View); the pole stands at the nearer edge
                edges = []
                for direction in (across, -across):
                    step = 0.5
                    while step < ARM_MAX and _in_any(point + direction * step, roads, road_boxes):
                        step += 0.5
                    edges.append((step, direction))
                step, direction = min(edges, key=lambda e: e[0])
                if step < ARM_MAX:
                    foot = point + direction * (step + 0.4)
                    lamps.append([round(float(foot[0]), 2), round(float(foot[1]), 2), round(z, 2),
                                  round(math.degrees(math.atan2(-direction[1], -direction[0])), 1), 0, round(step + 0.4, 2)])
                    stats["long_arms"] += 1
                    continue
            lamps.append([round(float(point[0]), 2), round(float(point[1]), 2), round(z, 2),
                          round(math.degrees(math.atan2(across[1], across[0])), 1), 2, back, ahead, back_pole, ahead_pole])
            stats["on_wires"] += 1
            continue
        if wall is not None:
            # on the wall: the bracket starts at the wall's face and reaches out, away from the building
            _, foot, edge = wall
            normal = np.array([-edge[1], edge[0]]) / max(float(np.hypot(*edge)), 1e-9)
            if toward is not None and normal @ toward < 0.0:
                normal = -normal
            point = foot
            heading = math.degrees(math.atan2(normal[1], normal[0]))
            mount = 3 if any(balconies._inside(point, [ring]) for ring in old_town_rings()) else 1   # 3: old-town lantern
            stats["on_walls"] += 1
        z = cell_trees.mesh_height(ground, box, point[0], point[1], E0, N0) - Z0 + LN02_TO_LOCAL
        lamps.append([round(float(point[0]), 2), round(float(point[1]), 2), round(z, 2), round(heading, 1), mount])
    stats["placed"] = len(lamps)
    return lamps, stats


_TRACK = None


def write_cell(cell, outputs=None):
    """Writes (or removes) the cell's lamps.json -> stats; outputs: the build record's outputs, given the new size."""
    global _TRACK
    if _TRACK is None:
        _TRACK = route_track()
    lamps, stats = lamps_in(cell, _TRACK)
    path = os.path.join(CELLS_DIR, cell["id"], "lamps.json")
    if lamps:
        with open(path + ".part", "w", encoding="utf-8") as handle:
            json.dump({"source": "ewz_brennstelle_p (Stadt Zürich, CC0), cell_lamps.py", "lamps": lamps}, handle,
                      separators=(",", ":"))
        os.replace(path + ".part", path)
    elif os.path.isfile(path):
        os.remove(path)
    if outputs is not None:
        if lamps:
            outputs["lamps.json"] = {"bytes": os.path.getsize(path)}
        else:
            outputs.pop("lamps.json", None)
    return stats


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
            print(f"cell-lamps: {count}/{len(cells)} cells, {totals}, {time.time() - started:.0f} s", flush=True)
    record_sizes([c["id"] for c in cells], "lamps.json")


if __name__ == "__main__":
    main()
