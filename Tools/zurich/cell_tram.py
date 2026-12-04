"""The tram network of the city cells away from today's route: rails in the street and the overhead line.

Source: VBZ_Infrastruktur_OGD (Stadt Zürich, CC0), fetched per block by fetch_city.py --blocks:
  strecke_schienen               every rail as a line: flat steel strips in the street
  fahrleitungen_fahrdraht        the contact wires, WIRE_HEIGHT over the street (the layer's heights are empty)
  fahrleitungen_tragwerk_linie   the span wires (Querspanner) between masts and walls, with their heights
  fahrleitungen_mast             the masts, from their foot to the surveyed top (hoehemastok)
  haltestellen_wartehalle        the stop shelters' outlines: roof on posts, glass wall on the side away from the track
build_street.py builds all of this along the route; what lies within ROUTE_REACH of the track is left out here.
z: swissALTI3D (cell_trees.raster).

    blender-python cell_tram.py --all             every built cell: RawData/zurich/cells/<id>/tram.json
    blender-python cell_tram.py C_4_m8            these cells
tram.json: {"tram": [[kind, x0, y0, z0, x1, y1, z1], ...]} local metres: kind 0 a rail piece, 1 a contact wire piece,
2 a span wire, 3 a mast (x0, y0, z0 its foot, z1 its top; x1, y1 = x0, y0), 4 a stop shelter (x0, y0, z0 the middle
of its outline at the ground; x1, y1 the middle of its back, away from the track, so the depth is the distance between
the two times 2; z1 its length).
build_cells.py runs it for each cell it builds; Tools/import-cells.py copies it to Content/Data/Cells/<id>.json ("tram").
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
from cell_parked import CELLS_DIR, record_sizes, route_track  # noqa: E402
from frame import E0, N0, Z0, LN02_TO_LOCAL  # noqa: E402

ROUTE_REACH = 45.0       # m: build_street.py has the overhead line within 40 m of the track, the masts within 60 m
WIRE_HEIGHT = 6.0        # m: contact wire over the rails (build_street.py)
SPAN_DEFAULT = 6.3       # m: a span wire without sensible heights
PIECE = 6.0              # m: rails and wires are cut into pieces no longer than this (they follow the ground)
MAST_REACH = 60.0


def _lines(feature):
    geometry = feature.get("geometry") or {}
    parts = geometry.get("coordinates") or []
    if geometry.get("type") == "LineString":
        parts = [parts]
    return [np.asarray(p, dtype=np.float64)[:, :2] - (E0, N0) for p in parts if len(p) > 1]


def _points(feature):
    geometry = feature.get("geometry") or {}
    coordinates = geometry.get("coordinates") or []
    if geometry.get("type") == "Point":
        coordinates = [coordinates]
    return [np.asarray(p[:2], dtype=np.float64) - (E0, N0) for p in coordinates if len(p) >= 2]


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def tram_in(cell, track):
    b = cell["bounds"]
    stats = {"rails": 0, "wires": 0, "spans": 0, "masts": 0, "route": 0}
    lo = np.array([b[0] - E0, b[1] - N0])
    hi = np.array([b[2] - E0, b[3] - N0])
    margin = 5.0
    box = (b[0] - margin, b[1] - margin, b[2] + margin, b[3] + margin)
    ground_raster = None

    def ground(point):
        nonlocal ground_raster
        if ground_raster is None:
            ground_raster = cell_trees.raster(box, "swissalti3d")
            if np.isnan(ground_raster).all():
                ground_raster = np.zeros((1, 1))
            ground_raster = np.nan_to_num(ground_raster, nan=float(np.nanmedian(ground_raster)))
        n = ground_raster.shape[0]
        col = min(n - 1, max(0, int((point[0] + E0 - box[0]) / cell_trees.PX)))
        row = min(n - 1, max(0, int((point[1] + N0 - box[1]) / cell_trees.PX)))
        return float(ground_raster[row, col]) - Z0 + LN02_TO_LOCAL

    def off_route(point, reach=ROUTE_REACH):
        return np.hypot(track[:, 0] - point[0], track[:, 1] - point[1]).min() > reach

    def inside(point):
        return lo[0] <= point[0] < hi[0] and lo[1] <= point[1] < hi[1]

    rows = []

    def pieces(line, kind, lift):
        # each piece belongs to the cell its middle lies in, so neighbours do not draw it twice
        for a, b_ in zip(line[:-1], line[1:]):
            length = float(np.hypot(*(b_ - a)))
            count = max(1, int(math.ceil(length / PIECE)))
            for k in range(count):
                p, q = a + (b_ - a) * (k / count), a + (b_ - a) * ((k + 1) / count)
                middle = (p + q) / 2.0
                if not inside(middle):
                    continue
                if not off_route(middle):
                    stats["route"] += 1
                    continue
                rows.append([kind, round(float(p[0]), 2), round(float(p[1]), 2), round(ground(p) + lift, 2),
                             round(float(q[0]), 2), round(float(q[1]), 2), round(ground(q) + lift, 2)])
                stats["rails" if kind == 0 else "wires"] += 1

    for feature in cell_data.cell_features(cell, "strecke_schienen", margin=PIECE):
        for line in _lines(feature):
            pieces(line, 0, 0.02)
    for feature in cell_data.cell_features(cell, "fahrleitungen_fahrdraht", margin=PIECE):
        for line in _lines(feature):
            pieces(line, 1, WIRE_HEIGHT)
    seen = set()
    for feature in cell_data.cell_features(cell, "fahrleitungen_tragwerk_linie", margin=30.0):
        props = feature.get("properties") or {}
        start, end = _number(props.get("hoeheanfang")), _number(props.get("hoeheende"))
        for line in _lines(feature):
            p, q = line[0], line[-1]
            key = (round(p[0], 1), round(p[1], 1), round(q[0], 1), round(q[1], 1))
            if key in seen or not inside((p + q) / 2.0):
                continue
            seen.add(key)
            if not off_route((p + q) / 2.0):
                stats["route"] += 1
                continue
            g0, g1 = ground(p), ground(q)
            z0 = start - Z0 + LN02_TO_LOCAL if start and start > 300.0 else g0 + SPAN_DEFAULT
            z1 = end - Z0 + LN02_TO_LOCAL if end and end > 300.0 else g1 + SPAN_DEFAULT
            if not (4.0 < z0 - g0 < 16.0 and 4.0 < z1 - g1 < 16.0):
                z0, z1 = g0 + SPAN_DEFAULT, g1 + SPAN_DEFAULT
            rows.append([2, round(float(p[0]), 2), round(float(p[1]), 2), round(z0, 2),
                         round(float(q[0]), 2), round(float(q[1]), 2), round(z1, 2)])
            stats["spans"] += 1
    for feature in cell_data.cell_features(cell, "fahrleitungen_mast", margin=0.0):
        props = feature.get("properties") or {}
        top = _number(props.get("hoehemastok"))
        length = _number(props.get("gesamtlaenge"))
        for point in _points(feature):
            if not inside(point):
                continue
            if not off_route(point, MAST_REACH):
                stats["route"] += 1
                continue
            base = ground(point)
            tall = top - Z0 + LN02_TO_LOCAL - base if top and top > 300.0 else (length - 1.5 if length else 8.0)
            tall = float(np.clip(tall, 5.0, 14.0))
            rows.append([3, round(float(point[0]), 2), round(float(point[1]), 2), round(base, 2),
                         round(float(point[0]), 2), round(float(point[1]), 2), round(base + tall, 2)])
            stats["masts"] += 1
    axes = None
    for feature in cell_data.cell_features(cell, "haltestellen_wartehalle", margin=0.0):
        geometry = feature.get("geometry") or {}
        coordinates = geometry.get("coordinates") or []
        if geometry.get("type") == "Polygon":
            coordinates = coordinates[:1]
        elif geometry.get("type") == "MultiPolygon":
            coordinates = [p[0] for p in coordinates[:1]]
        elif geometry.get("type") == "MultiLineString":
            coordinates = coordinates[:1]
        elif geometry.get("type") == "LineString":
            coordinates = [coordinates]
        else:
            continue
        outline = np.asarray([q[:2] for ring in coordinates for q in ring], dtype=np.float64) - (E0, N0)
        if len(outline) < 3:
            continue
        centre = outline.mean(axis=0)
        if not inside(centre):
            continue
        if not off_route(centre, 35.0):
            stats["route"] += 1
            continue
        _, _, svd = np.linalg.svd(outline - centre)
        along = svd[0]
        across = np.array([-along[1], along[0]])
        length = float(np.ptp((outline - centre) @ along))
        width = float(np.clip(np.ptp((outline - centre) @ across), 1.2, 2.6))
        if length < 1.5 or length > 30.0:
            continue
        if axes is None:
            axes = [line for f in cell_data.cell_features(cell, "strecke_gleisachse", margin=60.0) for line in _lines(f)]
            axes = np.vstack(axes) if axes else np.zeros((0, 2))
        if len(axes) and (axes - centre)[np.hypot(*(axes - centre).T).argmin()] @ across > 0.0:
            across = -across                  # the back wall faces away from the nearest track
        back = centre + across * (width / 2.0)
        rows.append([4, round(float(centre[0]), 2), round(float(centre[1]), 2), round(ground(centre), 2),
                     round(float(back[0]), 2), round(float(back[1]), 2), round(length, 2)])
        stats["shelters"] = stats.get("shelters", 0) + 1
    return rows, stats


_TRACK = None


def write_cell(cell, outputs=None):
    """Writes (or removes) the cell's tram.json -> stats; outputs: the build record's outputs, given the new size."""
    global _TRACK
    if _TRACK is None:
        _TRACK = route_track()
    rows, stats = tram_in(cell, _TRACK)
    path = os.path.join(CELLS_DIR, cell["id"], "tram.json")
    if rows:
        with open(path + ".part", "w", encoding="utf-8") as handle:
            json.dump({"source": "VBZ_Infrastruktur_OGD (Stadt Zürich, CC0), cell_tram.py", "tram": rows}, handle,
                      separators=(",", ":"))
        os.replace(path + ".part", path)
    elif os.path.isfile(path):
        os.remove(path)
    if outputs is not None:
        if rows:
            outputs["tram.json"] = {"bytes": os.path.getsize(path)}
        else:
            outputs.pop("tram.json", None)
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
            print(f"cell-tram: {count}/{len(cells)} cells, {totals}, {time.time() - started:.0f} s", flush=True)
    record_sizes([c["id"] for c in cells], "tram.json")


if __name__ == "__main__":
    main()
