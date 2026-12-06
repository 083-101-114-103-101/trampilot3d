"""The tram network of the city cells away from today's route: rails in the street and the overhead line.

Source: VBZ_Infrastruktur_OGD (Stadt Zürich, CC0), fetched per block by fetch_city.py --blocks:
  strecke_schienen               every rail as a line: flat steel strips in the street
  fahrleitungen_fahrdraht        the contact wires, WIRE_HEIGHT over the street (the layer's heights are empty)
  fahrleitungen_tragwerk_linie   the span wires (Querspanner) between masts and walls, with their heights
  fahrleitungen_mast             the masts, from their foot to the surveyed top (hoehemastok)
  haltestellen_wartehalle        the stop shelters' outlines: roof on posts, glass wall on the side away from the track
  haltestellen_sitzgelegenheit, _papierkorb, _ticketautomat, _dfi_anzeiger, _plakatstelle
                                 benches, litter bins, ticket machines, departure displays and poster cases at the stops
  haltestellen_sipf             the stop poles with the green H sign (kind 27)
  wvz_brunnen                    the public fountains (Wasserversorgung): a stone trough with its column along the
                                 nearest street, or the small bronze emergency-water fountain; courtyard and private
                                 ones and those shut for building work are left out (as build_street.py)
build_street.py builds all of this along the route; what lies within ROUTE_REACH of the track is left out here.
z: swissALTI3D (cell_trees.raster).

    blender-python cell_tram.py --all             every built cell: RawData/zurich/cells/<id>/tram.json
    blender-python cell_tram.py C_4_m8            these cells
tram.json: {"tram": [[kind, x0, y0, z0, x1, y1, z1], ...]} local metres: kind 0 a rail piece, 1 a contact wire piece,
2 a span wire, 3 a mast (x0, y0, z0 its foot, z1 its top; x1, y1 = x0, y0), 4 a stop shelter (x0, y0, z0 the middle
of its outline at the ground; x1, y1 the middle of its back, away from the track, so the depth is the distance between
the two times 2; z1 its length); 5 a fountain, 6 a bench, 7 a litter bin, 8 a ticket machine, 9 a departure display,
10 a poster case: x0, y0, z0 where it stands, x1, y1 a point 1 m along its front (z1 then not a height: for a
fountain shape * 10 + stone (shape 2 bronze, 3 trough; stone 0 granite, 1 light stone, 2 bronze), for a bench its
length in m, else 0); 11 and 12 a painted line of a parking space's outline, white or blue zone (as a rail piece); 13 a yellow bar of a pedestrian crossing, 50 cm wide, from one end to the other; 14 a dash of a cycle lane's yellow line; 15 a dash of a white centre line; 16 a tram stop's white bar across the track; 17 a kerb piece (z at its middle height); 20 a fire hydrant (as the furniture: where it stands, 1 m along); 21 a row of
bicycle stands (the middle, 1 m along the row, the number of stands); 22 a traffic-light post (1 m along the street);
23 a recycling point (the middle of its row of containers, 1 m along it, the number of containers);
24 a cabinet and 26 a switch-drive cover (the middle, 1 m along, height cm * 1e6 + length cm * 1e3 + depth cm); 25 a tactile
warning plate at a stop; 27 a stop pole (where it stands, 1 m towards the nearest track; value: its name's cell in T_Kit_StopNames); 28 a bollard (as the furniture); 29 a
pedestrian-crossing sign 4.11 (where it stands, 1 m along the crossing); 30 a street-name plate on a house wall
(where it hangs, PLATE_OUT out from the wall at the ground; 1 m along the wall; value: the name's cell in T_Kit_StreetNames); 31 a drain grating in the gutter and 32 a manhole
cover in the road (where it lies; 1 m along the kerb with the ground's height there); 33, 34, 35 a street
sign on its post, tall, round or square (where it stands, 1 m away from the road; value: front + 64 * back face); 36 a house-number plate beside an entrance (as the street plates; value: the number's cell in T_Kit_HouseNumbers).
build_cells.py runs it for each cell it builds; Tools/import-cells.py copies it to Content/Data/Cells/<id>.json ("tram").
"""
import argparse
import json
import math
import re
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cell_data  # noqa: E402
import cell_trees  # noqa: E402
from cell_parked import CELLS_DIR, nearest_on, record_sizes, route_track, street_lines  # noqa: E402
from frame import E0, N0, Z0, LN02_TO_LOCAL  # noqa: E402

ROUTE_REACH = 45.0       # m: build_street.py has the overhead line within 40 m of the track, the masts within 60 m
WIRE_HEIGHT = 6.0        # m: contact wire over the rails (build_street.py)
SPAN_DEFAULT = 6.3       # m: a span wire without sensible heights
PIECE = 6.0              # m: rails and wires are cut into pieces no longer than this (they follow the ground)
MAST_REACH = 60.0
# what stands at the stops (VBZ survey) and the public fountains (Wasserversorgung, wvz_brunnen): build_street.py
# has the furniture within 45 m of the route and the fountains within 120 m
FURNITURE = (("haltestellen_sitzgelegenheit", 6), ("haltestellen_papierkorb", 7), ("haltestellen_ticketautomat", 8),
             ("haltestellen_dfi_anzeiger", 9), ("haltestellen_plakatstelle", 10))
FURNITURE_REACH = 45.0
FOUNTAIN_REACH = 120.0
LANE_WIDTH = 1.5         # m, a cycle lane from the kerb to its yellow line
DASH = 1.5               # m, the line's dashes and gaps
CENTRE_DASH = 3.0        # m, a centre line's dash ...
CENTRE_EVERY = 9.0       # m ... and the dash with its gap
CENTRE_MIN_HALF = 3.0    # m of road either side of the axis for a centre line
KERB_WIDTH = 0.15        # m
KERB_HEIGHT = 0.12       # m over the road
GRATING_EVERY = 22.0     # m of kerb between drain gratings
GRATING_IN = 0.30        # m, a grating's middle from the kerb
MANHOLE_EVERY = 47.0     # m of kerb between manhole covers
MANHOLE_IN = 2.6         # m, a manhole cover from the kerb
UNMARKED_REACH = 10.0    # m, an OSM unmarked crossing this near (and no marked one) leaves a crossing unpainted
ZEBRA_WIDTH = 4.0        # m, a pedestrian crossing's bars along the road
SIGN_SETBACK = 0.5       # m, signal 4.11 from the kerb
PLATE_REACH = 25.0       # m, a street-name plate's house corner from the junction at most
PLATE_IN = 0.6           # m, the plate from the house's corner
PLATE_GAP = 25.0         # m, plates of the same street at least this far apart
PLATE_OUT = 0.08         # m, the plate out from the surveyed wall (the 3D shells stand a few cm off the footprint)
SIGN_IN = 3.0            # m, a zone or one-way sign into the street it is for
TENSIONERS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "RawData", "zurich", "city_extra",
                          "fahrleitungen_nachspanner.geojson")   # city-wide, 132 points (VBZ WFS, CC0)
TENSIONER_MAST = 3.0     # m, a tensioner's point from the mast it hangs on at most
HOUSE_REACH = 6.0        # m, a house number's point from the wall its plate goes on at most
SIGN_LIGHTS = 30.0       # m, no 4.11 sign at a crossing this close to traffic lights


def _lines(feature):
    geometry = feature.get("geometry") or {}
    parts = geometry.get("coordinates") or []
    if geometry.get("type") == "LineString":
        parts = [parts]
    return [np.asarray(p, dtype=np.float64)[:, :2] - (E0, N0) for p in parts if len(p) > 1]


def _points(feature):
    geometry = feature.get("geometry") or {}
    coordinates = geometry.get("coordinates") or []
    if geometry.get("type") == "Point":
        coordinates = [coordinates]
    return [np.asarray(p[:2], dtype=np.float64) - (E0, N0) for p in coordinates if len(p) >= 2]


SIGNAL_GAP = 4.0
LATTICE = 2.0             # m, the ground mesh's lattice (build_cell.STEP)
SIGNALS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "RawData", "osm", "signals", "signals.json")
_signal_points = None


def _signals():
    """OpenStreetMap's traffic-signal nodes (highway=traffic_signals, crossing=traffic_signals) in local metres, and the
    city's signalled junctions (tbl_knoten_p) where OSM has none."""
    global _signal_points
    if _signal_points is None:
        _signal_points = []
        if os.path.isfile(SIGNALS_FILE):
            import lv95
            with open(SIGNALS_FILE, encoding="utf-8") as handle:
                for element in json.load(handle).get("elements", []):
                    if element.get("type") == "node":
                        east, north, _ = lv95.wgs84_to_lv95(element["lon"], element["lat"])
                        _signal_points.append(np.array([east - E0, north - N0]))
        # the city's junctions with traffic lights that OSM lacks (qc_signals.py: 17 of 418)
        import qc_signals
        for east, north in qc_signals.city_only():
            _signal_points.append(np.array([east - E0, north - N0]))
    return _signal_points


CROSSINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "RawData", "osm", "crossings", "crossings.json")
_osm_crossings = None


