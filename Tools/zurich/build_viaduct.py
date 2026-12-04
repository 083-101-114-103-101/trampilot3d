"""Builds the Aussersihler Viadukt (1894): the railway viaduct of rubble-stone arches that crosses the section.

    blender --background --factory-startup --python Tools/zurich/build_viaduct.py

The city's 3D model has the viaduct only as rough blocks. This script rebuilds it after reference photos:
  https://commons.wikimedia.org/wiki/File:Aussersihler_Viadukt_2008.jpg
  https://commons.wikimedia.org/wiki/File:Aussersihler_Viadukt_-_Ladengesch%C3%A4fte.jpg
  https://commons.wikimedia.org/wiki/File:Z%C3%BCrich_-_Trinkbrunnen_am_Viadukt_(Heinrichstrasse).jpg
Grey rubble-stone piers and spandrels, semicircular arches of dressed voussoirs, a projecting cornice and an
iron railing on top; since 2010 the arches between Limmatstrasse and Heinrichstrasse hold shops behind glass
fronts, with a white band and a large number over each ("Im Viadukt"). Where it crosses a street it spans on
steel girders.

Geometry from the data, not guessed: the line from OpenStreetMap (railway, bridge=viaduct, both tracks),
the deck height from the city's 3D model (the roof of its viaduct blocks), the ground from the terrain, the
streets it crosses from the land survey.

Output: RawData/zurich/build/SX_Viaduct.fbx (slots Wall_Brick = stone, Steel, Glass, Sign), imported by
Tools/import-city.py into /Game/City/Structures; RawData/zurich/build/viaduct.json (the footprint, so that
build_facades.py leaves the city model's own viaduct blocks out).
"""
import json
import math
import os
import sys
import xml.etree.ElementTree as ElementTree

import bpy
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from frame import E0, N0  # noqa: E402
import lod2  # noqa: E402
import lv95  # noqa: E402
from geo_utils import Terrain, load_features, polygons_of, rasterize_polygon  # noqa: E402

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
BUILD_DIR = os.path.join(PROJECT, "RawData", "zurich", "build")
CITY_DIR = os.path.join(PROJECT, "RawData", "zurich", "city")
OSM_FILE = os.path.join(PROJECT, "RawData", "osm", "section.osm")
VIADUCT_WAYS = ("25951339", "107178141")      # the two tracks of the Aussersihler Viadukt in the section

HALF = 4.6          # half the width of the viaduct between its outer faces (two tracks)
SPAN = 9.2          # clear span of an arch, as in the photos (about five times the pier)
PIER = 2.1          # pier thickness along the line
STONE = (0.43, 0.41, 0.38)       # sRGB: weathered dark grey-brown rubble stone (Commons photo of 2014)
DRESSED = (0.52, 0.50, 0.47)     # sRGB: the dressed stone of voussoirs and cornice, a little lighter


def log(message):
    print("build-viaduct: " + message, flush=True)


def centre_line():
    """The middle between the two tracks, resampled every metre (local x, y)."""
    nodes, ways = {}, {}
    for _, element in ElementTree.iterparse(OSM_FILE, events=("end",)):
        if element.tag == "node":
            nodes[element.get("id")] = (float(element.get("lon")), float(element.get("lat")))
        elif element.tag == "way":
            if element.get("id") in VIADUCT_WAYS:
                ways[element.get("id")] = [n.get("ref") for n in element.findall("nd")]
            element.clear()
    lines = []
    for refs in ways.values():
        lon, lat = zip(*(nodes[r] for r in refs))
        east, north, _ = lv95.wgs84_to_lv95(np.array(lon), np.array(lat))
        line = np.column_stack([east - E0, north - N0])
        lines.append(line)
    # orient both the same way and resample to the same stations
    if np.linalg.norm(lines[1][0] - lines[0][0]) > np.linalg.norm(lines[1][-1] - lines[0][0]):
        lines[1] = lines[1][::-1]

    def resample(line, count):
        steps = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))])
        s = np.linspace(0.0, steps[-1], count)
        return np.column_stack([np.interp(s, steps, line[:, 0]), np.interp(s, steps, line[:, 1])])

    length = max(float(np.sum(np.linalg.norm(np.diff(l, axis=0), axis=1))) for l in lines)
    count = int(length) + 1
    middle = (resample(lines[0], count) + resample(lines[1], count)) / 2.0
    return middle


