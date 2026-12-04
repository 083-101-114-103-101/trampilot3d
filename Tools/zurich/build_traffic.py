"""Builds the file that brings the street to life: where cars are parked, where they drive, where people walk and wait.

    python build_traffic.py        (after build_city.py and build_street.py)

Sources:
    Stadt Zürich (CC0; downloaded by fetch_city.py)
        Öffentlich zugängliche Strassenparkplätze   every marked parking space
        Fuss- und Velowegnetz                       the pavements as lines (where people walk)
        Signalisierte Geschwindigkeiten             20 / 30 / 50 km/h and streets closed to cars
    (c) OpenStreetMap contributors                  the streets cars drive on (from the route file)
Output:
    Content/Data/Traffic_EscherWyss_Limmatplatz.json   (local metres: east, north, up)

The game (ATrampilotTraffic) parks a car on most parking spaces, lets cars wander over the "drive" network and
people over the "walk" network, and puts waiting passengers at the stop shelters.
"""
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from frame import E0, N0  # noqa: E402
from geo_utils import Surface, load_features  # noqa: E402

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
CITY_DIR = os.path.join(PROJECT, "RawData", "zurich", "city")
BUILD_DIR = os.path.join(PROJECT, "RawData", "zurich", "build")
SECTION = "EscherWyss_Limmatplatz"
ROUTE_FILE = os.path.join(PROJECT, "Content", "Data", f"Route_{SECTION}.json")
STREET_FILE = os.path.join(PROJECT, "Content", "Data", f"Street_{SECTION}.json")
OUT_FILE = os.path.join(PROJECT, "Content", "Data", f"Traffic_{SECTION}.json")

RANGE = 138.0             # the ground is built up to about 150 m from the track; stay inside it
OCCUPANCY = 0.78          # share of parking spaces with a car on them
DRIVE_TYPES = {"primary", "secondary", "tertiary", "residential", "unclassified", "living_street"}


def stable(text):
    """A number 0..1 that is the same on every run."""
    value = 2166136261
    for character in str(text).encode("utf-8"):
        value = ((value ^ character) * 16777619) & 0xFFFFFFFF
    return value / 4294967296.0


def lines_of(feature):
    geometry = feature.get("geometry") or {}
    if geometry.get("type") == "LineString":
        return [geometry["coordinates"]]
    if geometry.get("type") == "MultiLineString":
        return geometry["coordinates"]
    return []


def densify(points, step):
    points = np.asarray(points, dtype=np.float64)
    out = [points[0]]
    for a, b in zip(points[:-1], points[1:]):
        count = max(1, int(math.ceil(np.linalg.norm(b - a) / step)))
        out.extend(a + (b - a) * (i + 1) / count for i in range(count))
    return np.array(out)


def nearest_on_lines(point, lines):
    """(distance, direction) of the nearest segment of a list of polylines."""
    best = (1e9, np.array([1.0, 0.0]))
    for line in lines:
        a, b = line[:-1], line[1:]
        d = b - a
        length2 = np.maximum((d * d).sum(axis=1), 1e-9)
        t = np.clip(((point - a) * d).sum(axis=1) / length2, 0.0, 1.0)
        distance = np.linalg.norm(a + d * t[:, None] - point, axis=1)
        index = int(distance.argmin())
        if distance[index] < best[0]:
            best = (float(distance[index]), d[index] / math.sqrt(length2[index]))
    return best


class Network:
    """Polylines joined where they share a point: nodes and edges for agents to wander on."""

    def __init__(self):
        self.nodes, self.index, self.edges = [], {}, []

    def node(self, point):
        key = (round(float(point[0]), 1), round(float(point[1]), 1))
        if key not in self.index:
            self.index[key] = len(self.nodes)
            self.nodes.append(point)
        return self.index[key]

    def add(self, points, **attributes):
        if len(points) >= 2 and np.linalg.norm(points[-1] - points[0]) + len(points) > 2.5:
            self.edges.append({"a": self.node(points[0]), "b": self.node(points[-1]), "points": points, **attributes})

    def document(self, ground, minimum_length=8.0):
        # drop bits that lead nowhere: isolated edges shorter than a few steps
        degree = {}
        for edge in self.edges:
            for key in (edge["a"], edge["b"]):
                degree[key] = degree.get(key, 0) + 1
        edges = []
        for edge in self.edges:
            length = float(np.linalg.norm(np.diff(edge["points"], axis=0), axis=1).sum())
            if length < minimum_length and degree[edge["a"]] == 1 and degree[edge["b"]] == 1:
                continue
            item = {key: value for key, value in edge.items() if key != "points"}
            item["length"] = round(length, 1)
            item["points"] = [[round(float(x), 2), round(float(y), 2), round(ground(x, y), 2)] for x, y in edge["points"]]
            edges.append(item)
        return {"nodes": [[round(float(x), 2), round(float(y), 2), round(ground(x, y), 2)] for x, y in self.nodes],
                "edges": edges}