def _crossings():
    """OpenStreetMap's crossing nodes (highway=crossing, ODbL) in local metres: (marked or signalled, unmarked). The city's
    route network has a "... Überquerung" wherever the walking network crosses a road, painted or not; OSM says which."""
    global _osm_crossings
    if _osm_crossings is None:
        marked, unmarked = [], []
        if os.path.isfile(CROSSINGS_FILE):
            import lv95
            with open(CROSSINGS_FILE, encoding="utf-8") as handle:
                for element in json.load(handle).get("elements", []):
                    if element.get("type") != "node":
                        continue
                    tags = element.get("tags", {})
                    paint = str(tags.get("crossing:markings") or "")
                    kind = str(tags.get("crossing") or "")
                    east, north, _ = lv95.wgs84_to_lv95(element["lon"], element["lat"])
                    point = (east - E0, north - N0)
                    if paint.startswith("zebra") or paint == "yes" or kind in ("zebra", "marked", "uncontrolled", "traffic_signals"):
                        marked.append(point)
                    elif kind == "unmarked" or paint == "no":
                        unmarked.append(point)
        _osm_crossings = (np.asarray(marked).reshape(-1, 2), np.asarray(unmarked).reshape(-1, 2))
    return _osm_crossings


STOP_NAMES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "RawData", "zurich", "zvv", "stop_names.json")
STOP_NAME_REACH = 200.0  # m: a pole takes the name of the nearest ZVV stop (its point is the stop's middle) this near
_stop_names = None


def stop_name_index(point):
    """The atlas cell of the name of the stop nearest a pole (Tools/build-stop-names.py), 0 if none is near."""
    global _stop_names
    if _stop_names is None:
        rows = []
        if os.path.isfile(STOP_NAMES_FILE):
            with open(STOP_NAMES_FILE, encoding="utf-8") as handle:
                rows = json.load(handle)
        _stop_names = (np.array([r[0] for r in rows], dtype=np.int32),
                       np.array([(r[2] - E0, r[3] - N0) for r in rows], dtype=np.float64).reshape(-1, 2))
    index, where = _stop_names
    if not len(index):
        return 0
    d = np.hypot(*(where - point).T)
    k = int(d.argmin())
    return int(index[k]) if d[k] < STOP_NAME_REACH else 0


BOLLARDS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "RawData", "osm", "bollards", "bollards.json")
_bollard_points = None


