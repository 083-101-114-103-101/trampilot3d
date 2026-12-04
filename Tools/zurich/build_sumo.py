"""Records twenty minutes of car traffic with SUMO and adds it to the traffic file the game plays back.

    python build_sumo.py        (after build_traffic.py; needs SUMO, https://eclipse.dev/sumo, EPL 2.0)

SUMO (Simulation of Urban MObility) is an open-source traffic simulator. It turns the OpenStreetMap streets into
a network with lanes, turning rules, right of way and traffic lights, sends cars through it and lets them drive
as drivers do: keeping their lane and their distance, queueing, giving way at junctions.

Steps:
  1. netconvert: OpenStreetMap -> RawData/sumo/net.net.xml, in Swiss LV95 coordinates.
  2. randomTrips: cars with a start and a destination, most of them entering and leaving at the edge of the
     area; SUMO finds their routes.
  3. sumo: simulate, writing every car's position once a second.
  4. The cars near the track go into Content/Data/Traffic_<section>.json as "recorded": the game moves each
     car along its recorded path and holds it back when the player's tram is in its way.
  5. The lanes of the same network give the road markings (Content/Data/Markings_<section>.json): broken lines
     between lanes and between the two directions, and stop lines where a street meets a traffic light. They
     are only painted where the land survey has a carriageway, and not between the tram's rails.
"""
import json
import math
import os
import subprocess
import sys
import xml.etree.ElementTree as ElementTree

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from frame import E0, N0  # noqa: E402
from geo_utils import Surface, Terrain, load_features, polygons_of, rasterize_polygon  # noqa: E402

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SECTION = "EscherWyss_Limmatplatz"
OSM_FILE = os.path.join(PROJECT, "RawData", "osm", "section.osm")
WORK = os.path.join(PROJECT, "RawData", "sumo")
ROUTE_FILE = os.path.join(PROJECT, "Content", "Data", f"Route_{SECTION}.json")
TRAFFIC_FILE = os.path.join(PROJECT, "Content", "Data", f"Traffic_{SECTION}.json")
MARKINGS_FILE = os.path.join(PROJECT, "Content", "Data", f"Markings_{SECTION}.json")
CITY_DIR = os.path.join(PROJECT, "RawData", "zurich", "city")
BUILD_DIR = os.path.join(PROJECT, "RawData", "zurich", "build")

SUMO_HOME = os.environ.get("SUMO_HOME") or r"C:\Program Files (x86)\SUMO"
LV95 = ("+proj=somerc +lat_0=46.9524055555556 +lon_0=7.43958333333333 +k_0=1 +x_0=2600000 +y_0=1200000 "
        "+ellps=bessel +towgs84=674.374,15.056,405.346,0,0,0,0 +units=m +no_defs")
WARM_UP = 300          # seconds simulated before the recording starts, so that the streets are not empty
LENGTH = 1200          # seconds recorded; the game plays them in a loop
PERIOD = 2.2           # a new car every so many seconds
RANGE = 150.0          # cars are recorded while they are this close to the track


def run(arguments):
    result = subprocess.run(arguments, cwd=WORK, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"{os.path.basename(arguments[0])} failed:\n{result.stdout[-1500:]}\n{result.stderr[-1500:]}")
    return result


def offset_line(points, distance):
    """The polyline moved `distance` metres to its left."""
    points = np.asarray(points, dtype=np.float64)
    along = np.gradient(points, axis=0)
    along /= np.maximum(1e-9, np.linalg.norm(along, axis=1))[:, None]
    return points + np.column_stack([-along[:, 1], along[:, 0]]) * distance


def dashes(points, stroke, gap):
    """Cuts a polyline into strokes of `stroke` metres with `gap` metres between them (gap 0: unbroken,
    in pieces of at most 4 m so that the line follows the ground)."""
    points = np.asarray(points, dtype=np.float64)
    steps = np.linalg.norm(np.diff(points, axis=0), axis=1)
    along = np.concatenate([[0.0], np.cumsum(steps)])
    if along[-1] < 1.0:
        return []

    def at(s):
        return np.array([np.interp(s, along, points[:, 0]), np.interp(s, along, points[:, 1])])

    out, s = [], 0.0 if gap == 0.0 else gap / 2
    while s < along[-1] - 0.3:
        end = min(along[-1], s + (stroke if gap else 4.0))
        out.append((at(s), at(end)))
        s = end + gap
    return out