def deck_heights(line, city):
    """Top of the deck along the line: the highest roof points of the city model's blocks over the line."""
    datum = city["frame"]["ln02_to_local"]
    buildings = lod2.load_buildings(CITY_DIR, np.column_stack([line, np.zeros(len(line))]), datum, 60.0)
    samples = []
    for _, (_, polygons, properties) in buildings.items():
        if properties.get("art_txt") != "Bruecke_Passerelle":
            continue        # only the bridge blocks: houses and the market hall under the arches are lower or higher
        for kind, rings in polygons:
            if kind != "RoofSurface":
                continue
            for x, y, z in rings[0]:
                d = np.hypot(line[:, 0] - x, line[:, 1] - y)
                i = int(d.argmin())
                if d[i] < HALF - 0.5:
                    samples.append((i, z))
    if not samples:
        raise RuntimeError("no viaduct roofs found in the city model")
    samples = np.array(samples)
    heights = np.full(len(line), np.nan)
    for i in range(len(line)):
        near = samples[np.abs(samples[:, 0] - i) < 15]
        if len(near):
            heights[i] = np.median(near[:, 1])
    known = ~np.isnan(heights)
    heights = np.interp(np.arange(len(line)), np.flatnonzero(known), heights[known])
    # a railway rises evenly: a straight fit over a sliding 120 m window
    smooth = np.copy(heights)
    for i in range(len(line)):
        lo, hi = max(0, i - 60), min(len(line), i + 60)
        a, b = np.polyfit(np.arange(lo, hi), heights[lo:hi], 1)
        smooth[i] = a * i + b
    return smooth


def street_mask(line):
    """True where the ground under a station is a carriageway or tram track (the viaduct spans it on girders)."""
    low, high = line.min(axis=0) - 10.0, line.max(axis=0) + 10.0
    cell = 0.5
    mask = np.zeros((int((high[1] - low[1]) / cell) + 1, int((high[0] - low[0]) / cell) + 1), dtype=bool)
    origin = np.array([E0, N0])
    for feature in load_features(CITY_DIR, "av_bo_boflaeche_a"):
        if str(feature["properties"].get("art_txt", "")).startswith(("befestigt.Strasse_Weg.Strasse", "befestigt.Bahn")):
            for rings in polygons_of(feature):
                rasterize_polygon(mask, [np.asarray(r)[:, :2] - origin for r in rings], low[0], low[1], cell)
    on = []
    for x, y in line:
        c, r = int((x - low[0]) / cell), int((y - low[1]) / cell)
        on.append(bool(mask[r, c]) if 0 <= r < mask.shape[0] and 0 <= c < mask.shape[1] else False)
    return np.array(on)