def _bollards():
    """OpenStreetMap's bollards (barrier=bollard, ODbL, fetched with Overpass in the city box) in local metres, as an
    (n, 2) array; the city publishes none. Rising and removable ones stand like the fixed ones when shown."""
    global _bollard_points
    if _bollard_points is None:
        points = []
        if os.path.isfile(BOLLARDS_FILE):
            import lv95
            with open(BOLLARDS_FILE, encoding="utf-8") as handle:
                data = json.load(handle)                # an Overpass error page here fails loudly, as it should
                for element in data.get("elements", []):
                    if element.get("type") == "node":
                        east, north, _ = lv95.wgs84_to_lv95(element["lon"], element["lat"])
                        points.append((east - E0, north - N0))
        _bollard_points = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    return _bollard_points


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def tram_in(cell, track):
    b = cell["bounds"]
    stats = {"rails": 0, "wires": 0, "spans": 0, "masts": 0, "route": 0}
    lo = np.array([b[0] - E0, b[1] - N0])
    hi = np.array([b[2] - E0, b[3] - N0])
    margin = 5.0
    box = (b[0] - margin, b[1] - margin, b[2] + margin, b[3] + margin)
    ground_raster = None

    def ground(point):
        nonlocal ground_raster
        if ground_raster is None:
            ground_raster = cell_trees.raster(box, "swissalti3d")
            if np.isnan(ground_raster).all():
                ground_raster = np.zeros((1, 1))
            ground_raster = np.nan_to_num(ground_raster, nan=float(np.nanmedian(ground_raster)))
        # the cell's ground mesh (build_cell.py): bilinear between the 2 m lattice points anchored at the local origin,
        # each the mean of the 2 m square round it; the nearest raster pixel sat up to 0.3 m off it on slopes
        fx, fy = float(point[0]) / LATTICE, float(point[1]) / LATTICE
        i, j = math.floor(fx), math.floor(fy)
        tx, ty = fx - i, fy - j
        return ((lattice(i, j) * (1 - tx) + lattice(i + 1, j) * tx) * (1 - ty)
                + (lattice(i, j + 1) * (1 - tx) + lattice(i + 1, j + 1) * tx) * ty) - Z0 + LN02_TO_LOCAL

    heights = {}

    def lattice(i, j):
        if (i, j) not in heights:
            n = ground_raster.shape[0]
            per = int(round(LATTICE / cell_trees.PX))
            c0 = int(round((i * LATTICE - LATTICE / 2 + E0 - box[0]) / cell_trees.PX))
            r0 = int(round((j * LATTICE - LATTICE / 2 + N0 - box[1]) / cell_trees.PX))
            c0, r0 = min(max(c0, 0), n - per), min(max(r0, 0), n - per)
            heights[(i, j)] = float(ground_raster[r0:r0 + per, c0:c0 + per].mean())
        return heights[(i, j)]

    def off_route(point, reach=ROUTE_REACH):
        return np.hypot(track[:, 0] - point[0], track[:, 1] - point[1]).min() > reach

    def inside(point):
        return lo[0] <= point[0] < hi[0] and lo[1] <= point[1] < hi[1]

    rows = []

    def pieces(line, kind, lift):
        # each piece belongs to the cell its middle lies in, so neighbours do not draw it twice
        for a, b_ in zip(line[:-1], line[1:]):
            length = float(np.hypot(*(b_ - a)))
            count = max(1, int(math.ceil(length / PIECE)))
            for k in range(count):
                p, q = a + (b_ - a) * (k / count), a + (b_ - a) * ((k + 1) / count)
                middle = (p + q) / 2.0
                if not inside(middle):
                    continue
                if not off_route(middle):
                    stats["route"] += 1
                    continue
                rows.append([kind, round(float(p[0]), 2), round(float(p[1]), 2), round(ground(p) + lift, 2),
                             round(float(q[0]), 2), round(float(q[1]), 2), round(ground(q) + lift, 2)])
                stats["rails" if kind == 0 else "wires"] += 1

    for feature in cell_data.cell_features(cell, "strecke_schienen", margin=PIECE):
        for line in _lines(feature):
            pieces(line, 0, 0.02)
    for feature in cell_data.cell_features(cell, "fahrleitungen_fahrdraht", margin=PIECE):
        for line in _lines(feature):
            pieces(line, 1, WIRE_HEIGHT)
    seen = set()
    for feature in cell_data.cell_features(cell, "fahrleitungen_tragwerk_linie", margin=30.0):
        props = feature.get("properties") or {}
        start, end = _number(props.get("hoeheanfang")), _number(props.get("hoeheende"))
        for line in _lines(feature):
            p, q = line[0], line[-1]
            key = (round(p[0], 1), round(p[1], 1), round(q[0], 1), round(q[1], 1))
            if key in seen or not inside((p + q) / 2.0):
                continue
            seen.add(key)
            if not off_route((p + q) / 2.0):
                stats["route"] += 1
                continue
            g0, g1 = ground(p), ground(q)
            z0 = start - Z0 + LN02_TO_LOCAL if start and start > 300.0 else g0 + SPAN_DEFAULT
            z1 = end - Z0 + LN02_TO_LOCAL if end and end > 300.0 else g1 + SPAN_DEFAULT
            if not (4.0 < z0 - g0 < 16.0 and 4.0 < z1 - g1 < 16.0):
                z0, z1 = g0 + SPAN_DEFAULT, g1 + SPAN_DEFAULT
            rows.append([2, round(float(p[0]), 2), round(float(p[1]), 2), round(z0, 2),
                         round(float(q[0]), 2), round(float(q[1]), 2), round(z1, 2)])
            stats["spans"] += 1
    for feature in cell_data.cell_features(cell, "fahrleitungen_mast", margin=0.0):
        props = feature.get("properties") or {}
        top = _number(props.get("hoehemastok"))
        length = _number(props.get("gesamtlaenge"))
        for point in _points(feature):
            if not inside(point):
                continue
            if not off_route(point, MAST_REACH):
                stats["route"] += 1
                continue
            base = ground(point)
            tall = top - Z0 + LN02_TO_LOCAL - base if top and top > 300.0 else (length - 1.5 if length else 8.0)
            tall = float(np.clip(tall, 5.0, 14.0))
            rows.append([3, round(float(point[0]), 2), round(float(point[1]), 2), round(base, 2),
                         round(float(point[0]), 2), round(float(point[1]), 2), round(base + tall, 2)])
            stats["masts"] += 1
    axes = None
    for feature in cell_data.cell_features(cell, "haltestellen_wartehalle", margin=0.0):
        geometry = feature.get("geometry") or {}
        coordinates = geometry.get("coordinates") or []
        if geometry.get("type") == "Polygon":
            coordinates = coordinates[:1]
        elif geometry.get("type") == "MultiPolygon":
            coordinates = [p[0] for p in coordinates[:1]]
        elif geometry.get("type") == "MultiLineString":
            coordinates = coordinates[:1]
        elif geometry.get("type") == "LineString":
            coordinates = [coordinates]
        else:
            continue
        outline = np.asarray([q[:2] for ring in coordinates for q in ring], dtype=np.float64) - (E0, N0)
        if len(outline) < 3:
            continue
        centre = outline.mean(axis=0)
        if not inside(centre):
            continue
        if not off_route(centre, 35.0):
            stats["route"] += 1
            continue
        _, _, svd = np.linalg.svd(outline - centre)
        along = svd[0]
        across = np.array([-along[1], along[0]])
        length = float(np.ptp((outline - centre) @ along))
        width = float(np.clip(np.ptp((outline - centre) @ across), 1.2, 2.6))
        if length < 1.5 or length > 30.0:
            continue
        if axes is None:
            axes = [line for f in cell_data.cell_features(cell, "strecke_gleisachse", margin=60.0) for line in _lines(f)]
            axes = np.vstack(axes) if axes else np.zeros((0, 2))
        if len(axes) and (axes - centre)[np.hypot(*(axes - centre).T).argmin()] @ across > 0.0:
            across = -across                  # the back wall faces away from the nearest track
        back = centre + across * (width / 2.0)
        rows.append([4, round(float(centre[0]), 2), round(float(centre[1]), 2), round(ground(centre), 2),
                     round(float(back[0]), 2), round(float(back[1]), 2), round(length, 2)])
        stats["shelters"] = stats.get("shelters", 0) + 1
    def furniture_row(kind, point, direction, value):
        rows.append([kind, round(float(point[0]), 2), round(float(point[1]), 2), round(ground(point), 2),
                     round(float(point[0] + math.cos(direction)), 2), round(float(point[1] + math.sin(direction)), 2),
                     round(float(value), 1)])

    def iron_row(kind, point, t):
        # lying in the road, so tilted with it along the kerb: the last number is the ground's height 1 m along
        ahead = point + t
        rows.append([kind, round(float(point[0]), 2), round(float(point[1]), 2), round(ground(point), 3),
                     round(float(ahead[0]), 2), round(float(ahead[1]), 2), round(ground(ahead), 3)])

    for layer, kind in FURNITURE:
        for feature in cell_data.cell_features(cell, layer, margin=0.0):
            props = feature.get("properties") or {}
            geometry = feature.get("geometry") or {}
            if geometry.get("type") in ("Polygon", "MultiPolygon"):
                coordinates = geometry.get("coordinates") or []
                ring = coordinates[0] if geometry.get("type") == "Polygon" else (coordinates[0][0] if coordinates and coordinates[0] else [])
                ring = np.asarray([q[:2] for q in ring], dtype=np.float64) - (E0, N0) if len(ring) >= 4 else None
                if ring is None:
                    continue
                edges = np.diff(ring, axis=0)
                longest = edges[np.hypot(*edges.T).argmax()]
                places = [(ring[:-1].mean(axis=0), math.atan2(longest[1], longest[0]))]
            else:
                bearing = _number(props.get("orientierung")) or 0.0       # compass, clockwise from north
                places = [(point, math.radians(90.0 - bearing)) for point in _points(feature)]
            for point, direction in places:
                if not inside(point):
                    continue
                if not off_route(point, FURNITURE_REACH):
                    stats["route"] += 1
                    continue
                furniture_row(kind, point, direction, 1.8 if kind == 6 else 0.0)
                stats["furniture"] = stats.get("furniture", 0) + 1
    # the stop poles with the green H sign (haltestellen_sipf, points; their "orientierung" is mostly a default 90/270),
    # kind 27: turned from the nearest track axis so the flag sticks out towards the track and reads along it; the bus
    # stops' poles (no track within 25 m) towards the nearest street axis
    pole_axes = None
    pole_streets = None
    for feature in cell_data.cell_features(cell, "haltestellen_sipf", margin=0.0):
        for point in _points(feature):
            if not inside(point):
                continue
            if not off_route(point, FURNITURE_REACH):
                stats["route"] += 1
                continue
            if pole_axes is None:
                pole_axes = [line for f in cell_data.cell_features(cell, "strecke_gleisachse", margin=40.0) for line in _lines(f)]
            best = None
            for line in pole_axes:
                a, b = line[:-1], line[1:]
                d = b - a
                t = np.clip(((point - a) * d).sum(axis=1) / np.maximum((d * d).sum(axis=1), 1e-9), 0.0, 1.0)
                near = a + d * t[:, None]
                dist = np.hypot(*(near - point).T)
                k = int(dist.argmin())
                if best is None or dist[k] < best[0]:
                    best = (float(dist[k]), near[k])
            if best is not None and best[0] < 0.3:
                continue
            if best is not None and best[0] <= 25.0:
                toward = best[1] - point
                stats["poles"] = stats.get("poles", 0) + 1
            else:
                # a bus stop: towards the nearest street axis
                if pole_streets is None:
                    pole_streets = street_lines(cell)
                toward = nearest_on(point, pole_streets)[1] if pole_streets else None
                if toward is None or float(np.hypot(*toward)) < 0.3:
                    continue
                stats["bus_poles"] = stats.get("bus_poles", 0) + 1
            furniture_row(27, point, math.atan2(toward[1], toward[0]), stop_name_index(point))
    # the city's own street furniture: litter bins (abfallgefaess_p, drawn as the stops' bins), the bench register
    # (bankstandorte_ogd, as the stops' benches, the back away from the nearest street) and the fire hydrants above
    # ground (wvz_hydranten, kind 20); the route build has its own within FURNITURE_REACH
    lines = None
    houses = None
    stop_furniture = [row for row in rows if row[0] in (6, 7)]
    for layer in ("abfallgefaess_p", "bankstandorte_ogd", "wvz_hydranten", "zweiradabstellplaetze_p",
                  "poi_sammelstelle_view"):
        for feature in cell_data.cell_features(cell, layer, margin=0.0):
            props = feature.get("properties") or {}
            if layer == "wvz_hydranten" and "Unterflur" in str(props.get("art_txt") or ""):
                continue
            if layer == "abfallgefaess_p" and "Unterflur" in str(props.get("gefaesstyp_txt") or ""):
                continue
            if layer == "zweiradabstellplaetze_p" and "Velo" not in str(props.get("art") or ""):
                continue                        # the motorcycles' places have no stands
            for point in _points(feature):
                if not inside(point) or not off_route(point, FURNITURE_REACH):
                    continue
                if layer in ("abfallgefaess_p", "bankstandorte_ogd") and any(row[0] in (6, 7) and abs(row[1] - point[0]) < 1.5 and abs(row[2] - point[1]) < 1.5
                                                    for row in stop_furniture):
                    continue                    # the VBZ stop's own bench or bin
                if lines is None:
                    lines = street_lines(cell)
                along, toward = nearest_on(point, lines) if lines else (None, None)
                if along is None:
                    along, toward = np.array([1.0, 0.0]), np.array([0.0, 1.0])
                if along[0] * toward[1] - along[1] * toward[0] > 0.0:
                    along = -along              # the bench's back (on its left, as drawn) away from the street on its right
                direction = math.atan2(along[1], along[0])
                kind = {"abfallgefaess_p": 7, "bankstandorte_ogd": 6, "wvz_hydranten": 20, "zweiradabstellplaetze_p": 21,
                        "poi_sammelstelle_view": 23}[layer]
                value = 1.8 if kind == 6 else 0.0
                if kind == 21:                  # a row of stands along the street, one for two bicycles
                    value = min(max(round((_number(props.get("anzahl_pp")) or 4.0) / 2.0), 1), 20)
                if kind == 23:                  # a recycling point: glass (three colours), metal, textiles, oil containers
                    if houses is None:
                        import balconies
                        houses = []
                        for f in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=10.0):
                            if "Geb" in str((f.get("properties") or {}).get("art_txt") or ""):
                                g = f.get("geometry") or {}
                                for polygon in ([g.get("coordinates")] if g.get("type") == "Polygon" else g.get("coordinates") or []):
                                    if polygon:
                                        houses.append(np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0))
                    if any(balconies._inside(point, [ring]) for ring in houses):
                        stats["recycling_indoors"] = stats.get("recycling_indoors", 0) + 1
                        continue                # the address point lies in a house: the containers are not known
                    value = 3 * (props.get("glas") == "X") + sum(props.get(k) == "X" for k in ("metall", "textilien", "oel"))
                furniture_row(kind, point, direction, value)
                stats["city_furniture"] = stats.get("city_furniture", 0) + 1
    # bollards (kind 28) from OpenStreetMap; the route build has its own street within FURNITURE_REACH
    bollards = _bollards()
    if len(bollards):
        here = bollards[(bollards[:, 0] >= lo[0]) & (bollards[:, 0] < hi[0]) & (bollards[:, 1] >= lo[1]) & (bollards[:, 1] < hi[1])]
        for point in here:
            if off_route(point, FURNITURE_REACH):
                furniture_row(28, point, 0.0, 0.0)
                stats["bollards"] = stats.get("bollards", 0) + 1
    # VBZ track-side equipment off the route: control cabinets (strecke_steuerungskabine, footprints, the type's last
    # number the height in cm) and the stops' electrical cabinets (haltestellen_elektroschrank, points) as kind 24;
    # switch-drive covers in the road (strecke_weichenantriebskasten, footprints) as kind 26; the stops' tactile
    # warning plates (haltestellen_blindenrillenplat, points) as kind 25. Kinds 24 and 26 carry their size as
    # height cm * 1e6 + length cm * 1e3 + depth cm (length along the row's direction).
    def box_row(kind, centre, direction, length, depth, height):
        value = round(height * 100.0) * 1000000 + min(round(length * 100.0), 999) * 1000 + min(round(depth * 100.0), 999)
        rows.append([kind, round(float(centre[0]), 2), round(float(centre[1]), 2), round(ground(centre), 2),
                     round(float(centre[0] + math.cos(direction)), 2), round(float(centre[1] + math.sin(direction)), 2),
                     float(value)])

    for layer, kind in (("strecke_steuerungskabine", 24), ("strecke_weichenantriebskasten", 26)):
        for feature in cell_data.cell_features(cell, layer, margin=0.0):
            props = feature.get("properties") or {}
            geometry = feature.get("geometry") or {}
            polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
            for polygon in polygons:
                if not polygon or len(polygon[0]) < 4:
                    continue
                ring = np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0)
                edges = np.diff(ring, axis=0)
                longest = edges[np.hypot(*edges.T).argmax()]
                along = longest / max(float(np.hypot(*longest)), 1e-6)
                across = np.array([-along[1], along[0]])
                a_, c_ = ring @ along, ring @ across
                centre = along * (a_.min() + a_.max()) / 2.0 + across * (c_.min() + c_.max()) / 2.0
                length, depth = float(a_.max() - a_.min()), float(c_.max() - c_.min())
                if not inside(centre) or not off_route(centre, FURNITURE_REACH) or length > 6.0 or depth > 6.0:
                    continue
                if kind == 24:
                    numbers = [int(n) for n in re.findall(r"\d+", str(props.get("typ") or ""))]
                    height = min(max(numbers[-1] / 100.0, 0.5), 2.2) if numbers else 1.4
                    if numbers and len(numbers) >= 2 and numbers[-1] <= max(length, depth) * 100.0 + 5.0:
                        height = 1.2     # the type names the footprint, not the height
                else:
                    height = 0.02
                box_row(kind, centre, math.atan2(along[1], along[0]), max(length, 0.2), max(depth, 0.2), height)
                stats["vbz_equipment"] = stats.get("vbz_equipment", 0) + 1
    for layer in ("haltestellen_elektroschrank", "haltestellen_blindenrillenplat"):
        for feature in cell_data.cell_features(cell, layer, margin=0.0):
            props = feature.get("properties") or {}
            bearing = _number(props.get("orientierung")) or 0.0
            for point in _points(feature):
                if not inside(point) or not off_route(point, FURNITURE_REACH):
                    continue
                direction = math.radians(90.0 - bearing)
                if layer == "haltestellen_elektroschrank":
                    box_row(24, point, direction, 0.8, 0.35, 1.5)
                else:
                    furniture_row(25, point, direction, 0.0)
                stats["vbz_equipment"] = stats.get("vbz_equipment", 0) + 1
    basins = []          # the survey's own fountain basins (cell_bridges.objects_of builds them): no second fountain there
    for feature in cell_data.cell_features(cell, "av_ei_flaechenelement_a", margin=10.0):
        if (feature.get("properties") or {}).get("art_txt") == "Brunnen":
            geometry = feature.get("geometry") or {}
            polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
            for polygon in polygons:
                if polygon:
                    ring = np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0)
                    basins.append((ring.min(axis=0) - 3.0, ring.max(axis=0) + 3.0))
    for feature in cell_data.cell_features(cell, "wvz_brunnen", margin=0.0):
        props = feature.get("properties") or {}
        place = f"{props.get('ortsbezeichnung') or ''} {props.get('brunnenart') or ''}"
        if "Hof" in place or "privat" in place or (props.get("abgestellt") == "ja" and "Bau" in str(props.get("grund_abstellung"))):
            continue
        material = str(props.get("material_trog") or "").lower()
        if "notwasser" in place.lower() or "bronze" in material or "metall" in material:
            shape, stone = 2, 2
        else:
            shape, stone = 3, (0 if any(k in material for k in ("granit", "gneis", "basalt")) else 1)
        for point in _points(feature):
            if not inside(point):
                continue
            if not off_route(point, FOUNTAIN_REACH):
                stats["route"] += 1
                continue
            if any((lo_ <= point).all() and (point <= hi_).all() for lo_, hi_ in basins):
                stats["survey_basin"] = stats.get("survey_basin", 0) + 1
                continue
            if lines is None:
                lines = street_lines(cell)
            along, _ = nearest_on(point, lines) if lines else (None, None)
            furniture_row(5, point, math.atan2(along[1], along[0]) if along is not None else 0.0, shape * 10 + stone)
            stats["fountains"] = stats.get("fountains", 0) + 1
    # the stop bars (haltestellen_haltebalken): where a tram's front stops, a white bar across the track
    stop_axes = None
    for feature in cell_data.cell_features(cell, "haltestellen_haltebalken", margin=0.0):
        for point in _points(feature):
            if not inside(point) or not off_route(point, FURNITURE_REACH):
                continue
            if stop_axes is None:
                stop_axes = [line for f in cell_data.cell_features(cell, "strecke_gleisachse", margin=20.0) for line in _lines(f)]
            best = None
            for line in stop_axes:
                for a, b_ in zip(line[:-1], line[1:]):
                    ab = b_ - a
                    t = float(np.clip(np.dot(point - a, ab) / max(np.dot(ab, ab), 1e-9), 0.0, 1.0))
                    d = float(np.hypot(*(a + ab * t - point)))
                    if best is None or d < best[0]:
                        best = (d, ab / max(float(np.hypot(*ab)), 1e-9), a + ab * t)
            if best is None or best[0] > 2.0:
                continue
            across = np.array([-best[1][1], best[1][0]])
            p, q = best[2] - across * 1.1, best[2] + across * 1.1
            rows.append([16, round(float(p[0]), 2), round(float(p[1]), 2), round(ground(p) + 0.03, 2),
                         round(float(q[0]), 2), round(float(q[1]), 2), round(ground(q) + 0.03, 2)])
            stats["stop_bars"] = stats.get("stop_bars", 0) + 1
    # the painted outlines of the street parking spaces (view_pp_ogd), white or blue zone, taken or free
    import cell_parked
    bays = []
    cell_parked.parked_in(cell, track, bays)
    for x, y, _, heading, blue, across in bays:
        # an outline of four lines 10 cm wide, each end on the ground: 5.5 x 2 m along the street, 5 x 2.5 m side by side
        along = np.array([math.cos(math.radians(heading)), math.sin(math.radians(heading))])
        side = np.array([-along[1], along[0]])
        half_l, half_w = (2.5, 1.25) if across else (2.75, 1.0)
        centre = np.array([x, y])
        corners = [centre + along * a * half_l + side * b * half_w for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        for i in range(4):
            p, q = corners[i], corners[(i + 1) % 4]
            rows.append([12 if blue else 11, round(float(p[0]), 2), round(float(p[1]), 2), round(ground(p) + 0.015, 2),
                         round(float(q[0]), 2), round(float(q[1]), 2), round(ground(q) + 0.015, 2)])
    stats["bays"] = len(bays)
    # pedestrian crossings: the walking network's "... Überquerung" segments, yellow bars (as in Switzerland) 50 cm
    # wide every metre across the roadway, ZEBRA_WIDTH along the road; a bar only where the survey has road
    network = cell_data.cell_features(cell, "tbl_routennetz", margin=0.0)
    zebra_centres = []
    crossings = [f for f in network if "berquerung" in str((f.get("properties") or {}).get("name") or "")]
    lanes = [f for f in network if str((f.get("properties") or {}).get("velostreifen") or "").strip() in ("BOTH", "FT", "TF")]
    if crossings or lanes:
        import balconies
        roads = []
        for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=10.0):
            if "Strasse" not in str((feature.get("properties") or {}).get("art_txt") or ""):
                continue
            geometry = feature.get("geometry") or {}
            polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
            for polygon in polygons:
                if polygon:
                    ring = np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0)
                    roads.append((ring, ring.min(axis=0), ring.max(axis=0)))
        seen_crossings = set()
        crossing_ends = []                  # (first bar, last bar, walking direction) of each painted crossing
        for feature in crossings:
            identity = (feature.get("properties") or {}).get("id1")
            if identity in seen_crossings:
                continue
            seen_crossings.add(identity)
            painted = []
            vertices = np.vstack([line for line in _lines(feature)]) if _lines(feature) else np.zeros((0, 2))
            if len(vertices):
                # no paint where OSM maps an unmarked crossing here and no marked or signalled one (qc_crossings.py)
                middle = vertices.mean(axis=0)
                osm_marked, osm_unmarked = _crossings()
                near_marked = len(osm_marked) and np.hypot(*(osm_marked - middle).T).min() < UNMARKED_REACH + 2.0
                if not near_marked and len(osm_unmarked) and np.hypot(*(osm_unmarked - middle).T).min() < UNMARKED_REACH:
                    stats["unmarked_crossings"] = stats.get("unmarked_crossings", 0) + 1
                    continue
            for line in _lines(feature):
                for a, b_ in zip(line[:-1], line[1:]):
                    length = float(np.hypot(*(b_ - a)))
                    if length < 1.0:
                        continue
                    walk = (b_ - a) / length
                    road = np.array([-walk[1], walk[0]])
                    bars = 0
                    for k in range(int(length)):
                        centre = a + walk * (k + 0.5)
                        if not inside(centre) or not off_route(centre):
                            continue
                        if not any((rmin <= centre).all() and (centre <= rmax).all() and balconies._inside(centre, [ring])
                                   for ring, rmin, rmax in roads):
                            continue
                        p, q = centre - road * (ZEBRA_WIDTH / 2.0), centre + road * (ZEBRA_WIDTH / 2.0)
                        rows.append([13, round(float(p[0]), 2), round(float(p[1]), 2), round(ground(p) + 0.015, 2),
                                     round(float(q[0]), 2), round(float(q[1]), 2), round(ground(q) + 0.015, 2)])
                        bars += 1
                        zebra_centres.append(centre)
                        painted.append(centre)
                    stats["zebra_bars"] = stats.get("zebra_bars", 0) + bars
            if len(painted) >= 3:
                span = painted[-1] - painted[0]
                if np.hypot(*span) > 2.0:
                    crossing_ends.append((painted[0], painted[-1], span / np.hypot(*span)))

        def on_road(point):
            return any((rmin <= point).all() and (point <= rmax).all() and balconies._inside(point, [ring])
                       for ring, rmin, rmax in roads)

        # signal 4.11 (kind 29) at both ends of a crossing without traffic lights: on the pavement SIGN_SETBACK past the
        # kerb (where the survey's road ends along the crossing), the plates looking along the street
        lights = [q for q in _signals() if lo[0] - SIGN_LIGHTS <= q[0] < hi[0] + SIGN_LIGHTS and lo[1] - SIGN_LIGHTS <= q[1] < hi[1] + SIGN_LIGHTS]
        for first, last, walk in crossing_ends:
            middle = (first + last) / 2.0
            if any(np.hypot(*(q - middle)) < SIGN_LIGHTS for q in lights):
                continue                        # signalled: the lights stand there instead
            for end, out in ((first, -walk), (last, walk)):
                d = 0.0
                while d < 6.0 and on_road(end + out * (d + 0.25)):
                    d += 0.25
                if d >= 6.0:
                    continue
                point = end + out * (d + SIGN_SETBACK)
                if inside(point) and off_route(point, FURNITURE_REACH):
                    furniture_row(29, point, math.atan2(walk[1], walk[0]), 0.0)
                    stats["crossing_signs"] = stats.get("crossing_signs", 0) + 1

        # cycle lanes (velostreifen: both sides, or only right of the axis' drawing direction FT, or left of it TF):
        # a yellow dashed line LANE_WIDTH in from the kerb, the kerb where the survey's road ends across the axis
        seen_lanes = set()
        for feature in lanes:
            props = feature.get("properties") or {}
            if props.get("id1") in seen_lanes:
                continue
            seen_lanes.add(props.get("id1"))
            which = str(props.get("velostreifen")).strip()
            sides = (1.0, -1.0) if which == "BOTH" else ((-1.0,) if which == "FT" else (1.0,))   # -1: right of the axis
            for line in _lines(feature):
                for a, b_ in zip(line[:-1], line[1:]):
                    length = float(np.hypot(*(b_ - a)))
                    if length < DASH:
                        continue
                    t = (b_ - a) / length
                    n = np.array([-t[1], t[0]])
                    for k in range(int(length / (2 * DASH))):
                        centre = a + t * ((k + 0.5) * 2 * DASH)
                        if not inside(centre) or not off_route(centre) or not on_road(centre):
                            continue
                        for side in sides:
                            d = 0.0
                            while d < 12.0 and on_road(centre + n * side * (d + 0.25)):
                                d += 0.25
                            if d < 4.0 or d >= 12.0:
                                continue            # too narrow for a lane, or the road's edge not found
                            mid = centre + n * side * (d - LANE_WIDTH)
                            if zebra_centres and np.hypot(*(np.asarray(zebra_centres) - mid).T).min() < ZEBRA_WIDTH / 2.0 + DASH:
                                continue            # the lane's line stops at a pedestrian crossing
                            p, q = mid - t * (DASH / 2.0), mid + t * (DASH / 2.0)
                            rows.append([14, round(float(p[0]), 2), round(float(p[1]), 2), round(ground(p) + 0.015, 2),
                                         round(float(q[0]), 2), round(float(q[1]), 2), round(ground(q) + 0.015, 2)])
                            stats["lane_dashes"] = stats.get("lane_dashes", 0) + 1
    # centre lines: white dashes along the axes of the 50 and 60 km/h streets (signalled speeds,
    # view_geoserver_tempo_ist) where the survey's road is at least CENTRE_MIN_HALF wide on both sides and no tram
    # rails run down the middle (the tracks take the centre there); 30 km/h zones have none
    fast = [f for f in cell_data.cell_features(cell, "view_geoserver_tempo_ist", margin=0.0)
            if str((f.get("properties") or {}).get("temporegime") or "") in ("T50", "T60")]
    zebras = np.asarray(zebra_centres) if crossings and zebra_centres else np.zeros((0, 2))
    if fast:
        if not (crossings or lanes):
            import balconies
            roads = []
            for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=10.0):
                if "Strasse" not in str((feature.get("properties") or {}).get("art_txt") or ""):
                    continue
                geometry = feature.get("geometry") or {}
                polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
                for polygon in polygons:
                    if polygon:
                        ring = np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0)
                        roads.append((ring, ring.min(axis=0), ring.max(axis=0)))

            def on_road(point):
                return any((rmin <= point).all() and (point <= rmax).all() and balconies._inside(point, [ring])
                           for ring, rmin, rmax in roads)
        rails = [line for f in cell_data.cell_features(cell, "strecke_gleisachse", margin=10.0) for line in _lines(f)]
        rails = np.vstack(rails) if rails else np.zeros((0, 2))
        for feature in fast:
            for line in _lines(feature):
                for a, b_ in zip(line[:-1], line[1:]):
                    length = float(np.hypot(*(b_ - a)))
                    t = (b_ - a) / max(length, 1e-6)
                    n = np.array([-t[1], t[0]])
                    for k in range(int(length / CENTRE_EVERY)):
                        centre = a + t * ((k + 0.5) * CENTRE_EVERY)
                        if not inside(centre) or not off_route(centre) or not on_road(centre):
                            continue
                        if len(rails) and np.hypot(*(rails - centre).T).min() < 4.0:
                            continue
                        if not (on_road(centre + n * CENTRE_MIN_HALF) and on_road(centre - n * CENTRE_MIN_HALF)):
                            continue
                        if len(zebras) and np.hypot(*(zebras - centre).T).min() < ZEBRA_WIDTH / 2.0 + CENTRE_DASH:
                            continue            # the centre line stops at a pedestrian crossing
                        p, q = centre - t * (CENTRE_DASH / 2.0), centre + t * (CENTRE_DASH / 2.0)
                        rows.append([15, round(float(p[0]), 2), round(float(p[1]), 2), round(ground(p) + 0.015, 2),
                                     round(float(q[0]), 2), round(float(q[1]), 2), round(ground(q) + 0.015, 2)])
                        stats["centre_dashes"] = stats.get("centre_dashes", 0) + 1
    # kerbs: where the survey's pavement (Trottoir) meets road or track bed, a granite kerb along the edge, KERB_WIDTH
    # wide and KERB_HEIGHT over the road, in pieces of at most PIECE m with their ends on the ground
    cover = []
    for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=5.0):
        art = str((feature.get("properties") or {}).get("art_txt") or "")
        geometry = feature.get("geometry") or {}
        polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
        for polygon in polygons:
            if polygon:
                ring = np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0)
                cover.append((art, ring, ring.min(axis=0), ring.max(axis=0)))
    if any("Trottoir" in art for art, *_ in cover):
        import balconies

        def art_at(point):
            for art, ring, rmin, rmax in cover:
                if (rmin <= point).all() and (point <= rmax).all() and balconies._inside(point, [ring]):
                    return art
            return ""

        axes = []                               # the tracks' axes every metre: no manhole cover between the rails
        for f in cell_data.cell_features(cell, "strecke_gleisachse", margin=10.0):
            for line in _lines(f):
                for p0, p1 in zip(line[:-1], line[1:]):
                    steps = max(1, int(np.hypot(*(p1 - p0))))
                    axes.extend(p0 + (p1 - p0) * (k / steps) for k in range(steps + 1))
        axes = np.asarray(axes).reshape(-1, 2)
        for art, ring, _, _ in cover:
            if "Trottoir" not in art:
                continue
            run = 0.0                           # m of kerb along this pavement's edge, for the gratings and manholes
            for a, b_ in zip(ring[:-1], ring[1:]):
                length = float(np.hypot(*(b_ - a)))
                middle = (a + b_) / 2.0
                if length < 0.2 or not inside(middle) or not off_route(middle):
                    continue
                t = (b_ - a) / length
                n = np.array([-t[1], t[0]])
                left, right = art_at(middle + n * 0.3), art_at(middle - n * 0.3)
                beside = left + " " + right
                if "Strasse" not in beside and "Bahn" not in beside:
                    continue
                # drain gratings in the gutter GRATING_IN from the kerb every GRATING_EVERY m of kerb, manhole covers
                # MANHOLE_IN out in the road every MANHOLE_EVERY m, where the survey has road there (not track bed)
                road = n if "Strasse" in left else -n
                if "Strasse" in beside:
                    for s_ in np.arange(-(run % GRATING_EVERY) + GRATING_EVERY / 2.0, length, GRATING_EVERY):
                        if s_ < 0.0:
                            continue
                        spot = a + t * s_ + road * GRATING_IN
                        if inside(spot):
                            iron_row(31, spot, t)
                            stats["gratings"] = stats.get("gratings", 0) + 1
                    for s_ in np.arange(-(run % MANHOLE_EVERY) + MANHOLE_EVERY * 0.3, length, MANHOLE_EVERY):
                        if s_ < 0.0:
                            continue
                        spot = a + t * s_ + road * MANHOLE_IN
                        if len(axes) and np.hypot(*(axes - spot).T).min() < 2.2:
                            continue
                        if inside(spot) and "Strasse" in art_at(spot) and "Strasse" in art_at(spot + road * 1.0):
                            iron_row(32, spot, t)
                            stats["manholes"] = stats.get("manholes", 0) + 1
                run += length
                count = max(1, int(math.ceil(length / PIECE)))
                for k in range(count):
                    p, q = a + (b_ - a) * (k / count), a + (b_ - a) * ((k + 1) / count)
                    rows.append([17, round(float(p[0]), 2), round(float(p[1]), 2), round(ground(p) + KERB_HEIGHT / 2.0, 2),
                                 round(float(q[0]), 2), round(float(q[1]), 2), round(ground(q) + KERB_HEIGHT / 2.0, 2)])
                    stats["kerb_pieces"] = stats.get("kerb_pieces", 0) + 1
    # traffic lights (OpenStreetMap's signal nodes, ODbL, RawData/osm/signals: the city publishes none): the node lies
    # on the street's axis, so a signal post goes on the pavement just past the kerb on either side, across the axis,
    # its heads looking both ways along the street; posts closer than SIGNAL_GAP merge
    signals = [q for q in _signals() if lo[0] <= q[0] < hi[0] and lo[1] <= q[1] < hi[1]]
    if signals and cover:
        import balconies

        def art_here(point):
            for art, ring, rmin, rmax in cover:
                if (rmin <= point).all() and (point <= rmax).all() and balconies._inside(point, [ring]):
                    return art
            return ""

        if lines is None:
            lines = street_lines(cell)
        posts = []
        for node in signals:
            if not off_route(node, FURNITURE_REACH) or "Strasse" not in art_here(node):
                continue
            along, _ = nearest_on(node, lines) if lines else (None, None)
            if along is None:
                continue
            n = np.array([-along[1], along[0]])
            for side in (1.0, -1.0):
                d = 0.0
                while d < 16.0 and "Strasse" in art_here(node + n * side * (d + 0.25)):
                    d += 0.25
                if d >= 16.0:
                    continue
                post = node + n * side * (d + 0.6)
                if "Geb" in art_here(post) or any(np.hypot(*(post - q)) < SIGNAL_GAP for q in posts):
                    continue                    # not into a house; one post for neighbouring nodes
                posts.append(post)
                heading = math.atan2(along[1], along[0])
                furniture_row(22, post, heading, 1.0 if math.cos(2.0 * heading) > 0.0 else 0.0)   # crossing streets: opposite
                stats["signals"] = stats.get("signals", 0) + 1
    stats.update(street_plates(cell, lo, hi, inside, furniture_row))
    stats.update(road_signs(cell, inside, lambda point: off_route(point, FURNITURE_REACH), furniture_row))
    stats.update(house_plates(cell, lo, hi, furniture_row, ground))
    stats.update(tensioners(cell, lo, hi, furniture_row))
    stats.update(tree_grates(cell, inside, lambda point: off_route(point, FURNITURE_REACH), iron_row))
    return rows, stats


