"""Two-source check of the street lights: the city's lamp register (ewz_brennstelle_p, CC0, the lamps the cells draw,
cell_lamps.py) against OpenStreetMap's street lamps (highway=street_lamp, ODbL, RawData/osm/lamps/lamps.json, fetched
with Overpass: node["highway"="street_lamp"] in the city box). OSM maps only some of the city's lamps, so the check
asks how well the two agree where both have a lamp: the distance from each OSM lamp to the nearest register lamp.
2026-12-05: of 2,849 OSM lamps inside the city, 82.4% have a register lamp within 5 m (median 1.9 m), 92.2% within 25 m.

    python qc_lamps.py        -> prints the comparison, Saved/QC/lamps.csv (OSM lamps with no register lamp near)
"""
import csv
import glob
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lv95  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.normpath(os.path.join(HERE, "..", "..", "RawData"))
OSM_FILE = os.path.join(RAW, "osm", "lamps", "lamps.json")
OUT = os.path.normpath(os.path.join(HERE, "..", "..", "Saved", "QC", "lamps.csv"))


def register_points():
    points, seen = [], set()
    for path in glob.glob(os.path.join(RAW, "zurich", "blocks", "*", "ewz_brennstelle_p.geojson")):
        with open(path, encoding="utf-8") as handle:
            for feature in json.load(handle)["features"]:
                key = feature.get("id") or json.dumps(feature["geometry"]["coordinates"])
                if key in seen:
                    continue
                seen.add(key)
                c = feature["geometry"]["coordinates"]
                while isinstance(c[0], list):
                    c = c[0]
                points.append(c[:2])
    points = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    if len(points) and points[0, 0] < 1000.0:          # WGS84
        points = np.array([lv95.wgs84_to_lv95(p[0], p[1])[:2] for p in points])
    return points


def main():
    with open(OSM_FILE, encoding="utf-8") as handle:
        nodes = [e for e in json.load(handle)["elements"] if e.get("type") == "node"]
    osm = np.array([lv95.wgs84_to_lv95(e["lon"], e["lat"])[:2] for e in nodes]).reshape(-1, 2)
    city = register_points()
    import balconies
    with open(os.path.join(RAW, "zurich", "boundary", "adm_stadtkreise_a.geojson"), encoding="utf-8") as handle:
        rings = [np.asarray(polygon[0])[:, :2] for f in json.load(handle)["features"]
                 for polygon in (f["geometry"]["coordinates"] if f["geometry"]["type"] == "MultiPolygon"
                                 else [f["geometry"]["coordinates"]])]
    keep = np.array([any(balconies._inside(p, [r]) for r in rings) for p in osm], dtype=bool)   # inside the city
    osm, nodes = osm[keep], [n for n, k in zip(nodes, keep) if k]
    # nearest register lamp for each OSM lamp, on a 50 m grid of the register
    grid = {}
    for i, p in enumerate(city):
        grid.setdefault((int(p[0] // 50), int(p[1] // 50)), []).append(i)
    nearest = np.full(len(osm), np.inf)
    for j, p in enumerate(osm):
        gx, gy = int(p[0] // 50), int(p[1] // 50)
        idx = [i for dx in (-1, 0, 1) for dy in (-1, 0, 1) for i in grid.get((gx + dx, gy + dy), [])]
        if idx:
            nearest[j] = float(np.hypot(*(city[idx] - p).T).min())
    print(f"qc-lamps: register {len(city)} lamps, OSM {len(osm)} lamps inside the city")
    for limit in (2.0, 5.0, 10.0, 25.0):
        print(f"qc-lamps: OSM lamps with a register lamp within {limit:.0f} m: {(nearest < limit).mean() * 100:.1f}%")
    print(f"qc-lamps: median distance {np.median(nearest[np.isfinite(nearest)]):.1f} m")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["osm_id", "east", "north", "nearest_register_m"])
        for n, p, d in zip(nodes, osm, nearest):
            if d >= 10.0:
                writer.writerow([n["id"], round(p[0], 1), round(p[1], 1), round(d, 1) if np.isfinite(d) else ""])


if __name__ == "__main__":
    main()
