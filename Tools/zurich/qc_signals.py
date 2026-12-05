"""Two-source check of the traffic lights: OpenStreetMap's signal nodes (RawData/osm/signals/signals.json, ODbL)
against the city's list of junctions with traffic lights (Verkehrsknoten_mit_Lichtsignalanlage, tbl_knoten_p, CC0,
RawData/zurich/city_extra/tbl_knoten_p.geojson). The city names one point per junction; OSM has a node per stop line
or crossing. 2026-12-05: 401 of the city's 418 junctions have an OSM node within 50 m; the 17 without one get their
posts from the city's point (cell_tram.py _signals). Of the 2,535 OSM nodes inside the city, 64 lie more than 120 m
from any city junction (motorway ramps and other roads the canton runs, which the city's list leaves out).

    python qc_signals.py        -> prints the comparison
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import balconies  # noqa: E402
import lv95  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.normpath(os.path.join(HERE, "..", "..", "RawData"))
OSM_FILE = os.path.join(RAW, "osm", "signals", "signals.json")
CITY_FILE = os.path.join(RAW, "zurich", "city_extra", "tbl_knoten_p.geojson")
BOUNDARY_FILE = os.path.join(RAW, "zurich", "boundary", "adm_stadtkreise_a.geojson")
AGREE = 50.0        # m: an OSM node this close to a city junction belongs to it


def osm_points():
    with open(OSM_FILE, encoding="utf-8") as handle:
        elements = [e for e in json.load(handle).get("elements", []) if e.get("type") == "node"]
    return np.array([lv95.wgs84_to_lv95(e["lon"], e["lat"])[:2] for e in elements]).reshape(-1, 2), elements


def city_points():
    if not os.path.isfile(CITY_FILE):
        return np.zeros((0, 2)), []
    with open(CITY_FILE, encoding="utf-8") as handle:
        features = json.load(handle)["features"]
    return np.array([lv95.wgs84_to_lv95(*f["geometry"]["coordinates"][:2])[:2] for f in features]).reshape(-1, 2), features


def city_only(osm=None, city=None):
    """LV95 points of the city's junctions with no OSM signal node within AGREE."""
    osm = osm_points()[0] if osm is None else osm
    city = city_points()[0] if city is None else city
    if not len(osm):
        return city
    return np.array([p for p in city if np.hypot(*(osm - p).T).min() >= AGREE]).reshape(-1, 2)


def main():
    osm, elements = osm_points()
    city, features = city_points()
    with open(BOUNDARY_FILE, encoding="utf-8") as handle:
        rings = [np.asarray(polygon[0])[:, :2] for f in json.load(handle)["features"]
                 for polygon in (f["geometry"]["coordinates"] if f["geometry"]["type"] == "MultiPolygon"
                                 else [f["geometry"]["coordinates"]])]
    inside = np.array([any(balconies._inside(p, [r]) for r in rings) for p in osm])
    to_city = np.array([np.hypot(*(city - p).T).min() for p in osm])
    to_osm = np.array([np.hypot(*(osm - p).T).min() for p in city])
    print(f"qc-signals: city junctions {len(city)}, with an OSM node within {AGREE:.0f} m: {(to_osm < AGREE).sum()}")
    print(f"qc-signals: OSM nodes {len(osm)}, inside the city {inside.sum()}, of those over 120 m from a city junction: "
          f"{(inside & (to_city > 120)).sum()}")
    for i in np.argsort(-to_osm)[:(to_osm >= AGREE).sum()]:
        print(f"  city only: {features[i]['properties'].get('knotenbezeichnung')} ({to_osm[i]:.0f} m to OSM)")


if __name__ == "__main__":
    main()