def shell_walls(cell, height_of):
    """The cell's house walls as built (CB_<id>.fbx, the shells the game shows), cut level with a house-number plate:
    for every upright wall triangle that reaches 2 m above its own street, the cut (two points), the outward
    normal, and the facade grid's window pitch coordinate (UV "Facade" x, build_cell.facade_grid: the windows sit
    where frac(x) is near 0.5, so a whole x is the pier between two) at both points, and the grid's column count."""
    import build_far
    path = os.path.join(CELLS_DIR, cell["id"], f"CB_{cell['id']}.fbx")
    if not os.path.isfile(path):
        return None
    objects = next(n for n in build_far.fbx_nodes(path) if n[0] == "Objects")
    geometry = next(c for c in objects[2] if c[0] == "Geometry")
    vertices = build_far.child(geometry, "Vertices")[1][0].reshape(-1, 3)
    index = build_far.child(geometry, "PolygonVertexIndex")[1][0]
    index = np.where(index < 0, ~index, index).reshape(-1, 3)
    uv = {}
    for layer in geometry[2]:
        if layer[0] == "LayerElementUV":
            name = build_far.child(layer, "Name")[1][0]
            name = name.decode() if isinstance(name, bytes) else str(name)
            table = build_far.child(layer, "UV")[1][0].reshape(-1, 2)
            uv[name] = table[build_far.child(layer, "UVIndex")[1][0]].reshape(-1, 3, 2)
    if "Facade" not in uv or "FacadeSize" not in uv:
        return None
    corners = vertices[index]
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    size = np.linalg.norm(normal, axis=1)
    upright = (size > 1e-6) & (np.abs(normal[:, 2]) < 0.15 * np.maximum(size, 1e-9))
    cuts = []
    for t in np.where(upright)[0]:
        tri, x = corners[t], uv["Facade"][t, :, 0]
        if (x < -0.5).all():                       # a wall without a window grid
            x = np.full(3, np.nan)
        centre = tri[:, :2].mean(axis=0)
        level = height_of(centre) + 2.0
        low, high = tri[:, 2].min(), tri[:, 2].max()
        if not low < level < high:
            continue
        ends = []
        for i, j in ((0, 1), (1, 2), (2, 0)):
            zi, zj = tri[i, 2], tri[j, 2]
            if (zi - level) * (zj - level) < 0:
                f = (level - zi) / (zj - zi)
                ends.append((tri[i, :2] + (tri[j, :2] - tri[i, :2]) * f, x[i] + (x[j] - x[i]) * f))
        if len(ends) != 2:
            continue
        n = normal[t, :2] / max(np.hypot(*normal[t, :2]), 1e-9)
        columns = float(np.floor(uv["FacadeSize"][t, 0, 0]))
        cuts.append((ends[0][0], ends[1][0], n, ends[0][1], ends[1][1], columns))
    return cuts


