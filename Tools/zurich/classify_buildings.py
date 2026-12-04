"""Sorts every building along the tram route into five categories of detail.

    python classify_buildings.py        (after build_facades.py)

The categories decide where the work goes (Serge's digital-twin brief, 2026-11-30):
  1  landmark        churches, civic and listed buildings, towers, named landmarks of the quarter,
                     the viaduct and the Migros tower at Limmatplatz, and every stop with the
                     buildings around it (Serge, 2026-11-30)                                         maximum detail
  2  at a stop       (now part of category 1; kept as a number for other sections)                   very high detail
  3  on the route    a wall faces the track and stands within 35 m of it                            high detail
  4  side street     within 120 m of the track                                                      medium detail
  5  background      everything further away                                                        silhouette

Sources: the facade description (Content/Data/Facades_*.json, built from the city's 3D model) and
OpenStreetMap (names, addresses, building kinds, heritage tags).

Output: Content/Data/Buildings_<section>.json (category, reason, address, name per building id) and
RawData/zurich/build/buildings.md, a readable list for checking by hand.
"""
import json
import os
import sys
import xml.etree.ElementTree as ElementTree

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from frame import E0, N0  # noqa: E402
import lv95  # noqa: E402
from geo_utils import load_features  # noqa: E402

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SECTION = "EscherWyss_Limmatplatz"
DATA = os.path.join(PROJECT, "Content", "Data")
CITY_DIR = os.path.join(PROJECT, "RawData", "zurich", "city")
OSM_FILE = os.path.join(PROJECT, "RawData", "osm", "section.osm")
OUT_FILE = os.path.join(DATA, f"Buildings_{SECTION}.json")
LIST_FILE = os.path.join(PROJECT, "RawData", "zurich", "build", "buildings.md")

LANDMARK_KINDS = {"church", "cathedral", "chapel", "civic", "public", "train_station", "transportation", "museum"}
# Landmarks of this section by name, as people of the quarter know them; matched against OpenStreetMap names.
# Always category 1, whatever their distance from the track (Serge, 2026-11-30).
ALWAYS_NAMES = ("Viadukt", "Migros")
LANDMARK_NAMES = ("Johanneskirche", "Limmathaus", "Löwenbräu", "Silo", "Prime Tower", "Viadukt", "Quellenhof",
                  "Schiffbau", "Puls 5", "KV Zürich", "Kirche", "Toni")
NAMES = {1: "landmark", 2: "at a stop", 3: "on the route", 4: "side street", 5: "background"}


def osm_buildings():
    """[(polygon local xy, tags)] of the mapped buildings."""
    if not os.path.isfile(OSM_FILE):
        return []
    nodes, out = {}, []
    for _, element in ElementTree.iterparse(OSM_FILE, events=("end",)):
        if element.tag == "node":
            nodes[element.get("id")] = (float(element.get("lon")), float(element.get("lat")))
            element.clear()
        elif element.tag == "way":
            tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
            refs = [n.get("ref") for n in element.findall("nd")]
            if "building" in tags and len(refs) >= 4 and all(r in nodes for r in refs):
                lon, lat = zip(*(nodes[r] for r in refs))
                east, north, _ = lv95.wgs84_to_lv95(np.array(lon), np.array(lat))
                out.append((np.column_stack([east - E0, north - N0]), tags))
            element.clear()
    return out


def inside(polygon, point):
    x, y = polygon[:, 0], polygon[:, 1]
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    crossing = ((y <= point[1]) != (y1 <= point[1])) & (point[0] < x + (point[1] - y) * (x1 - x) / np.where(y1 == y, 1e-9, y1 - y))
    return bool(crossing.sum() % 2)


