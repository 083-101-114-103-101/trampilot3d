"""Builds the decks of the road bridges over the section, above all the Hardbrücke over Escher-Wyss-Platz.

    blender --background --factory-startup --python Tools/zurich/build_bridges.py

The city's 3D model has the Hardbrücke's round pillars but not its deck, so the tram's first stop stood in the
open air. Reference: https://commons.wikimedia.org/wiki/File:Escher-Wyss-Platz_-_2014-09-22_-_Bild_1.JPG
(a wide flat concrete deck on round pillars, a concrete parapet along its edges, the tram stop underneath).

From the data:
  outline  OpenStreetMap man_made=bridge areas (the deck as seen from above), near the track
  height   the tops of the city model's pillars (Pfeiler) under each outline: the underside of the deck
Output: RawData/zurich/build/SX_Bridges.fbx (slot Wall_Concrete), imported by Tools/import-city.py.
"""
import json
import math
import os
import sys
import xml.etree.ElementTree as ElementTree

import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import tessellate_polygon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from frame import E0, N0  # noqa: E402
import lod2  # noqa: E402
import lv95  # noqa: E402
from geo_utils import Terrain  # noqa: E402

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
BUILD_DIR = os.path.join(PROJECT, "RawData", "zurich", "build")
CITY_DIR = os.path.join(PROJECT, "RawData", "zurich", "city")
OSM_FILE = os.path.join(PROJECT, "RawData", "osm", "section.osm")
ROUTE_FILE = os.path.join(PROJECT, "Content", "Data", "Route_EscherWyss_Limmatplatz.json")
THICKNESS = 1.9          # deck from underside to road surface
PARAPET = 1.1            # concrete parapet above the road
CONCRETE = (0.60, 0.59, 0.56)   # sRGB, weathered concrete
UNDERSIDE = (0.48, 0.47, 0.45)
TRUSS = (0.66, 0.67, 0.66)      # sRGB, light grey paint
RUBBLE = (0.41, 0.39, 0.36)     # sRGB, dark grey-brown rubble masonry of the Lettenviadukt (Commons photo 2014)
RUBBLE_DRESSED = (0.49, 0.47, 0.44)


def log(message):
    print("build-bridges: " + message, flush=True)