PAVED_FOR_GRATES = ("befestigt.Trottoir", "befestigt.Strasse_Weg.Strasse", "befestigt.Verkehrsinsel",
                    "befestigt.Strasse_Weg.Velo_Fussweg", "befestigt.uebrige_befestigte")
GRATE_GAP = 1.7          # m between two grates' middles at least
GRATE_WALL = 1.0         # m, a grate's middle from a house at least


def tree_grates(cell, inside, clear, iron_row):
    """Cast-iron tree grates (kind 38, kit TreeGrate) round the cadastre's trees (the first rows of the cell's
    trees.json, where the trunks stand in the game) that stand in paved ground of the survey (pavement, street,
    traffic island, other paved ground): square to the nearest edge of that paved area."""
    import balconies
    path = os.path.join(CELLS_DIR, cell["id"], "trees.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        document = json.load(handle)
    trees = [np.array(row[:2], dtype=np.float64) for row in document.get("trees", [])[:int(document.get("cadastre", 0))]]
    trees = [t for t in trees if inside(t) and clear(t)]
    if not trees:
        return {}
    paved, houses = [], []
    for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=10.0):
        art = str((feature.get("properties") or {}).get("art_txt") or "")
        target = paved if art.startswith(PAVED_FOR_GRATES) else houses if art.startswith("Gebaeude") else None
        if target is None:
            continue
        geometry = feature.get("geometry") or {}
        polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
        for polygon in polygons:
            if polygon:
                target.append(np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0))
    if not paved:
        return {}
    boxes = np.array([[r[:, 0].min(), r[:, 1].min(), r[:, 0].max(), r[:, 1].max()] for r in paved])
    placed, stats = [], {}
    for tree in trees:
        if placed and min(np.hypot(*(p - tree)) for p in placed) < GRATE_GAP:
            continue
        near = np.where((boxes[:, 0] <= tree[0]) & (boxes[:, 2] >= tree[0]) & (boxes[:, 1] <= tree[1]) &
                        (boxes[:, 3] >= tree[1]))[0]
        ring = next((paved[i] for i in near if balconies._inside(tree, [paved[i]])), None)
        if ring is None:
            continue
        if any(balconies._inside(tree + offset, houses) for offset in
               ((GRATE_WALL, 0.0), (-GRATE_WALL, 0.0), (0.0, GRATE_WALL), (0.0, -GRATE_WALL))):
            continue
        p, q = ring[:-1], ring[1:]
        pq = q - p
        length2 = np.maximum((pq ** 2).sum(axis=1), 1e-9)
        t = np.clip(((tree - p) * pq).sum(axis=1) / length2, 0.0, 1.0)
        e = int(np.argmin(np.hypot(*(p + pq * t[:, None] - tree).T)))
        iron_row(38, tree, pq[e] / np.sqrt(length2[e]))      # tilted with the ground along the edge, as the gratings
        placed.append(tree)
        stats["tree_grates"] = stats.get("tree_grates", 0) + 1
    return stats


