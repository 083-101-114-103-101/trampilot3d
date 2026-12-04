"""Builds the street furniture file the game loads: everything is at its surveyed position.

    python build_street.py        (after build_city.py, which provides the terrain heights)

Sources (Stadt Zürich, CC0; downloaded by fetch_city.py):
    VBZ-Infrastruktur OGD   contact wire, span wires with heights, masts with heights, stop shelters
    Baumkataster            street and park trees: position, species, crown width, height class
    Öffentliche Beleuchtung street lights with orientation
Output:
    Content/Data/Street_EscherWyss_Limmatplatz.json   (local metres: east, north, up)
"""
import json
import math
import os
import re
import sys

import xml.etree.ElementTree as ElementTree

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from frame import E0, N0, Z0  # noqa: E402
import lv95  # noqa: E402
from geo_utils import Surface, load_features, polygons_of, rasterize_polygon  # noqa: E402

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
CITY_DIR = os.path.join(PROJECT, "RawData", "zurich", "city")
BUILD_DIR = os.path.join(PROJECT, "RawData", "zurich", "build")
ROUTE_FILE = os.path.join(PROJECT, "Content", "Data", "Route_EscherWyss_Limmatplatz.json")
OUT_FILE = os.path.join(PROJECT, "Content", "Data", "Street_EscherWyss_Limmatplatz.json")
OSM_FILE = os.path.join(PROJECT, "RawData", "osm", "section.osm")

WIRE_HEIGHT = 5.5        # contact wire above the rail where no height is recorded (VBZ standard is about 5.5 m)
CONIFERS = {"Pinus", "Picea", "Abies", "Taxus", "Thuja", "Cedrus", "Larix", "Chamaecyparis", "Juniperus",
            "Metasequoia", "Sequoiadendron", "Cupressus", "Tsuga", "Pseudotsuga"}


COLUMNAR = ("Fastigiat", "Italica", "Erecta", "Columnar", "Frans Fontaine", "Lucas", "Pyramidal")


def tree_kind(genus, name):
    """Which tree model: 0 round broadleaf, 1 conifer, 2 plane (broad dome), 3 lime (tall dense egg), 4 columnar,
    5 birch (slender, white bark), 6 small ornamental (Prunus, Malus, Koelreuteria ...), 7 maple (Acer), 8 horse
    chestnut (Aesculus), 9 hornbeam (Carpinus), 10 robinia and sophora (open crowns), 11 oak (Quercus)."""
    if any(word.lower() in name.lower() for word in COLUMNAR):
        return 4
    if genus in CONIFERS:
        return 1
    if genus == "Acer":
        return 7
    if genus == "Aesculus":
        return 8
    if genus == "Carpinus":
        return 9
    if genus in ("Robinia", "Sophora", "Styphnolobium", "Gleditsia"):
        return 10
    if genus == "Quercus":
        return 11
    if genus == "Platanus":
        return 2
    if genus in ("Tilia", "Fagus"):
        return 3
    if genus == "Betula":
        return 5
    if genus in ("Prunus", "Malus", "Pyrus", "Koelreuteria", "Crataegus", "Sorbus", "Cercis", "Magnolia", "Amelanchier"):
        return 6
    return 0