def main():
    with open(os.path.join(DATA, f"Route_{SECTION}.json"), encoding="utf-8-sig") as handle:
        route = json.load(handle)
    track = np.vstack([np.array(t["points"])[:, :2] for t in route["tracks"]])
    stops = np.array([[s["e"], s["n"]] for t in route["tracks"] for s in t["stops"]])
    with open(os.path.join(DATA, f"Facades_{SECTION}.json"), encoding="utf-8-sig") as handle:
        facades = json.load(handle)
    # (the register's gschutzr is a civil-defence shelter, not heritage: listed status comes from OpenStreetMap)
    mapped = osm_buildings()

    def distance(points, xy):
        return float(np.hypot(points[:, 0] - xy[0], points[:, 1] - xy[1]).min())

    result, rows = {}, []
    for building in facades["buildings"]:
        walls = building.get("facades", [])
        if not walls:
            continue
        middles = np.array([np.array(w["origin"][:2]) + np.array(w["direction"]) * w["length"] / 2 for w in walls])
        centre = middles.mean(axis=0)
        # a wall faces the track when its outward normal points towards the nearest track point
        facing = []
        for wall, middle in zip(walls, middles):
            nearest = track[np.hypot(track[:, 0] - middle[0], track[:, 1] - middle[1]).argmin()]
            to_track = nearest - middle
            gap = float(np.linalg.norm(to_track))
            if gap > 0.1 and float(np.dot(np.array(wall["normal"]), to_track / gap)) > 0.35 and wall["length"] >= 3.0:
                facing.append((gap, distance(stops, middle)))
        near_track = distance(track, centre)
        tags = next((t for polygon, t in mapped if inside(polygon, centre)), {})
        name = tags.get("name", "")
        address = " ".join(v for v in (tags.get("addr:street"), tags.get("addr:housenumber")) if v)
        height = building.get("eave", 0.0) - building.get("ground", 0.0) if building.get("eave") else 0.0
        landmark = (tags.get("building") in LANDMARK_KINDS or "historic" in tags or "heritage" in tags
                    or any(word in name for word in LANDMARK_NAMES))
        tower = height > 45.0
        # a landmark counts where it is seen from the tram: near the route, or tall enough to stand over it
        if any(word in name for word in ALWAYS_NAMES) and near_track < 400.0:
            category, reason = 1, name
        elif any(gap < 30.0 and to_stop < 45.0 for gap, to_stop in facing):
            category, reason = 1, f"at a stop, faces the track {min(f[1] for f in facing):.0f} m from it"
        elif (landmark and near_track < 150.0) or (tower and near_track < 400.0):
            category, reason = 1, (f"tower, {height:.0f} m" if tower else
                                   "listed (OpenStreetMap)" if ("heritage" in tags or "historic" in tags) else name or tags.get("building", "landmark"))
        elif any(gap < 30.0 and to_stop < 45.0 for gap, to_stop in facing):
            category, reason = 2, f"faces the track {min(f[1] for f in facing):.0f} m from a stop"
        elif any(gap < 35.0 for gap, _ in facing):
            category, reason = 3, f"faces the track at {min(f[0] for f in facing):.0f} m"
        elif near_track < 120.0:
            category, reason = 4, f"{near_track:.0f} m from the track"
        else:
            category, reason = 5, f"{near_track:.0f} m from the track"
        result[building["id"]] = {"category": category, "reason": reason, "name": name, "address": address,
                                  "egid": building.get("egid"), "floors": building.get("floors"), "year": building.get("year")}
        rows.append((category, near_track, building["id"], name, address, reason, building.get("year"), building.get("floors")))

    counts = {c: sum(1 for r in rows if r[0] == c) for c in NAMES}
    with open(OUT_FILE, "w", encoding="utf-8") as handle:
        json.dump({"about": "Detail category of every building of the section (Tools/zurich/classify_buildings.py): "
                            "1 landmark, 2 at a stop, 3 on the route, 4 side street, 5 background.",
                   "counts": {NAMES[c]: n for c, n in counts.items()},
                   # not buildings, but category 1 all the same (Serge, 2026-11-30)
                   "also_category_1": ["the railway viaduct over Limmatstrasse with its arches and piers",
                                       "every tram stop: platform, shelter, signs, ticket machine, displays, furniture"],
                   "buildings": result}, handle, ensure_ascii=False, indent=1)
    os.makedirs(os.path.dirname(LIST_FILE), exist_ok=True)
    with open(LIST_FILE, "w", encoding="utf-8") as handle:
        handle.write("| Cat | Building | Address | Built | Floors | Why |\n| --- | --- | --- | --- | --- | --- |\n")
        for category, _, gid, name, address, reason, year, floors in sorted(rows, key=lambda r: (r[0], r[1])):
            if category <= 3:
                handle.write(f"| {category} | {name or gid[-6:]} | {address} | {year or ''} | {floors or ''} | {reason} |\n")
    print("classify-buildings: " + ", ".join(f"{counts[c]} {NAMES[c]}" for c in NAMES) + f" -> {OUT_FILE}")


if __name__ == "__main__":
    main()
