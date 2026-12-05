"""Two-source check of the street furniture the cells draw (cell_tram.py) against OpenStreetMap, as qc_lamps.py does
for the lamps: the city's litter bins (abfallgefaess_p), its bench register (bankstandorte_ogd) and its fire hydrants
(wvz_hydranten), all CC0, against OSM's amenity=waste_basket, amenity=bench and emergency=fire_hydrant (ODbL,
RawData/osm/furniture/<name>.json, fetched with Overpass: node[...](47.32,8.44,47.44,8.63)). OSM maps only some of
them and the register only the city's own (no private benches or bins), so the check asks how well the two agree where
both have one: the distance from each OSM point inside the city to the nearest register point.
2026-12-05: hydrants agree (of 4,784 OSM hydrants 93.2% have a register hydrant within 2 m, 96.1% within 10 m). Benches:
of 8,968 OSM benches 35.1% have a register bench within 2 m and 45.7% within 10 m; the rest have none within some 75 m
(courtyards, schools, private grounds and forest benches the city's register does not keep). Bins: 47.3% within 10 m,
median 8.1 m; the register's bins sit several metres from where OSM puts them, so the cells' bins are near, not exact.

    python qc_furniture.py        -> prints the comparison, Saved/QC/furniture_<name>.csv (OSM points with none near)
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
OUT = os.path.normpath(os.path.join(HERE, "..", "..", "Saved", "QC"))

# name: (register layer, a filter on its properties, OSM file, a filter on the OSM tags)
CHECKS = {
    "bins": ("abfallgefaess_p", None, "waste_basket", None),
    "benches": ("bankstandorte_ogd", None, "bench", None),
    "hydrants": ("wvz_hydranten", None, "fire_hydrant", None),
    "hydrants_above_ground": ("wvz_hydranten", lambda p: "Unterflur" not in str(p.get("art_txt") or ""),
                              "fire_hydrant", lambda t: t.get("fire_hydrant:type") == "pillar"),
}


def register_points(layer, keep):
    points, seen = [], set()
    for path in glob.glob(os.path.join(RAW, "zurich", "blocks", "*", f"{layer}.geojson")):
        with open(path, encoding="utf-8") as handle:
            for feature in json.load(handle)["features"]:
                key = feature.get("id") or json.dumps(feature["geometry"]["coordinates"])
                if key in seen or (keep and not keep(feature.get("properties") or {})):
                    continue
                seen.add(key)
                c = feature["geometry"]["coordinates"]
                while isinstance(c[0], list):
                    c = c[0]
                points.append(c[:2])
    return np.asarray(points, dtype=np.float64).reshape(-1, 2)


def city_rings():
    with open(os.path.join(RAW, "zurich", "boundary", "adm_stadtkreise_a.geojson"), encoding="utf-8") as handle:
        return [np.asarray(polygon[0])[:, :2] for f in json.load(handle)["features"]
                for polygon in (f["geometry"]["coordinates"] if f["geometry"]["type"] == "MultiPolygon"
                                else [f["geometry"]["coordinates"]])]


def nearest(register, points, cell=50.0):
    grid = {}
    for i, p in enumerate(register):
        grid.setdefault((int(p[0] // cell), int(p[1] // cell)), []).append(i)
    out = np.full(len(points), np.inf)
    for j, p in enumerate(points):
        gx, gy = int(p[0] // cell), int(p[1] // cell)
        idx = [i for dx in (-1, 0, 1) for dy in (-1, 0, 1) for i in grid.get((gx + dx, gy + dy), [])]
        if idx:
            out[j] = float(np.hypot(*(register[idx] - p).T).min())
    return out


def main():
    import balconies
    rings = city_rings()
    os.makedirs(OUT, exist_ok=True)
    for name, (layer, keep, osm_name, osm_keep) in CHECKS.items():
        with open(os.path.join(RAW, "osm", "furniture", f"{osm_name}.json"), encoding="utf-8") as handle:
            nodes = [e for e in json.load(handle)["elements"]
                     if e.get("type") == "node" and (osm_keep is None or osm_keep(e.get("tags") or {}))]
        osm = np.array([lv95.wgs84_to_lv95(e["lon"], e["lat"])[:2] for e in nodes]).reshape(-1, 2)
        keep_in = np.array([any(balconies._inside(p, [r]) for r in rings) for p in osm], dtype=bool)
        osm, nodes = osm[keep_in], [n for n, k in zip(nodes, keep_in) if k]
        register = register_points(layer, keep)
        d = nearest(register, osm)
        shares = ", ".join(f"{(d < limit).mean() * 100:.1f}% within {limit:.0f} m" for limit in (2.0, 5.0, 10.0))
        median = np.median(d[np.isfinite(d)]) if np.isfinite(d).any() else float("nan")
        print(f"qc-furniture: {name}: register {len(register)}, OSM {len(osm)} inside the city; {shares}; median {median:.1f} m")
        with open(os.path.join(OUT, f"furniture_{name}.csv"), "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["osm_id", "east", "north", "nearest_register_m"])
            for n, p, dist in zip(nodes, osm, d):
                if dist >= 10.0:
                    writer.writerow([n["id"], round(p[0], 1), round(p[1], 1), round(dist, 1) if np.isfinite(dist) else ""])


if __name__ == "__main__":
    main()
