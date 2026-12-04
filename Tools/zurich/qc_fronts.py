"""Quality check: which street fronts along the tram route have a studied recipe, and which still follow the
measurement and the rules alone.

    python qc_fronts.py      (after build_facades.py)

For every building with a street-facing wall of at least 8 m within 25 m of the track, by distance along the
outbound track: its recipe name (Content/Data/Landmarks_*.json) or "measured", the wall colour, the year, and a
point 10 m in front of the wall (WGS84) with the compass heading to look at it, for checking in reference imagery.
Writes Saved/QC/fronts.csv and prints a summary per kilometre.
"""
import csv
import json
import math
import os

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
DATA = os.path.join(PROJECT, "Content", "Data")
OUT = os.path.join(PROJECT, "Saved", "QC", "fronts.csv")
E0, N0 = 2682250.0, 1249050.0


def wgs84(east, north):
    """LV95 -> WGS84, swisstopo's approximate formulas (about a metre)."""
    y, x = (east - 2600000.0) / 1e6, (north - 1200000.0) / 1e6
    lon = 2.6779094 + 4.728982 * y + 0.791484 * y * x + 0.1306 * y * x * x - 0.0436 * y ** 3
    lat = 16.9023892 + 3.238272 * x - 0.270978 * y * y - 0.002528 * x * x - 0.0447 * y * y * x - 0.0140 * x ** 3
    return lat * 100.0 / 36.0, lon * 100.0 / 36.0


def main():
    with open(os.path.join(DATA, "Route_EscherWyss_Limmatplatz.json"), encoding="utf-8-sig") as handle:
        track = json.load(handle)["tracks"][0]
    points = np.array(track["points"])[:, :2]
    along = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))])
    with open(os.path.join(DATA, "Facades_EscherWyss_Limmatplatz.json"), encoding="utf-8") as handle:
        buildings = json.load(handle)["buildings"]
    with open(os.path.join(DATA, "Landmarks_EscherWyss_Limmatplatz.json"), encoding="utf-8") as handle:
        recipes = json.load(handle)["buildings"]
    rows = []
    for building in buildings:
        best = None
        for facade in building["facades"]:
            if not facade["street"] or facade["length"] < 8.0:
                continue
            middle = np.array(facade["origin"][:2]) + np.array(facade["direction"]) * facade["length"] / 2
            distances = np.linalg.norm(points - middle, axis=1)
            nearest = int(np.argmin(distances))
            if distances[nearest] < 25.0 and (best is None or facade["length"] > best[0]["length"]):
                best = (facade, middle, nearest)
        if best is None:
            continue
        facade, middle, nearest = best
        normal = np.array(facade["normal"])
        lat, lon = wgs84(E0 + middle[0] + normal[0] * 10.0, N0 + middle[1] + normal[1] * 10.0)
        heading = math.degrees(math.atan2(-normal[0], -normal[1])) % 360.0
        recipe = recipes.get(building["id"])
        rows.append((round(float(along[nearest])), building["id"], building.get("year"), building.get("use"),
                     recipe["name"] if recipe else "measured", building["wall"]["material"],
                     " ".join(f"{c:.2f}" for c in building["wall"]["colour"]), round(facade["length"]),
                     f"{lat:.6f}", f"{lon:.6f}", round(heading)))
    rows.sort()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["metres_along", "gid", "year", "use", "recipe", "material", "colour", "front_m", "look_from_lat",
                         "look_from_lon", "heading"])
        writer.writerows(rows)
    print(f"qc-fronts: {len(rows)} street fronts along {along[-1] / 1000:.2f} km, "
          f"{sum(r[4] != 'measured' for r in rows)} with a studied recipe -> {OUT}")
    for km in range(int(along[-1] // 1000) + 1):
        part = [r for r in rows if km * 1000 <= r[0] < (km + 1) * 1000]
        if part:
            done = sum(r[4] != "measured" for r in part)
            print(f"    km {km}-{km + 1}: {done} of {len(part)} fronts studied")


if __name__ == "__main__":
    main()