_TENSIONER_POINTS = None


def tensioners(cell, lo, hi, furniture_row):
    """The overhead line's spring tensioners (kind 37, kit Tensioner) where a contact wire is anchored at a mast: on
    the nearest mast within TENSIONER_MAST, turned along the nearest contact wire and pointing away from the mast
    along it (the layer's own orientierung has no documented reference)."""
    global _TENSIONER_POINTS
    if _TENSIONER_POINTS is None:
        _TENSIONER_POINTS = np.zeros((0, 2))
        if os.path.isfile(TENSIONERS):
            with open(TENSIONERS, encoding="utf-8") as handle:
                points = [p for f in json.load(handle).get("features", []) for p in _points(f)]
            if points:
                _TENSIONER_POINTS = np.array(points)
    here = _TENSIONER_POINTS[(_TENSIONER_POINTS[:, 0] >= lo[0]) & (_TENSIONER_POINTS[:, 0] < hi[0]) &
                             (_TENSIONER_POINTS[:, 1] >= lo[1]) & (_TENSIONER_POINTS[:, 1] < hi[1])]
    if not len(here):
        return {}
    masts = [p for f in cell_data.cell_features(cell, "fahrleitungen_mast", margin=10.0) for p in _points(f)]
    wires = [(p, q) for f in cell_data.cell_features(cell, "fahrleitungen_fahrdraht", margin=40.0)
             for line in _lines(f) for p, q in zip(line[:-1], line[1:]) if np.hypot(*(q - p)) > 0.05]
    if not masts or not wires:
        return {}
    masts = np.array(masts)
    a = np.array([w[0] for w in wires])
    b = np.array([w[1] for w in wires])
    ab = b - a
    length2 = (ab ** 2).sum(axis=1)
    stats, used = {}, {}
    for point in here:
        d = np.hypot(*(masts - point).T)
        if d.min() > TENSIONER_MAST:
            continue
        mast = masts[int(np.argmin(d))]
        t = np.clip(((mast - a) * ab).sum(axis=1) / length2, 0.0, 1.0)
        w = int(np.argmin(np.hypot(*(a + ab * t[:, None] - mast).T)))
        run = ab[w] / np.sqrt(length2[w])
        if np.hypot(*(b[w] - mast)) < np.hypot(*(a[w] - mast)):
            run = -run                                  # away from the mast, along the wire
        key = (round(float(mast[0]), 1), round(float(mast[1]), 1))
        if used.get(key, 0) == 1:
            run = -run                                  # a second one on the same mast: the wire from the other side
        elif used.get(key, 0) >= 2:
            continue
        used[key] = used.get(key, 0) + 1
        furniture_row(37, mast, math.atan2(run[1], run[0]), 0)
        stats["tensioners"] = stats.get("tensioners", 0) + 1
    return stats