class Mesh:
    def __init__(self):
        self.verts, self.faces, self.slots, self.colours = [], [], [], []
        self.slot_names = []

    def slot(self, name):
        if name not in self.slot_names:
            self.slot_names.append(name)
        return self.slot_names.index(name)

    def quad(self, corners, slot, colour=(1.0, 1.0, 1.0), height=1.0):
        base = len(self.verts)
        self.verts.extend(corners)
        index = self.slot(slot)
        for tri in ((0, 1, 2), (0, 2, 3)) if len(corners) == 4 else ((0, 1, 2),):
            self.faces.append(tuple(base + k for k in tri))
            self.slots.append(index)
            self.colours.extend([(*colour, height)] * 3)

    def box(self, frame, s0, s1, w0, w1, z0, z1, slot, colour=(1.0, 1.0, 1.0), skip=""):
        """A box in the frame of the line: s along, w across (to the left), z up."""
        P = lambda s, w, z: frame(s, w, z)  # noqa: E731
        sides = {"bottom": [P(s0, w0, z0), P(s0, w1, z0), P(s1, w1, z0), P(s1, w0, z0)],
                 "top": [P(s0, w0, z1), P(s1, w0, z1), P(s1, w1, z1), P(s0, w1, z1)],
                 "start": [P(s0, w0, z0), P(s0, w0, z1), P(s0, w1, z1), P(s0, w1, z0)],
                 "end": [P(s1, w0, z0), P(s1, w1, z0), P(s1, w1, z1), P(s1, w0, z1)],
                 "right": [P(s0, w0, z0), P(s1, w0, z0), P(s1, w0, z1), P(s0, w0, z1)],
                 "left": [P(s0, w1, z0), P(s0, w1, z1), P(s1, w1, z1), P(s1, w1, z0)]}
        for name, corners in sides.items():
            if name not in skip:
                self.quad(corners, slot, colour)

    def beam(self, a, b, size, slot, colour):
        """A square steel member from point a to point b (world metres): truss diagonals and verticals."""
        a, b = np.array(a), np.array(b)
        d = b - a
        if np.linalg.norm(d) < 1e-3:
            return
        d /= np.linalg.norm(d)
        side = np.cross(d, [0.0, 0.0, 1.0])
        if np.linalg.norm(side) < 1e-3:
            side = np.array([1.0, 0.0, 0.0])
        side = side / np.linalg.norm(side) * size / 2
        up = np.cross(side, d)
        up = up / np.linalg.norm(up) * size / 2
        for u, v in ((side, up), (up, -side), (-side, -up), (-up, side)):
            self.quad([tuple(a + u + v), tuple(b + u + v), tuple(b + u - v), tuple(a + u - v)], slot, colour)


