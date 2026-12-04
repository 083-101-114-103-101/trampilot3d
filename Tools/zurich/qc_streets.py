"""Quality check, two sources: the city's street network (tbl_routennetz, the axes the game uses for parked cars and
lights) against the land survey's cover (av_bo_boflaeche_a, from which the cells' ground is drawn), every city cell.

    blender-python qc_streets.py

Every STEP metres along each street axis (footpaths left out) the cover under the point is looked up: road, pavement,
tracks or traffic island count as street; a building means the axis runs through a house (a passage, an arcade, or
a street the survey has built over); anything else (garden, meadow, wood) means the ground shows no street there.
Writes Saved/QC/streets.csv (cell, east, north, cover) for the points off the street and prints the shares.
"""
import collections
import csv
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cell_data  # noqa: E402
import balconies  # noqa: E402
from frame import E0, N0  # noqa: E402

STEP = 5.0
STREET = ("Strasse", "Trottoir", "Bahn", "Verkehrsinsel", "Velo_Fussweg", "Verkehrsteiler", "Parkplatz", "Platz")
PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
OUT = os.path.join(PROJECT, "Saved", "QC", "streets.csv")


def main():
    cells = [c for c in cell_data.load_cells()["cells"] if c.get("zone") == "city"]
    shares = collections.Counter()
    rows = []
    for count, cell in enumerate(cells, 1):
        b = cell["bounds"]
        lo, hi = np.array([b[0] - E0, b[1] - N0]), np.array([b[2] - E0, b[3] - N0])
        cover = []
        for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=2.0):
            art = str((feature.get("properties") or {}).get("art_txt") or "")
            geometry = feature.get("geometry") or {}
            polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
            for polygon in polygons:
                if polygon:
                    ring = np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0)
                    cover.append((art, ring, ring.min(axis=0), ring.max(axis=0)))
        if not cover:
            continue
        for feature in cell_data.cell_features(cell, "tbl_routennetz", margin=0.0):
            props = feature.get("properties") or {}
            if props.get("fuss") == 1 and props.get("velo") != 1:
                continue
            geometry = feature.get("geometry") or {}
            parts = geometry.get("coordinates") or []
            for part in ([parts] if geometry.get("type") == "LineString" else parts):
                line = np.asarray(part, dtype=np.float64)[:, :2] - (E0, N0)
                for a, c in zip(line[:-1], line[1:]):
                    n = max(1, int(np.hypot(*(c - a)) / STEP))
                    for k in range(n):
                        p = a + (c - a) * ((k + 0.5) / n)
                        if not (lo <= p).all() or not (p < hi).all():
                            continue
                        art = next((art for art, ring, rmin, rmax in cover
                                    if (rmin <= p).all() and (p <= rmax).all() and balconies._inside(p, [ring])), "")
                        kind = ("street" if any(word in art for word in STREET) else
                                "building" if "Gebaeude" in art else "other")
                        shares[kind] += 1
                        if kind != "street":
                            rows.append([cell["id"], round(float(p[0] + E0), 1), round(float(p[1] + N0), 1), art or "none"])
        if count % 300 == 0:
            print(f"qc-streets: {count}/{len(cells)} cells, {dict(shares)}", flush=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["cell", "east", "north", "cover"])
        writer.writerows(rows)
    total = sum(shares.values()) or 1
    kinds = collections.Counter(r[3] for r in rows)
    print(f"qc-streets: done, {dict(shares)}, on the street {shares['street'] / total:.1%}; off it most often: "
          f"{kinds.most_common(6)}; {OUT}")


if __name__ == "__main__":
    main()
