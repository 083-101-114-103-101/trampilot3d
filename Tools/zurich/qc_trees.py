"""Two-source check of the city's tree cadastre (baumkataster_baumstandorte) against the laser survey
(swissSURFACE3D - swissALTI3D, 0.5 m): the highest point within 2.5 m of each cadastre tree. Below 2 m nothing
stands there in the scan (felled since, newly planted, or a misplaced point); 2-5 m a young tree.

    blender-python qc_trees.py   -> Saved/QC/trees.csv and a summary
Note: swissSURFACE3D is mostly flown leaf-off, so a bare deciduous crown can read lower than it is.
"""
import csv
import os
import sys
from collections import Counter

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cell_data  # noqa: E402
import cell_trees  # noqa: E402
from cell_trees import E0, N0, PX  # noqa: E402

OUT = os.path.join(cell_data.RAW_DIR, "..", "..", "Saved", "QC", "trees.csv")
REACH = 2.5


def main():
    cells = [c for c in cell_data.load_cells()["cells"] if c["zone"] == "city"]
    rows = []
    for count, cell in enumerate(cells, 1):
        trees = cell_trees.cadastre_trees(cell, 0.0)
        if len(trees) == 0:
            continue
        b = cell["bounds"]
        m = 5.0
        box = (b[0] - m, b[1] - m, b[2] + m, b[3] + m)
        ground = cell_trees.raster(box, "swissalti3d")
        surface = cell_trees.raster(box, "swisssurface3d")
        if np.isnan(surface).all():
            continue
        height = surface - ground
        n = height.shape[0]
        r = int(round(REACH / PX))
        for x, y, kind in trees:
            col, row = int((x + E0 - box[0]) / PX), int((y + N0 - box[1]) / PX)
            if not (0 <= col < n and 0 <= row < n):
                continue
            patch = height[max(0, row - r):row + r + 1, max(0, col - r):col + r + 1]
            if np.isnan(patch).all():
                continue
            top = float(np.nanmax(patch))
            rows.append({"cell": cell["id"], "x": round(x, 1), "y": round(y, 1), "kind": int(kind), "scan_top_m": round(top, 1),
                         "verdict": "none" if top < 2.0 else "young" if top < 5.0 else "ok"})
        if count % 200 == 0:
            print(f"qc-trees: {count}/{len(cells)} cells, {len(rows)} trees", flush=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    verdicts = Counter(r["verdict"] for r in rows)
    print(f"qc-trees: {len(rows)} cadastre trees checked: {dict(verdicts)}; "
          f"by kind where none: {Counter(r['kind'] for r in rows if r['verdict'] == 'none').most_common(6)}")
    print(f"qc-trees: -> {os.path.abspath(OUT)}")


if __name__ == "__main__":
    main()
