"""Builds the route data file the game loads, from OpenStreetMap and the city's survey data.

    python build_route.py

Inputs (see fetch_city.py, fetch_mesh.py, build_photo_mesh.py):
    RawData/osm/section.osm                  which tracks line 17 uses, stop names (OpenStreetMap, ODbL)
    RawData/zurich/city/*.geojson            VBZ track axes and stop bars, ground cover ... (Stadt Zürich, CC0)
    RawData/zurich/photomesh/ground.npz      street heights taken from the city's 3D mesh
Output:
    Content/Data/Route_EscherWyss_Limmatplatz.json   (format version 2: local metres with heights)

Track geometry comes from the VBZ track axes; OpenStreetMap only decides which axis to follow.
"""
import json
import math
import os
import sys
import xml.etree.ElementTree as ElementTree

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lv95  # noqa: E402
from frame import E0, N0, Z0  # noqa: E402
from geo_utils import Terrain  # noqa: E402

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
OSM_FILE = os.path.join(PROJECT, "RawData", "osm", "section.osm")
CITY_DIR = os.path.join(PROJECT, "RawData", "zurich", "city")
GROUND_FILE = os.path.join(PROJECT, "RawData", "zurich", "build", "ground.npz")
OUT_FILE = os.path.join(PROJECT, "Content", "Data", "Route_EscherWyss_Limmatplatz.json")

# Tram 17 runs Escher-Wyss-Platz - Löwenbräu - Quellenstrasse - Limmatplatz - Museum für Gestaltung - Sihlquai/HB - Stampfenbachplatz - Beckenhof - Kronenstrasse - Schaffhauserplatz - Laubiweg - Bucheggplatz
# (sections two and three, added 1 Dec 2026; RawData/osm/section.osm is merged from one extract per section). OSM route relation and stop nodes. The file and direction
# names keep the first section's name, which the whole pipeline and the game read.
TRACKS = [
    ("EscherWyss_to_Limmatplatz", "17", "1903835", ["2268535002", "2268534978", "2268534971", "2267027159", "2267027131", "301139406", "2275416928", "2281916750", "2281916838", "2281944654", "2282408206", "809690628"]),
    ("Limmatplatz_to_EscherWyss", "17", "1903834", ["4880303432", "4880303440", "5104780267", "2281916809", "2281916761", "2275416910", "2267027099", "2267027134", "2267027162", "2268534972", "2268534980", "2268535003"]),
]
MARGIN = 80.0          # metres of track kept before the first and after the last stop
SPACING = 4.0          # metres between track points in the output
SNAP_DISTANCE = 1.6    # an OSM track point is moved onto a surveyed axis if one is this close
CITY_RADIUS = 220.0    # OSM buildings/roads kept within this distance (fallback city)


# --------------------------------------------------------------------------- helpers

def local_xy(lon, lat):
    east, north, _ = lv95.wgs84_to_lv95(lon, lat)
    return np.column_stack([np.atleast_1d(east) - E0, np.atleast_1d(north) - N0])


def cumulative(points):
    return np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(points[:, :2], axis=0), axis=1))])


def resample(points, spacing):
    s = cumulative(points)
    count = max(2, int(round(s[-1] / spacing)) + 1)
    target = np.linspace(0.0, s[-1], count)
    return np.column_stack([np.interp(target, s, points[:, i]) for i in range(points.shape[1])])


