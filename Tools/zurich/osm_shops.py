"""Second source for shopfronts: OpenStreetMap's shops, restaurants, cafes, banks, pharmacies and bars in the city
(Overpass, ODbL), each given to the register building (gwr_stzh_gebaeude) nearest it within 25 m.
The register alone misses ground-floor shops in office and housing blocks (2026-12-04: of 4449 buildings with an OSM
shop, 1220 were not shops by the register, 605 of them office buildings, e.g. along Bahnhofstrasse).

    python osm_shops.py [--fetch]   -> RawData/osm/shops/shops.json (with --fetch), RawData/zurich/osm_shops.json
build_cell.py reads osm_shops.json: a building listed there gets a shopfront ground floor.
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cell_data  # noqa: E402
import lv95  # noqa: E402

RAW = os.path.join(cell_data.RAW_DIR, "..", "osm", "shops", "shops.json")
OUT = os.path.join(cell_data.RAW_DIR, "osm_shops.json")
QUERY = ('[out:json][timeout:180][bbox:47.32,8.44,47.44,8.63];(nwr["shop"];'
         'nwr["amenity"~"^(restaurant|cafe|bank|pharmacy|bar|fast_food|pub)$"];);out center tags;')
REACH = 25.0


def fetch():
    data = urllib.parse.urlencode({"data": QUERY}).encode()
    for attempt in range(5):
        try:
            request = urllib.request.Request("https://overpass-api.de/api/interpreter", data=data,
                                             headers={"User-Agent": "trampilot-data-fetch"})
            body = urllib.request.urlopen(request, timeout=240).read()
            if body.lstrip().startswith(b"{"):
                os.makedirs(os.path.dirname(RAW), exist_ok=True)
                with open(RAW, "wb") as handle:
                    handle.write(body)
                return
        except OSError as error:
            print(f"osm-shops: {error}")
        time.sleep(20 * (attempt + 1))
    raise SystemExit("osm-shops: Overpass did not answer")


def main():
    if "--fetch" in sys.argv or not os.path.isfile(RAW):
        fetch()
    from build_street import number
    register = {}
    for cell in cell_data.load_cells()["cells"]:
        for feature in cell_data.cell_features(cell, "gwr_stzh_gebaeude", margin=0.0):
            p = feature["properties"]
            if p.get("egid") is None or p.get("gabbj"):
                continue
            g = feature["geometry"]["coordinates"]
            while isinstance(g[0], list):
                g = g[0]
            register[int(p["egid"])] = (float(g[0]), float(g[1]))
    egids = np.array(list(register), dtype=np.int64)
    points = np.array(list(register.values()))
    grid = defaultdict(list)
    for i, (x, y) in enumerate(points):
        grid[(int(x // REACH), int(y // REACH))].append(i)
    with open(RAW, encoding="utf-8") as handle:
        elements = json.load(handle)["elements"]
    found, unmatched = set(), 0
    for element in elements:
        lat = element.get("lat") or element.get("center", {}).get("lat")
        lon = element.get("lon") or element.get("center", {}).get("lon")
        if lat is None:
            continue
        x, y = lv95.wgs84_to_lv95(lon, lat)[:2]
        best, distance = None, REACH
        gx, gy = int(x // REACH), int(y // REACH)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for i in grid.get((gx + dx, gy + dy), []):
                    d = float(np.hypot(points[i, 0] - x, points[i, 1] - y))
                    if d < distance:
                        best, distance = i, d
        if best is None:
            unmatched += 1
        else:
            found.add(int(egids[best]))
    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump({"about": "register buildings (egid) with an OpenStreetMap shop within 25 m (osm_shops.py; data (c) "
                            "OpenStreetMap contributors, ODbL)", "egids": sorted(found)}, handle)
    print(f"osm-shops: {len(elements)} OSM places, {len(found)} buildings, {unmatched} without a building in reach -> {OUT}")


if __name__ == "__main__":
    main()
