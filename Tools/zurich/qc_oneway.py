"""Two-source check of the one-way streets: the city's route network (tbl_routennetz, einbahn FT = one-way along the
line's drawing, TF = against it; the one-way and no-entry signs of cell_tram.road_signs come from it) against
OpenStreetMap's one-way ways (oneway=yes/-1, ODbL, RawData/osm/oneway/oneway.json, fetched with Overpass:
way[highway][oneway~"yes|-1"] in the city box, motorways left out). For each piece of a city one-way street, the OSM
one-way way nearest its middle (within 6 m) and running the same line: do the directions agree?

    python qc_oneway.py      -> prints the comparison, Saved/QC/oneway.csv (pieces whose direction disagrees)
"""
import csv
import glob
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lv95  # noqa: E402
from cell_tram import E0, N0, _lines  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.normpath(os.path.join(HERE, "..", "..", "RawData"))
OUT = os.path.normpath(os.path.join(HERE, "..", "..", "Saved", "QC", "oneway.csv"))
REACH = 6.0


def main():
    with open(os.path.join(RAW, "osm", "oneway", "oneway.json"), encoding="utf-8") as handle:
        ways = json.load(handle)["elements"]
    segments = []                                   # (a, b) in local metres, drawn in the direction of travel
    for way in ways:
        pts = np.array([lv95.wgs84_to_lv95(p["lon"], p["lat"])[:2] for p in way.get("geometry", [])]) - (E0, N0)
        if len(pts) < 2:
            continue
        if str(way.get("tags", {}).get("oneway")) == "-1":
            pts = pts[::-1]
        segments.extend(zip(pts[:-1], pts[1:]))
    a = np.array([s[0] for s in segments])
    b = np.array([s[1] for s in segments])
    seen, pieces = set(), []
    for path in glob.glob(os.path.join(RAW, "zurich", "blocks", "*", "tbl_routennetz.geojson")):
        with open(path, encoding="utf-8") as handle:
            for feature in json.load(handle)["features"]:
                props = feature.get("properties") or {}
                way = str(props.get("einbahn") or "").strip()
                if way not in ("FT", "TF") or props.get("id1") in seen:
                    continue
                seen.add(props.get("id1"))
                for line in _lines(feature):
                    if len(line) < 2:
                        continue
                    line = line if way == "FT" else line[::-1]
                    k = len(line) // 2
                    p, q = (line[k - 1], line[k]) if len(line) > 2 else (line[0], line[1])
                    pieces.append((props.get("name"), (p + q) / 2.0, (q - p) / max(np.hypot(*(q - p)), 1e-6)))
    ab = b - a
    length2 = np.maximum((ab ** 2).sum(axis=1), 1e-9)
    agree = disagree = missing = 0
    rows = []
    for name, middle, d in pieces:
        t = np.clip(((middle - a) * ab).sum(axis=1) / length2, 0.0, 1.0)
        dist = np.hypot(*(a + ab * t[:, None] - middle).T)
        near = np.where(dist < REACH)[0]
        best = None
        for i in near[np.argsort(dist[near])]:
            u = ab[i] / np.sqrt(length2[i])
            if abs(float(u @ d)) > 0.8:            # the same street, not one crossing it
                best = float(u @ d)
                break
        if best is None:
            missing += 1
        elif best > 0:
            agree += 1
        else:
            disagree += 1
            rows.append([name, round(middle[0] + E0, 1), round(middle[1] + N0, 1)])
    both = agree + disagree
    print(f"qc-oneway: {len(pieces)} one-way pieces in the city's network, {len(segments)} OSM one-way segments")
    print(f"qc-oneway: with an OSM one-way along them within {REACH:.0f} m: {both} ({both / max(len(pieces), 1) * 100:.1f}%),"
          f" direction agrees {agree / max(both, 1) * 100:.1f}%, opposite {disagree / max(both, 1) * 100:.1f}%; none near {missing}")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["name", "east", "north"])
        writer.writerows(rows)


if __name__ == "__main__":
    main()