def main():
    with open(ROUTE_FILE, encoding="utf-8-sig") as handle:
        track_3d = np.vstack([np.array(t["points"])[:, :3] for t in json.load(handle)["tracks"]])
    track = track_3d[:, :2]
    with open(os.path.join(BUILD_DIR, "city.json"), encoding="utf-8") as handle:
        datum = json.load(handle)["frame"]["ln02_to_local"]
    nodes, outlines = {}, []
    for _, element in ElementTree.iterparse(OSM_FILE, events=("end",)):
        if element.tag == "node":
            nodes[element.get("id")] = (float(element.get("lon")), float(element.get("lat")))
        elif element.tag == "way":
            tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
            refs = [n.get("ref") for n in element.findall("nd")]
            if tags.get("man_made") == "bridge" and tags.get("layer", "0") >= "2" and "Aussersihler" not in tags.get("name", "") and len(refs) >= 4 and refs[0] == refs[-1]:
                outlines.append((element.get("id"), tags.get("name", ""), refs[:-1]))
            element.clear()
    pillars = lod2.load_buildings(CITY_DIR, np.column_stack([track, np.zeros(len(track))]), datum, 400.0)
    tops = []
    for _, (centre, polygons, properties) in pillars.items():
        if properties.get("art_txt") == "Pfeiler":
            top = max(float(np.max(rings[0][:, 2])) for _, rings in polygons)
            tops.append((centre, top))

    verts, faces, colours, slots = [], [], [], []
    slot_names = ["Wall_Concrete", "Wall_Panel", "Wall_Stone"]   # Wall_Panel: smooth painted metal in the vertex colour

    def add(corners, colour, slot=0):
        base = len(verts)
        verts.extend(corners)
        for tri in ((0, 1, 2), (0, 2, 3)) if len(corners) == 4 else ((0, 1, 2),):
            faces.append(tuple(base + k for k in tri))
            colours.extend([(*colour, 1.0)] * 3)
            slots.append(slot)

    def beam(a, b, size, colour):
        """A square steel member from a to b (world metres)."""
        a, b = np.array(a, dtype=float), np.array(b, dtype=float)
        d = b - a
        if np.linalg.norm(d) < 1e-3:
            return
        d /= np.linalg.norm(d)
        side = np.cross(d, [0.0, 0.0, 1.0])
        side = (side / np.linalg.norm(side) if np.linalg.norm(side) > 1e-3 else np.array([1.0, 0.0, 0.0])) * size / 2
        up = np.cross(side, d)
        up = up / np.linalg.norm(up) * size / 2
        for u, v in ((side, up), (up, -side), (-side, -up), (-up, side)):
            add([tuple(a + u + v), tuple(b + u + v), tuple(b + u - v), tuple(a + u - v)], colour, 1)



    terrain = Terrain.load(os.path.join(BUILD_DIR, "ground.npz"))

    def add_arches(ring, underside):
        """The Lettenviadukt stands on stone arches (Street View at Limmatstrasse 231, 2021, looked at only):
        rubble piers about 2.5 m thick and round arches of about 10 m between them, lighter dressed stone round
        the arches. Built along the long axis of the deck outline; over the street the steel truss takes over."""
        centre = ring.mean(axis=0)
        _, _, axes = np.linalg.svd(ring - centre)
        axis, across = axes[0], np.array([-axes[0][1], axes[0][0]])
        along = (ring - centre) @ axis
        width = (ring - centre) @ across
        s0, s1 = along.min() + 1.0, along.max() - 1.0
        half = max(2.0, (width.max() - width.min()) / 2 - 0.4)
        mid_w = (width.max() + width.min()) / 2
        span, pier = 10.0, 2.5
        bay = span + pier

        def at(s_, w, z):
            q = centre + axis * s_ + across * (mid_w + w)
            return (float(q[0]), float(q[1]), float(z))

        def ground(s_):
            q = centre + axis * s_ + across * mid_w
            return float(terrain.sample(q[0], q[1]))

        def over_street(s_):
            q = centre + axis * s_ + across * mid_w
            return float(np.hypot(track[:, 0] - q[0], track[:, 1] - q[1]).min()) < 14.0

        def under(s_):
            q = centre + axis * s_ + across * mid_w
            return underside(q[0], q[1])

        def quad(a, b, c, d, colour):
            add([a, b, c, d], colour, 2)

        count = int((s1 - s0) // bay)
        start = s0 + ((s1 - s0) - count * bay) / 2
        for k in range(count + 1):
            sp = start + k * bay
            if over_street(sp):
                continue
            g, top = ground(sp) - 0.3, under(sp)
            # pier: a box across the full width
            a0, a1 = sp - pier / 2, sp + pier / 2
            for w0, w1 in ((-half, half),):
                quad(at(a0, w0, g), at(a1, w0, g), at(a1, w0, top), at(a0, w0, top), RUBBLE)
                quad(at(a1, w1, g), at(a0, w1, g), at(a0, w1, top), at(a1, w1, top), RUBBLE)
                quad(at(a0, w1, g), at(a0, w0, g), at(a0, w0, top), at(a0, w1, top), RUBBLE)
                quad(at(a1, w0, g), at(a1, w1, g), at(a1, w1, top), at(a1, w0, top), RUBBLE)
            if k == count:
                break
            b0, b1 = a1, a1 + span
            if over_street((b0 + b1) / 2) or over_street(b0) or over_street(b1):
                continue
            top_b = (under(b0) + under(b1)) / 2
            radius = span / 2
            spring = top_b - radius - 0.6
            cs = (b0 + b1) / 2
            sides = 12
            for j in range(sides):
                t0, t1 = math.pi * j / sides, math.pi * (j + 1) / sides
                x0, x1 = cs - radius * math.cos(t0), cs - radius * math.cos(t1)
                z0, z1 = spring + radius * math.sin(t0), spring + radius * math.sin(t1)
                for w, flip in ((-half, False), (half, True)):
                    face = [at(x0, w, z0), at(x1, w, z1), at(x1, w, top_b), at(x0, w, top_b)]
                    quad(*(face[::-1] if flip else face), RUBBLE)
                    rr = radius + 0.5
                    ring_face = [at(x0, w, z0), at(x1, w, z1), at(cs - rr * math.cos(t1), w, spring + rr * math.sin(t1)),
                                 at(cs - rr * math.cos(t0), w, spring + rr * math.sin(t0))]
                    quad(*(ring_face[::-1] if flip else ring_face), RUBBLE_DRESSED)
                # the barrel vault underneath
                quad(at(x0, half, z0), at(x0, -half, z0), at(x1, -half, z1), at(x1, half, z1), RUBBLE)
            # the piers' faces inside the opening down to the ground
            for sf, flip in ((b0, False), (b1, True)):
                gg = ground(sf) - 0.3
                face = [at(sf, -half, gg), at(sf, half, gg), at(sf, half, spring), at(sf, -half, spring)]
                quad(*(face[::-1] if flip else face), RUBBLE)

    built = 0
    decks = []
    for way, name, refs in outlines:
        if not all(r in nodes for r in refs):
            continue
        lon, lat = zip(*(nodes[r] for r in refs))
        east, north, _ = lv95.wgs84_to_lv95(np.array(lon), np.array(lat))
        ring = np.column_stack([east - E0, north - N0])
        if np.hypot(track[:, 0][:, None] - ring[:, 0], track[:, 1][:, None] - ring[:, 1]).min() > 120.0:
            continue
        # the pillars that stand under this outline give the underside of the deck
        inside, where = [], []
        for centre, top in tops:
            x, y = ring[:, 0], ring[:, 1]
            x1, y1 = np.roll(x, -1), np.roll(y, -1)
            cross = ((y <= centre[1]) != (y1 <= centre[1])) & (centre[0] < x + (centre[1] - y) * (x1 - x) / np.where(y1 == y, 1e-9, y1 - y))
            if cross.sum() % 2:
                inside.append(top)
                where.append(centre)
        if not inside:
            log(f"way {way} {name}: no pillars under it, left out")
            continue
        under = float(np.median(inside))
        where, heights = np.array(where), np.array(inside)

        def underside(x, y):
            """The deck follows its pillars: it ramps where they get shorter (inverse-distance mean of the nearest)."""
            d = np.hypot(where[:, 0] - x, where[:, 1] - y)
            near = np.argsort(d)[:4]
            w = 1.0 / np.maximum(d[near], 1.0) ** 2
            return float(np.sum(w * heights[near]) / np.sum(w))
        area = 0.5 * float(np.sum(ring[:, 0] * np.roll(ring[:, 1], -1) - np.roll(ring[:, 0], -1) * ring[:, 1]))
        if area < 0:
            ring = ring[::-1]       # counter-clockwise seen from above
        # densify the outline so that the deck can follow the pillars
        dense = []
        for i in range(len(ring)):
            p, q = ring[i], ring[(i + 1) % len(ring)]
            pieces = max(1, int(np.linalg.norm(q - p) / 8.0))
            dense.extend(p + (q - p) * k / pieces for k in range(pieces))
        ring = np.array(dense)
        low = np.array([underside(x, y) for x, y in ring])
        for a, b, c in tessellate_polygon([[Vector((x, y, 0.0)) for x, y in ring]]):
            add([(*ring[a], low[a] + THICKNESS), (*ring[b], low[b] + THICKNESS), (*ring[c], low[c] + THICKNESS)], CONCRETE)
            add([(*ring[a], low[a]), (*ring[c], low[c]), (*ring[b], low[b])], UNDERSIDE)
        for i in range(len(ring)):
            j = (i + 1) % len(ring)
            p, q = ring[i], ring[j]
            edge = q - p
            if np.linalg.norm(edge) < 0.05:
                continue
            out = np.array([edge[1], -edge[0]]) / np.linalg.norm(edge)     # outward for a ccw ring
            up, uq = low[i] + THICKNESS + PARAPET, low[j] + THICKNESS + PARAPET
            add([(*p, low[i]), (*q, low[j]), (*q, uq), (*p, up)], CONCRETE)   # deck edge and parapet face
            pi, qi = p - out * 0.3, q - out * 0.3
            add([(*qi, low[j] + THICKNESS), (*pi, low[i] + THICKNESS), (*pi, up), (*qi, uq)], CONCRETE)   # parapet inner face
            add([(*p, up), (*q, uq), (*qi, uq), (*pi, up)], CONCRETE)
        if "Letten" in name:
            add_arches(ring, underside)
        built += 1
        decks.append({"name": name, "ring": np.round(ring, 2).tolist(), "top": np.round(low + THICKNESS, 2).tolist()})
        log(f"way {way} {name or '(no name)'}: {len(inside)} pillars, underside {under:.1f} m, area {abs(area):.0f} m2")

    # The low footbridge over Limmatstrasse near the Löwenbräu stop (the city model's Bruecke_Passerelle there, about
    # 5 m above the street) is a riveted steel truss painted light grey (Street View at Limmatstrasse 231,
    # September 2024, looked at only). The model has its deck; the truss walls stand on both long sides.
    viaduct_line = None
    viaduct_file = os.path.join(BUILD_DIR, "viaduct.json")
    if os.path.isfile(viaduct_file):
        with open(viaduct_file, encoding="utf-8") as handle:
            viaduct_line = np.array(json.load(handle)["line"])
    trusses = 0
    for gid, (centre, polygons, properties) in pillars.items():
        if properties.get("art_txt") != "Bruecke_Passerelle":
            continue
        if viaduct_line is not None and np.hypot(*(viaduct_line - centre[:2]).T).min() < 8.0:
            continue        # the Aussersihler Viadukt: rebuilt by build_viaduct.py
        roofs = [rings[0] for kind, rings in polygons if kind == "RoofSurface"]
        if not roofs:
            continue
        roof = max(roofs, key=lambda r: np.ptp(r[:, 0]) * np.ptp(r[:, 1]))
        top = float(roof[:, 2].max())
        bottom = min(float(np.min(rings[0][:, 2])) for _, rings in polygons)
        ring = roof[:, :2]
        x, y = ring[:, 0], ring[:, 1]
        x1, y1 = np.roll(x, -1), np.roll(y, -1)
        over_track = False
        for tx, ty, tz in track_3d:
            cross = ((y <= ty) != (y1 <= ty)) & (tx < x + (ty - y) * (x1 - x) / np.where(y1 == y, 1e-9, y1 - y))
            # over the track, high enough for a tram to pass under: Walchebrücke is filed as a footbridge too, but
            # the tram runs on it
            if cross.sum() % 2 and bottom > tz + 3.0:
                over_track = True
                break
        if not over_track or top - bottom > 4.0 or bottom > 12.0:
            continue
        trusses += 1
        centre_xy = ring.mean(axis=0)
        for i in range(len(ring) - 1):
            p, q = ring[i], ring[i + 1]
            edge = float(np.linalg.norm(q - p))
            if edge < 6.0:
                continue
            middle = (p + q) / 2
            inward = (centre_xy - middle) - ((centre_xy - middle) @ ((q - p) / edge)) * (q - p) / edge
            inward = inward / max(np.linalg.norm(inward), 1e-6) * 0.25
            panels = max(2, int(round(edge / 3.0)))
            a0, b0 = p + inward, q + inward
            beam((*a0, top + 2.4), (*b0, top + 2.4), 0.25, TRUSS)
            beam((*a0, top), (*b0, top), 0.3, TRUSS)
            for k in range(panels + 1):
                a = a0 + (b0 - a0) * k / panels
                beam((*a, top), (*a, top + 2.4), 0.2, TRUSS)
                if k < panels:
                    b = a0 + (b0 - a0) * (k + 1) / panels
                    lo, hi = (a, b) if k % 2 == 0 else (b, a)
                    beam((*lo, top), (*hi, top + 2.4), 0.14, TRUSS)
    log(f"{trusses} steel truss footbridges over the track")

    positions = np.array(verts, dtype=np.float32)
    triangles = np.array(faces, dtype=np.int32)
    mesh = bpy.data.meshes.new("SX_Bridges")
    mesh.vertices.add(len(positions))
    mesh.vertices.foreach_set("co", positions.ravel())
    mesh.loops.add(triangles.size)
    mesh.loops.foreach_set("vertex_index", triangles.ravel())
    mesh.polygons.add(len(triangles))
    mesh.polygons.foreach_set("loop_start", np.arange(0, triangles.size, 3, dtype=np.int32))
    mesh.polygons.foreach_set("loop_total", np.full(len(triangles), 3, dtype=np.int32))
    uv = np.column_stack([positions[:, 0] + positions[:, 2], positions[:, 1]]) / 3.0
    layer = mesh.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv", uv[triangles.ravel()].astype(np.float32).ravel())
    for name in slot_names:
        mesh.materials.append(bpy.data.materials.new(name))
    mesh.update()
    mesh.polygons.foreach_set("material_index", np.array(slots, dtype=np.int32))
    attribute = mesh.color_attributes.new(name="Col", type="BYTE_COLOR", domain="CORNER")
    attribute.data.foreach_set("color_srgb", np.array(colours, dtype=np.float32).ravel())
    mesh.update()
    obj = bpy.data.objects.new("SX_Bridges", mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.fbx(
        filepath=os.path.join(BUILD_DIR, "SX_Bridges.fbx"), use_selection=True, object_types={"MESH"},
        mesh_smooth_type="FACE", apply_unit_scale=True, apply_scale_options="FBX_SCALE_NONE",
        axis_forward="-Z", axis_up="Y", bake_space_transform=False, path_mode="STRIP", colors_type="SRGB")
    with open(os.path.join(BUILD_DIR, "bridges.json"), "w", encoding="utf-8") as handle:
        json.dump({"about": "Road bridge decks (build_bridges.py): outline and road surface height at each outline point.",
                   "decks": decks}, handle)
    log(f"{built} bridge decks, {len(triangles)} triangles -> SX_Bridges.fbx")
    log("done")


main()