def house_plates(cell, lo, hi, furniture_row, ground=None):
    """The small blue house-number plates (kind 36, value: the number's cell in T_Kit_HouseNumbers) beside the
    entrances: each built address of the city (house_numbers.py; its survey point lies at the entrance) on the nearest
    house wall within HOUSE_REACH, on its outside, PLATE_OUT off the wall."""
    import balconies
    import house_numbers
    if not os.path.isfile(house_numbers.SOURCE) or not os.path.isfile(house_numbers.OUT):
        return {}
    xy, labels = house_numbers.points()
    local = xy - (E0, N0)
    here = np.where((local[:, 0] >= lo[0]) & (local[:, 0] < hi[0]) & (local[:, 1] >= lo[1]) & (local[:, 1] < hi[1]))[0]
    if not len(here):
        return {}
    walls = []
    for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=HOUSE_REACH * 2.0):
        if not str((feature.get("properties") or {}).get("art_txt") or "").startswith("Gebaeude"):
            continue
        geometry = feature.get("geometry") or {}
        polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
        for polygon in polygons:
            if polygon:
                ring = np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0)
                for p, q in zip(ring[:-1], ring[1:]):
                    if np.hypot(*(q - p)) >= 0.8:
                        walls.append((p, q, ring))
    shell = shell_walls(cell, ground) if ground else None
    if not walls and not shell:
        return {}
    stats = {}
    # the building register's point of each address's building (qc_house_numbers.py: without it 8% of the plates
    # hung on the neighbouring house): the plate goes on a wall of the survey outline that holds it
    register, special = {}, set()
    for feature in cell_data.cell_features(cell, "gwr_stzh_gebaeude", margin=HOUSE_REACH * 4.0):
        props = feature.get("properties") or {}
        coordinates = (feature.get("geometry") or {}).get("coordinates")
        if props.get("egid") and coordinates and props.get("gstatlang") != "Abgebrochen":
            register[str(props["egid"])] = np.array(coordinates[:2], dtype=np.float64) - (E0, N0)
            if props.get("gkat") == 1080:
                special.add(str(props["egid"]))
    egids = house_numbers.buildings()
    all_rings = list({id(w[2]): w[2] for w in walls}.values())
    outlines = {}
    for i in here:
        house = register.get(egids[i])
        if house is not None:
            outlines[i] = next((r for r in all_rings if balconies._inside(house, [r])), None)
    # an address of a special structure (register category 1080: an underground garage, a transformer station, a
    # kiosk) that stands in no survey building gets no plate: it would hang on the neighbouring house
    keep = np.array([not (egids[i] in special and outlines.get(i) is None) for i in here], dtype=bool)
    stats["house_plates_special_skipped"] = int((~keep).sum())
    here = here[keep]
    if shell:
        # on the walls the game shows, level with the plate: beside the entrance, moved to the nearest pier so it
        # never sits on a window the wall material draws
        sa = np.array([c[0] for c in shell])
        sb = np.array([c[1] for c in shell])
        sab = sb - sa
        slen2 = np.maximum((sab ** 2).sum(axis=1), 1e-9)
        placed = set()
        rings = list({id(w[2]): w[2] for w in walls}.values())
        middles = (sa + sb) / 2.0
        for i in here:
            point = local[i]
            t = np.clip(((point - sa) * sab).sum(axis=1) / slen2, 0.0, 1.0)
            dist = np.hypot(*(sa + sab * t[:, None] - point).T)
            w = int(np.argmin(dist))
            if dist[w] > HOUSE_REACH:
                continue
            outline = outlines.get(i)
            if outline is not None and not balconies._inside(middles[w] - shell[w][2] * 0.6, [outline]):
                ok = [j for j in np.where(dist <= HOUSE_REACH)[0]
                      if balconies._inside(middles[j] - shell[j][2] * 0.6, [outline])]
                if not ok:
                    stats["house_plates_to_survey_walls"] = stats.get("house_plates_to_survey_walls", 0) + 1
                    continue                            # no shell of that house in reach: its survey walls below
                w = min(ok, key=lambda j: dist[j])
                stats["house_plates_moved_to_register_house"] = stats.get("house_plates_moved_to_register_house", 0) + 1
            _, _, n, x0, x1, columns = shell[w]
            reach = float(np.sqrt(slen2[w]))
            run = sab[w] / reach
            s_ = float(t[w]) * reach
            if np.isfinite(x0) and np.isfinite(x1) and abs(x1 - x0) > 1e-6 and columns >= 1:
                x = x0 + (x1 - x0) * s_ / reach
                pier = float(np.clip(np.round(x), 0.0, columns))
                s_ += (pier - x) * reach / (x1 - x0)
            s_ = min(max(s_, min(0.25, reach / 2.0)), max(reach - 0.25, reach / 2.0))
            on = sa[w] + run * s_
            key = (round(float(on[0]), 1), round(float(on[1]), 1))
            index = house_numbers.index_of(labels[i])
            if index and key not in placed:
                placed.add(key)
                furniture_row(36, on + n * PLATE_OUT, math.atan2(run[1], run[0]), index)
                stats["house_plates"] = stats.get("house_plates", 0) + 1
                stats["house_plates_on_shells"] = stats.get("house_plates_on_shells", 0) + 1
                if rings and balconies._inside(on + n * 0.4, rings) and not balconies._inside(on - n * 0.4, rings):
                    stats["house_plates_facing_in"] = stats.get("house_plates_facing_in", 0) + 1  # a check only
            here = here[here != i]
        if not walls or not len(here):
            return stats
    a = np.array([w[0] for w in walls])
    b = np.array([w[1] for w in walls])
    ab = b - a
    length2 = (ab ** 2).sum(axis=1)
    for i in here:
        point = local[i]
        t = np.clip(((point - a) * ab).sum(axis=1) / length2, 0.0, 1.0)
        foot = a + ab * t[:, None]
        dist = np.hypot(*(foot - point).T)
        w = int(np.argmin(dist))
        if dist[w] > HOUSE_REACH:
            continue
        outline = outlines.get(i)
        if outline is not None and walls[w][2] is not outline:
            ok = [j for j in np.where(dist <= HOUSE_REACH * 2.0)[0] if walls[j][2] is outline]
            if ok:
                w = min(ok, key=lambda j: dist[j])
        run = ab[w] / np.sqrt(length2[w])
        # keep the plate on the wall, 0.3 m in from its ends
        reach = float(np.sqrt(length2[w]))
        s_ = min(max(float((point - a[w]) @ run), min(0.3, reach / 2.0)), max(reach - 0.3, reach / 2.0))
        on = a[w] + run * s_
        out = np.array([-run[1], run[0]])
        if balconies._inside(on + out * 0.2, [walls[w][2]]):
            out = -out
        index = house_numbers.index_of(labels[i])
        if index:
            furniture_row(36, on + out * PLATE_OUT, math.atan2(run[1], run[0]), index)
            stats["house_plates"] = stats.get("house_plates", 0) + 1
    return stats


ZONE_FAST = ("T50", "T60", "T50 tagsüber, T30 nachts")
ZONE_30 = ("T30", "T30 tagsüber, Nachtfahrverbot")
DRIVEN = ZONE_FAST + ZONE_30 + ("T20",)


