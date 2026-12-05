"""Two-source check of the painted pedestrian crossings: the cells' yellow zebra bars (tram.json kind 13, from the city's
route network's "... Überquerung" segments over the surveyed road, cell_tram.py) against OpenStreetMap's crossing
nodes (highway=crossing, ODbL, RawData/osm/crossings/crossings.json, fetched with Overpass:
node["highway"="crossing"] in the city box). Marked in OSM: crossing:markings=zebra/yes, or crossing=zebra/marked/
uncontrolled. Asks (1) how many OSM marked crossings have a painted crossing of ours within 10 m, (2) how many of our
crossings have an OSM marked crossing within 10 m, (3) for our 4.11 signs (kind 29), how many stand at a crossing OSM
says has traffic lights.

    python qc_crossings.py        -> prints the comparison, Saved/QC/crossings.csv (OSM marked crossings we lack)
"""
import csv
import glob
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lv95  # noqa: E402
from cell_tram import E0, N0  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.normpath(os.path.join(HERE, "..", "..", "RawData"))
OUT = os.path.normpath(os.path.join(HERE, "..", "..", "Saved", "QC", "crossings.csv"))


def marked(tags):
    m = str(tags.get("crossing:markings") or "")
    c = str(tags.get("crossing") or "")
    return m.startswith("zebra") or m == "yes" or c in ("zebra", "marked", "uncontrolled", "uncontrolled;marked")


def nearest(points, targets, cell=25.0):
    grid = {}
    for i, p in enumerate(targets):
        grid.setdefault((int(p[0] // cell), int(p[1] // cell)), []).append(i)
    out = np.full(len(points), np.inf)
    for j, p in enumerate(points):
        gx, gy = int(p[0] // cell), int(p[1] // cell)
        idx = [i for dx in (-1, 0, 1) for dy in (-1, 0, 1) for i in grid.get((gx + dx, gy + dy), [])]
        if idx:
            out[j] = float(np.hypot(*(targets[idx] - p).T).min())
    return out


def main():
    bars, signs = [], []
    for path in glob.glob(os.path.join(RAW, "zurich", "cells", "*", "tram.json")):
        with open(path, encoding="utf-8") as handle:
            for row in json.load(handle)["tram"]:
                if row[0] == 13:
                    bars.append(((row[1] + row[4]) / 2.0, (row[2] + row[5]) / 2.0))
                elif row[0] == 29:
                    signs.append((row[1], row[2]))
    bars = np.asarray(bars).reshape(-1, 2)
    signs = np.asarray(signs).reshape(-1, 2)
    # our crossings: bars within 1.5 m of each other belong to one crossing (single-link on a grid)
    order = np.lexsort((bars[:, 1], bars[:, 0]))
    label = -np.ones(len(bars), dtype=int)
    grid = {}
    for i, p in enumerate(bars):
        grid.setdefault((int(p[0] // 2), int(p[1] // 2)), []).append(i)
    count = 0
    for start in order:
        if label[start] >= 0:
            continue
        label[start] = count
        stack = [start]
        while stack:
            i = stack.pop()
            gx, gy = int(bars[i][0] // 2), int(bars[i][1] // 2)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j in grid.get((gx + dx, gy + dy), []):
                        if label[j] < 0 and np.hypot(*(bars[j] - bars[i])) < 1.5:
                            label[j] = count
                            stack.append(j)
        count += 1
    ours = np.array([bars[label == k].mean(axis=0) for k in range(count)]).reshape(-1, 2)
    with open(os.path.join(RAW, "osm", "crossings", "crossings.json"), encoding="utf-8") as handle:
        nodes = [e for e in json.load(handle)["elements"] if e.get("type") == "node"]
    xy = np.array([lv95.wgs84_to_lv95(e["lon"], e["lat"])[:2] for e in nodes]).reshape(-1, 2) - (E0, N0)
    # only where the cells have roads with crossings at all: inside the bounding box of our bars
    lo, hi = bars.min(axis=0), bars.max(axis=0)
    keep = (xy >= lo).all(axis=1) & (xy <= hi).all(axis=1)
    osm_marked = np.array([marked(e.get("tags", {})) for e in nodes]) & keep
    osm_lights = np.array([str(e.get("tags", {}).get("crossing")) == "traffic_signals" for e in nodes]) & keep
    m_xy, l_xy = xy[osm_marked], xy[osm_lights]
    d_osm = nearest(m_xy, ours)
    d_ours = nearest(ours, xy[osm_marked | osm_lights])
    print(f"qc-crossings: ours {len(ours)} painted crossings ({len(bars)} bars), OSM {len(m_xy)} marked and "
          f"{len(l_xy)} signalled crossings in the same box")
    for limit in (5.0, 10.0, 20.0):
        print(f"qc-crossings: OSM marked with one of ours within {limit:.0f} m: {(d_osm < limit).mean() * 100:.1f}%;"
              f" ours with an OSM marked or signalled crossing within {limit:.0f} m: {(d_ours < limit).mean() * 100:.1f}%")
    print(f"qc-crossings: median distance OSM -> ours {np.median(d_osm[np.isfinite(d_osm)]):.1f} m")
    if len(signs):
        d_sign_light = nearest(signs, l_xy)
        d_sign_marked = nearest(signs, m_xy)
        print(f"qc-crossings: 4.11 signs {len(signs)}: within 15 m of an OSM signalled crossing "
              f"{(d_sign_light < 15).mean() * 100:.1f}%, of an OSM unsignalled marked one {(d_sign_marked < 15).mean() * 100:.1f}%")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["osm_id", "east", "north", "nearest_ours_m"])
        for n, p, d in zip([n for n, k in zip(nodes, osm_marked) if k], m_xy, d_osm):
            if d >= 10.0:
                writer.writerow([n["id"], round(p[0] + E0, 1), round(p[1] + N0, 1), round(d, 1) if np.isfinite(d) else ""])


if __name__ == "__main__":
    main()