def road_markings(track, terrain):
    """Lane lines, centre lines and stop lines from the SUMO network, as [x0, y0, z0, x1, y1, z1, width]."""
    low, high = track.min(axis=0) - 200.0, track.max(axis=0) + 200.0
    cell = 0.25
    road = np.zeros((int((high[1] - low[1]) / cell) + 1, int((high[0] - low[0]) / cell) + 1), dtype=bool)
    origin = np.array([E0, N0])
    for feature in load_features(CITY_DIR, "av_bo_boflaeche_a"):
        if str(feature["properties"].get("art_txt", "")).startswith(("befestigt.Strasse_Weg.Strasse", "befestigt.Bahn")):
            for rings in polygons_of(feature):
                rasterize_polygon(road, [np.asarray(r)[:, :2] - origin for r in rings], low[0], low[1], cell)

    def on_road(p):
        column, row = int((p[0] - low[0]) / cell), int((p[1] - low[1]) / cell)
        return 0 <= row < road.shape[0] and 0 <= column < road.shape[1] and bool(road[row, column])

    def from_track(p):
        return float(np.hypot(track[:, 0] - p[0], track[:, 1] - p[1]).min())

    root = ElementTree.parse(os.path.join(WORK, "net.net.xml")).getroot()
    lights = {j.get("id") for j in root.findall("junction") if j.get("type", "").startswith("traffic_light")}
    edges = {}
    for edge in root.findall("edge"):
        if edge.get("function") == "internal":
            continue
        lanes = []
        for lane in edge.findall("lane"):
            shape = np.array([[float(v) for v in p.split(",")[:2]] for p in lane.get("shape").split()]) - origin
            lanes.append((int(lane.get("index")), shape, float(lane.get("width", 3.2))))
        lanes.sort(key=lambda item: item[0])          # index 0 is the lane at the right-hand edge
        edges[edge.get("id")] = (edge.get("from"), edge.get("to"), lanes)
    opposite = {(start, end): name for name, (start, end, _) in edges.items()}

    lines = []

    def paint(a, b, width, clear):
        middle = (a + b) / 2
        if not (on_road(a) and on_road(b) and on_road(middle)) or from_track(middle) > 170.0 or from_track(middle) < clear:
            return
        lines.append([round(float(a[0]), 2), round(float(a[1]), 2), round(float(terrain.sample(*a)), 2),
                      round(float(b[0]), 2), round(float(b[1]), 2), round(float(terrain.sample(*b)), 2), width])

    for name, (start, end, lanes) in edges.items():
        if not lanes:
            continue
        # between lanes of the same direction: short strokes
        for (_, shape, width), _ in zip(lanes[:-1], lanes[1:]):
            for a, b in dashes(offset_line(shape, width / 2), 3.0, 6.0):
                paint(a, b, 0.15, 1.9)
        # between the two directions: once per pair of edges. Not between the tram's tracks.
        other = opposite.get((end, start))
        if other is not None and name < other:
            _, shape, width = lanes[-1]
            for a, b in dashes(offset_line(shape, width / 2), 3.0, 6.0):
                paint(a, b, 0.15, 4.5)
        # stop line across the lanes in front of a traffic light
        if end in lights:
            for _, shape, width in lanes:
                if len(shape) >= 2 and np.linalg.norm(shape[-1] - shape[-2]) > 0.1:
                    along = (shape[-1] - shape[-2]) / np.linalg.norm(shape[-1] - shape[-2])
                    across = np.array([-along[1], along[0]])
                    centre = shape[-1] - along * 0.6
                    paint(centre - across * (width / 2 - 0.1), centre + across * (width / 2 - 0.1), 0.5, 0.0)
    document = {"about": "Road markings from the lanes of the SUMO network: start (east, north, up in metres), end, width.",
                "attribution": "OpenStreetMap contributors (ODbL); Stadt Zürich: Amtliche Vermessung (CC0)",
                "lines": lines}
    with open(MARKINGS_FILE, "w", encoding="utf-8-sig") as handle:
        json.dump(document, handle, ensure_ascii=False, separators=(",", ":"))
    print(f"build-sumo: {len(lines)} strokes of road marking -> {MARKINGS_FILE} ({os.path.getsize(MARKINGS_FILE) / 1024:.0f} KB)")


