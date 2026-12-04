"""Quality check: the city's LoD2 roofs against swisstopo's LiDAR surface model (swissSURFACE3D).

    python qc_heights.py          (after fetch_city.py and fetch_terrain.py)

For every roof surface of the Dachmodell in the section, the surface model is sampled on a 1 m grid inside the
roof's outline; the median of (LiDAR - roof plane) says how well the roof sits. Roofs off by more than 2 m are
listed: a building raised or demolished since the model, a wrong storey count, or a tree over the roof (the
LiDAR sees the tree). Writes Saved/QC/heights.csv and prints a summary.
"""
import csv
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from geo_utils import rasterize_polygon  # noqa: E402

PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
CITY = os.path.join(PROJECT, "RawData", "zurich", "city", "bauten_dachmodell_3d.geojson")
DSM = os.path.join(PROJECT, "RawData", "zurich", "terrain", "dsm.npz")
OUT = os.path.join(PROJECT, "Saved", "QC", "heights.csv")


def main():
    dsm = np.load(DSM)
    heights, e0, n1, cell = dsm["heights"], float(dsm["e0"]), float(dsm["n1"]), float(dsm["cell"])
    with open(CITY, encoding="utf-8-sig") as handle:
        features = json.load(handle)["features"]
    by_building = {}
    for feature in features:
        properties = feature["properties"]
        if properties.get("type") != "RoofSurface" or feature["geometry"]["type"] != "MultiPolygon":
            continue
        for polygon in feature["geometry"]["coordinates"]:
            ring = np.asarray(polygon[0], dtype=np.float64)
            if len(ring) < 3:
                continue
            lo, hi = ring[:, :2].min(axis=0), ring[:, :2].max(axis=0)
            if lo[0] < e0 or hi[1] > n1 or hi[0] >= e0 + heights.shape[1] * cell or lo[1] <= n1 - heights.shape[0] * cell:
                continue
            # the roof plane through its vertices (least squares), sampled where the LiDAR grid falls inside
            design = np.column_stack([ring[:, 0] - lo[0], ring[:, 1] - lo[1], np.ones(len(ring))])
            plane, *_ = np.linalg.lstsq(design, ring[:, 2], rcond=None)
            c0, c1 = int((lo[0] - e0) / cell), int((hi[0] - e0) / cell) + 1
            r0, r1 = int((n1 - hi[1]) / cell), int((n1 - lo[1]) / cell) + 1
            mask = np.zeros((r1 - r0, c1 - c0), dtype=bool)
            # the rasteriser counts rows from the south: give it the window's south-west corner
            rasterize_polygon(mask, [ring[:, :2]], e0 + c0 * cell, n1 - r1 * cell, cell)
            mask = mask[::-1]
            if mask.sum() < 4:
                continue
            rows, cols = np.nonzero(mask)
            east = e0 + (c0 + cols + 0.5) * cell
            north = n1 - (r0 + rows + 0.5) * cell
            roof = plane[0] * (east - lo[0]) + plane[1] * (north - lo[1]) + plane[2]
            lidar = heights[r0 + rows, c0 + cols]
            ok = np.isfinite(lidar)
            if ok.sum() < 4:
                continue
            entry = by_building.setdefault(properties.get("gid"), {"egid": properties.get("egid"), "use": properties.get("art_txt"),
                                                                   "differences": [], "area": 0.0})
            entry["differences"].extend((lidar[ok] - roof[ok]).tolist())
            entry["area"] += float(mask.sum()) * cell * cell
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    rows_out, medians = [], []
    for gid, entry in by_building.items():
        median = float(np.median(entry["differences"]))
        medians.append(median)
        rows_out.append((gid, entry["egid"], entry["use"], round(entry["area"], 1), round(median, 2)))
    rows_out.sort(key=lambda r: -abs(r[4]))
    with open(OUT, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["gid", "egid", "use", "roof_area_m2", "median_lidar_minus_roof_m"])
        writer.writerows(rows_out)
    medians = np.array(medians)
    off = int((np.abs(medians) > 2.0).sum())
    print(f"qc-heights: {len(medians)} buildings; median offset {np.median(medians):+.2f} m (LiDAR LN02 vs model LN02); "
          f"within 0.5 m: {np.mean(np.abs(medians) < 0.5):.0%}, within 1 m: {np.mean(np.abs(medians) < 1.0):.0%}; "
          f"{off} off by more than 2 m -> {OUT}")
    for row in rows_out[:8]:
        print("   ", row)


if __name__ == "__main__":
    main()