def number(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def lines_of(feature):
    geometry = feature.get("geometry") or {}
    if geometry.get("type") == "LineString":
        return [geometry["coordinates"]]
    if geometry.get("type") == "MultiLineString":
        return geometry["coordinates"]
    return []


def points_of(feature):
    geometry = feature.get("geometry") or {}
    if geometry.get("type") == "Point":
        return [geometry["coordinates"]]
    if geometry.get("type") == "MultiPoint":
        return geometry["coordinates"]
    return []


def main():
    with open(ROUTE_FILE, encoding="utf-8-sig") as handle:
        route = json.load(handle)
    track = np.vstack([np.array(t["points"])[:, :2] for t in route["tracks"]])
    terrain = Surface.load(os.path.join(BUILD_DIR, "ground.npz"))
    with open(os.path.join(BUILD_DIR, "city.json"), encoding="utf-8") as handle:
        ln02_to_local = json.load(handle)["frame"]["ln02_to_local"]

    def local(point):
        return float(point[0] - E0), float(point[1] - N0)

    def distance(x, y):
        return float(np.hypot(track[:, 0] - x, track[:, 1] - y).min())

    def ground(x, y):
        return float(terrain.sample(x, y))

    def height(ln02):
        return float(ln02) - Z0 + ln02_to_local

    # --- trees
    trees = []
    for feature in load_features(CITY_DIR, "baumkataster_baumstandorte"):
        for point in points_of(feature):
            x, y = local(point)
            if distance(x, y) > 170.0:
                continue
            properties = feature["properties"]
            crown = number(properties.get("kronendurchmesser"), 0.0) or 0.0
            # height class, e.g. "Höhe:10-20m, Breite:<10m"
            match = re.search(r"H\S*he:\s*(?:(\d+)-(\d+)|[<>]\s*(\d+))", str(properties.get("baumtyptext") or ""))
            if match and match.group(1):
                tall = (float(match.group(1)) + float(match.group(2))) / 2.0
            elif match:
                tall = float(match.group(3)) * (0.7 if "<" in match.group(0) else 1.15)
            else:
                tall = 9.0
            planted = number(properties.get("pflanzjahr"))
            if planted and planted > 2015:
                tall = min(tall, 3.0 + (2026 - planted) * 0.5)   # young trees have not reached their class yet
            if crown <= 0.5:
                crown = max(2.0, tall * 0.55)
            genus = str(properties.get("baumgattunglat") or "")
            trees.append([round(x, 2), round(y, 2), round(ground(x, y), 2), round(crown, 1), round(tall, 1),
                          tree_kind(genus, str(properties.get("baumnamelat") or ""))])

    # --- trees the cadastre does not know (private gardens, courtyards, railway land): from the LiDAR. Where the
    # surface model (swissSURFACE3D) stands 3-35 m above the bare earth (swissALTI3D) on ground the land survey
    # calls garden or wooded, each local top of that canopy is a tree, as tall as it stands and with a crown as
    # wide as its patch. Not within 4 m of a cadastre tree.
    dtm_path, dsm_path = (os.path.join(PROJECT, "RawData", "zurich", "terrain", name) for name in ("dtm.npz", "dsm.npz"))
    if os.path.isfile(dtm_path) and os.path.isfile(dsm_path):
        dtm, dsm = np.load(dtm_path), np.load(dsm_path)
        cell_in = float(dtm["cell"])
        step = 2                                          # work on a 1 m grid
        cell = cell_in * step
        canopy = (dsm["heights"] - dtm["heights"])[::step, ::step]       # row 0 north
        east0, north1 = float(dtm["e0"]), float(dtm["n1"])
        x_min, y_max = east0 - E0, north1 - N0
        rows, cols = canopy.shape
        # green ground (garden, lawn, woods) from the land survey, on the same grid (south-up for the rasteriser)
        green = np.zeros((rows, cols), dtype=bool)
        y_min = y_max - rows * cell
        for feature in load_features(CITY_DIR, "av_bo_boflaeche_a"):
            kind = str(feature["properties"].get("art_txt", ""))
            if kind.startswith(("humusiert", "bestockt")):
                for rings in polygons_of(feature):
                    rasterize_polygon(green, [np.asarray(r)[:, :2] - np.array([E0, N0]) for r in rings], x_min, y_min, cell)
        green = green[::-1]                               # to row 0 north
        tall = np.nan_to_num(canopy) * green
        tall[(tall < 3.0) | (tall > 35.0)] = 0.0
        # The cadastre gives heights only in classes (e.g. 10-20 m): measure each of its trees in the LiDAR
        # instead, the highest canopy point within half its crown, when the canopy there is plausibly that tree.
        measured = 0
        for tree in trees:
            col = int((tree[0] - x_min) / cell)
            row = int((y_max - tree[1]) / cell)
            reach = max(1, int(tree[3] / 2.0 / cell))
            if not (reach <= row < rows - reach and reach <= col < cols - reach):
                continue
            window = np.nan_to_num(canopy[row - reach:row + reach + 1, col - reach:col + reach + 1])
            top = float(window.max())
            if 2.5 < top < 40.0 and 0.4 * tree[4] < top < 2.2 * tree[4]:
                tree[4] = round(top, 1)
                # the crown: as wide as the canopy stands above half the height round the top
                wide = float((window > top * 0.5).sum()) * cell * cell
                tree[3] = round(float(np.clip(2.0 * math.sqrt(wide / math.pi), 2.0, max(4.0, tree[3] * 1.6))), 1)
                measured += 1
        print(f"build-street: {measured} of the cadastre's {len(trees)} trees measured in the LiDAR (height and crown)")
        known = np.array([[t[0], t[1]] for t in trees]) if trees else np.zeros((0, 2))
        known_kinds = np.array([t[5] for t in trees], dtype=np.int64) if trees else np.zeros(0, dtype=np.int64)

        def neighbourhood_kind(x, y, height):
            """A tree the LiDAR found has no genus: it takes one of the nearest 15 cadastre trees' (a garden is
            planted much like its street), chosen by a hash of its position; small ornamentals and columnar
            cultivars only for small trees, conifers kept as they are common in gardens."""
            if len(known) == 0:
                return 0
            nearest = np.argsort(np.hypot(known[:, 0] - x, known[:, 1] - y))[:15]
            kinds = [int(k) for k in known_kinds[nearest] if height < 12.0 or int(k) not in (4, 6)]
            if not kinds:
                return 0
            pick = (int(abs(x) * 100) * 73856093 ^ int(abs(y) * 100) * 19349663) % len(kinds)
            return kinds[pick]
        found = 0
        radius = 4                                         # a top must be the highest point within 4 m
        padded = np.pad(tall, radius)
        peak = np.ones_like(tall, dtype=bool)
        for dr in range(-radius, radius + 1):
            for dc in range(-radius, radius + 1):
                if dr or dc:
                    peak &= tall >= padded[radius + dr:radius + dr + rows, radius + dc:radius + dc + cols]
        for row, col in zip(*np.nonzero(peak & (tall > 0.0))):
            x, y = x_min + (col + 0.5) * cell, y_max - (row + 0.5) * cell
            if distance(x, y) > 170.0:
                continue
            if len(known) and float(np.hypot(known[:, 0] - x, known[:, 1] - y).min()) < 4.0:
                continue
            top_height = float(tall[row, col])
            patch = tall[max(0, row - 7):row + 8, max(0, col - 7):col + 8]
            crown = float(np.clip(2.0 * math.sqrt((patch > top_height * 0.5).sum() * cell * cell / math.pi), 2.5, 14.0))
            trees.append([round(x, 2), round(y, 2), round(ground(x, y), 2), round(crown, 1), round(top_height, 1),
                          neighbourhood_kind(x, y, top_height)])
            found += 1
        print(f"build-street: {found} trees from the LiDAR canopy (gardens, courtyards) besides the cadastre's")
        # Hedges and shrubs: low canopy (0.8-3 m) on the same green ground, one bush every 2.5 m where there is
        # some (a 5 x 5 cell block counts when a third of it is low canopy), not under a tree.
        low = np.nan_to_num(canopy) * green
        low = ((low > 0.8) & (low < 3.0))
        block = 5
        bushes = 0
        known = np.array([[t[0], t[1]] for t in trees])
        for row in range(0, rows - block, block):
            for col in range(0, cols - block, block):
                patch = low[row:row + block, col:col + block]
                if patch.mean() < 0.34:
                    continue
                x, y = x_min + (col + block / 2) * cell, y_max - (row + block / 2) * cell
                if distance(x, y) > 170.0 or float(np.hypot(known[:, 0] - x, known[:, 1] - y).min()) < 3.0:
                    continue
                bush = float(np.nanmedian(np.where(patch, np.nan_to_num(canopy[row:row + block, col:col + block]), np.nan)))
                trees.append([round(x, 2), round(y, 2), round(ground(x, y), 2), round(max(1.5, bush * 1.3), 1), round(bush, 1), 6])
                bushes += 1
        print(f"build-street: {bushes} bushes and hedge pieces from the low LiDAR canopy")

    # --- the railway embankment north of the viaduct is overgrown with shrubs and young trees (Street View at
    # Limmatstrasse 231, looked at only): a staggered row on each slope along the OpenStreetMap embankment ways
    if os.path.isfile(OSM_FILE):
        nodes, banks = {}, []
        for _, element in ElementTree.iterparse(OSM_FILE, events=("end",)):
            if element.tag == "node":
                nodes[element.get("id")] = (float(element.get("lon")), float(element.get("lat")))
            elif element.tag == "way":
                tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
                if tags.get("embankment") == "yes" and tags.get("railway"):
                    banks.append([n.get("ref") for n in element.findall("nd")])
                element.clear()
        planted = 0
        for refs in banks:
            pts = [nodes[r] for r in refs if r in nodes]
            if len(pts) < 2:
                continue
            lon, lat = zip(*pts)
            east, north, _ = lv95.wgs84_to_lv95(np.array(lon), np.array(lat))
            line = np.column_stack([east - E0, north - N0])
            for a, b in zip(line[:-1], line[1:]):
                length = float(np.linalg.norm(b - a))
                if length < 0.5 or distance(*((a + b) / 2)) > 170.0:
                    continue
                along = (b - a) / length
                side = np.array([-along[1], along[0]])
                for k in range(int(length / 3.5)):
                    for sign in (-1, 1):
                        seed = hash((round(a[0] + k), sign)) % 1000
                        q = a + along * (k * 3.5 + (seed % 7) * 0.3) + side * sign * (5.5 + (seed % 5) * 0.5)
                        tall = 3.5 + (seed % 40) / 10.0
                        trees.append([round(float(q[0]), 2), round(float(q[1]), 2), round(ground(*q), 2), round(tall * 0.8, 1), round(tall, 1), 0])
                        planted += 1
        print(f"build-street: {planted} shrubs on the railway embankments")

    # --- street lights (those on a bridge deck stand on the deck, not on the street under it)
    decks = []
    bridges_file = os.path.join(BUILD_DIR, "bridges.json")
    if os.path.isfile(bridges_file):
        with open(bridges_file, encoding="utf-8") as handle:
            decks = [(np.array(d["ring"]), np.array(d["top"])) for d in json.load(handle)["decks"]]

    def on_deck(x, y):
        for ring, top in decks:
            rx, ry = ring[:, 0], ring[:, 1]
            rx1, ry1 = np.roll(rx, -1), np.roll(ry, -1)
            crossing = ((ry <= y) != (ry1 <= y)) & (x < rx + (y - ry) * (rx1 - rx) / np.where(ry1 == ry, 1e-9, ry1 - ry))
            if crossing.sum() % 2:
                d = np.hypot(rx - x, ry - y)
                near = np.argsort(d)[:3]
                return float(np.average(top[near], weights=1.0 / np.maximum(d[near], 1.0)))
        return None

    lamps = []
    lamp_seen = set()      # the lighting register repeats some luminaires (same point, same direction, up to 5 times)
    for feature in load_features(CITY_DIR, "ewz_brennstelle_p"):
        for point in points_of(feature):
            x, y = local(point)
            key = (round(x, 1), round(y, 1), round(number(feature["properties"].get("orientierung"), 0.0)))
            if key in lamp_seen:
                continue
            lamp_seen.add(key)
            if distance(x, y) <= 110.0:
                deck = on_deck(x, y)
                if deck is not None and distance(x, y) < 6.5:
                    # over the tram tracks under a bridge the lamps hang from the deck's underside: the game hangs
                    # a lamp this close to the track 7.6 m above its point, so that point goes 7.6 m below the underside
                    deck = deck - 1.9 - 0.3 - 7.6
                lamps.append([round(x, 2), round(y, 2), round(deck if deck is not None else ground(x, y), 2),
                              round(number(feature["properties"].get("orientierung"), 0.0), 1)])

    # --- overhead line
    masts = []
    for feature in load_features(CITY_DIR, "fahrleitungen_mast"):
        properties = feature["properties"]
        for point in points_of(feature):
            x, y = local(point)
            if distance(x, y) > 60.0:
                continue
            base = ground(x, y)
            top = number(properties.get("hoehemastok"))
            length = number(properties.get("gesamtlaenge"))
            tall = height(top) - base if top else (length - 1.5 if length else 8.0)   # part of the length is in the ground
            masts.append([round(x, 2), round(y, 2), round(base, 2), round(float(np.clip(tall, 5.0, 14.0)), 2)])

    wires = []
    for feature in load_features(CITY_DIR, "fahrleitungen_fahrdraht"):
        for line in lines_of(feature):
            points = [local(p) for p in line]
            if min(distance(x, y) for x, y in points) > 40.0:
                continue
            wires.append([[round(x, 2), round(y, 2), round(ground(x, y) + WIRE_HEIGHT, 2)] for x, y in points])

    spans = []
    for feature in load_features(CITY_DIR, "fahrleitungen_tragwerk_linie"):
        properties = feature["properties"]
        start, end = number(properties.get("hoeheanfang")), number(properties.get("hoeheende"))
        for line in lines_of(feature):
            points = [local(p) for p in line]
            if len(points) < 2 or min(distance(x, y) for x, y in points) > 40.0:
                continue
            z0 = height(start) if start and start > 300.0 else ground(*points[0]) + 6.3
            z1 = height(end) if end and end > 300.0 else ground(*points[-1]) + 6.3
            # keep spans that the recorded heights place sensibly above the street
            if not (4.0 < z0 - ground(*points[0]) < 16.0 and 4.0 < z1 - ground(*points[-1]) < 16.0):
                z0, z1 = ground(*points[0]) + 6.3, ground(*points[-1]) + 6.3
            spans.append([[round(points[0][0], 2), round(points[0][1], 2), round(z0, 2)],
                          [round(points[-1][0], 2), round(points[-1][1], 2), round(z1, 2)]])

    # --- stop shelters: outline -> centre, length, width, direction
    shelters = []
    for feature in load_features(CITY_DIR, "haltestellen_wartehalle"):
        outline = np.array([local(p) for line in lines_of(feature) for p in line])
        if len(outline) < 3:
            continue
        centre = outline.mean(axis=0)
        if distance(*centre) > 35.0:
            continue
        # principal axis of the outline
        _, _, axes = np.linalg.svd(outline - centre)
        along = axes[0]
        across = np.array([-along[1], along[0]])
        length = float(np.ptp((outline - centre) @ along))
        width = float(np.ptp((outline - centre) @ across))
        if length < 1.5:
            continue
        shelters.append([round(float(centre[0]), 2), round(float(centre[1]), 2), round(ground(*centre), 2),
                         round(length, 2), round(max(width, 1.2), 2),
                         round(math.degrees(math.atan2(along[1], along[0])), 1)])

    # --- what stands at the stops, where VBZ surveyed it: benches, litter bins, poster cases, ticket machines and
    # the displays with the next departures. "orientierung" is a compass bearing (0 = north, clockwise); the
    # game wants the direction as an angle from east, counter-clockwise, like the shelters.
    def surveyed(layer, reach=45.0):
        for feature in load_features(CITY_DIR, layer):
            geometry = feature.get("geometry") or {}
            coordinates = geometry.get("coordinates") or []
            properties = feature["properties"]
            if geometry.get("type") in ("Polygon", "MultiPolygon"):
                ring = np.array([local(q) for q in (polygons_of(feature) or [[[]]])[0][0]])
                if len(ring) < 3:
                    continue
                x, y = ring[:-1].mean(axis=0)
                edges = np.diff(ring, axis=0)
                longest = edges[np.linalg.norm(edges, axis=1).argmax()]
                direction = math.degrees(math.atan2(longest[1], longest[0]))
            else:
                while coordinates and isinstance(coordinates[0], (list, tuple)):
                    coordinates = coordinates[0]
                if len(coordinates) < 2:
                    continue
                x, y = local(coordinates)
                direction = 90.0 - (number(properties.get("orientierung"), 0.0) or 0.0)
            if distance(x, y) <= reach:
                yield round(x, 2), round(y, 2), round(ground(x, y), 2), round(direction % 360.0, 1), str(properties.get("typ") or "")

    furniture = {
        # benches: east, north, up, direction, length in metres
        "seats": [[x, y, z, d, 2.4 if "lang" in kind else 1.3 if "kurz" in kind else 1.8] for x, y, z, d, kind in surveyed("haltestellen_sitzgelegenheit")],
        "bins": [[x, y, z, d] for x, y, z, d, _ in surveyed("haltestellen_papierkorb")],
        "posters": [[x, y, z, d] for x, y, z, d, _ in surveyed("haltestellen_plakatstelle")],
        "tickets": [[x, y, z, d] for x, y, z, d, _ in surveyed("haltestellen_ticketautomat")],
        # displays: the last number is 1 if it hangs under the shelter's roof, 0 if it stands on its own post
        "displays": [[x, y, z, d, 1 if "Decke" in kind else 0] for x, y, z, d, kind in surveyed("haltestellen_dfi_anzeiger")],
    }

    # --- public fountains of the water supply (layer wvz_brunnen): the shape from what is known of each design,
    # the stone from the trough material. Fountains in courtyards and private ones are left out.
    fountains = []
    known_shapes = {"253": 0, "1275": 1, "1276": 1}     # Limmatplatz: granite bowl; Escher-Wyss-Platz: stone pots
    for feature in load_features(CITY_DIR, "wvz_brunnen"):
        properties = feature["properties"]
        place = f"{properties.get('ortsbezeichnung') or ''} {properties.get('brunnenart') or ''}"
        if "Hof" in place or "privat" in place or properties.get("abgestellt") == "ja" and "Bau" in str(properties.get("grund_abstellung")):
            continue
        for point in points_of(feature):
            x, y = local(point)
            if distance(x, y) > 120.0:
                continue
            material = str(properties.get("material_trog") or "").lower()
            number_text = str(properties.get("brunnennummer") or "")
            if "notwasser" in place.lower() or "bronze" in material or "metall" in material:
                shape, stone = 2, 2                       # the bronze emergency-water fountain (Alf Aebersold, 1980)
            else:
                shape = known_shapes.get(number_text, 3)  # otherwise a trough with a column
                stone = 0 if any(k in material for k in ("granit", "gneis", "basalt")) else 1
            fountains.append([round(x, 2), round(y, 2), round(ground(x, y), 2), 0.0, shape, stone])

    # --- drain gratings in the gutter along the kerbs, every 20 to 25 m, and manhole covers out in the road
    gratings, manholes = [], []
    pavement_file = os.path.join(PROJECT, "Content", "Data", "Pavement_EscherWyss_Limmatplatz.json")
    if os.path.isfile(pavement_file):
        with open(pavement_file, encoding="utf-8-sig") as handle:
            edges = [e for e in json.load(handle)["edges"] if e[8]]
        run, next_grating, next_manhole = 0.0, 8.0, 30.0
        for e in edges:
            a, b, out = np.array(e[0:2]), np.array(e[3:5]), np.array(e[6:8])
            length = float(np.linalg.norm(b - a))
            if length < 0.05:
                continue
            middle = (a + b) / 2
            if distance(*middle) > 110.0:
                continue
            along = (b - a) / length
            direction = round(math.degrees(math.atan2(along[1], along[0])) % 360.0, 1)
            for k in range(int(length / 0.5) + 1):
                run += 0.5
                p = a + along * min(k * 0.5, length)
                if run >= next_grating:
                    q = p + out * 0.30                    # in the gutter, just off the kerb
                    gratings.append([round(float(q[0]), 2), round(float(q[1]), 2), round(ground(*q), 2), direction])
                    next_grating = run + 20.0 + (hash((round(q[0]), round(q[1]))) % 50) / 10.0
                if run >= next_manhole:
                    q = p + out * 2.6
                    if distance(*q) > 1.4:                # not in the tram's track bed
                        manholes.append([round(float(q[0]), 2), round(float(q[1]), 2), round(ground(*q), 2), direction])
                    next_manhole = run + 38.0 + (hash((round(q[1]), round(q[0]))) % 140) / 10.0

    # --- street name signs: the blue Zurich plates with white letters at the corners of junctions, one post per
    # junction of differently named streets near the route, a plate for each street, turned along it
    street_signs = []
    if os.path.isfile(OSM_FILE):
        nodes, named = {}, []
        for _, element in ElementTree.iterparse(OSM_FILE, events=("end",)):
            if element.tag == "node":
                nodes[element.get("id")] = (float(element.get("lon")), float(element.get("lat")))
            elif element.tag == "way":
                tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
                if tags.get("name") and tags.get("highway") in ("primary", "secondary", "tertiary", "residential", "unclassified", "living_street", "pedestrian"):
                    named.append((tags["name"], [n.get("ref") for n in element.findall("nd")]))
                element.clear()
        at_node = {}
        for name, refs in named:
            for index, ref in enumerate(refs):
                at_node.setdefault(ref, []).append((name, refs, index))
        done = []
        for ref, ways in at_node.items():
            names = sorted({w[0] for w in ways})
            if len(names) < 2 or ref not in nodes:
                continue
            east, north, _ = lv95.wgs84_to_lv95(np.array([nodes[ref][0]]), np.array([nodes[ref][1]]))
            j = np.array([east[0] - E0, north[0] - N0])
            if distance(*j) > 120.0 or any(np.linalg.norm(j - d) < 25.0 for d in done):
                continue
            arms = {}
            for name, refs, index in ways:
                other = refs[index + 1] if index + 1 < len(refs) else refs[index - 1]
                if other not in nodes:
                    continue
                oe, on, _ = lv95.wgs84_to_lv95(np.array([nodes[other][0]]), np.array([nodes[other][1]]))
                d = np.array([oe[0] - E0, on[0] - N0]) - j
                if np.linalg.norm(d) > 0.5 and name not in arms:
                    arms[name] = d / np.linalg.norm(d)
            if len(arms) < 2:
                continue
            (name_a, a), (name_b, b) = list(arms.items())[:2]
            corner = a + b
            corner = corner / np.linalg.norm(corner) if np.linalg.norm(corner) > 0.1 else np.array([-a[1], a[0]])
            q = j + corner * 8.0
            if distance(*q) < 3.0:
                continue
            done.append(j)
            for name, d in ((name_a, a), (name_b, b)):
                street_signs.append([round(float(q[0]), 2), round(float(q[1]), 2), round(ground(*q), 2),
                                     round(math.degrees(math.atan2(d[1], d[0])) % 360.0, 1), name])
        print(f"build-street: {len(street_signs)} street name plates at {len(done)} junctions")

    # --- house numbers: the blue enamel plates with white digits beside the house doors (numbers from the
    # OpenStreetMap addresses, doors from the facade description)
    house_numbers = []
    facade_file = os.path.join(PROJECT, "Content", "Data", "Facades_EscherWyss_Limmatplatz.json")
    building_file = os.path.join(PROJECT, "Content", "Data", "Buildings_EscherWyss_Limmatplatz.json")
    if os.path.isfile(facade_file) and os.path.isfile(building_file):
        with open(building_file, encoding="utf-8") as handle:
            addresses = {k: v.get("address", "") for k, v in json.load(handle)["buildings"].items()}
        with open(facade_file, encoding="utf-8-sig") as handle:
            facade_buildings = json.load(handle)["buildings"]
        for building in facade_buildings:
            match = re.search(r"(\d+[a-z]?)$", addresses.get(building["id"], "") or "")
            if not match:
                continue
            best = None
            for facade in building["facades"]:
                if not facade.get("street"):
                    continue
                for rule in facade["rules"]:
                    if rule["component"] != "door" or not rule.get("columns"):
                        continue
                    u = min(rule["columns"], key=lambda c: abs(c - facade["length"] / 2))
                    if best is None or abs(u - facade["length"] / 2) < best[0]:
                        best = (abs(u - facade["length"] / 2), facade, u, rule["rows"][0])
            if best is None:
                continue
            _, facade, u, v = best
            origin, along, normal = np.array(facade["origin"]), np.array(facade["direction"]), np.array(facade["normal"])
            q = origin[:2] + along * (u + 0.95) + normal * 0.04
            house_numbers.append([round(float(q[0]), 2), round(float(q[1]), 2), round(float(origin[2] + v + 2.2), 2),
                                  round(math.degrees(math.atan2(normal[1], normal[0])) % 360.0, 1), match.group(1)])
        print(f"build-street: {len(house_numbers)} house number plates")

    # --- shop names on the fascia over the shop windows: the shops and restaurants OpenStreetMap lists, each put on
    # the nearest street front that has shop windows, in plain letters (no logos)
    shop_signs = []
    if os.path.isfile(OSM_FILE) and os.path.isfile(facade_file):
        shops = []
        for _, element in ElementTree.iterparse(OSM_FILE, events=("end",)):
            if element.tag == "node":
                tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
                if tags.get("name") and (tags.get("shop") or tags.get("amenity") in ("restaurant", "cafe", "bar", "pub", "fast_food", "pharmacy", "bank")):
                    shops.append((float(element.get("lon")), float(element.get("lat")), tags["name"]))
                element.clear()
            elif element.tag == "way":
                element.clear()
        fronts = []
        for building in facade_buildings:
            for facade in building["facades"]:
                bands = [r for r in facade["rules"] if r["component"] == "band" and r.get("span")]
                if facade.get("street") and any(r["component"] == "shopfront" for r in facade["rules"]) and bands:
                    fronts.append((np.array(facade["origin"]), np.array(facade["direction"]), np.array(facade["normal"]),
                                   facade["length"], bands[0]["rows"][0] + bands[0]["size"][1] / 2))
        used = []
        for lon, lat, name in shops:
            east, north, _ = lv95.wgs84_to_lv95(np.array([lon]), np.array([lat]))
            q = np.array([east[0] - E0, north[0] - N0])
            if distance(*q) > 120.0:
                continue
            best = None
            for origin, along, normal, length, row in fronts:
                u = float(np.clip((q - origin[:2]) @ along, 1.5, length - 1.5))
                point = origin[:2] + along * u
                gap = float(np.linalg.norm(q - point))
                if gap < 14.0 and (best is None or gap < best[0]):
                    best = (gap, point, normal, origin[2] + row)
            if best is None or any(np.linalg.norm(best[1] - p) < 4.0 for p in used):
                continue
            used.append(best[1])
            point = best[1] + best[2] * 0.08
            shop_signs.append([round(float(point[0]), 2), round(float(point[1]), 2), round(float(best[3]), 2),
                               round(math.degrees(math.atan2(best[2][1], best[2][0])) % 360.0, 1), name[:28]])
        print(f"build-street: {len(shop_signs)} shop names on the fascias")

    # --- parked bicycles: OpenStreetMap's bicycle parkings near the route, a row of bikes side by side (about
    # two thirds of the stated capacity), turned across the row
    bicycles = []
    if os.path.isfile(OSM_FILE):
        for _, element in ElementTree.iterparse(OSM_FILE, events=("end",)):
            if element.tag == "node":
                tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
                if tags.get("amenity") == "bicycle_parking":
                    east, north, _ = lv95.wgs84_to_lv95(np.array([float(element.get("lon"))]), np.array([float(element.get("lat"))]))
                    q = np.array([east[0] - E0, north[0] - N0])
                    if distance(*q) < 110.0:
                        capacity = int(number(tags.get("capacity"), 8) or 8)
                        # the row runs along the nearest street: along the track as a stand-in
                        j = int(np.hypot(track[:, 0] - q[0], track[:, 1] - q[1]).argmin())
                        k = min(j + 1, len(track) - 1)
                        along = track[k] - track[max(j - 1, 0)]
                        along = along / max(np.linalg.norm(along), 1e-6)
                        count = max(2, min(20, int(capacity * 0.65)))
                        seed = hash((round(q[0]), round(q[1]))) % 997
                        for b in range(count):
                            if (seed + b * 7) % 5 == 0:
                                continue              # a gap here and there
                            p = q + along * (b - count / 2) * 0.62
                            heading = math.degrees(math.atan2(along[1], along[0])) + 90.0 + ((seed + b) % 2) * 180.0
                            bicycles.append([round(float(p[0]), 2), round(float(p[1]), 2), round(ground(*p), 2), round(heading % 360.0, 1)])
                element.clear()
            elif element.tag == "way":
                element.clear()
        print(f"build-street: {len(bicycles)} parked bicycles")

    # --- zebra crossings: where OpenStreetMap has a marked crossing, as wide as the carriageway of the land survey
    crossings = []
    if os.path.isfile(OSM_FILE):
        cell = 0.25
        low = track.min(axis=0) - 160.0
        size = np.ceil((track.max(axis=0) + 160.0 - low) / cell).astype(int)
        carriageway = np.zeros((int(size[1]), int(size[0])), dtype=bool)
        origin = np.array([E0, N0])
        for feature in load_features(CITY_DIR, "av_bo_boflaeche_a"):
            if str(feature["properties"].get("art_txt", "")).startswith(("befestigt.Strasse_Weg.Strasse", "befestigt.Bahn")):
                for rings in polygons_of(feature):
                    rasterize_polygon(carriageway, [np.asarray(r)[:, :2] - origin for r in rings], low[0], low[1], cell)

        def on_road(point):
            column, row = int((point[0] - low[0]) / cell), int((point[1] - low[1]) / cell)
            return 0 <= row < carriageway.shape[0] and 0 <= column < carriageway.shape[1] and carriageway[row, column]

        nodes, marked, ways = {}, set(), []
        for _, element in ElementTree.iterparse(OSM_FILE, events=("end",)):
            if element.tag == "node":
                nodes[element.get("id")] = (float(element.get("lon")), float(element.get("lat")))
                tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
                if tags.get("highway") == "crossing" and (tags.get("crossing:markings") == "zebra" or tags.get("crossing") in ("zebra", "marked")):
                    marked.add(element.get("id"))
                element.clear()
            elif element.tag == "way":
                tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
                if tags.get("highway") in ("primary", "secondary", "tertiary", "residential", "unclassified", "living_street", "service"):
                    ways.append([n.get("ref") for n in element.findall("nd")])
                element.clear()
        done = set()
        for refs in ways:
            for index, ref in enumerate(refs):
                if ref not in marked or ref in done or len(refs) < 2:
                    continue
                a, b = refs[max(0, index - 1)], refs[min(len(refs) - 1, index + 1)]
                lon, lat = zip(nodes[ref], nodes[a], nodes[b])
                east, north, _ = lv95.wgs84_to_lv95(np.array(lon), np.array(lat))
                points = np.column_stack([east - E0, north - N0])
                along = points[2] - points[1]
                if np.linalg.norm(along) < 0.5 or distance(*points[0]) > 130.0:
                    continue
                along /= np.linalg.norm(along)
                across = np.array([-along[1], along[0]])
                reach = []
                for sign in (-1.0, 1.0):
                    step = 0.0
                    while step < 14.0 and on_road(points[0] + across * sign * (step + 0.25)):
                        step += 0.25
                    reach.append(step)
                if reach[0] + reach[1] < 2.5:
                    continue        # not on a carriageway of the survey
                done.add(ref)
                crossings.append([round(float(points[0][0]), 2), round(float(points[0][1]), 2), round(ground(*points[0]), 2),
                                  round(math.degrees(math.atan2(along[1], along[0])), 1), round(reach[0], 2), round(reach[1], 2)])

    document = {
        "version": 1,
        "attribution": "Stadt Zürich: VBZ-Infrastruktur OGD, Baumkataster, Öffentliche Beleuchtung (CC0)",
        "trees": trees, "lamps": lamps, "masts": masts, "wires": wires, "spans": spans, "shelters": shelters,
        # zebra crossings: east, north, up, direction of the street (degrees, 0 = east), carriageway to the right and left
        "crossings": crossings,
        "furniture": furniture,
        # fountains: east, north, up, direction (0 = face the track), shape (0 granite bowl on a foot, 1 stone pot,
        # 2 bronze emergency fountain, 3 trough with a column), stone (0 granite or gneiss, 1 light stone, 2 bronze)
        "fountains": fountains,
        # cast iron in the road: east, north, up, direction along the kerb (degrees from east)
        "gratings": gratings,
        # street name plates: east, north, up of the post, direction of the street (degrees from east), name
        "street_signs": street_signs,
        # house numbers: east, north, up, direction the wall faces (degrees from east), number
        "house_numbers": house_numbers,
        # shop names on the fascia: east, north, up (middle of the fascia), direction the wall faces, name
        "shop_signs": shop_signs,
        # parked bicycles: east, north, up, direction (degrees from east)
        "bicycles": bicycles,
        "manholes": manholes,
    }
    with open(OUT_FILE, "w", encoding="utf-8-sig") as handle:
        json.dump(document, handle, ensure_ascii=False, separators=(",", ":"))
    print(f"build-street: {len(trees)} trees, {len(lamps)} street lights, {len(masts)} masts, {len(wires)} contact wires, "
          f"{len(spans)} span wires, {len(shelters)} shelters, {len(crossings)} zebra crossings, "
          f"{sum(len(v) for v in furniture.values())} pieces of stop furniture, {len(fountains)} fountains, {len(gratings)} gratings, {len(manholes)} manholes -> {OUT_FILE} ({os.path.getsize(OUT_FILE) / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