def traffic_lights(surface):
    """One signal per lane that runs up to a traffic light of the network: where it stands, which way the
    drivers it is for are heading, and its programme as [seconds, colour] steps (r, y, g; u = red and yellow)."""
    origin = np.array([E0, N0])
    root = ElementTree.parse(os.path.join(WORK, "net.net.xml")).getroot()
    programmes = {}
    for logic in root.findall("tlLogic"):
        phases = [(float(p.get("duration")), p.get("state")) for p in logic.findall("phase")]
        if len({state for _, state in phases}) > 1:          # a light that never changes is left out
            programmes[logic.get("id")] = (float(logic.get("offset", 0.0)), phases)
    lanes = {}
    for edge in root.findall("edge"):
        if edge.get("function") != "internal":
            for lane in edge.findall("lane"):
                shape = np.array([[float(v) for v in p.split(",")[:2]] for p in lane.get("shape").split()]) - origin
                lanes[(edge.get("id"), lane.get("index"))] = (shape, float(lane.get("width", 3.2)), len(edge.findall("lane")))
    signals, seen = [], set()
    for connection in root.findall("connection"):
        light, key = connection.get("tl"), (connection.get("from"), connection.get("fromLane"))
        if light not in programmes or key in seen or key not in lanes or connection.get("dir") in ("l", "r", "t"):
            continue
        seen.add(key)
        shape, width, count = lanes[key]
        if len(shape) < 2 or np.linalg.norm(shape[-1] - shape[-2]) < 0.1 or key[1] != "0":
            continue                                         # one signal per approach, at the right-hand kerb
        along = (shape[-1] - shape[-2]) / np.linalg.norm(shape[-1] - shape[-2])
        right = np.array([along[1], -along[0]])
        position = shape[-1] - along * 0.3 + right * (width / 2 + 0.9)
        offset, phases = programmes[light]
        index = int(connection.get("linkIndex"))
        steps = []
        for duration, state in phases:
            colour = {"G": "g", "g": "g", "y": "y", "Y": "y", "u": "u", "r": "r"}.get(state[index], "r")
            if steps and steps[-1][1] == colour:
                steps[-1][0] += duration
            else:
                steps.append([duration, colour])
        signals.append({"at": [round(float(position[0]), 2), round(float(position[1]), 2), round(float(surface.sample(*position)), 2)],
                        "heading": round(float(np.degrees(np.arctan2(along[0], along[1]))) % 360.0, 1),
                        # seconds into its programme when the recording starts
                        "start": round((WARM_UP - offset) % sum(d for d, _ in steps), 1), "steps": steps})
    return signals


def tram_signals(signals):
    """Signals for the tram where its track runs through a junction with traffic lights: 14 m before the junction,
    showing "go" while the cars that drive the same way as the tram have green."""
    with open(ROUTE_FILE, encoding="utf-8-sig") as handle:
        tracks = [np.array(t["points"])[:, :2] for t in json.load(handle)["tracks"]]
    # the lights of one junction stand within a few metres of each other
    junctions = []
    for signal in signals:
        at = np.array(signal["at"][:2])
        for junction in junctions:
            if np.linalg.norm(junction["centre"] - at) < 28.0:
                junction["members"].append(signal)
                junction["centre"] = np.mean([m["at"][:2] for m in junction["members"]], axis=0)
                break
        else:
            junctions.append({"centre": at, "members": [signal]})
    out = []
    for index, points in enumerate(tracks):
        along = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))])
        for junction in junctions:
            distance = np.hypot(points[:, 0] - junction["centre"][0], points[:, 1] - junction["centre"][1])
            nearest = int(distance.argmin())
            if distance[nearest] > 14.0 or along[nearest] < 30.0 or along[nearest] > along[-1] - 10.0:
                continue
            ahead = points[min(nearest + 1, len(points) - 1)] - points[max(nearest - 1, 0)]
            bearing = np.degrees(np.arctan2(ahead[0], ahead[1])) % 360.0
            same_way = min(junction["members"], key=lambda m: abs((m["heading"] - bearing + 180.0) % 360.0 - 180.0))
            if abs((same_way["heading"] - bearing + 180.0) % 360.0 - 180.0) > 50.0:
                continue        # no cars drive the tram's way here
            out.append({"track": index, "s": round(float(along[nearest]) - 14.0, 1), "start": same_way["start"], "steps": same_way["steps"]})
    return out


