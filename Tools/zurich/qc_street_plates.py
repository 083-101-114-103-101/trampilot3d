"""Two-source check of the street-name plates (cell_tram.street_plates, tram kind 30): the names come from the city's
route network (tbl_routennetz); OpenStreetMap's named streets (ODbL, RawData/osm/streets/streets.json, fetched with
Overpass: way[highway][name] in the city box, motorways left out) are the second source.

For each plate: does an OSM street of the same name run within REACH of it (the name is right for that corner), and
is the nearest named OSM street the plate's own (the plate hangs on the wall along its street, not round the
corner)? Names are compared case-blind, with "str." spelled out and hyphens and spaces ignored.

    blender-python qc_street_plates.py            every 2nd built cell
    blender-python qc_street_plates.py --every 1

Writes Saved/QC/street_plates.csv (the plates without a same-name OSM street in reach) and prints the shares.
"""
import argparse
import csv
import json
import os
import re
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cell_data  # noqa: E402
import lv95  # noqa: E402
from cell_parked import CELLS_DIR  # noqa: E402
from frame import E0, N0  # noqa: E402

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
OSM = os.path.join(PROJECT, "RawData", "osm", "streets", "streets.json")
NAMES = os.path.join(PROJECT, "RawData", "zurich", "street_names.json")
OUT = os.path.join(PROJECT, "Saved", "QC", "street_plates.csv")
REACH = 30.0


def key(name):
    name = str(name or "").casefold().replace("str.", "strasse").replace("ß", "ss")
    return re.sub(r"[\s\-.']", "", name)


def osm_segments():
    with open(OSM, encoding="utf-8") as handle:
        elements = json.load(handle).get("elements", [])
    a, b, names = [], [], []
    for way in elements:
        geometry = way.get("geometry") or []
        name = key((way.get("tags") or {}).get("name"))
        if len(geometry) < 2 or not name:
            continue
        lat = np.array([g["lat"] for g in geometry])
        lon = np.array([g["lon"] for g in geometry])
        east, north, _ = lv95.wgs84_to_lv95(lon, lat)
        xy = np.stack([np.asarray(east) - E0, np.asarray(north) - N0], axis=1)
        a.append(xy[:-1])
        b.append(xy[1:])
        names += [name] * (len(xy) - 1)
    return np.concatenate(a), np.concatenate(b), np.array(names)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--every", type=int, default=2)
    options = parser.parse_args()
    with open(NAMES, encoding="utf-8") as handle:
        name_of = {index: name for index, name in json.load(handle)}
    a, b, names = osm_segments()
    ab = b - a
    length2 = np.maximum((ab ** 2).sum(axis=1), 1e-9)
    cells = cell_data.load_cells()
    cells = [c for c in (cells["cells"] if isinstance(cells, dict) else cells)
             if os.path.isfile(os.path.join(CELLS_DIR, c["id"], "tram.json"))][::options.every]
    counts = {"plates": 0, "osm_near": 0, "same_name_in_reach": 0, "nearest_is_own": 0}
    misses = []
    for cell in cells:
        with open(os.path.join(CELLS_DIR, cell["id"], "tram.json"), encoding="utf-8") as handle:
            plates = [r for r in json.load(handle).get("tram", []) if r[0] == 30]
        for row in plates:
            plate = np.array(row[1:3])
            name = name_of.get(int(round(row[6])), "")
            box = (np.minimum(a[:, 0], b[:, 0]) < plate[0] + REACH) & (np.maximum(a[:, 0], b[:, 0]) > plate[0] - REACH) & \
                  (np.minimum(a[:, 1], b[:, 1]) < plate[1] + REACH) & (np.maximum(a[:, 1], b[:, 1]) > plate[1] - REACH)
            idx = np.where(box)[0]
            counts["plates"] += 1
            if not len(idx):
                misses.append([cell["id"], name, "", "no OSM street in reach"])
                continue
            t = np.clip(((plate - a[idx]) * ab[idx]).sum(axis=1) / length2[idx], 0.0, 1.0)
            d = np.hypot(*(a[idx] + ab[idx] * t[:, None] - plate).T)
            near = d <= REACH
            if not near.any():
                misses.append([cell["id"], name, "", "no OSM street in reach"])
                continue
            counts["osm_near"] += 1
            own = key(name)
            if (names[idx][near] == own).any():
                counts["same_name_in_reach"] += 1
            else:
                misses.append([cell["id"], name, sorted(set(names[idx][near]))[:4], "name not in reach"])
            if names[idx][int(np.argmin(d))] == own:
                counts["nearest_is_own"] += 1
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["cell", "plate", "osm_names_in_reach", "verdict"])
        writer.writerows(misses)
    n = max(counts["osm_near"], 1)
    print(f"qc-street-plates: {len(cells)} cells, {counts['plates']} plates, {counts['osm_near']} with an OSM street "
          f"within {REACH:.0f} m; its name among them {100 * counts['same_name_in_reach'] / n:.1f}%, the nearest OSM "
          f"street is the plate's own {100 * counts['nearest_is_own'] / n:.1f}% -> {OUT}")


if __name__ == "__main__":
    main()
