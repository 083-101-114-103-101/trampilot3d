"""Buildings the city's LoD2 roof model does not know yet, and buildings it still shows though they are gone.

Stadt Zürich's roof model (bauten_dachmodell_3d) is older than the land survey and the building register. Found
by a like-for-like check at Stampfenbachstrasse 48: a cantonal office block of eight floors, finished in
December 2025, is in the survey and in the register, the roof model has nothing there, and the game showed the
bare ground. The survey (Amtliche Vermessung, av_bo_boflaeche_a, dated 2026) is the arbiter:

  * fresh:      a survey building polygon (art_txt "Gebaeude...") of 12 m2 or more with less than a quarter of
                its area under LoD2 roofs. It is built as a block with a flat roof on the polygon (holes kept):
                height = floors of the register (gastw) x 3.1 m + 0.6 m, at least 3 m; an outbuilding without
                floors on record is 3 m high. Where swisstopo's swissBUILDINGS3D has a finished building on the
                polygon, the cells take its shape instead (a real roof); the route build keeps the block, whose
                whole walls can carry windows (the swisstopo model is a triangle mesh). Id "s<egid>", or "s<survey objid>" without an EGID or
                where several polygons carry the same EGID.
  * demolished: a LoD2 building whose register entry has a year of demolition (gabbj) and under whose footprint
                the survey shows a building on less than half. A replaced house often keeps its footprint and
                its EGID's successor: then the survey still shows a building and the LoD2 shape stays.

Used by the route build (build_facades.py, with the layers of RawData/zurich/city) and by the cells
(build_cell.py reads RawData/zurich/fresh/index.json, written here for the whole city from the fetch blocks):

    python fresh_buildings.py             # the whole city from the blocks -> RawData/zurich/fresh/
    python fresh_buildings.py --route     # only say what the route's layers give (nothing written)
    python fresh_buildings.py --no-b3d    # do not look into the swissBUILDINGS3D tiles (5 minutes)

numpy and the standard library only (Blender's Python).
"""
import argparse
import hashlib
import json
import math
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from frame import E0, N0, Z0  # noqa: E402
from geo_utils import polygons_of, rasterize_polygon  # noqa: E402

RAW_DIR = os.path.normpath(os.path.join(HERE, "..", "..", "RawData", "zurich"))
OUT_DIR = os.path.join(RAW_DIR, "fresh")
INDEX = os.path.join(OUT_DIR, "index.json")
B3D_FILE = os.path.join(OUT_DIR, "swissbuildings3d.json")
B3D_TILES = os.path.join(RAW_DIR, "buildings3d", "tiles")

ROOFS, SURVEY, REGISTER = "bauten_dachmodell_3d", "av_bo_boflaeche_a", "gwr_stzh_gebaeude"
MIN_AREA = 12.0          # m2: smaller survey polygons are sheds and slivers
COVERED = 0.25           # a survey building with this share under LoD2 roofs is in the roof model
STILL_THERE = 0.5        # a LoD2 building with this share of its footprint on survey buildings still stands
PIXEL = 0.5              # raster of the area tests (m)
FLOOR, ROOF_SLAB = 3.1, 0.6      # height = floors x FLOOR + ROOF_SLAB
MIN_HEIGHT = 3.0
STRAIGHT = 0.12          # m: outline points nearer than this to the line between their neighbours are dropped
BELOW = 2.8              # the walls reach this far below the lowest ground, as the LoD2 and swisstopo shells do
B3D_MATCH = 0.5          # a swissBUILDINGS3D building is the survey building when it covers this share of it ...
B3D_UNFINISHED = ("Im Bau",)     # OBJEKTART of swissBUILDINGS3D objects that are not taken
B3D_OWN = 0.5            # ... and this share of its own footprint lies on it
MARGIN = 192.0           # blocks: the roof model is read this far round a block, so its buildings are whole
VERSION = 1


def log(message):
    print(f"fresh-buildings: {message}", flush=True)