def main():
    with open(os.path.join(BUILD_DIR, "city.json"), encoding="utf-8") as handle:
        city = json.load(handle)
    terrain = Terrain.load(os.path.join(BUILD_DIR, "ground.npz"))
    line = centre_line()
    deck = deck_heights(line, city)
    # sanity: the rails of the Aussersihler Viadukt run 6.5 to 10 m above the streets below
    under = np.array([float(terrain.sample(x, y)) for x, y in line])
    deck = np.clip(deck, under + 6.5, under + 10.0)
    streets = street_mask(line)
    steps = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))])
    length = steps[-1]
    direction = np.gradient(line, axis=0)
    direction /= np.linalg.norm(direction, axis=1)[:, None]

    def frame(s, w, z):
        i = float(np.clip(np.interp(s, steps, np.arange(len(line))), 0, len(line) - 1))
        i0 = int(i)
        i1 = min(i0 + 1, len(line) - 1)
        t = i - i0
        p = line[i0] * (1 - t) + line[i1] * t
        d = direction[i0] * (1 - t) + direction[i1] * t
        d /= np.linalg.norm(d)
        left = np.array([-d[1], d[0]])
        q = p + left * w
        return (float(q[0]), float(q[1]), float(z))

    def ground(s):
        x, y, _ = frame(s, 0.0, 0.0)
        return float(min(terrain.sample(x, y), terrain.sample(*frame(s, HALF, 0.0)[:2]), terrain.sample(*frame(s, -HALF, 0.0)[:2])))

    def deck_at(s):
        return float(np.interp(s, steps, deck))

    def on_street(s0, s1):
        idx = (steps >= s0) & (steps <= s1)
        return bool(streets[idx].mean() > 0.3) if idx.any() else False

    mesh = Mesh()
    bay = SPAN + PIER
    count = int(length // bay)
    start = (length - count * bay) / 2.0
    rail = 1.05                 # railing height above the deck
    cornice = 0.45
    arches = shops = girders = 0
    street_bays = []            # runs of bays over a street: [first, last]
    for k in range(count + 1):
        # pier at s = start + k * bay
        s_pier = start + k * bay
        z_top = deck_at(s_pier) - cornice
        z0 = ground(s_pier) - 0.3
        if not on_street(s_pier - PIER / 2, s_pier + PIER / 2):
            mesh.box(frame, s_pier - PIER / 2, s_pier + PIER / 2, -HALF, HALF, z0, z_top, "Wall_Stone", STONE, skip="bottom")
        if k == count:
            break
        s0, s1 = s_pier + PIER / 2, s_pier + PIER / 2 + SPAN
        z_deck = (deck_at(s0) + deck_at(s1)) / 2 - cornice
        if on_street(s0, s1):
            # a street underneath: the bay belongs to a steel truss span, built below in one piece
            if street_bays and street_bays[-1][1] == k - 1:
                street_bays[-1][1] = k
            else:
                street_bays.append([k, k])
            continue
        arches += 1
        g = max(ground(s0), ground(s1))
        radius = SPAN / 2
        spring = min(z_deck - radius - 0.9, g + 3.2)      # where the arch springs from the piers
        if spring < g + 0.5:
            spring = g + 0.5
        centre_s = (s0 + s1) / 2
        sides = 12
        for side, w in ((-1, -HALF), (1, HALF)):
            # spandrel wall: from the arch to the deck, in strips that follow the curve
            for j in range(sides):
                a0, a1 = math.pi * j / sides, math.pi * (j + 1) / sides
                x0, x1 = centre_s - radius * math.cos(a0), centre_s - radius * math.cos(a1)
                z0a, z1a = spring + radius * math.sin(a0), spring + radius * math.sin(a1)
                corners = [frame(x0, w, z0a), frame(x1, w, z1a), frame(x1, w, z_deck), frame(x0, w, z_deck)]
                mesh.quad(corners if side < 0 else corners[::-1], "Wall_Stone", STONE)
                # the ring of dressed voussoirs, a little proud of the wall
                ring = [frame(x0, w - side * 0.05, z0a), frame(x1, w - side * 0.05, z1a),
                        frame(centre_s - (radius + 0.55) * math.cos(a1), w - side * 0.05, spring + (radius + 0.55) * math.sin(a1)),
                        frame(centre_s - (radius + 0.55) * math.cos(a0), w - side * 0.05, spring + (radius + 0.55) * math.sin(a0))]
                mesh.quad(ring if side < 0 else ring[::-1], "Wall_Stone", DRESSED)
            # straight wall below the springing, on both piers' faces of the opening (none: it is open)
        # the barrel vault underneath
        for j in range(sides):
            a0, a1 = math.pi * j / sides, math.pi * (j + 1) / sides
            x0, x1 = centre_s - radius * math.cos(a0), centre_s - radius * math.cos(a1)
            z0a, z1a = spring + radius * math.sin(a0), spring + radius * math.sin(a1)
            mesh.quad([frame(x0, -HALF, z0a), frame(x0, HALF, z0a), frame(x1, HALF, z1a), frame(x1, -HALF, z1a)], "Wall_Stone", STONE)
        # the piers' faces inside the opening up to the springing
        for s_face, flip in ((s0, 1), (s1, -1)):
            corners = [frame(s_face, -HALF, g - 0.3), frame(s_face, HALF, g - 0.3), frame(s_face, HALF, spring), frame(s_face, -HALF, spring)]
            mesh.quad(corners if flip > 0 else corners[::-1], "Wall_Stone", STONE)
        # a shop in the arch: glass front set back from the face, a white band with a number over it
        shops += 1
        for w, side in ((-HALF + 0.7, -1), (HALF - 0.7, 1)):
            top = spring + radius * 0.82
            front = [frame(s0 + 0.1, w, g), frame(s1 - 0.1, w, g), frame(s1 - 0.1, w, spring + 0.3), frame(s0 + 0.1, w, spring + 0.3)]
            mesh.quad(front if side < 0 else front[::-1], "Glass", (1.0, 1.0, 1.0))
            # the shop front's dark steel frame: posts about every 1.4 m, a transom at door height, a base rail
            out = 0.06 if side > 0 else -0.06
            w0, w1 = sorted((w, w + out))
            bays = max(2, int(round((s1 - s0 - 0.2) / 1.4)))
            for k in range(bays + 1):
                post = s0 + 0.1 + (s1 - s0 - 0.2) * k / bays
                mesh.box(frame, post - 0.05, post + 0.05, w0, w1, g, spring + 0.3, "Steel", (0.12, 0.12, 0.12))
            mesh.box(frame, s0 + 0.1, s1 - 0.1, w0, w1, g + 2.35, g + 2.45, "Steel", (0.12, 0.12, 0.12))
            mesh.box(frame, s0 + 0.1, s1 - 0.1, w0, w1, g, g + 0.25, "Steel", (0.12, 0.12, 0.12))
            band = [frame(s0 + 0.1, w, spring + 0.3), frame(s1 - 0.1, w, spring + 0.3), frame(s1 - 0.1, w, spring + 1.4), frame(s0 + 0.1, w, spring + 1.4)]
            mesh.quad(band if side < 0 else band[::-1], "Sign", (0.86, 0.86, 0.84))
            # above the band the glass follows the arch
            for j in range(sides):
                a0, a1 = math.pi * j / sides, math.pi * (j + 1) / sides
                r = radius - 0.15
                x0, x1 = centre_s - r * math.cos(a0), centre_s - r * math.cos(a1)
                z0a, z1a = max(spring + 1.4, spring + r * math.sin(a0)), max(spring + 1.4, spring + r * math.sin(a1))
                if z0a <= spring + 1.4 and z1a <= spring + 1.4:
                    continue
                tri = [frame(x0, w, spring + 1.4), frame(x1, w, spring + 1.4), frame(x1, w, z1a), frame(x0, w, z0a)]
                mesh.quad(tri if side < 0 else tri[::-1], "Glass", (1.0, 1.0, 1.0))
            del top
    # Over the streets the line crosses on riveted steel trusses (reference: Street View at Limmatstrasse 231,
    # September 2024, looked at only): a deep bottom girder under the deck, a truss wall on both sides about 2.6 m
    # above the deck with verticals and alternating diagonals, painted light grey.
    truss_colour = (0.62, 0.63, 0.62)
    spans = []
    for first, last in street_bays:
        girders += 1
        a = start + first * bay
        b = start + (last + 1) * bay + PIER
        spans.append((a, b))
        z_deck = (deck_at(a) + deck_at(b)) / 2 - cornice
        mesh.box(frame, a, b, -HALF, HALF, z_deck - 1.0, z_deck, "Wall_Panel", truss_colour)
        top = z_deck + cornice + 2.6
        panels = max(2, int(round((b - a) / 3.0)))
        for w in (-HALF + 0.15, HALF - 0.15):
            mesh.box(frame, a, b, w - 0.15, w + 0.15, top - 0.3, top, "Wall_Panel", truss_colour)
            for j in range(panels + 1):
                s_j = a + (b - a) * j / panels
                mesh.beam(frame(s_j, w, z_deck), frame(s_j, w, top - 0.3), 0.22, "Wall_Panel", truss_colour)
                if j < panels:
                    s_n = a + (b - a) * (j + 1) / panels
                    low, high = (s_j, s_n) if j % 2 == 0 else (s_n, s_j)
                    mesh.beam(frame(low, w, z_deck + cornice), frame(high, w, top - 0.3), 0.16, "Wall_Panel", truss_colour)
        # the end posts stand on the stone abutments
        for s_end in (a, b):
            mesh.box(frame, s_end - 0.4, s_end + 0.4, -HALF, HALF, z_deck - 1.0, z_deck - 0.6, "Wall_Panel", truss_colour)

    def over_street(s0, s1):
        return any(s0 < b and s1 > a for a, b in spans)

    # the deck slab, the cornice along both faces and the railing, over the whole length
    piece = 3.0
    s = 0.0
    while s < length:
        s1 = min(length, s + piece)
        z0, z1 = deck_at(s) - cornice, deck_at(s1) - cornice
        z = (z0 + z1) / 2
        steel = over_street(s, s1)
        mesh.box(frame, s, s1, -HALF, HALF, z, z + cornice, *(("Wall_Panel", truss_colour) if steel else ("Wall_Stone", DRESSED)), skip="bottom")
        if not steel:
            for w in (-HALF - 0.25, HALF - 0.0):
                mesh.box(frame, s, s1, w, w + 0.25, z - 0.25, z + cornice + 0.05, "Wall_Stone", DRESSED)
        for w in (-HALF + 0.05, HALF - 0.1):
            mesh.box(frame, s, s1, w, w + 0.05, z + cornice + rail - 0.06, z + cornice + rail, "Steel", (0.12, 0.12, 0.12))
            mesh.box(frame, s, s1, w, w + 0.03, z + cornice + 0.25, z + cornice + 0.28, "Steel", (0.12, 0.12, 0.12))
            post = s
            while post < s1:
                mesh.box(frame, post, post + 0.05, w, w + 0.05, z + cornice, z + cornice + rail, "Steel", (0.12, 0.12, 0.12))
                post += 1.5
        s = s1

    positions = np.array(mesh.verts, dtype=np.float32)
    triangles = np.array(mesh.faces, dtype=np.int32)
    blender_mesh = bpy.data.meshes.new("SX_Viaduct")
    blender_mesh.vertices.add(len(positions))
    blender_mesh.vertices.foreach_set("co", positions.ravel())
    blender_mesh.loops.add(triangles.size)
    blender_mesh.loops.foreach_set("vertex_index", triangles.ravel())
    blender_mesh.polygons.add(len(triangles))
    blender_mesh.polygons.foreach_set("loop_start", np.arange(0, triangles.size, 3, dtype=np.int32))
    blender_mesh.polygons.foreach_set("loop_total", np.full(len(triangles), 3, dtype=np.int32))
    # texture coordinates by position: along the face and up (the stone material tiles by world position anyway)
    uv = np.column_stack([positions[:, 0] + positions[:, 1], positions[:, 2]]) / 3.0
    layer = blender_mesh.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv", uv[triangles.ravel()].astype(np.float32).ravel())
    for name in mesh.slot_names:
        blender_mesh.materials.append(bpy.data.materials.get(name) or bpy.data.materials.new(name))
    blender_mesh.update()
    blender_mesh.polygons.foreach_set("material_index", np.array(mesh.slots, dtype=np.int32))
    attribute = blender_mesh.color_attributes.new(name="Col", type="BYTE_COLOR", domain="CORNER")
    attribute.data.foreach_set("color_srgb", np.array(mesh.colours, dtype=np.float32).ravel())
    blender_mesh.update()
    blender_mesh.validate()
    blender_mesh.normals_split_custom_set_from_vertices if False else None
    obj = bpy.data.objects.new("SX_Viaduct", blender_mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    # the faces were wound by hand; let Blender make the normals point out of the solid where it can
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.normals_make_consistent(inside=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.export_scene.fbx(
        filepath=os.path.join(BUILD_DIR, "SX_Viaduct.fbx"), use_selection=True, object_types={"MESH"},
        mesh_smooth_type="FACE", apply_unit_scale=True, apply_scale_options="FBX_SCALE_NONE",
        axis_forward="-Z", axis_up="Y", bake_space_transform=False, path_mode="STRIP", colors_type="SRGB")
    with open(os.path.join(BUILD_DIR, "viaduct.json"), "w", encoding="utf-8") as handle:
        json.dump({"line": np.round(line, 2).tolist(), "half_width": HALF}, handle)
    log(f"{length:.0f} m, {arches} arches with shops, {girders} girder spans over streets, deck "
        f"{deck.min():.1f}..{deck.max():.1f} m, {len(triangles)} triangles -> SX_Viaduct.fbx")
    log("done")


main()