def road_signs(cell, inside, clear, furniture_row):
    """Street signs on their own posts (kinds 33 tall, 34 round, 35 square; value: front + 64 * back in T_Kit_SignFaces,
    build-sign-faces.py), where the city's data says the rules change:
      - zone 30 (2.59.1, its end 2.59.2 on the back) where a 30 street (view_geoserver_tempo_ist) leaves a 50/60 one;
        Begegnungszone (2.59.5 / 2.59.6) where a 20 street leaves a faster one;
      - no vehicles (2.01) where a street with a driving ban (Fahrverbot) leaves a driven one;
      - one-way (4.08) at the start of a one-way street of the route network (einbahn FT: along its drawing, TF:
        against it) and no entry (2.02) at its end, where the next piece of the street is not one-way too.
    Each stands SIGN_IN into the new street on the right of the traffic entering it, SIGN_SETBACK past the kerb (the
    survey's road ends), its front looking at that traffic."""
    import balconies
    import street_names
    stats = {}
    roads = []
    for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=30.0):
        if "Strasse" not in str((feature.get("properties") or {}).get("art_txt") or ""):
            continue
        geometry = feature.get("geometry") or {}
        polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
        for polygon in polygons:
            if polygon:
                ring = np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0)
                roads.append((ring, ring.min(axis=0), ring.max(axis=0)))
    if not roads:
        return stats

    def on_road(point):
        return any((rmin <= point).all() and (point <= rmax).all() and balconies._inside(point, [ring])
                   for ring, rmin, rmax in roads)

    placed = []

    def sign(kind, node, d, front, back):
        right = np.array([d[1], -d[0]])
        base = node + d * SIGN_IN
        if not on_road(base):
            return
        k = 0.0
        while k < 12.0 and on_road(base + right * (k + 0.25)):
            k += 0.25
        if k >= 12.0:
            return
        point = base + right * (k + SIGN_SETBACK)
        if not inside(point) or not clear(point) or any(np.hypot(*(point - q)) < 3.0 for q in placed):
            return
        placed.append(point)
        # B away from the road (right of the traffic): the kit's front then looks back along d, at the traffic
        furniture_row(kind, point, math.atan2(right[1], right[0]), front + 64 * back)
        stats["road_signs"] = stats.get("road_signs", 0) + 1

    def ends(line):
        out = []
        for end, toward in ((line[0], line[1]), (line[-1], line[-2])):
            d = toward - end
            if np.hypot(*d) >= 0.5:
                out.append((end, d / np.hypot(*d)))
        return out

    # zones and driving bans: at each node, the regimes of the tempo pieces that meet there
    nodes = {}
    for feature in cell_data.cell_features(cell, "view_geoserver_tempo_ist", margin=20.0):
        regime = str((feature.get("properties") or {}).get("temporegime") or "")
        for line in _lines(feature):
            if len(line) >= 2:
                for end, d in ends(line):
                    nodes.setdefault((int(round(end[0])), int(round(end[1]))), []).append((regime, end, d))
    for key, pieces in sorted(nodes.items()):
        regimes = {r for r, _, _ in pieces}
        for regime, end, d in pieces:
            if regime in ZONE_30 and regimes & set(ZONE_FAST):
                sign(33, end, d, 1, 2)
            elif regime == "T20" and regimes & set(ZONE_FAST + ZONE_30):
                sign(33, end, d, 3, 4)
            elif regime == "Fahrverbot" and regimes & set(DRIVEN):
                sign(34, end, d, 7, 15)
    # one-way streets
    ways, ends_at = [], {}
    for feature in cell_data.cell_features(cell, "tbl_routennetz", margin=20.0):
        props = feature.get("properties") or {}
        way = str(props.get("einbahn") or "").strip()
        if way not in ("FT", "TF") or not street_names.index_of(props.get("name")):
            continue
        for line in _lines(feature):
            if len(line) < 2:
                continue
            line = line if way == "FT" else line[::-1]
            ways.append((props.get("name"), line))
            for end in (line[0], line[-1]):
                key = (int(round(end[0])), int(round(end[1])))
                ends_at[key] = ends_at.get(key, 0) + 1
    for name, line in ways:
        start, finish = line[0], line[-1]
        if ends_at.get((int(round(start[0])), int(round(start[1]))), 0) == 1:
            d = line[1] - start
            if np.hypot(*d) >= 0.5:
                sign(35, start, d / np.hypot(*d), 5, 15)
        if ends_at.get((int(round(finish[0])), int(round(finish[1]))), 0) == 1:
            d = line[-2] - finish
            if np.hypot(*d) >= 0.5:
                sign(34, finish, d / np.hypot(*d), 6, 15)
    return stats


def street_plates(cell, lo, hi, inside, furniture_row):
    """The blue street-name plates (kind 30, value: the name's cell in T_Kit_StreetNames) on the corner houses: at each
    junction of the route network (tbl_routennetz) where streets of different names meet, for each street one plate on
    the nearest house wall that runs along it, PLATE_IN from the corner nearest the junction. A plate belongs to the
    cell it lies in; junctions up to PLATE_REACH outside the cell are looked at too, so neighbours agree."""
    import balconies
    import street_names
    stats = {}
    nodes = {}
    for feature in cell_data.cell_features(cell, "tbl_routennetz", margin=PLATE_REACH * 2.4):
        index = street_names.index_of((feature.get("properties") or {}).get("name"))
        if not index:
            continue
        for line in _lines(feature):
            if len(line) < 2:
                continue
            for end, toward in ((line[0], line[1]), (line[-1], line[-2])):
                d = toward - end
                if np.hypot(*d) < 0.5:
                    continue
                key = (int(round(end[0] * 2.0)), int(round(end[1] * 2.0)))
                nodes.setdefault(key, {}).setdefault(index, (end, d / np.hypot(*d)))
    junctions = [(key, streets) for key, streets in sorted(nodes.items()) if len(streets) >= 2
                 and lo[0] - PLATE_REACH <= key[0] / 2.0 < hi[0] + PLATE_REACH and lo[1] - PLATE_REACH <= key[1] / 2.0 < hi[1] + PLATE_REACH]
    if not junctions:
        return stats
    walls = []
    for feature in cell_data.cell_features(cell, "av_bo_boflaeche_a", margin=PLATE_REACH * 2.4):
        if not str((feature.get("properties") or {}).get("art_txt") or "").startswith("Gebaeude"):
            continue
        geometry = feature.get("geometry") or {}
        polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates") or []
        for polygon in polygons:
            if not polygon:
                continue
            ring = np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0)
            for p, q in zip(ring[:-1], ring[1:]):
                if np.hypot(*(q - p)) >= 2.0:
                    walls.append((p, q, ring))
    if not walls:
        return stats
    starts = np.array([w[0] for w in walls])
    ends = np.array([w[1] for w in walls])
    placed = []
    for key, streets in junctions:
        for index, (node, d) in sorted(streets.items()):
            near = np.where(np.minimum(np.hypot(*(starts - node).T), np.hypot(*(ends - node).T)) < PLATE_REACH)[0]
            best = None
            for w in near:
                p, q, ring = walls[w]
                t = (q - p) / np.hypot(*(q - p))
                if abs(float(t @ d)) < 0.85:
                    continue                    # not along this street
                sp, sq = float((p - node) @ d), float((q - node) @ d)
                corner, far = (p, q) if sp <= sq else (q, p)
                s = min(sp, sq)
                if not -3.0 <= s <= 18.0:
                    continue                    # the house's corner is not at the junction
                n = np.array([-d[1], d[0]])
                off = float((corner - node) @ n)
                if not 2.0 <= abs(off) <= 22.0:
                    continue                    # on the street, or too far from it
                run = (far - corner) / np.hypot(*(far - corner))
                point = corner + run * PLATE_IN
                out = np.array([-run[1], run[0]])
                if balconies._inside(point + out * 0.3, [ring]):
                    out = -out
                if float(out @ (node + d * float((point - node) @ d) - point)) <= 0.0:
                    continue                    # the wall looks away from the street
                score = float(np.hypot(*(corner - node)))
                if best is None or score < best[0]:
                    best = (score, point + out * PLATE_OUT, run)
            if best is None:
                continue
            _, point, run = best
            if any(i == index and np.hypot(*(point - q)) < PLATE_GAP for i, q in placed):
                continue
            placed.append((index, point))
            if inside(point):
                furniture_row(30, point, math.atan2(run[1], run[0]), index)
                stats["street_plates"] = stats.get("street_plates", 0) + 1
    return stats


_TRACK = None


def write_cell(cell, outputs=None):
    """Writes (or removes) the cell's tram.json -> stats; outputs: the build record's outputs, given the new size."""
    global _TRACK
    if _TRACK is None:
        _TRACK = route_track()
    rows, stats = tram_in(cell, _TRACK)
    path = os.path.join(CELLS_DIR, cell["id"], "tram.json")
    if rows:
        with open(path + ".part", "w", encoding="utf-8") as handle:
            json.dump({"source": "VBZ_Infrastruktur_OGD (Stadt Zürich, CC0), cell_tram.py", "tram": rows}, handle,
                      separators=(",", ":"))
        os.replace(path + ".part", path)
    elif os.path.isfile(path):
        os.remove(path)
    if outputs is not None:
        if rows:
            outputs["tram.json"] = {"bytes": os.path.getsize(path)}
        else:
            outputs.pop("tram.json", None)
    return stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cells", nargs="*")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    document = cell_data.load_cells()
    cells = document["cells"] if args.all else [c for c in document["cells"] if c["id"] in set(args.cells)]
    cells = [c for c in cells if os.path.isdir(os.path.join(CELLS_DIR, c["id"]))]
    cells.sort(key=lambda c: (math.floor(c["bounds"][1] / 1000), math.floor(c["bounds"][0] / 1000), c["id"]))
    started, totals = time.time(), {}
    for count, cell in enumerate(cells, 1):
        for key, value in write_cell(cell).items():
            totals[key] = totals.get(key, 0) + int(value)
        if count % 200 == 0 or count == len(cells):
            print(f"cell-tram: {count}/{len(cells)} cells, {totals}, {time.time() - started:.0f} s", flush=True)
    record_sizes([c["id"] for c in cells], "tram.json")


if __name__ == "__main__":
    main()