def smooth(values, window):
    if window < 2:
        return values
    kernel = np.ones(window) / window
    padded = np.pad(values, (window // 2, window - 1 - window // 2), mode="edge")
    return np.convolve(padded, kernel, mode="valid")


def load_layer(name):
    path = os.path.join(CITY_DIR, name + ".geojson")
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)["features"]


def lines_of(feature):
    geometry = feature["geometry"]
    if geometry["type"] == "LineString":
        return [geometry["coordinates"]]
    if geometry["type"] == "MultiLineString":
        return geometry["coordinates"]
    return []


def points_of(feature):
    geometry = feature["geometry"]
    if geometry["type"] == "Point":
        return [geometry["coordinates"]]
    if geometry["type"] == "MultiPoint":
        return geometry["coordinates"]
    return []


class Segments:
    """All segments of a set of polylines, for nearest-point queries."""

    def __init__(self, polylines):
        starts, ends = [], []
        for line in polylines:
            line = np.asarray(line, dtype=np.float64)[:, :2]
            starts.append(line[:-1])
            ends.append(line[1:])
        self.a = np.vstack(starts) if starts else np.zeros((0, 2))
        self.b = np.vstack(ends) if ends else np.zeros((0, 2))
        self.d = self.b - self.a
        self.length2 = np.maximum((self.d ** 2).sum(axis=1), 1e-9)

    def nearest(self, point, direction=None, max_angle_deg=25.0):
        """Closest point on any segment; segments not roughly parallel to `direction` are ignored."""
        if len(self.a) == 0:
            return None, float("inf")
        t = np.clip(((point - self.a) * self.d).sum(axis=1) / self.length2, 0.0, 1.0)
        closest = self.a + self.d * t[:, None]
        distance = np.linalg.norm(closest - point, axis=1)
        if direction is not None:
            unit = self.d / np.sqrt(self.length2)[:, None]
            cos = np.abs(unit @ direction)
            distance = np.where(cos >= math.cos(math.radians(max_angle_deg)), distance, np.inf)
        index = int(np.argmin(distance))
        return closest[index], float(distance[index])


# --------------------------------------------------------------------------- OpenStreetMap

class Osm:
    def __init__(self, path):
        self.nodes, self.node_tags, self.ways, self.relations = {}, {}, {}, {}
        for _, element in ElementTree.iterparse(path, events=("end",)):
            if element.tag == "node":
                self.nodes[element.get("id")] = (float(element.get("lon")), float(element.get("lat")))
                tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
                if tags:
                    self.node_tags[element.get("id")] = tags
                element.clear()
            elif element.tag == "way":
                self.ways[element.get("id")] = (
                    [n.get("ref") for n in element.findall("nd")],
                    {t.get("k"): t.get("v") for t in element.findall("tag")})
                element.clear()
            elif element.tag == "relation":
                self.relations[element.get("id")] = [
                    (m.get("type"), m.get("ref"), m.get("role") or "") for m in element.findall("member")]
                element.clear()

    def route_segments(self, relation_id):
        """Chains the tram ways of a route relation into node-id sequences (a gap starts a new one)."""
        segments, current, ways_in_current = [], None, 0
        for kind, ref, role in self.relations[relation_id]:
            if kind != "way" or role not in ("", "forward", "backward"):
                continue
            way = self.ways.get(ref)
            if not way or way[1].get("railway") != "tram":
                continue
            ids = list(way[0])
            if (current is not None and ways_in_current == 1 and ids[0] != current[-1] and ids[-1] != current[-1]
                    and (ids[0] == current[0] or ids[-1] == current[0])):
                current.reverse()   # the first way of the chain is stored against the direction of travel
            if current is not None:
                if ids[-1] == current[-1] and ids[0] != current[-1]:
                    ids.reverse()
                if ids[0] == current[-1]:
                    current.extend(ids[1:])
                    ways_in_current += 1
                    continue
                segments.append(current)
            current, ways_in_current = ids, 1
        if current:
            segments.append(current)
        return segments


# --------------------------------------------------------------------------- build

def build_track(osm, axes, ground, track_id, line, relation_id, stop_ids, stop_bars):
    chain = next((s for s in osm.route_segments(relation_id) if stop_ids[0] in s and stop_ids[-1] in s), None)
    if chain is None:
        raise RuntimeError(f"No continuous track of relation {relation_id} contains both end stops")
    lon, lat = zip(*(osm.nodes[n] for n in chain))
    path = local_xy(np.array(lon), np.array(lat))
    s = cumulative(path)
    first, last = chain.index(stop_ids[0]), chain.index(stop_ids[-1])
    if first > last:
        raise RuntimeError(f"Stops are in the wrong order in relation {relation_id}")
    dense = resample(path, 1.0)
    dense_s = cumulative(dense)
    dense = dense[(dense_s >= s[first] - MARGIN) & (dense_s <= s[last] + MARGIN)]
    # WGS84 outline of just this section (plus a little), for the scripts that fetch data around it
    section = (s >= s[first] - MARGIN - 60.0) & (s <= s[last] + MARGIN + 60.0)
    lon, lat = np.array(lon)[section], np.array(lat)[section]

    # Move the OSM line onto the surveyed track axis it runs along.
    directions = np.gradient(dense, axis=0)
    directions /= np.maximum(np.linalg.norm(directions, axis=1), 1e-9)[:, None]
    snapped, offsets, hits = dense.copy(), [], 0
    for index, point in enumerate(dense):
        target, distance = axes.nearest(point, directions[index])
        if distance <= SNAP_DISTANCE:
            snapped[index] = target
            offsets.append(distance)
            hits += 1
    snapped = np.column_stack([smooth(snapped[:, 0], 3), smooth(snapped[:, 1], 3)])
    track = resample(snapped, SPACING)

    # Heights: street level under the track from the 3D mesh, smoothed along the track.
    if ground is None:
        heights = np.zeros(len(track))
    else:
        # build_city.py has already pressed an even track bed into the terrain: take the height as it is,
        # but never steeper than 8 % from one point to the next (a safety net for gaps in the terrain; 3 % left the
        # rails under the road on the climb to Stampfenbachplatz, Zurich tram lines climb up to about 10 %).
        heights = np.array(ground.sample(track[:, 0], track[:, 1]), dtype=np.float64)
        # On bridges the terrain is the river bed's: the track lay up to a metre under the deck (Walchebrücke, which
        # the city model files as Bruecke_Passerelle). Where the track crosses such a bridge's roof surface at most
        # 2 m above the terrain, the rails sit on that surface.
        city_file = os.path.join(CITY_DIR, "bauten_dachmodell_3d.geojson")
        if os.path.isfile(city_file):
            with open(city_file, encoding="utf-8-sig") as handle:
                features = json.load(handle)["features"]
            decks = []
            for feature in features:
                properties = feature["properties"]
                if properties.get("art_txt") != "Bruecke_Passerelle" or properties.get("type") != "RoofSurface":
                    continue
                if feature["geometry"]["type"] != "MultiPolygon":
                    continue
                for polygon in feature["geometry"]["coordinates"]:
                    ring = np.asarray(polygon[0], dtype=np.float64)
                    if len(ring) < 3:
                        continue
                    ring = ring - np.array([E0, N0, 400.0 - 0.26])        # LN02 -> local (frame.py)
                    design = np.column_stack([ring[:, 0], ring[:, 1], np.ones(len(ring))])
                    plane, *_ = np.linalg.lstsq(design, ring[:, 2], rcond=None)
                    decks.append((ring[:, :2], plane))
            lifted = 0
            for i, (x, y) in enumerate(track[:, :2]):
                for ring, plane in decks:
                    if not (ring[:, 0].min() <= x <= ring[:, 0].max() and ring[:, 1].min() <= y <= ring[:, 1].max()):
                        continue
                    rx, ry = ring[:, 0], ring[:, 1]
                    rx1, ry1 = np.roll(rx, -1), np.roll(ry, -1)
                    cross = ((ry <= y) != (ry1 <= y)) & (x < rx + (y - ry) * (rx1 - rx) / np.where(ry1 == ry, 1e-9, ry1 - ry))
                    if cross.sum() % 2:
                        deck = float(plane[0] * x + plane[1] * y + plane[2])
                        if heights[i] + 0.05 < deck < heights[i] + 2.0:
                            heights[i] = deck
                            lifted += 1
                        break
            heights = smooth(heights, 3)
            print(f"build-route: {track_id}: {lifted} track points lifted onto bridge decks of the city model")
        middle = len(heights) // 2
        limit = 0.08 * SPACING
        for i in range(middle + 1, len(heights)):
            heights[i] = np.clip(heights[i], heights[i - 1] - limit, heights[i - 1] + limit)
        for i in range(middle - 1, -1, -1):
            heights[i] = np.clip(heights[i], heights[i + 1] - limit, heights[i + 1] + limit)
    track = np.column_stack([track, heights])
    s = cumulative(track)

    # Stops: the surveyed stop bar if there is one on this track near the OSM stop, else the OSM position.
    stops = []
    for stop_id in stop_ids:
        name = osm.node_tags[stop_id].get("name", "")
        position = local_xy(*osm.nodes[stop_id])[0]
        best, best_distance = None, 45.0
        for bar in stop_bars:
            index = int(np.argmin(np.linalg.norm(track[:, :2] - bar, axis=1)))
            lateral = float(np.linalg.norm(track[index, :2] - bar))
            distance = float(np.linalg.norm(bar - position))
            if lateral <= 2.2 and distance < best_distance:
                best, best_distance = (index, bar), distance
        if best is not None:
            index, bar = best
            source = "VBZ stop bar"
        else:
            index = int(np.argmin(np.linalg.norm(track[:, :2] - position, axis=1)))
            source = "OpenStreetMap"
        stops.append({"name": name, "s": round(float(s[index]), 2), "e": round(float(track[index, 0]), 2),
                      "n": round(float(track[index, 1]), 2), "source": source})

    print(f"build-route: {track_id}: {len(track)} points, {s[-1]:.0f} m, {hits / len(dense):.0%} on surveyed axes "
          f"(OSM was off by {np.mean(offsets) if offsets else float('nan'):.2f} m on average), "
          f"height {heights.min():.2f}..{heights.max():.2f} m, stops: "
          + ", ".join(f"{stop['name']} [{stop['source']}]" for stop in stops))
    return {"id": track_id, "line": line, "length": round(float(s[-1]), 2),
            "points": np.round(track, 3).tolist(), "stops": stops}, lon, lat


def osm_city(osm, tracks):
    """Buildings and roads from OpenStreetMap near the track (used only when the 3D mesh is not installed)."""
    track_points = np.vstack([np.array(t["points"])[:, :2] for t in tracks])
    ids = list(osm.nodes)
    lon = np.array([osm.nodes[i][0] for i in ids])
    lat = np.array([osm.nodes[i][1] for i in ids])
    xy = dict(zip(ids, local_xy(lon, lat)))

    def near(points):
        return bool((np.linalg.norm(points[:, None, :] - track_points[None, ::4, :], axis=2).min() < CITY_RADIUS))

    def metres(value):
        try:
            return float(str(value).replace(",", ".").split()[0].rstrip("m"))
        except (ValueError, IndexError):
            return None

    road_width = {"primary": 14, "secondary": 12, "tertiary": 10, "residential": 7, "unclassified": 7,
                  "living_street": 6, "pedestrian": 6, "service": 4.5}
    buildings, roads = [], []
    for nodes, tags in osm.ways.values():
        if len(nodes) < 2 or any(n not in xy for n in nodes):
            continue
        points = np.array([xy[n] for n in nodes])
        kind = tags.get("building")
        if kind and len(nodes) >= 4 and nodes[0] == nodes[-1]:
            if not near(points[:-1].mean(axis=0, keepdims=True)):
                continue
            canopy = kind in ("roof", "carport", "canopy")
            height = metres(tags.get("height")) if tags.get("height") else None
            if height is None and tags.get("building:levels"):
                levels = metres(tags["building:levels"])
                height = levels * 3.2 + 1.5 if levels else None
            if height is None:
                height = 4.5 if canopy else 4.0 if kind in ("garage", "shed", "kiosk") else 17.0
            entry = {"h": round(height, 1), "p": np.round(points[:-1], 2).tolist()}
            if canopy:
                entry["c"] = 1
            buildings.append(entry)
        elif tags.get("highway") in road_width and near(points):
            roads.append({"type": tags["highway"], "name": tags.get("name"), "w": road_width[tags["highway"]],
                          "p": np.round(points, 2).tolist()})
    return buildings, roads


def main():
    osm = Osm(OSM_FILE)
    axes = Segments([np.asarray(line)[:, :2] - [E0, N0] for f in load_layer("strecke_gleisachse") for line in lines_of(f)])
    ground = Terrain.load(GROUND_FILE) if os.path.isfile(GROUND_FILE) else None
    if ground is None:
        print("build-route: no terrain yet (run build_city.py, then this script again): heights are 0")
    stop_bars = [np.asarray(p[:2]) - [E0, N0] for f in load_layer("haltestellen_haltebalken") for p in points_of(f)]
    print(f"build-route: {len(axes.a)} surveyed track segments, {len(stop_bars)} stop bars")

    tracks, wgs84 = [], []
    for track_id, line, relation_id, stop_ids in TRACKS:
        track, lon, lat = build_track(osm, axes, ground, track_id, line, relation_id, stop_ids, stop_bars)
        tracks.append(track)
        wgs84.append([[round(a, 7), round(b, 7)] for a, b in zip(lon, lat)])

    buildings, roads = osm_city(osm, tracks)
    document = {
        "version": 2,
        "name": "Escher-Wyss-Platz - Bucheggplatz",
        "attribution": "Track and city data: Stadt Zürich (CC0). Line and stops: (c) OpenStreetMap contributors (ODbL)",
        "frame": {"e0": E0, "n0": N0, "z0": Z0, "note": "local metres: east, north, up from this LV95 point"},
        "origin": {"lat": 47.38719, "lon": 8.52802},   # WGS84 of the frame origin, for sun position and weather
        "tracks": tracks,
        "tracks_wgs84": wgs84,
        "buildings": buildings,
        "roads": roads,
    }
    with open(OUT_FILE, "w", encoding="utf-8-sig") as handle:
        json.dump(document, handle, ensure_ascii=False, separators=(",", ":"))
    print(f"build-route: wrote {OUT_FILE} ({os.path.getsize(OUT_FILE) / 1024:.0f} KB), "
          f"{len(buildings)} OSM buildings, {len(roads)} OSM roads")


if __name__ == "__main__":
    main()
