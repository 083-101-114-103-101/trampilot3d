"""Two-source check of the house-number plates (cell_tram.house_plates, tram kind 36).

Source 1 is the city's address layer (house_numbers.py: every built address, its number and the register id of its
building, gwr_egid). Source 2 is the building register (gwr_stzh_gebaeude: one point per building, egid). A plate is
right when it hangs on the house the register puts that address in: the survey building (av_bo_boflaeche_a,
"Gebaeude") whose outline is nearest the plate holds the register's point of the address's building.

    blender-python qc_house_numbers.py            every 4th built cell
    blender-python qc_house_numbers.py --every 1  all of them

Writes Saved/QC/house_numbers.csv (one line per checked plate) and prints the shares.
"""
import argparse
import csv
import glob
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import balconies  # noqa: E402
import cell_data  # noqa: E402
import house_numbers  # noqa: E402
from cell_parked import CELLS_DIR  # noqa: E402
from frame import E0, N0  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.join(HERE, "..", "..")
OUT = os.path.join(PROJECT, "Saved", "QC", "house_numbers.csv")
MATCH = 7.0      # m, a plate's distance from its address point at most


def register_points():
    points = {}
    for path in glob.glob(os.path.join(PROJECT, "RawData", "zurich", "blocks", "*", "gwr_stzh_gebaeude.geojson")):
        with open(path, encoding="utf-8") as handle:
            for feature in json.load(handle).get("features", []):
                props = feature.get("properties") or {}
                if props.get("gstatlang") == "Abgebrochen":
                    continue
                coordinates = (feature.get("geometry") or {}).get("coordinates")
                if props.get("egid") and coordinates:
                    points[str(props["egid"])] = np.array(coordinates[:2], dtype=np.float64) - (E0, N0)
    return points


def addresses():
    with open(house_numbers.SOURCE, encoding="utf-8") as handle:
        features = json.load(handle).get("features", [])
    rows = []
    for feature in features:
        props = feature.get("properties") or {}
        if props.get("status_txt") != "real" or not props.get("hausnummer"):
            continue
        east, north = props.get("hausnummer_koord_ost"), props.get("hausnummer_koord_nord")
        if east and north:
            rows.append((np.array([east - E0, north - N0]), str(props["hausnummer"]), str(props.get("gwr_egid") or ""),
                         str(props.get("lokalisationsname") or "")))
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--every", type=int, default=4)
    options = parser.parse_args()
    register = register_points()
    every_address = addresses()
    xy = np.array([a[0] for a in every_address])
    cells = cell_data.load_cells()
    cells = [c for c in (cells["cells"] if isinstance(cells, dict) else cells)
             if os.path.isfile(os.path.join(CELLS_DIR, c["id"], "tram.json"))][::options.every]
    with open(house_numbers.OUT, encoding="utf-8") as handle:
        label_of = {index: label for index, label in json.load(handle)}
    lines, counts = [], {"plates": 0, "with_register": 0, "right_house": 0, "other_house": 0, "no_house": 0}
    for cell in cells:
        with open(os.path.join(CELLS_DIR, cell["id"], "tram.json"), encoding="utf-8") as handle:
            plates = [r for r in json.load(handle).get("tram", []) if r[0] == 36]
        if not plates:
            continue
        rings = []
        for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=20.0):
            if not str((feature.get("properties") or {}).get("art_txt") or "").startswith("Gebaeude"):
                continue
            geometry = feature.get("geometry") or {}
            polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
            rings += [np.asarray(p[0], dtype=np.float64)[:, :2] - (E0, N0) for p in polygons if p]
        if not rings:
            continue
        for row in plates:
            plate = np.array(row[1:3])
            label = label_of.get(int(round(row[6])), "")
            d = np.hypot(*(xy - plate).T)
            near = [i for i in np.where(d < MATCH)[0] if every_address[i][1] == label]
            if not near:
                continue
            address = every_address[min(near, key=lambda i: d[i])]
            counts["plates"] += 1
            house = register.get(address[2])
            if house is None:
                lines.append([cell["id"], address[3], label, "", "no register point"])
                continue
            counts["with_register"] += 1
            # the survey building whose outline is nearest the plate
            best, best_d = None, 1e9
            for ring in rings:
                p, q = ring[:-1], ring[1:]
                pq = q - p
                t = np.clip(((plate - p) * pq).sum(axis=1) / np.maximum((pq ** 2).sum(axis=1), 1e-9), 0.0, 1.0)
                gap = float(np.hypot(*(p + pq * t[:, None] - plate).T).min())
                if gap < best_d:
                    best, best_d = ring, gap
            if best is None or best_d > 1.5:
                verdict = "no_house"
            elif balconies._inside(house, [best]):
                verdict = "right_house"
            else:
                verdict = "other_house"
            counts[verdict] += 1
            lines.append([cell["id"], address[3], label, round(best_d, 2), verdict])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["cell", "street", "number", "wall_gap_m", "verdict"])
        writer.writerows(lines)
    n = max(counts["with_register"], 1)
    print(f"qc-house-numbers: {len(cells)} cells, {counts['plates']} plates matched to their address, "
          f"{counts['with_register']} with the building's register point; on the register's house "
          f"{100 * counts['right_house'] / n:.1f}%, on another house {100 * counts['other_house'] / n:.1f}%, "
          f"more than 1.5 m from any survey building {100 * counts['no_house'] / n:.1f}% -> {OUT}")


if __name__ == "__main__":
    main()
