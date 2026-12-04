"""Two-source check of the city's buildings: the roof model's height (bauten_dachmodell_3d) against the building
register's floors above ground (gwr_stzh_gebaeude, gastw), per building (egid), every city cell.

eave = the median roof vertex (the bulk of the roof; annexes, canopies share the egid), ground = swissALTI3D under the building's centre (LN02, as the roof model);
storey = (eave - ground) / floors. A Zürich storey is 2.6-4.5 m (old town and halls more); far outside that, one of
the two sources is out of date (a house raised or rebuilt since the flight, a register entry not updated) or the
roof model shows a different building. build_cell.py then keeps the style's floor height for the windows.

    blender-python qc_floors.py          -> Saved/QC/floors.csv (one line per building) and a summary
"""
import csv
import math
import os
import sys
from collections import Counter

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cell_data  # noqa: E402
import cell_trees  # noqa: E402
from build_street import number  # noqa: E402

OUT = os.path.join(cell_data.RAW_DIR, "..", "..", "Saved", "QC", "floors.csv")


def ground_at(e, n):
    for (te, tn), path in cell_data.terrain_tiles((e, n, e + 0.1, n + 0.1), "swissalti3d"):
        if path is None:
            return None
        tile = cell_trees._tile(path)
        col = min(1999, max(0, int((e - te * 1000.0) / 0.5)))
        row = min(1999, max(0, int((n - tn * 1000.0) / 0.5)))
        value = float(tile[row, col])
        return None if math.isnan(value) else value
    return None


def main():
    document = cell_data.load_cells()
    cells = [c for c in document["cells"] if c["zone"] == "city"]
    cells.sort(key=lambda c: (math.floor(c["bounds"][1] / 1000), math.floor(c["bounds"][0] / 1000)))
    rows, seen = [], set()
    for count, cell in enumerate(cells, 1):
        register = {}
        for feature in cell_data.cell_features(cell, "gwr_stzh_gebaeude", margin=30.0):
            p = feature["properties"]
            if p.get("egid") is not None and not p.get("gabbj"):
                register[int(p["egid"])] = (int(number(p.get("gastw")) or 0), int(number(p.get("gbauj")) or 0),
                                            str(p.get("gklaslang") or ""))
        roofs = {}
        b = cell["bounds"]
        for feature in cell_data.cell_features(cell, "bauten_dachmodell_3d", margin=0.0):
            p = feature["properties"]
            if p.get("type") != "RoofSurface" or p.get("egid") is None:
                continue
            g = feature["geometry"]
            polygons = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
            points = np.vstack([np.asarray(poly[0], dtype=np.float64) for poly in polygons])
            entry = roofs.setdefault(int(p["egid"]), [])
            entry.append(points)
        for egid, parts in roofs.items():
            if egid in seen or egid not in register:
                continue
            points = np.vstack(parts)
            centre = (points[:, :2].min(axis=0) + points[:, :2].max(axis=0)) / 2
            if not (b[0] <= centre[0] < b[2] and b[1] <= centre[1] < b[3]):
                continue
            seen.add(egid)
            floors, year, kind = register[egid]
            ground = ground_at(centre[0], centre[1])
            if ground is None or floors <= 0:
                continue
            eave, ridge = float(np.median(points[:, 2])), float(points[:, 2].max())     # the bulk of the roof (annexes and canopies share the egid)
            storey = (eave - ground) / floors
            rows.append({"egid": egid, "cell": cell["id"], "e": round(centre[0], 1), "n": round(centre[1], 1),
                         "floors": floors, "year": year, "kind": kind, "eave_m": round(eave - ground, 1),
                         "ridge_m": round(ridge - ground, 1), "storey_m": round(storey, 2),
                         "verdict": "low" if storey < 2.2 else "high" if storey > 5.5 else "ok"})
        if count % 200 == 0 or count == len(cells):
            print(f"qc-floors: {count}/{len(cells)} cells, {len(rows)} buildings", flush=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    verdicts = Counter(r["verdict"] for r in rows)
    storeys = np.array([r["storey_m"] for r in rows])
    multi = [r for r in rows if r["floors"] >= 2]
    print(f"qc-floors: {len(rows)} buildings with register floors and a roof; storey median {np.median(storeys):.2f} m, "
          f"p10 {np.percentile(storeys, 10):.2f}, p90 {np.percentile(storeys, 90):.2f}; {dict(verdicts)}")
    print(f"qc-floors: of {len(multi)} with 2+ floors: "
          f"{sum(r['verdict'] == 'ok' for r in multi) / max(len(multi), 1) * 100:.1f} % within 2.2-5.5 m per storey")
    for r in sorted(multi, key=lambda r: r["storey_m"])[:8] + sorted(multi, key=lambda r: -r["storey_m"])[:8]:
        print("  ", r)
    print(f"qc-floors: -> {os.path.abspath(OUT)}")


if __name__ == "__main__":
    main()