def main():
    os.makedirs(WORK, exist_ok=True)
    tool = lambda name: os.path.join(SUMO_HOME, "bin", name + ".exe")  # noqa: E731
    with open(ROUTE_FILE, encoding="utf-8-sig") as handle:
        track = np.vstack([np.array(t["points"])[:, :2] for t in json.load(handle)["tracks"]])
    low, high = track.min(axis=0) - 260.0, track.max(axis=0) + 260.0
    boundary = f"{low[0] + E0:.0f},{low[1] + N0:.0f},{high[0] + E0:.0f},{high[1] + N0:.0f}"

    run([tool("netconvert"), "--osm-files", OSM_FILE, "-o", "net.net.xml", "--proj", LV95,
         "--offset.disable-normalization", "true", "--keep-edges.by-vclass", "passenger",
         "--keep-edges.in-boundary", boundary, "--remove-edges.isolated", "true",
         "--geometry.remove", "true", "--roundabouts.guess", "true", "--ramps.guess", "true",
         "--junctions.join", "true", "--tls.guess-signals", "true",
         "--tls.join", "true", "--no-turnarounds", "true", "--no-warnings", "true"])
    run([sys.executable, os.path.join(SUMO_HOME, "tools", "randomTrips.py"), "-n", "net.net.xml", "-o", "trips.trips.xml",
         "--begin", "0", "--end", str(WARM_UP + LENGTH), "--period", str(PERIOD),
         "--fringe-factor", "8", "--min-distance", "150", "--seed", "17", "--vehicle-class", "passenger"])
    run([tool("sumo"), "-n", "net.net.xml", "-r", "trips.trips.xml", "--ignore-route-errors", "true", "--fcd-output", "fcd.xml", "--fcd-output.attributes",
         "x,y,angle,speed", "--begin", "0", "--end", str(WARM_UP + LENGTH), "--step-length", "1", "--no-warnings", "true",
         "--no-step-log", "true", "--time-to-teleport", "120", "--seed", "17"])

    terrain = Terrain.load(os.path.join(BUILD_DIR, "ground.npz"))
    road_markings(track, terrain)
    cars = {}
    for _, element in ElementTree.iterparse(os.path.join(WORK, "fcd.xml"), events=("end",)):
        if element.tag != "timestep":
            continue
        time = float(element.get("time")) - WARM_UP
        if 0.0 <= time < LENGTH:
            for vehicle in element.findall("vehicle"):
                x, y = float(vehicle.get("x")) - E0, float(vehicle.get("y")) - N0
                cars.setdefault(vehicle.get("id"), []).append((time, x, y, float(vehicle.get("angle"))))
        element.clear()

    recorded = []
    for samples in cars.values():
        samples = np.array(samples)
        near = np.array([np.hypot(track[:, 0] - x, track[:, 1] - y).min() <= RANGE for _, x, y, _ in samples])
        # the longest stretch near the track, as one drive
        best, start = (0, 0), None
        for index, ok in enumerate(np.append(near, False)):
            if ok and start is None:
                start = index
            elif not ok and start is not None:
                if index - start > best[1] - best[0]:
                    best = (start, index)
                start = None
        part = samples[best[0]:best[1]]
        if len(part) < 12 or np.linalg.norm(part[-1, 1:3] - part[0, 1:3]) < 40.0:
            continue
        # SUMO gives the front bumper and the compass direction; the game wants the middle of the car
        heading = np.radians(part[:, 3])
        x = part[:, 1] - np.sin(heading) * 2.2
        y = part[:, 2] - np.cos(heading) * 2.2
        z = terrain.sample(x, y)
        recorded.append({"start": round(float(part[0, 0]), 1),
                         "path": [[round(float(a), 2), round(float(b), 2), round(float(c), 2), round(float(d), 1)]
                                  for a, b, c, d in zip(x, y, z, part[:, 3])]})
    with open(TRAFFIC_FILE, encoding="utf-8-sig") as handle:
        document = json.load(handle)
    document["recorded"] = {"about": "Car drives recorded with SUMO, one sample a second: east, north, up, compass direction "
                                     "in degrees (0 = north, 90 = east). start: second of the loop at which the drive begins.",
                            "length": LENGTH, "cars": recorded}
    document["signals"] = traffic_lights(Surface.load(os.path.join(BUILD_DIR, "ground.npz")))
    document["tram_signals"] = tram_signals(document["signals"])
    with open(TRAFFIC_FILE, "w", encoding="utf-8-sig") as handle:
        json.dump(document, handle, ensure_ascii=False, separators=(",", ":"))
    on_road = np.mean([len(c["path"]) for c in recorded]) * len(recorded) / LENGTH if recorded else 0.0
    print(f"build-sumo: {len(document['signals'])} traffic lights, {len(document['tram_signals'])} signals for the tram")
    print(f"build-sumo: {len(cars)} cars simulated, {len(recorded)} drives recorded near the track, about {on_road:.0f} on the "
          f"road at any moment -> {TRAFFIC_FILE} ({os.path.getsize(TRAFFIC_FILE) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
