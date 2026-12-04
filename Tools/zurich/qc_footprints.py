"""Quality check, two sources: the buildings of the city's LoD2 model (bauten_dachmodell_3d, the ground surfaces the
cells build from) against the land survey's buildings (av_bo_boflaeche_a, art Gebaeude), for every city cell.

    blender-python qc_footprints.py

A survey building of MIN_AREA or more with no model building over most of its sample points is "missing in the
model" (built since the model, or left out); a model building with no survey building under most of its points is
"not in the survey" (demolished since, or a structure the survey files differently). Writes Saved/QC/footprints.csv
(kind, cell, east, north, area m2) and prints the counts.
"""
import csv
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cell_data  # noqa: E402
import balconies  # noqa: E402
from frame import E0, N0  # noqa: E402

MIN_AREA = 25.0          # m2
PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
OUT = os.path.join(PROJECT, "Saved", "QC", "footprints.csv")


def rings_of(features, keep):
    rings = []
    for feature in features:
        if not keep(feature.get("properties") or {}):
            continue
        geometry = feature.get("geometry") or {}
        polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
        for polygon in polygons:
            if polygon and len(polygon[0]) >= 4:
                rings.append(np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0))
    return rings


def area(ring):
    x, y = ring[:, 0], ring[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def samples(ring):
    """The centroid and points a third of the way to each of up to 8 corners: inside points for most shapes."""
    centre = ring[:-1].mean(axis=0)
    corners = ring[:-1][:: max(1, len(ring) // 8)]
    points = [centre] + [centre + (c - centre) * 0.66 for c in corners]
    return [p for p in points if balconies._inside(p, [ring])] or [centre]


def covered(ring, others, boxes):
    points = samples(ring)
    hits = 0
    for p in points:
        near = np.nonzero((boxes[:, 0] <= p[0]) & (boxes[:, 2] >= p[0]) & (boxes[:, 1] <= p[1]) & (boxes[:, 3] >= p[1]))[0]
        if len(near) and balconies._inside(p, [others[i] for i in near]):
            hits += 1
    return hits / len(points)


def main():
    cells = [c for c in cell_data.load_cells()["cells"] if c.get("zone") == "city"]
    rows, counts = [], {"cells": 0, "survey": 0, "model": 0, "missing_in_model": 0, "not_in_survey": 0}
    for count, cell in enumerate(cells, 1):
        b = cell["bounds"]
        lo, hi = (b[0] - E0, b[1] - N0), (b[2] - E0, b[3] - N0)
        survey = rings_of(cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=30.0),
                          lambda p: "Gebaeude" in str(p.get("art_txt") or ""))
        model = rings_of(cell_data.cell_features(cell, "bauten_dachmodell_3d", margin=30.0),
                         lambda p: p.get("type") in ("GroundSurface", "RoofSurface"))   # some buildings have no ground surface (the Oerlikon hall)
        if not survey and not model:
            continue
        counts["cells"] += 1
        sbox = np.array([[r[:, 0].min(), r[:, 1].min(), r[:, 0].max(), r[:, 1].max()] for r in survey]) if survey else np.zeros((0, 4))
        mbox = np.array([[r[:, 0].min(), r[:, 1].min(), r[:, 0].max(), r[:, 1].max()] for r in model]) if model else np.zeros((0, 4))
        for kind, mine, others, boxes in (("missing_in_model", survey, model, mbox), ("not_in_survey", model, survey, sbox)):
            for ring in mine:
                centre = ring[:-1].mean(axis=0)
                if not (lo[0] <= centre[0] < hi[0] and lo[1] <= centre[1] < hi[1]):
                    continue
                size = area(ring)
                if size < MIN_AREA:
                    continue
                counts["survey" if kind == "missing_in_model" else "model"] += 1
                if covered(ring, others, boxes) < 0.5:
                    counts[kind] += 1
                    rows.append([kind, cell["id"], round(float(centre[0] + E0), 1), round(float(centre[1] + N0), 1), round(size)])
        if count % 300 == 0:
            print(f"qc-footprints: {count}/{len(cells)} cells, {counts}", flush=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["kind", "cell", "east", "north", "area_m2"])
        writer.writerows(sorted(rows, key=lambda r: -r[4]))
    print(f"qc-footprints: done, {counts}; {OUT}")


if __name__ == "__main__":
    main()