def main():
    with open(ROUTE_FILE, encoding="utf-8-sig") as handle:
        route = json.load(handle)
    with open(STREET_FILE, encoding="utf-8-sig") as handle:
        street = json.load(handle)
    tracks = [np.array(t["points"])[:, :2] for t in route["tracks"]]
    track = np.vstack(tracks)
    terrain = Surface.load(os.path.join(BUILD_DIR, "ground.npz"))
    origin = np.array([E0, N0])

    def ground(x, y):
        return float(terrain.sample(x, y))

    def reach(points):
        """Distance of each point from the track."""
        points = np.atleast_2d(points)
        return np.array([np.hypot(track[:, 0] - x, track[:, 1] - y).min() for x, y in points])

    def inside_runs(points, limit):
        """The stretches of a polyline that lie within `limit` of the track."""
        keep = reach(points) <= limit
        runs, start = [], None
        for index, ok in enumerate(keep):
            if ok and start is None:
                start = index
            if (not ok or index == len(keep) - 1) and start is not None:
                end = index + 1 if ok else index
                if end - start >= 2:
                    runs.append(points[start:end])
                start = None
        return runs

    # --- streets cars may use, with their speed limit
    limits = []
    for feature in load_features(CITY_DIR, "view_geoserver_tempo_ist"):
        regime = str(feature["properties"].get("temporegime") or "")
        speed = 0 if regime.startswith("Fahrverbot") else 20 if "T20" in regime else 30 if "T30" in regime else 50 if "T50" in regime else None
        if speed is None:
            continue
        for line in lines_of(feature):
            limits.append((np.asarray(line, dtype=np.float64)[:, :2] - origin, speed))

    def speed_limit(point, fallback):
        best = (14.0, fallback)
        for line, speed in limits:
            distance, _ = nearest_on_lines(point, [line])
            if distance < best[0]:
                best = (distance, speed)
        return best[1]

    roads = [r for r in route.get("roads", []) if r.get("type") in DRIVE_TYPES and len(r.get("p", [])) >= 2]
    # junctions: points that belong to more than one street
    uses = {}
    for road in roads:
        for x, y in road["p"]:
            uses[(x, y)] = uses.get((x, y), 0) + 1
    drive = Network()
    road_lines = []
    for road in roads:
        points = np.asarray(road["p"], dtype=np.float64)
        road_lines.append(points)
        pieces, start = [], 0
        for index in range(1, len(points)):
            if uses[tuple(road["p"][index])] > 1 or index == len(points) - 1:
                pieces.append(points[start:index + 1])
                start = index
        for piece in pieces:
            middle = piece[len(piece) // 2] if len(piece) > 2 else (piece[0] + piece[-1]) / 2
            fallback = 50 if road["type"] in ("primary", "secondary", "tertiary") else 30 if road["type"] != "living_street" else 20
            speed = speed_limit(middle, fallback)
            if speed == 0:
                continue        # closed to cars
            dense = densify(piece, 4.0)
            # where the street is the tram's own lane, cars would sit on the rails in front of the player
            shared = float((reach(dense) < 3.2).mean())
            if shared > 0.5 and len(dense) > 12:
                continue
            for run in inside_runs(dense, RANGE):
                drive.add(run, speed=speed, name=road.get("name") or "")

    # --- pavements
    walk = Network()
    for feature in load_features(CITY_DIR, "tbl_routennetz"):
        if feature["properties"].get("fuss") != 1:
            continue
        for line in lines_of(feature):
            dense = densify(np.asarray(line, dtype=np.float64)[:, :2] - origin, 3.0)
            for run in inside_runs(dense, RANGE):
                walk.add(run)

    # --- parked cars
    spaces = []
    for feature in load_features(CITY_DIR, "view_pp_ogd"):
        geometry = feature.get("geometry") or {}
        kind = str(feature["properties"].get("art") or "")
        if geometry.get("type") != "Point" or "Reisecar" in kind:
            continue
        point = np.asarray(geometry["coordinates"][:2], dtype=np.float64) - origin
        if reach(point)[0] <= RANGE:
            spaces.append((point, feature["properties"].get("id1") or feature["properties"].get("objectid")))
    parked = []
    positions = np.array([s[0] for s in spaces]) if spaces else np.zeros((0, 2))
    for point, identity in spaces:
        if stable(f"car{identity}") > OCCUPANCY:
            continue
        others = np.linalg.norm(positions - point, axis=1)
        others[others < 0.3] = 1e9
        neighbour = int(others.argmin()) if len(others) else -1
        road_distance, road_direction = nearest_on_lines(point, road_lines)
        if neighbour >= 0 and others[neighbour] < 8.5:
            row = (positions[neighbour] - point) / others[neighbour]
            # spaces closer together than a car is long are side by side: the cars stand across the row
            along = np.array([-row[1], row[0]]) if others[neighbour] < 3.6 else row
        else:
            along = road_direction
        # drive on the right: the middle of the street is on the car's left (for cars parked along the street)
        to_road = None
        best = 1e9
        for line in road_lines:
            dense = line if len(line) > 1 else None
            if dense is None:
                continue
            distance = np.linalg.norm(dense - point, axis=1)
            if distance.min() < best:
                best = float(distance.min())
                to_road = dense[int(distance.argmin())] - point
        if to_road is not None and (along[0] * to_road[1] - along[1] * to_road[0]) < 0.0:
            along = -along
        if stable(f"turn{identity}") < 0.12:
            along = -along      # some park against the direction
        parked.append([round(float(point[0]), 2), round(float(point[1]), 2), round(ground(*point), 2),
                       round(math.degrees(math.atan2(along[1], along[0])), 1)])

    # --- people waiting at the stop shelters
    waiting = []
    for index, (x, y, z, length, width, direction) in enumerate(street.get("shelters", [])):
        centre = np.array([x, y])
        along = np.array([math.cos(math.radians(direction)), math.sin(math.radians(direction))])
        nearest = track[int(np.hypot(track[:, 0] - x, track[:, 1] - y).argmin())]
        to_track = nearest - centre
        gap = float(np.linalg.norm(to_track))
        if gap < 0.5:
            continue
        to_track /= gap
        count = 1 + int(stable(f"wait{index}") * 5.0)
        placed = []
        for person in range(count):
            # people keep a little room to strangers: spread along the platform (a few metres either side of the
            # shelter), and at least 0.9 m from one another
            spot = None
            for attempt in range(12):
                offset = (stable(f"w{index}a{person}t{attempt}") - 0.5) * (length + 8.0)
                forward = 0.2 + stable(f"w{index}b{person}t{attempt}") * min(1.6, max(0.4, gap - 2.2))
                candidate = centre + along * offset + to_track * forward
                if all(np.hypot(*(candidate - other)) > 0.9 for other in placed):
                    spot = candidate
                    break
            if spot is None:
                continue
            placed.append(spot)
            facing = to_track if stable(f"w{index}c{person}") < 0.6 else along * (1 if stable(f"w{index}d{person}") < 0.5 else -1)
            waiting.append([round(float(spot[0]), 2), round(float(spot[1]), 2), round(ground(*spot), 2),
                            round(math.degrees(math.atan2(facing[1], facing[0])), 1)])

    document = {
        "version": 1,
        "attribution": "Stadt Zürich: Strassenparkplätze, Fuss- und Velowegnetz, Signalisierte Geschwindigkeiten (CC0); "
                       "streets (c) OpenStreetMap contributors",
        "about": "parked: [east, north, up, heading in degrees (0 = east, 90 = north)]. drive / walk: networks of "
                 "nodes and edges (a, b = node numbers; points along the edge; speed in km/h). waiting: people at stops.",
        "parked": parked, "waiting": waiting,
        "drive": drive.document(ground), "walk": walk.document(ground),
    }
    # build_sumo.py adds the recorded drives and the signal plans to this file afterwards; keep them when this
    # runs again on its own (they were lost once that way)
    if os.path.isfile(OUT_FILE):
        with open(OUT_FILE, encoding="utf-8-sig") as handle:
            previous = json.load(handle)
        for key in ("recorded", "signals", "tram_signals"):
            if key in previous and key not in document:
                document[key] = previous[key]
    with open(OUT_FILE, "w", encoding="utf-8-sig") as handle:
        json.dump(document, handle, ensure_ascii=False, separators=(",", ":"))
    drive_km = sum(e["length"] for e in document["drive"]["edges"]) / 1000.0
    walk_km = sum(e["length"] for e in document["walk"]["edges"]) / 1000.0
    print(f"build-traffic: {len(parked)} parked cars on {len(spaces)} spaces, {drive_km:.1f} km of streets for cars "
          f"({len(document['drive']['edges'])} edges), {walk_km:.1f} km of pavement ({len(document['walk']['edges'])} edges), "
          f"{len(waiting)} people waiting -> {OUT_FILE} ({os.path.getsize(OUT_FILE) / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