# ---- area tests -------------------------------------------------------------------------------------------------

class Shapes:
    """Polygons seen from above (LV95), found by box through a 64 m grid."""

    CELL = 64.0

    def __init__(self):
        self.items, self.grid = [], {}

    def add(self, rings, tag=None):
        rings = [np.asarray(ring, dtype=np.float64)[:, :2] for ring in rings if len(ring) >= 3]
        if not rings:
            return
        low, high = rings[0].min(axis=0), rings[0].max(axis=0)
        index = len(self.items)
        self.items.append((low, high, rings, tag))
        for gx in range(int(low[0] // self.CELL), int(high[0] // self.CELL) + 1):
            for gy in range(int(low[1] // self.CELL), int(high[1] // self.CELL) + 1):
                self.grid.setdefault((gx, gy), []).append(index)

    def near(self, low, high):
        found = set()
        for gx in range(int(low[0] // self.CELL), int(high[0] // self.CELL) + 1):
            for gy in range(int(low[1] // self.CELL), int(high[1] // self.CELL) + 1):
                found.update(self.grid.get((gx, gy), ()))
        return [self.items[i] for i in sorted(found)
                if self.items[i][0][0] < high[0] and self.items[i][1][0] > low[0]
                and self.items[i][0][1] < high[1] and self.items[i][1][1] > low[1]]


def mask_of(polygons, x0, y0, shape):
    """Raster of polygons (each a list of rings: outline and holes), their union."""
    total, one = np.zeros(shape, dtype=bool), np.zeros(shape, dtype=bool)
    for rings in polygons:
        one[:] = False
        rasterize_polygon(one, rings, x0, y0, PIXEL)
        total |= one
    return total


def share_under(polygons, shapes):
    """(area of the polygons in m2, share of it under the shapes) on a 0.5 m raster."""
    points = np.vstack([np.asarray(ring, dtype=np.float64)[:, :2] for rings in polygons for ring in rings])
    low, high = points.min(axis=0), points.max(axis=0)
    x0, y0 = math.floor(low[0]) - 1.0, math.floor(low[1]) - 1.0
    shape = (int(math.ceil((high[1] - y0 + 1.0) / PIXEL)), int(math.ceil((high[0] - x0 + 1.0) / PIXEL)))
    own = mask_of(polygons, x0, y0, shape)
    count = int(own.sum())
    near = shapes.near(low, high)
    if not near or not count:
        return count * PIXEL * PIXEL, 0.0
    other = mask_of([rings for _, _, rings, _ in near], x0, y0, shape)
    return count * PIXEL * PIXEL, float((own & other).sum()) / count


def ring_area(ring):
    ring = np.asarray(ring, dtype=np.float64)
    return 0.5 * float(np.sum(ring[:, 0] * np.roll(ring[:, 1], -1) - np.roll(ring[:, 0], -1) * ring[:, 1]))


def polygon_area(rings):
    return abs(ring_area(rings[0])) - sum(abs(ring_area(ring)) for ring in rings[1:])


# ---- finding them -----------------------------------------------------------------------------------------------

def integer(value):
    try:
        return int(value) if value is not None and int(value) > 0 else None
    except (TypeError, ValueError):
        return None


def height_of(kind, register):
    """(height in m, what it comes from, floors or None) of a survey building of this kind."""
    floors = integer((register or {}).get("gastw"))
    if floors:
        return max(MIN_HEIGHT, floors * FLOOR + ROOF_SLAB), "floors", floors
    volume, area = (register or {}).get("gvol"), (register or {}).get("garea")
    if volume and area and area > 0 and "Nebengebaeude" not in kind:
        return float(np.clip(volume / area, MIN_HEIGHT, 60.0)), "volume", None      # the register's volume over its area
    return MIN_HEIGHT, "outbuilding" if "Nebengebaeude" in kind else "unknown", None


def find(roofs, survey, register, owns=None):
    """What the roof model is missing and what it has too much, from the features of the three layers (LV95).

    owns(east, north) -> bool, optional: only survey and LoD2 buildings whose box centre it accepts are looked at
    (a block reads its neighbours' edge too). Returns (fresh, demolished, counts):
      fresh       [{id, egid, objid, kind, area, covered, polygons [[ring, ...], ...] in LV95 (outline first),
                    centre, height, height_from, floors, year, month, register (the entry or None)}]
      demolished  {gid: {egid, demolished (year), survey_share, area, centre}}
    """
    register_of = {}
    for feature in register:
        egid = integer(feature["properties"].get("egid"))
        if egid:
            register_of[egid] = feature["properties"]

    buildings, per_egid = [], {}
    survey_shapes = Shapes()
    for feature in survey:
        properties = feature["properties"]
        kind = str(properties.get("art_txt") or "")
        if not kind.startswith("Gebaeude") or "unterirdisch" in kind.lower():
            continue
        if str(properties.get("status_txt") or "real") != "real":       # projected buildings are not built yet
            continue
        polygons = [[np.asarray(ring, dtype=np.float64)[:, :2] for ring in rings if len(ring) >= 4]
                    for rings in polygons_of(feature)]
        polygons = [rings for rings in polygons if rings]
        if not polygons:
            continue
        for rings in polygons:
            survey_shapes.add(rings)
        egid = integer(properties.get("gwr_egid"))
        buildings.append((properties, kind, egid, polygons))
        if egid:
            per_egid[egid] = per_egid.get(egid, 0) + 1

    roof_shapes = Shapes()
    footprints = {}
    for feature in roofs:
        properties = feature["properties"]
        if properties.get("type") not in ("RoofSurface", "GroundSurface"):
            continue
        gid = properties.get("gid") or properties.get("objectid")
        for rings in polygons_of(feature):
            rings = [np.asarray(ring, dtype=np.float64)[:, :2] for ring in rings if len(ring) >= 4]
            if rings and abs(ring_area(rings[0])) > 0.01:       # seen from above: walls and slivers have no area
                roof_shapes.add(rings, gid)
                footprints.setdefault(gid, [integer(properties.get("egid")), []])[1].append(rings)

    counts = {"survey_buildings": len(buildings), "lod2_buildings": len(footprints), "small": 0, "without_egid": 0,
              "with_demolition_year": 0, "replaced_on_the_footprint": 0}
    fresh = []
    for properties, kind, egid, polygons in buildings:
        points = np.vstack([ring for rings in polygons for ring in rings])
        centre = (points.min(axis=0) + points.max(axis=0)) / 2
        if owns is not None and not owns(float(centre[0]), float(centre[1])):
            continue
        area = sum(polygon_area(rings) for rings in polygons)
        if area < MIN_AREA:
            counts["small"] += 1
            continue
        _, covered = share_under(polygons, roof_shapes)
        if covered >= COVERED:
            continue
        entry = register_of.get(egid) if egid else None
        height, height_from, floors = height_of(kind, entry)
        objid = str(properties.get("objid") or properties.get("objectid"))
        counts["without_egid"] += egid is None
        fresh.append({
            "id": f"s{egid}" if egid and per_egid[egid] == 1 else f"s{objid}", "egid": egid, "objid": objid,
            "kind": kind, "area": round(area, 1), "covered": round(covered, 3),
            "polygons": polygons, "centre": [round(float(centre[0]), 2), round(float(centre[1]), 2)],
            "height": round(height, 2), "height_from": height_from, "floors": floors,
            "year": integer((entry or {}).get("gbauj")), "month": integer((entry or {}).get("gbaum")),
            "register": entry})
    fresh.sort(key=lambda item: item["id"])

    demolished = {}
    for gid, (egid, polygons) in footprints.items():
        year = integer((register_of.get(egid) or {}).get("gabbj")) if egid else None
        if not year:
            continue
        points = np.vstack([ring for rings in polygons for ring in rings])
        centre = (points.min(axis=0) + points.max(axis=0)) / 2
        if owns is not None and not owns(float(centre[0]), float(centre[1])):
            continue
        counts["with_demolition_year"] += 1
        area, share = share_under(polygons, survey_shapes)
        if share >= STILL_THERE:
            counts["replaced_on_the_footprint"] += 1
            continue
        demolished[str(gid)] = {"egid": egid, "demolished": year, "survey_share": round(share, 3), "area": round(area, 1),
                                "centre": [round(float(centre[0]), 2), round(float(centre[1]), 2)]}
    counts.update({"fresh": len(fresh), "demolished": len(demolished)})
    return fresh, demolished, counts


# ---- the block -------------------------------------------------------------------------------------------------

def tidy(ring, counter_clockwise):
    """A ring without its closing point and without the points that stand less than STRAIGHT off the line between
    their neighbours (a wall per kink, not per survey point; a curved front becomes facets of a few metres, wide
    enough for a window each), turned the wanted way."""
    ring = np.asarray(ring, dtype=np.float64)[:, :2]
    if len(ring) > 1 and np.allclose(ring[0], ring[-1]):
        ring = ring[:-1]
    while len(ring) > 3:
        before, after = np.roll(ring, 1, axis=0), np.roll(ring, -1, axis=0)
        along = after - before
        length = np.maximum(np.hypot(along[:, 0], along[:, 1]), 1e-9)
        off = np.abs(along[:, 0] * (ring[:, 1] - before[:, 1]) - along[:, 1] * (ring[:, 0] - before[:, 0])) / length
        # a point that only doubles its neighbour goes first; a spike (neighbours on the same side) stays
        ahead = ((ring - before) * (after - ring)).sum(axis=1) > 0.0
        off = np.where(ahead, off, np.where(np.hypot(*(ring - before).T) < 0.02, -1.0, np.inf))
        drop = int(np.argmin(off))
        if off[drop] >= STRAIGHT:
            break
        ring = np.delete(ring, drop, axis=0)
    if (ring_area(ring) > 0.0) != counter_clockwise:
        ring = ring[::-1]
    return ring


def block_polygons(polygons_local, ground, height):
    """A survey building as a flat-roofed block, in the form lod2.buildings_from_features gives a building:
    [(kind, [rings])] with "RoofSurface" (the polygon with its holes at roof height) and "WallSurface" (one
    upright rectangle per side, facing out; the sides of a hole face into the hole).

    polygons_local: [[ring, ...], ...] in local metres (x, y). ground(x, y) -> local z of the ground (arrays).
    The roof stands `height` above the lowest ground along the outline (the register counts the floors from the
    lowest one that shows); the walls reach BELOW under it. Returns (polygons, {"ground", "low", "top"}), ground =
    the middle ground along the outline."""
    tidied, along = [], []
    for rings in polygons_local:
        rings = [tidy(ring, index == 0) for index, ring in enumerate(rings)]
        rings = [ring for ring in rings if len(ring) >= 3]
        if not rings or abs(ring_area(rings[0])) < 1.0:
            continue
        tidied.append(rings)
        for ring in rings:
            following = np.roll(ring, -1, axis=0)
            for a, b in zip(ring, following):
                steps = max(1, int(math.ceil(float(np.hypot(*(b - a))) / 2.0)))
                along.append(a + (b - a) * (np.arange(steps) / steps)[:, None])
    if not tidied:
        return [], {}
    along = np.vstack(along)
    heights = np.asarray(ground(along[:, 0], along[:, 1]), dtype=np.float64)
    middle, low = float(np.median(heights)), float(heights.min())
    top, foot = low + height, low - BELOW
    result = []
    for rings in tidied:
        result.append(("RoofSurface", [np.column_stack([ring, np.full(len(ring), top)]) for ring in rings]))
        for ring in rings:
            following = np.roll(ring, -1, axis=0)
            for a, b in zip(ring, following):
                if float(np.hypot(*(b - a))) < 0.02:
                    continue
                result.append(("WallSurface", [np.array([[a[0], a[1], foot], [b[0], b[1], foot],
                                                         [b[0], b[1], top], [a[0], a[1], top]])]))
    return result, {"ground": round(middle, 2), "low": round(low, 2), "top": round(top, 2)}


def local_polygons(item):
    """The survey polygons of a fresh building in local metres."""
    origin = np.array([E0, N0])
    return [[np.asarray(ring, dtype=np.float64)[:, :2] - origin for ring in rings] for rings in item["polygons"]]


def b3d_polygons(shape, ln02_to_local):
    """A swissBUILDINGS3D building kept in the index ({"RoofSurface": triangles, "WallSurface": triangles} in LV95
    and LN02) in the form of lod2.buildings_from_features."""
    origin = np.array([E0, N0, Z0 - ln02_to_local])
    result = []
    for kind in ("RoofSurface", "WallSurface"):
        for triangle in shape.get(kind) or []:
            result.append((kind, [np.asarray(triangle, dtype=np.float64) - origin]))
    return result


def properties_of(item):
    """What build_facades.py and build_cell.py read of a building: as the LoD2 properties, from the survey and
    the register. art_txt in the roof model's spelling ("Gebaeude_Verwaltung")."""
    return {"gid": item["id"], "egid": item["egid"], "art_txt": item["kind"].replace(".", "_"), "source": "survey",
            "objid": item["objid"], "year": item["year"], "floors": item["floors"], "fresh_height": item["height"],
            "height_from": item["height_from"]}


# ---- the whole city, for the cells ------------------------------------------------------------------------------

def record_of(item, document):
    """A fresh building as the index keeps it."""
    grid = document["grid"]
    ix = math.floor((item["centre"][0] - grid["origin"][0]) / grid["cell"])
    iy = math.floor((item["centre"][1] - grid["origin"][1]) / grid["cell"])
    record = {key: item[key] for key in ("id", "egid", "objid", "kind", "area", "covered", "centre", "height",
                                         "height_from", "floors", "year", "month")}
    record["cell"] = f"C_{ix}_{iy}".replace("-", "m")
    record["polygons"] = [[np.round(ring, 3).tolist() for ring in rings] for rings in item["polygons"]]
    return record


def digest(value):
    return hashlib.sha1(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]


_index = None


def load_index(path=INDEX):
    """The city-wide list written by main(): {"buildings": {id: record}, "demolished": {gid: ...}, "cells": {cell:
    [ids]}, "shapes": {id: swissBUILDINGS3D shape}}; empty when it was never written."""
    global _index
    if _index is None:
        _index = {"buildings": {}, "demolished": {}, "cells": {}, "shapes": {}}
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as handle:
                _index.update(json.load(handle))
            _index["shapes"] = {}
            if os.path.isfile(B3D_FILE):
                with open(B3D_FILE, encoding="utf-8") as handle:
                    _index["shapes"] = json.load(handle).get("shapes") or {}
    return _index


def cell_state(cell_id, owned=(), route=()):
    """Digest of what the index says for a cell: its fresh buildings (with their shapes), which of them the route
    build has built (`route`: its ids), and which of the LoD2 buildings the cell owns are demolished. "" when
    there is none of all that: so a cell built before this existed counts as built."""
    index = load_index()
    ids = index["cells"].get(cell_id) or []
    gone = sorted(str(gid) for gid in owned if str(gid) in index["demolished"])
    if not ids and not gone:
        return ""
    return digest([[index["buildings"][i] for i in sorted(ids)], sorted(i for i in ids if i in index["shapes"]), gone,
                   sorted(i for i in ids if i in route)])


def match_b3d(fresh, tiles_dir=B3D_TILES):
    """{fresh id: {"gid", "objektart", "release", "RoofSurface": [...], "WallSurface": [...]}} for the fresh
    buildings swissBUILDINGS3D has: reads every tile on disk that reaches one of them (CityGML, as
    fetch_buildings3d.py), and takes the building that covers at least half of the survey polygon with at least
    half of its own footprint."""
    import fetch_buildings3d
    index_file = os.path.join(os.path.dirname(tiles_dir), "index.json")      # fetch_buildings3d.INDEX
    if not fresh or not os.path.isfile(index_file):
        return {}, {"tiles": 0}
    with open(index_file, encoding="utf-8") as handle:
        tiles = json.load(handle)["tiles"]
    wanted = Shapes()
    for number, item in enumerate(fresh):
        for rings in item["polygons"]:
            wanted.add(rings, number)
    centres = np.array([item["centre"] for item in fresh])
    best, read, used = {}, 0, 0
    for name in sorted(tiles):
        tile = tiles[name]
        path = os.path.join(tiles_dir, tile["file"])
        box = tile["box"]
        if not os.path.isfile(path) or not ((centres[:, 0] > box[0] - 100) & (centres[:, 0] < box[2] + 100)
                                            & (centres[:, 1] > box[1] - 100) & (centres[:, 1] < box[3] + 100)).any():
            continue
        used += 1
        for gid, attributes, surfaces in fetch_buildings3d.buildings_of(path):
            read += 1
            roofs = surfaces["RoofSurface"]
            # "Im Bau" is the state of the building site on the day of the flight (often a slab a few metres high):
            # there the block of the register's floors is the better guess. A roof without walls is a canopy.
            if (not len(roofs) or not len(surfaces["WallSurface"])
                    or attributes.get("OBJEKTART") in fetch_buildings3d.NOT_SEEN + B3D_UNFINISHED):
                continue
            low, high = roofs[:, :, :2].min(axis=(0, 1)), roofs[:, :, :2].max(axis=(0, 1))
            near = wanted.near(low, high)
            if not near:
                continue
            own = [[triangle[:, :2]] for triangle in roofs]
            for number in sorted({tag for _, _, _, tag in near}):
                item = fresh[number]
                target = Shapes()
                for rings in item["polygons"]:
                    target.add(rings)
                _, on_it = share_under(own, target)
                mine = Shapes()
                for triangle in own:
                    mine.add(triangle)
                _, covers = share_under(item["polygons"], mine)
                if covers >= B3D_MATCH and on_it >= B3D_OWN and covers > best.get(item["id"], (0.0,))[0]:
                    best[item["id"]] = (covers, {
                        "gid": gid, "objektart": attributes.get("OBJEKTART"), "release": tile["year"],
                        "covers": round(covers, 3), "own_share": round(on_it, 3),
                        "RoofSurface": np.round(roofs, 2).tolist(),
                        "WallSurface": np.round(surfaces["WallSurface"], 2).tolist()})
        log(f"swissBUILDINGS3D {name}: {len(best)} matches so far")
    return {key: value[1] for key, value in best.items()}, {"tiles": used, "buildings_read": read}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--route", action="store_true", help="only report what the route's layers give")
    parser.add_argument("--no-b3d", action="store_true", help="do not read the swissBUILDINGS3D tiles")
    args = parser.parse_args()
    started = time.time()

    if args.route:
        from geo_utils import load_features
        city = os.path.join(RAW_DIR, "city")
        fresh, demolished, counts = find(load_features(city, ROOFS), load_features(city, SURVEY), load_features(city, REGISTER))
        log(f"route layers: {counts}")
        for item in fresh:
            log(f"  fresh {item['id']}: {item['kind']}, {item['area']:.0f} m2, {item['height']} m ({item['height_from']}), "
                f"built {item['year']}/{item['month']}, at {item['centre']}")
        for gid, item in sorted(demolished.items()):
            log(f"  demolished {gid}: EGID {item['egid']}, gone {item['demolished']}, {item['area']:.0f} m2, "
                f"survey building on {item['survey_share']:.0%}, at {item['centre']}")
        return

    import cell_data
    document = cell_data.load_cells()
    every = cell_data.blocks(document)
    known = set(document["by_id"])
    buildings, demolished, totals = {}, {}, {}
    for number, block in enumerate(every.values(), 1):
        low_e, low_n, high_e, high_n = block["bounds"]
        # the survey a little beyond the block too: a LoD2 building on the edge is compared with all that is under it
        survey = cell_data.features_in([low_e - 64.0, low_n - 64.0, high_e + 64.0, high_n + 64.0], SURVEY)
        if not survey:
            continue
        reach = [low_e - MARGIN, low_n - MARGIN, high_e + MARGIN, high_n + MARGIN]
        roofs = cell_data.features_in(reach, ROOFS)
        register = cell_data.features_in([low_e - 500.0, low_n - 500.0, high_e + 500.0, high_n + 500.0], REGISTER)
        found, gone, counts = find(roofs, survey, register,
                                   owns=lambda e, n: low_e <= e < high_e and low_n <= n < high_n)
        for item in found:
            record = record_of(item, document)
            if record["cell"] in known:
                buildings[record["id"]] = record
        demolished.update(gone)
        for key in ("small", "with_demolition_year", "replaced_on_the_footprint"):      # of the block's own buildings
            totals[key] = totals.get(key, 0) + counts[key]
        log(f"{block['id']} ({number}/{len(every)}): {len(survey)} survey polygons, {counts['fresh']} fresh, "
            f"{counts['demolished']} demolished, {time.time() - started:.0f} s")

    shapes, b3d = {}, {"tiles": 0}
    if not args.no_b3d:
        fresh = [dict(record, polygons=[[np.array(ring) for ring in rings] for rings in record["polygons"]])
                 for record in buildings.values()]
        shapes, b3d = match_b3d(fresh)
    elif os.path.isfile(B3D_FILE):
        with open(B3D_FILE, encoding="utf-8") as handle:
            shapes = {key: value for key, value in (json.load(handle).get("shapes") or {}).items() if key in buildings}
    cells = {}
    for record in buildings.values():
        cells.setdefault(record["cell"], []).append(record["id"])
    sources = {}
    for record in buildings.values():
        sources[record["height_from"]] = sources.get(record["height_from"], 0) + 1
    os.makedirs(OUT_DIR, exist_ok=True)
    summary = {"fresh": len(buildings), "fresh_with_swissbuildings3d_shape": len(shapes), "demolished": len(demolished),
               "cells_with_fresh": len(cells), "height_from": sources,
               "over_150_m2": sum(1 for r in buildings.values() if r["area"] >= 150.0),
               "built_2025_or_later": sum(1 for r in buildings.values() if (r["year"] or 0) >= 2025),
               "without_egid": sum(1 for r in buildings.values() if not r["egid"]), "counts": totals,
               "swissbuildings3d": b3d, "seconds": round(time.time() - started)}
    for path, content in ((B3D_FILE, {"version": VERSION, "source": "swissBUILDINGS3D 3.0, (c) swisstopo", "shapes": shapes}),
                          (INDEX, {"version": VERSION, "when": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                   "about": "fresh_buildings.py: survey buildings the LoD2 roof model lacks (buildings, by "
                                            "id; cells: ids per owning cell) and LoD2 buildings that are demolished.",
                                   "summary": summary, "cells": {key: sorted(ids) for key, ids in sorted(cells.items())},
                                   "demolished": dict(sorted(demolished.items())),
                                   "buildings": dict(sorted(buildings.items()))})):
        with open(path + ".part", "w", encoding="utf-8") as handle:
            json.dump(content, handle, separators=(",", ":"))
        os.replace(path + ".part", path)
    log(f"done: {summary}")


if __name__ == "__main__":
    main()
