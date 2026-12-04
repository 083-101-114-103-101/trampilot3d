# Builds the tram model (Flexity-style low-floor tram in VBZ colours) and exports one FBX per module.
#
#   blender --background --python Tools/build-tram.py
#
# Output (RawData/tram, not committed - this script is the source):
#   SM_Tram_Cab.fbx, SM_Tram_Mid.fbx, SM_Tram_MidPanto.fbx, SM_Tram_Tail.fbx, tram.blend, preview.png
# Import into Unreal with Tools/import-tram.py.
#
# Conventions: metres, +X = direction of travel, +Z = up, doors on the right (-Y in Blender).
# Each module is 8.4 m long with its origin at the centre of the module at rail level; the game
# places five of them along the track with a 0.35 m gap that the bellows cover.
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

OUT_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "RawData", "tram"))
DATA_FILE = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Content", "Data", "Tram.json"))
SEATS = {}           # module name -> places to sit: (x, y, z of the middle of the cushion's top, looks backwards)
DOORS = {}           # module name -> doors: (x of the middle, y of the body's side, z of the threshold)
DOOR_HALF = 0.72     # half the width of a door opening
DOOR_BOTTOM, DOOR_TOP = 0.375, 2.30

BELLOWS = 0.325      # a bellows reaches this far beyond the end of a body, to the middle of the gap
LONG_HALF = 3.125    # half the body of a long module (hangs between two bogie modules, two double doors): 6.9 m with its bellows
SHORT_HALF = 1.825   # half the body of a short module (stands on a bogie): 4.3 m
END_REAR = 2.08      # the cab and tail modules' bodies reach this far behind their middle; with the nose 6.78 m
END_SHIFT = (4.2 - (END_REAR + 0.15)) / 2.0     # moves an end module so that its origin is the middle of its length
# The train from the front, and the length of each module between the points the game places it by (metres;
# the game adds a gap of 0.35 m between modules).
TRAIN = [("SM_Tram_Cab", 4.2 + END_REAR + 0.15), ("SM_Tram_Long", 2 * LONG_HALF + 0.30), ("SM_Tram_ShortPanto", 2 * SHORT_HALF + 0.30),
         ("SM_Tram_Long", 2 * LONG_HALF + 0.30), ("SM_Tram_Short", 2 * SHORT_HALF + 0.30), ("SM_Tram_Long", 2 * LONG_HALF + 0.30),
         ("SM_Tram_Tail", 4.2 + END_REAR + 0.15)]
AXIS_Z = 1.75        # height of the body axis used to decide what is "outside"
NOSE_START = 2.6     # x where the cab starts to taper
NOSE_TIP_WIDTH = 0.86   # the Flexity has a broad, nearly flat front with rounded corners

# Half cross-section from the bottom centre up to the roof centre: (half width y, height z).
RING_HALF = [
    (0.00, 0.28), (1.10, 0.28), (1.20, 0.36), (1.20, 1.00), (1.20, 1.10),
    (1.195, 2.30), (1.17, 2.85), (1.08, 3.08), (0.80, 3.20), (0.00, 3.24),
]
# What each segment of the half ring is.
ZONES = ["under", "sill", "skirt", "band", "window", "upper", "cant", "roof", "roof"]
# How far forward the nose reaches at each ring point (the windscreen leans back).
NOSE_FRONT = [4.12, 4.12, 4.18, 4.20, 4.20, 4.00, 3.80, 3.62, 3.40, 3.30]
WINDSCREEN_TOP = 2.62
WINDSCREEN_TOP_X = 3.95   # the tall windscreen leans back only a little

MATERIALS = {
    #  name            base colour (linear)     rough  metal  emission (colour, strength)
    "TramWhite":     ((0.86, 0.87, 0.88),      0.32,  0.0,   None),
    "TramBlue":      ((0.018, 0.15, 0.44),     0.30,  0.0,   None),
    "TramBlack":     ((0.012, 0.012, 0.014),   0.25,  0.0,   None),
    "TramGlass":     ((0.010, 0.013, 0.016),   0.05,  0.0,   None),
    "TramRoof":      ((0.30, 0.31, 0.32),      0.60,  0.0,   None),
    "TramRubber":    ((0.025, 0.025, 0.025),   0.90,  0.0,   None),
    "TramSteel":     ((0.16, 0.16, 0.17),      0.50,  0.8,   None),
    "TramHeadlight": ((1.00, 0.97, 0.90),      0.20,  0.0,   ((1.0, 0.95, 0.85), 12.0)),
    "TramTaillight": ((0.60, 0.02, 0.02),      0.20,  0.0,   ((1.0, 0.03, 0.02), 6.0)),
    "TramDisplay":   ((0.90, 0.90, 0.85),      0.40,  0.0,   ((1.0, 1.0, 0.95), 6.0)),
    "TramAmber":     ((0.85, 0.87, 0.90),      0.30,  0.0,   ((0.80, 0.88, 1.0), 5.0)),     # the light ring round each lamp unit (white at night, Commons photo "Testfahrt 01")
    # passenger room, seen through the windows (names must not begin with another material's name)
    # (after the interior photo of no. 4004 on Wikimedia Commons: light grey walls, a white perforated ceiling
    # with warm light along both edges, moulded wooden seats on steel frames, lime green round the doors)
    "TramLining":    ((0.66, 0.67, 0.67),      0.55,  0.0,   None),
    "TramCeiling":   ((0.80, 0.80, 0.79),      0.70,  0.0,   None),
    "TramFloor":     ((0.055, 0.058, 0.062),   0.75,  0.0,   None),
    "TramSeat":      ((0.36, 0.14, 0.04),      0.38,  0.0,   None),      # moulded plywood
    "TramShell":     ((0.45, 0.46, 0.47),      0.35,  0.9,   None),      # the seats' steel frames
    "TramBellowsIn": ((0.30, 0.31, 0.32),     0.85,  0.0,   None),      # grey folds inside the gangway
    "TramGreen":     ((0.20, 0.36, 0.05),      0.45,  0.0,   None),      # the green round the doors
    "TramYellow":    ((0.70, 0.52, 0.03),      0.50,  0.0,   None),      # the edge of the floor at a door
    "TramLed":       ((0.95, 0.80, 0.60),      0.30,  0.0,   ((1.0, 0.78, 0.52), 1.1)),
    "TramScreen":    ((0.02, 0.05, 0.15),      0.20,  0.0,   ((0.10, 0.30, 0.85), 1.2)),
    "TramRail":      ((0.55, 0.56, 0.57),      0.30,  0.9,   None),      # brushed steel
    "TramLamp":      ((0.90, 0.90, 0.85),      0.30,  0.0,   ((1.0, 0.96, 0.88), 2.5)),
    "CabInterior":   ((0.34, 0.345, 0.35),     0.70,  0.0,   None),
    "CabCeiling":    ((0.55, 0.55, 0.55),      0.80,  0.0,   None),
    "CabDash":       ((0.07, 0.072, 0.076),    0.55,  0.0,   None),
    "CabScreen":     ((0.01, 0.02, 0.04),      0.15,  0.0,   ((0.05, 0.20, 0.50), 0.35)),
    "PageLight":      ((0.30, 0.32, 0.35),     0.75,  0.0,   ((0.55, 0.60, 0.66), 0.10)),
    "PageDark":       ((0.015, 0.02, 0.03),    0.55,  0.0,   ((0.03, 0.05, 0.08), 0.10)),
    "PageBlue":      ((0.02, 0.15, 0.70),      0.75,  0.0,   ((0.03, 0.15, 0.80), 0.18)),
    "CabGrey":       ((0.30, 0.32, 0.33),      0.65,  0.0,   None),
    "CabSeat":       ((0.06, 0.09, 0.16),      0.70,  0.0,   None),
    "ButtonGreen":   ((0.05, 0.45, 0.08),      0.35,  0.0,   None),
    "ButtonYellow":  ((0.75, 0.55, 0.02),      0.35,  0.0,   None),
    "ButtonRed":     ((0.60, 0.03, 0.03),      0.35,  0.0,   None),
    "ButtonWhite":   ((0.70, 0.70, 0.68),      0.35,  0.0,   None),
}


# --------------------------------------------------------------------------- helpers

def make_materials():
    for name, (colour, roughness, metallic, emission) in MATERIALS.items():
        material = bpy.data.materials.new(name)
        try:
            material.use_nodes = True
        except Exception:  # newer Blender versions always use nodes
            pass
        bsdf = material.node_tree.nodes.get("Principled BSDF")
        bsdf.inputs["Base Color"].default_value = (*colour, 1.0)
        bsdf.inputs["Roughness"].default_value = roughness
        bsdf.inputs["Metallic"].default_value = metallic
        if emission:
            bsdf.inputs["Emission Color"].default_value = (*emission[0], 1.0)
            bsdf.inputs["Emission Strength"].default_value = emission[1]


def window_run(x0, x1, target=1.45, pillar=0.09):
    """Windows of roughly `target` width separated by narrow pillars."""
    count = max(1, round((x1 - x0) / target))
    width = (x1 - x0 - pillar * (count - 1)) / count
    spans, x = [], x0
    for index in range(count):
        spans.append((x, x + width, "window"))
        x += width
        if index < count - 1:
            spans.append((x, x + pillar, "pillar"))
            x += pillar
    return spans


def door(centre, half=0.72, frame=0.07):
    """Double door: frame, leaf, centre seal, leaf, frame."""
    return [
        (centre - half - frame, centre - half, "doorframe"),
        (centre - half, centre - 0.025, "doorglass"),
        (centre - 0.025, centre + 0.025, "doorseal"),
        (centre + 0.025, centre + half, "doorglass"),
        (centre + half, centre + half + frame, "doorframe"),
    ]


def single_door(centre, half=0.48, frame=0.07):
    """The narrow door behind the cab: one leaf."""
    return [(centre - half - frame, centre - half, "doorframe"), (centre - half, centre + half, "doorglass"),
            (centre + half, centre + half + frame, "doorframe")]


def span_kind(spans, x):
    for x0, x1, kind in spans:
        if x0 <= x < x1:
            return kind
    return "panel"


def body_material(zone, kind):
    if zone == "under":
        return "TramBlack"
    if zone == "roof":
        return "TramRoof"
    if zone == "cant":
        return "TramWhite"
    if zone == "sill":
        return "TramBlue"
    is_door = kind.startswith("door")
    if is_door and zone in ("skirt", "band", "window"):
        return "TramBlack" if kind == "doorframe" else None      # the opening: the leaves are SM_Tram_Door
    if zone == "skirt":
        return "TramBlue"
    if zone == "band":
        return "TramWhite"
    if zone == "window":
        return "TramGlass" if kind == "window" else "TramBlack"
    if zone == "upper":
        return "TramBlack" if is_door else "TramWhite"
    return "TramWhite"


def interior_material(outer):
    if outer == "TramGlass":
        return None   # look out through the windows
    if outer == "TramRoof":
        return "CabCeiling"
    return "CabInterior"


def ring_at(x, half=None, width=1.0, fronts=None, progress=0.0, inset=0.0):
    """Full ring of 18 points: bottom centre, up the right side (-Y), roof centre, down the left side (+Y)."""
    half = half or RING_HALF
    points = []
    for index, (y, z) in enumerate(half):
        px = x if fronts is None else NOSE_START + (fronts[index] - NOSE_START) * progress
        py = y * width
        pz = z
        if inset:
            radial = Vector((py, pz - AXIS_Z))
            if radial.length > 1e-6:
                radial = radial.normalized() * inset
                py -= radial.x
                pz -= radial.y
            px -= inset * progress
        points.append((px, py, pz))
    right = [Vector((px, -py, pz)) for px, py, pz in points]
    left = [Vector((px, py, pz)) for px, py, pz in points[-2:0:-1]]
    return right + left


def segment_zone(k):
    """Zone and side of ring segment k (between ring points k and k+1)."""
    return (ZONES[k], "R") if k < 9 else (ZONES[17 - k], "L")


class Builder:
    """Collects faces for one module; every face is oriented explicitly, vertices are welded at the end."""

    def __init__(self, name):
        self.name = name
        self.bm = bmesh.new()
        self.slots = []
        self.seats = []
        self.doors = []

    def slot(self, material):
        if material not in self.slots:
            self.slots.append(material)
        return self.slots.index(material)

    def face(self, points, material, ref, inward=False):
        points = [Vector(p) for p in points]
        # skip degenerate faces (collapsed rings at the centre line)
        unique = []
        for p in points:
            if all((p - q).length > 1e-5 for q in unique):
                unique.append(p)
        if len(unique) < 3:
            return None
        face = self.bm.faces.new([self.bm.verts.new(p) for p in unique])
        face.material_index = self.slot(material)
        face.normal_update()
        outward = face.calc_center_median() - Vector(ref)
        if (face.normal.dot(outward) < 0.0) != inward:
            face.normal_flip()
        return face

    def loft(self, rings, material_fn, inward=False, ref_x_max=None):
        count = len(rings[0])
        for j in range(len(rings) - 1):
            for k in range(count):
                material = material_fn(j, k)
                if material is None:
                    continue
                a, b = rings[j][k], rings[j][(k + 1) % count]
                c, d = rings[j + 1][(k + 1) % count], rings[j + 1][k]
                x = (a.x + b.x + c.x + d.x) / 4.0
                if ref_x_max is not None:
                    x = min(x, ref_x_max)
                self.face([a, b, c, d], material, (x, 0.0, AXIS_Z), inward)

    def cap_strips(self, ring, material_fn, ref, inward=False):
        """Closes a ring with horizontal strips so that every height band can have its own material."""
        for i in range(9):
            material = material_fn(i)
            if material is None:
                continue
            right_a, right_b = ring[i], ring[i + 1]
            left_a, left_b = ring[(18 - i) % 18], ring[17 - i]
            self.face([right_a, right_b, left_b, left_a], material, ref, inward)

    def box(self, x0, x1, y0, y1, z0, z1, material, faces="xXyYzZ"):
        centre = ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)
        quads = {
            "x": [(x0, y0, z0), (x0, y1, z0), (x0, y1, z1), (x0, y0, z1)],
            "X": [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)],
            "y": [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)],
            "Y": [(x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)],
            "z": [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)],
            "Z": [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)],
        }
        for key in faces:
            self.face(quads[key], material, centre)

    def beam(self, start, end, thickness, material):
        """Square bar between two points (pantograph arms)."""
        start, end = Vector(start), Vector(end)
        direction = (end - start).normalized()
        side = direction.cross(Vector((0, 1, 0)))
        if side.length < 1e-4:
            side = direction.cross(Vector((1, 0, 0)))
        side = side.normalized() * thickness / 2
        other = direction.cross(side).normalized() * thickness / 2
        centre = (start + end) / 2
        corners = [side + other, side - other, -side - other, -side + other]
        for i in range(4):
            a, b = corners[i], corners[(i + 1) % 4]
            self.face([start + a, start + b, end + b, end + a], material, centre)

    def cylinder(self, centre, radius, half_width, material, sides=20):
        """Wheel: axis along Y."""
        centre = Vector(centre)
        rim = [Vector((math.cos(2 * math.pi * i / sides) * radius, 0.0, math.sin(2 * math.pi * i / sides) * radius))
               for i in range(sides)]
        for sign in (-1, 1):
            offset = Vector((0.0, sign * half_width, 0.0))
            self.face([centre + offset + p for p in rim], material, centre)
        for i in range(sides):
            a, b = rim[i], rim[(i + 1) % sides]
            y = Vector((0.0, half_width, 0.0))
            self.face([centre + a - y, centre + b - y, centre + b + y, centre + a + y], material, centre)

    def text(self, body, size, matrix, material):
        curve = bpy.data.curves.new(self.name + "_text", "FONT")
        curve.body = body
        curve.size = size
        curve.align_x = "CENTER"
        curve.align_y = "CENTER"
        text_object = bpy.data.objects.new(self.name + "_text", curve)
        bpy.context.scene.collection.objects.link(text_object)
        bpy.context.view_layer.update()
        mesh = bpy.data.meshes.new_from_object(text_object.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        mesh.transform(matrix)
        first_new = len(self.bm.faces)
        self.bm.from_mesh(mesh)
        self.bm.faces.ensure_lookup_table()
        index = self.slot(material)
        for face in self.bm.faces[first_new:]:
            face.material_index = index
        bpy.data.objects.remove(text_object)
        bpy.data.meshes.remove(mesh)

    def finish(self, rotate_z=0.0, shift_x=0.0):
        # the tail is the cab module turned round: its seats then look backwards
        SEATS[self.name] = [(-(x - shift_x), -y, z, not back) if rotate_z else (x - shift_x, y, z, back)
                            for x, y, z, *flag in self.seats for back in (bool(flag and flag[0]),)]
        DOORS[self.name] = [(-(x - shift_x), -y, z, single) if rotate_z else (x - shift_x, y, z, single) for x, y, z, single in self.doors]
        bmesh.ops.remove_doubles(self.bm, verts=self.bm.verts, dist=0.0005)
        if shift_x:
            bmesh.ops.translate(self.bm, verts=self.bm.verts, vec=(-shift_x, 0.0, 0.0))
        if rotate_z:
            bmesh.ops.rotate(self.bm, verts=self.bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(rotate_z, 3, "Z"))
        mesh = bpy.data.meshes.new(self.name)
        self.bm.to_mesh(mesh)
        self.bm.free()
        for name in self.slots:
            mesh.materials.append(bpy.data.materials[name])
        for polygon in mesh.polygons:
            polygon.use_smooth = True
        if hasattr(mesh, "set_sharp_from_angle"):
            mesh.set_sharp_from_angle(angle=math.radians(38.0))
        obj = bpy.data.objects.new(self.name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj


# --------------------------------------------------------------------------- parts shared by the modules

def add_body(builder, x0, x1, right_spans, left_spans):
    """Straight part of the body between x0 and x1."""
    edges = {round(x0, 4), round(x1, 4)}
    for spans in (right_spans, left_spans):
        for a, b, _ in spans:
            for x in (a, b):
                if x0 < x < x1:
                    edges.add(round(x, 4))
    stations = sorted(edges)
    rings = [ring_at(x) for x in stations]

    def material(j, k):
        zone, side = segment_zone(k)
        x = (stations[j] + stations[j + 1]) / 2
        return body_material(zone, span_kind(right_spans if side == "R" else left_spans, x))

    builder.loft(rings, material)
    return rings


def add_passenger_room(builder, x0, x1, right_spans, left_spans):
    """What is seen through the windows: lining, floor, strips of light, seats and handrails."""
    edges = {round(x0, 4), round(x1, 4)}
    for spans in (right_spans, left_spans):
        for a, b, _ in spans:
            for x in (a, b):
                if x0 < x < x1:
                    edges.add(round(x, 4))
    stations = sorted(edges)
    rings = [ring_at(x, inset=0.03) for x in stations]

    def lining(j, k):
        zone, side = segment_zone(k)
        if zone == "under":
            return None
        x = (stations[j] + stations[j + 1]) / 2
        outer = body_material(zone, span_kind(right_spans if side == "R" else left_spans, x))
        if outer is None or outer == "TramGlass":
            return None                       # look in and out through the windows and the door openings
        return "TramCeiling" if outer == "TramRoof" else "TramLining"

    builder.loft(rings, lining, inward=True)
    floor = 0.37
    builder.box(x0, x1, -1.16, 1.16, 0.30, floor, "TramFloor", faces="Z")
    # warm light along both upper edges of the ceiling, steel handrails under it
    for y in (-0.93, 0.93):
        builder.box(x0 + 0.15, x1 - 0.15, y - 0.06, y + 0.06, 2.62, 2.65, "TramLed", faces="xXyYz")
    for y in (-0.42, 0.42):
        builder.beam((x0 + 0.2, y, 2.05), (x1 - 0.2, y, 2.05), 0.035, "TramRail")
    doors_right = [(a, b) for a, b, kind in right_spans if kind.startswith("door")]
    doors_left = [(a, b) for a, b, kind in left_spans if kind.startswith("door")]

    def free(x, doors):
        return all(not (a - 0.35 < x < b + 0.35) for a, b in doors)

    # seats in rows, two on the right and one on the left of the aisle, in facing pairs (vis-a-vis) as in the
    # Flexity: a moulded plywood shell (seat and back in one) on a steel pedestal, a steel grab rail on top of
    # the back. u runs from the back of a seat to its front; a seat facing backwards is mirrored.
    x = x0 + 0.55
    row = 0
    while x < x1 - 0.55:
        backwards = row % 2 == 1
        def X(u):
            return x + 0.47 - u if backwards else x + u
        def span(u0, u1):
            return tuple(sorted((X(u0), X(u1))))
        placed = False
        for y0, y1, doors in ((-1.13, -0.25, doors_right), (0.68, 1.13, doors_left)):
            if free(x, doors) and free(x + 0.45, doors):
                placed = True
                middle = (y0 + y1) / 2
                builder.box(*span(0.17, 0.27), middle - 0.03, middle + 0.03, floor, floor + 0.36, "TramShell", faces="xXyY")
                builder.box(*span(0.05, 0.40), middle - 0.10, middle + 0.10, floor + 0.34, floor + 0.37, "TramShell")
                builder.box(*span(0.02, 0.46), y0 + 0.02, y1 - 0.02, floor + 0.38, floor + 0.43, "TramSeat")
                builder.box(*span(0.40, 0.47), y0 + 0.02, y1 - 0.02, floor + 0.40, floor + 0.44, "TramSeat")     # rounded front edge
                for k in range(4):                    # the back leans and curves a little
                    z0, z1 = floor + 0.43 + k * 0.12, floor + 0.43 + (k + 1) * 0.12
                    lean = 0.035 * k
                    builder.box(*span(-lean - 0.02, -lean + 0.025), y0 + 0.02, y1 - 0.02, z0, z1 + 0.005, "TramSeat")
                builder.beam((X(-0.16), y0 + 0.06, floor + 0.93), (X(-0.16), y1 - 0.06, floor + 0.93), 0.028, "TramRail")
                for y in (y0 + 0.06, y1 - 0.06):
                    builder.beam((X(-0.16), y, floor + 0.93), (X(-0.10), y, floor + 0.80), 0.022, "TramRail")
                if not backwards:
                    # a floor-to-ceiling pole at the aisle corner of each facing bay, with a red stop button
                    # at hand height on the aisle side (as in the VBZ Flexity)
                    py, out = (y1 + 0.03, 1.0) if y0 < 0.0 else (y0 - 0.03, -1.0)
                    builder.beam((X(-0.10), py, floor), (X(-0.10), py, 2.62), 0.019, "TramRail")
                    b0, b1 = sorted((py, py + out * 0.045))
                    builder.box(X(-0.10) - 0.03, X(-0.10) + 0.03, b0, b1, floor + 1.02, floor + 1.12, "ButtonRed", faces="xXyYzZ")
                    c0, c1 = sorted((py + out * 0.045, py + out * 0.05))
                    builder.box(X(-0.10) - 0.018, X(-0.10) + 0.018, c0, c1, floor + 1.05, floor + 1.09, "ButtonWhite", faces="xXyYzZ")
                places = [middle] if y1 - y0 < 0.6 else [y0 + 0.22, y1 - 0.22]
                builder.seats.extend((X(0.27), y, floor + 0.45, backwards) for y in places)
        # facing seats need room for the knees between them; back-to-back seats stand close
        x += (1.12 if not backwards else 0.62) if placed else 0.82
        row = row + 1 if placed else 0

    # at every door: lime green panels on both sides, a yellow edge on the floor, steel posts
    for doors, side in ((doors_right, -1), (doors_left, 1)):
        for a, b in doors:
            for x in (a - 0.06, b + 0.06):
                builder.box(x - 0.05, x + 0.05, side * 1.10 - 0.02, side * 1.10 + 0.02, floor, 2.40, "TramGreen")
            y_lo, y_hi = sorted((side * 1.02, side * 1.15))
            builder.box(a, b, y_lo, y_hi, floor, floor + 0.004, "TramYellow", faces="Z")
    for doors, y in ((doors_right, -0.55), (doors_left, 0.55)):
        if doors:
            for x in (min(a for a, _ in doors) - 0.12, max(b for _, b in doors) + 0.12):
                if x0 + 0.1 < x < x1 - 0.1:
                    builder.beam((x, y, floor), (x, y, 2.62), 0.035, "TramRail")
            # a next-stop screen hangs from the ceiling over the door
            centre = (min(a for a, _ in doors) + max(b for _, b in doors)) / 2
            if x0 + 0.4 < centre < x1 - 0.4:
                builder.box(centre - 0.24, centre + 0.24, y * 0.2 - 0.03, y * 0.2 + 0.03, 2.30, 2.58, "TramBlack")
                builder.box(centre - 0.21, centre + 0.21, y * 0.2 - 0.034, y * 0.2 + 0.034, 2.34, 2.54, "TramScreen", faces="yY")
                builder.beam((centre, y * 0.2, 2.58), (centre, y * 0.2, 2.68), 0.02, "TramRail")


def add_bellows(builder, x_body, direction):
    """Ribbed rubber gangway from the end of the body to the middle of the gap."""
    def shrink(scale):
        return [(y * scale, (z - AXIS_Z) * scale + AXIS_Z) for y, z in RING_HALF]

    steps = 5
    rings = []
    for i in range(steps + 1):
        x = x_body + direction * BELLOWS * i / steps
        rings.append(ring_at(x, half=shrink(0.955 if i % 2 == 0 else 0.90)))
    builder.loft(rings, lambda j, k: "TramRubber")
    # the inside of the gangway: grey folds round an open passage to the next module (Commons photo of no. 4004)
    inner = []
    for i in range(steps + 1):
        x = x_body + direction * BELLOWS * i / steps
        inner.append(ring_at(x, half=shrink(0.92 if i % 2 == 0 else 0.87)))
    builder.loft(inner, lambda j, k: "TramBellowsIn", inward=True)
    # the end of the body: a light grey portal with an opening 1.3 m wide and 2 m high
    xa, xb = sorted((x_body, x_body - direction * 0.04))
    floor, head, half_open = 0.37, 2.37, 0.65
    builder.box(xa, xb, -1.17, -half_open, 0.30, 3.05, "TramLining")
    builder.box(xa, xb, half_open, 1.17, 0.30, 3.05, "TramLining")
    builder.box(xa, xb, -half_open, half_open, head, 3.05, "TramLining")
    builder.box(xa, xb, -half_open, half_open, 0.30, floor, "TramFloor")
    fa, fb = sorted((x_body, x_body + direction * BELLOWS))
    builder.box(fa, fb, -half_open, half_open, 0.30, floor, "TramFloor", faces="Z")       # the turntable floor


SIDE_Y = 1.20        # half width of the body at the skirt and the window band
FLEET_NUMBER = "4012"


def side_text(builder, body, size, x, z, side, material, y=SIDE_Y + 0.004):
    """Lettering on a side of the body. side: -1 = right (doors), 1 = left."""
    right = Vector((-side, 0.0, 0.0))
    up = Vector((0.0, 0.0, 1.0))
    normal = right.cross(up)
    matrix = Matrix((
        (right.x, up.x, normal.x, x),
        (right.y, up.y, normal.y, side * y),
        (right.z, up.z, normal.z, z),
        (0.0, 0.0, 0.0, 1.0)))
    builder.text(body, size, matrix, material)


def side_plate(builder, side, x0, x1, z0, z1, material, out=0.006):
    """Thin plate lying on a side of the body."""
    y0, y1 = sorted((side * (SIDE_Y - 0.03), side * (SIDE_Y + out)))
    builder.box(x0, x1, y0, y1, z0, z1, material, faces="xXzZ" + ("y" if side < 0 else "Y"))


def add_door_details(builder, centre, side, half=0.72):
    """What makes a door read as a door: step plate, header with a light strip, push buttons, handle bars."""
    side_plate(builder, side, centre - half - 0.07, centre + half + 0.07, 0.335, 0.375, "TramSteel", out=0.03)   # step
    side_plate(builder, side, centre - half, centre + half, 0.375, 0.39, "ButtonYellow", out=0.031)
    side_plate(builder, side, centre - half - 0.07, centre + half + 0.07, 2.22, 2.30, "TramBlack", out=0.012)    # header
    side_plate(builder, side, centre - half + 0.05, centre + half - 0.05, 2.245, 2.262, "TramDisplay", out=0.016)  # door light
    builder.doors.append((centre, side * SIDE_Y, DOOR_BOTTOM, half < 0.6))


def build_door_leaf(name="SM_Tram_Door", width=DOOR_HALF - 0.025):
    """One door leaf, for the right-hand side of the tram: from its closing edge at x = 0 towards +X, outside
    towards -Y, threshold at z = 0. As in the photos: a white frame, a tall pane, a second pane below the bar.
    The game puts two at every double door (the second mirrored) and slides them apart when the doors open."""
    builder = Builder(name)
    height = DOOR_TOP - DOOR_BOTTOM
    out, back = -0.012, 0.030
    bar = 0.62          # the bar between the two panes
    for x0, x1, z0, z1 in ((0.0, width, 0.0, 0.10), (0.0, width, height - 0.07, height), (0.0, 0.055, 0.10, height - 0.07),
                           (width - 0.055, width, 0.10, height - 0.07), (0.055, width - 0.055, bar, bar + 0.07)):
        builder.box(x0, x1, out, back, z0, z1, "TramWhite")
    for z0, z1 in ((0.10, bar), (bar + 0.07, height - 0.07)):
        builder.face([(0.055, 0.0, z0), (width - 0.055, 0.0, z0), (width - 0.055, 0.0, z1), (0.055, 0.0, z1)],
                     "TramGlass", (width / 2, 1.0, height / 2))
        builder.face([(0.055, 0.012, z0), (width - 0.055, 0.012, z0), (width - 0.055, 0.012, z1), (0.055, 0.012, z1)],
                     "TramGlass", (width / 2, -1.0, height / 2))
    builder.box(-0.012, 0.0, out + 0.004, back - 0.004, 0.0, height, "TramRubber")                      # seal at the closing edge
    builder.box(0.065, 0.155, out - 0.012, out, 0.705, 0.795, "ButtonYellow", faces="xXyzZ")            # push button
    builder.box(0.088, 0.132, out - 0.016, out - 0.012, 0.728, 0.772, "ButtonGreen", faces="xXyzZ")
    sides = 12
    ring = [(width / 2 + 0.085 * math.cos(2 * math.pi * k / sides), -0.004, 1.25 + 0.085 * math.sin(2 * math.pi * k / sides)) for k in range(sides)]
    builder.face(ring, "ButtonYellow", (width / 2, 1.0, 1.25))
    builder.box(width - 0.10, width - 0.076, back, back + 0.03, 0.30, 1.72, "TramRail", faces="xXYzZ")  # handle bar inside
    return builder.finish()


def add_side_graphics(builder, x0, x1, logo_x=None, sign_x=None, number_x=None):
    """Seams, lettering and the route sign on both sides of a module's straight body."""
    for side in (-1, 1):
        # panel seams in the skirt and a dark rubbing strip along its lower edge
        x = x0 + 1.3
        while x < x1 - 0.6:
            side_plate(builder, side, x - 0.004, x + 0.004, 0.40, 0.99, "TramBlack", out=0.002)
            x += 1.54
        side_plate(builder, side, x0 + 0.02, x1 - 0.02, 0.36, 0.40, "TramRubber", out=0.010)
        if logo_x is not None:
            side_text(builder, "VBZ", 0.17, logo_x, 0.72, side, "TramWhite")
        if number_x is not None:
            side_text(builder, FLEET_NUMBER, 0.11, number_x, 0.55, side, "TramWhite")
    if sign_x is not None:
        # route sign above the windows on the door side
        y0, y1 = -1.205, -1.16
        builder.box(sign_x - 0.85, sign_x + 0.85, y0, y1, 2.44, 2.72, "TramBlack", faces="xXyzZ")
        # (the line and destination are lit by the game: ATramPawn::MakeDestinationSigns)


def add_rounded_hood(builder, x0, x1, half_width, z0, z1, corner=0.2, nose=0.17, arc=5):
    """A box with rounded top edges along its length, whose front rounds in over its last `nose` metres in plan
    and elevation, closed by a rounded front face. Open at the back and the bottom (it sits on the cab)."""
    def ring(inset):
        w, top, r = half_width - inset, z1 - inset, max(0.02, corner - inset * 0.5)
        points = [(w, z0)]
        for i in range(arc + 1):                      # right top corner, from the side up to the roof
            a = math.radians(90.0 * i / arc)
            points.append((w - r + r * math.cos(a), top - r + r * math.sin(a)))
        for i in range(arc + 1):                      # left top corner
            a = math.radians(90.0 + 90.0 * i / arc)
            points.append((-w + r + r * math.cos(a), top - r + r * math.sin(a)))
        points.append((-w, z0))
        return points
    stations = [(x0, 0.0)]
    for i in range(arc + 1):
        a = math.radians(90.0 * i / arc)
        stations.append((x1 - nose + nose * math.sin(a), nose * (1.0 - math.cos(a))))
    rings = [[(x, y, z) for y, z in ring(inset)] for x, inset in stations]
    centre = ((x0 + x1) / 2.0, 0.0, (z0 + z1) / 2.0)
    for j in range(len(rings) - 1):
        for k in range(len(rings[0]) - 1):
            builder.face([rings[j][k], rings[j][k + 1], rings[j + 1][k + 1], rings[j + 1][k]], "TramWhite", centre)
    builder.face(list(reversed(rings[-1])), "TramWhite", centre)


def add_roof_box(builder, x0, x1, half_width=1.0, height=0.30):
    """The fairing along the roof edge that hides the equipment, and the dark equipment deck between."""
    # the side panels with their top edge rounded inwards (as flat-topped boxes they read as planks from outside)
    top, r, thick, arc = 3.21 + height, 0.07, 0.06, 4
    for side in (-1, 1):
        profile = [(half_width, 3.05)]
        for i in range(arc + 1):
            a = math.radians(90.0 * i / arc)
            profile.append((half_width - r + r * math.cos(a), top - r + r * math.sin(a)))
        profile += [(half_width - thick - 0.02, top), (half_width - thick, top - 0.03), (half_width - thick, 3.05)]
        profile = [(side * y, z) for y, z in profile]
        centre = ((x0 + x1) / 2.0, side * (half_width - thick / 2.0), (3.05 + top) / 2.0)
        for k in range(len(profile) - 1):
            (ya, za), (yb, zb) = profile[k], profile[k + 1]
            builder.face([(x0, ya, za), (x0, yb, zb), (x1, yb, zb), (x1, ya, za)], "TramWhite", centre)
        for x in (x0, x1):
            builder.face([(x, y, z) for y, z in profile], "TramWhite", centre)
    builder.box(x0, x1, -half_width + 0.06, half_width - 0.06, 3.19, 3.21 + height - 0.10, "TramRoof", faces="xXZ")


def add_bogie(builder, x_centre):
    """Bogie: frame, four wheels with their bearings, and the magnetic track brakes between the wheels."""
    builder.box(x_centre - 1.25, x_centre + 1.25, -0.80, 0.80, 0.10, 0.30, "TramSteel", faces="xXyYz")
    for y in (-0.535, 0.535):
        for dx in (-0.90, 0.90):
            builder.cylinder((x_centre + dx, y, 0.30), 0.30, 0.055, "TramSteel")
            # axle box outside the wheel
            outer = y + (0.14 if y > 0 else -0.14)
            builder.box(x_centre + dx - 0.13, x_centre + dx + 0.13, min(y, outer), max(y, outer), 0.20, 0.42, "TramBlack")
        # side beam of the frame, and the brake shoe hanging just above the rail
        side = 0.74 if y > 0 else -0.74
        builder.box(x_centre - 1.15, x_centre + 1.15, side - 0.05, side + 0.05, 0.24, 0.40, "TramSteel")
        builder.box(x_centre - 0.45, x_centre + 0.45, y - 0.05, y + 0.05, 0.035, 0.11, "TramBlack")


def add_underfloor(builder, x0, x1):
    """Dark equipment boxes under the floor, so that the body does not seem to float above the track."""
    builder.box(x0 + 0.15, x1 - 0.15, -1.04, 1.04, 0.13, 0.29, "TramBlack", faces="xXyYz")


def nose_rings(inset=0.0):
    """Rings of the tapering nose, from NOSE_START to the tip."""
    samples = [0.0, 0.12, 0.24, 0.30, 0.345, 0.385, 0.42, 0.52, 0.64, 0.76, 0.84, 0.90, 0.95, 1.0]   # dense at the front corners
    rings, params = [], []
    for s in samples:
        theta = s * math.pi / 2
        t = min(1.0, s / 0.42)
        t = t * t * (3 - 2 * t)                    # the windscreen grows taller towards the front
        half = list(RING_HALF)
        half[5] = (1.195 - 0.011 * t, 2.30 + (WINDSCREEN_TOP - 2.30) * t)
        fronts = list(NOSE_FRONT)
        fronts[5] = NOSE_FRONT[5] + (WINDSCREEN_TOP_X - NOSE_FRONT[5]) * t
        width = NOSE_TIP_WIDTH + (1.0 - NOSE_TIP_WIDTH) * math.cos(theta)
        rings.append(ring_at(NOSE_START, half=half, width=width, fronts=fronts, progress=math.sin(theta), inset=inset))
        params.append(s)
    return rings, params


def nose_material(zone, s, is_tail):
    if zone == "under":
        return "TramBlack"
    if zone == "roof":
        return "TramRoof"
    if zone == "cant":
        return "TramWhite"
    if zone in ("sill", "skirt"):
        return "TramBlue"
    if zone == "band":
        return "TramWhite"
    if zone == "window":
        # side window, A-pillar, then the windscreen wrapping around the corner
        return "TramBlack" if 0.345 <= s < 0.385 else "TramGlass"     # a slim A pillar
    if zone == "upper":
        return "TramBlack" if s >= 0.30 else "TramWhite"
    return "TramWhite"


def add_nose(builder, is_tail):
    rings, params = nose_rings()

    def material(j, k):
        zone, _ = segment_zone(k)
        return nose_material(zone, (params[j] + params[j + 1]) / 2, is_tail)

    builder.loft(rings, material, ref_x_max=NOSE_START)

    def tip_material(i):
        return {"under": "TramBlack", "sill": "TramBlue", "skirt": "TramBlue", "band": "TramWhite",
                "window": "TramGlass", "upper": "TramBlack", "cant": "TramWhite", "roof": "TramRoof"}[ZONES[i]]

    tip = rings[-1]
    builder.cap_strips(tip, tip_material, (NOSE_START, 0.0, AXIS_Z))

    # A white band under the windscreen carries the lights: three lamps a side, as in the photos.
    light = "TramTaillight" if is_tail else "TramHeadlight"
    x_front = NOSE_FRONT[3] + 0.004
    half_tip = 1.20 * NOSE_TIP_WIDTH
    builder.box(x_front - 0.02, x_front + 0.012, -half_tip + 0.04, half_tip - 0.04, 1.08, 1.12, "TramWhite", faces="XyYzZ")
    # Each corner carries a white rounded light unit with three round lamps, outlined by a thin amber light
    # (Commons photo ADVL2324549 of a new Flexity in the depot).
    for sign in (-1, 1):
        centre = sign * 0.66
        builder.box(x_front + 0.004, x_front + 0.022, centre - 0.27, centre + 0.27, 0.90, 1.05, "TramWhite", faces="XyYzZ")
        for y0, y1, z0, z1 in ((centre - 0.29, centre + 0.29, 1.05, 1.065), (centre - 0.29, centre + 0.29, 0.885, 0.90),
                               (centre - 0.29, centre - 0.27, 0.90, 1.05), (centre + 0.27, centre + 0.29, 0.90, 1.05)):
            builder.box(x_front + 0.004, x_front + 0.024, y0, y1, z0, z1, "TramAmber", faces="XyYzZ")
        for index in range(3):
            y = centre + sign * (-0.13 + index * 0.13)
            builder.box(x_front + 0.020, x_front + 0.034, y - 0.045, y + 0.045, 0.93, 1.02, light if index < 2 else "TramSteel", faces="XyYzZ")
            builder.box(x_front + 0.018, x_front + 0.030, y - 0.055, y + 0.055, 0.92, 1.03, "TramSteel", faces="XyYzZ")
    builder.box(x_front + 0.010, x_front + 0.020, -0.10, 0.10, 0.93, 1.07, "TramBlue", faces="XyYzZ")      # the city's crest
    if not is_tail:
        # rear-view camera housings on short arms at the upper front corners of the cab
        for sign in (-1, 1):
            arm_y0, arm_y1 = sorted((sign * 1.16, sign * 1.36))
            builder.box(3.70, 3.76, arm_y0, arm_y1, 2.40, 2.45, "TramBlack")
            y0, y1 = sorted((sign * 1.30, sign * 1.42))
            builder.box(3.66, 3.88, y0, y1, 2.28, 2.52, "TramBlack")
            builder.box(3.655, 3.665, y0 + 0.02, y1 - 0.02, 2.34, 2.46, "TramGlass", faces="x")
    # (the windscreen wiper moves, so the game adds it: ATramPawn::UpdateWiper)

    # The tall front of the Flexity: the roof fairing comes forward over the windscreen as a white box, and the
    # black destination display fills its face - line number above, destination below.
    # (modelled with rounded edges: as a box its razor corners made the front read as a block from outside)
    add_rounded_hood(builder, 3.00, 3.97, 0.99, 2.60, 3.50, corner=0.20, nose=0.17)
    builder.box(3.97, 3.985, -0.76, 0.76, 2.70, 3.27, "TramBlack", faces="XyYzZ")

    def on_front(z):
        return Matrix(((0.0, 0.0, 1.0, 3.99), (1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, z), (0.0, 0.0, 0.0, 1.0)))

    # line and destination: lit by the game (ATramPawn::MakeDestinationSigns), so that every tram shows its own
    return rings, params


def add_cab_interior(builder, right_spans, left_spans):
    """What the driver sees: inner lining of the cab, the desk and its instrument binnacle."""
    inset = 0.025
    # lining of the straight cab section
    stations = [1.55, 2.1, NOSE_START]
    rings = [ring_at(x, inset=inset) for x in stations]

    def straight_material(j, k):
        zone, side = segment_zone(k)
        if zone == "under":
            return None
        x = (stations[j] + stations[j + 1]) / 2
        return interior_material(body_material(zone, span_kind(right_spans if side == "R" else left_spans, x)))

    builder.loft(rings, straight_material, inward=True)

    # lining of the nose: pillars, header above the windscreen, panel below it
    rings, params = nose_rings(inset=inset)

    def nose_lining(j, k):
        zone, _ = segment_zone(k)
        if zone == "under":
            return None
        return interior_material(nose_material(zone, (params[j] + params[j + 1]) / 2, False))

    builder.loft(rings, nose_lining, inward=True, ref_x_max=NOSE_START)

    def tip_lining(i):
        zone = ZONES[i]
        if zone in ("under", "window"):
            return None
        return "CabCeiling" if zone == "roof" else "CabInterior"

    builder.cap_strips(rings[-1], tip_lining, (NOSE_START, 0.0, AXIS_Z), inward=True)

    # Driver's desk: follows the inside of the nose at windscreen-sill height.
    desk_top, desk_bottom, desk_back = 1.20, 0.75, 3.12
    outline = []
    for s in [0.22, 0.30, 0.42, 0.52, 0.64, 0.76, 0.88, 1.0]:
        theta = s * math.pi / 2
        width = NOSE_TIP_WIDTH + (1.0 - NOSE_TIP_WIDTH) * math.cos(theta)
        x = NOSE_START + (NOSE_FRONT[4] - NOSE_START) * math.sin(theta) - 0.04
        outline.append((max(x, desk_back), 1.20 * width - 0.04))
    plan = [(x, -y) for x, y in outline] + [(x, y) for x, y in reversed(outline)]
    centre = (3.5, 0.0, 1.0)
    builder.face([(x, y, desk_top) for x, y in plan], "CabDash", (3.5, 0.0, 0.0))
    back_right, back_left = plan[0], plan[-1]
    builder.face([(back_right[0], back_right[1], desk_bottom), (back_left[0], back_left[1], desk_bottom),
                  (back_left[0], back_left[1], desk_top), (back_right[0], back_right[1], desk_top)],
                 "CabDash", (4.5, 0.0, 1.0))
    # Instrument hood as in the Flexity: three screens in a row, the outer two turned towards the driver.
    # Seen from the seat: diagnostics on the left, speedometer in the middle, radio screen and a row of
    # buttons on the right. (+Y is the left of the driver.)
    ahead = (6.0, 0.0, 1.35)     # faces towards the driver point away from here
    z0, z1 = desk_top, 1.52

    def panel(xa, ya, xb, yb):
        """Upright panel between two points of the plan, with its top and back; returns a point mapper."""
        depth = 0.22
        builder.face([(xa, ya, z0), (xb, yb, z0), (xb, yb, z1), (xa, ya, z1)], "CabDash", ahead)
        builder.face([(xa, ya, z1), (xb, yb, z1), (xb + depth, yb, z1 - 0.10), (xa + depth, ya, z1 - 0.10)], "CabDash", (3.3, 0.0, 0.0))
        builder.face([(xa + depth, ya, z0), (xb + depth, yb, z0), (xb + depth, yb, z1 - 0.10), (xa + depth, ya, z1 - 0.10)], "CabDash", (2.0, 0.0, 1.3))

        def at(u, z, lift=0.004):
            # u: 0 at (xa, ya) .. 1 at (xb, yb); lifted a little towards the driver
            return (xa + (xb - xa) * u - lift, ya + (yb - ya) * u, z)
        return at

    def rect(at, u0, u1, za, zb, material, lift=0.004):
        builder.face([at(u0, za, lift), at(u1, za, lift), at(u1, zb, lift), at(u0, zb, lift)], material, ahead)

    left = panel(2.98, 0.86, 3.22, 0.30)
    middle = panel(3.22, 0.28, 3.22, -0.28)
    right = panel(3.22, -0.30, 2.98, -0.86)
    for y in (0.29, -0.29):      # close the joints between the panels
        builder.box(3.215, 3.44, y - 0.012, y + 0.012, z0, z1 - 0.10, "CabDash", faces="xZ")
    # left: vehicle diagnostics, a light page with a darker title bar
    rect(left, 0.14, 0.86, 1.25, 1.47, "PageDark")
    rect(left, 0.14, 0.86, 1.435, 1.47, "CabGrey", lift=0.006)
    # (the lines of text on the left and right screens are written by the game: ATramPawn::UpdateCabScreens)
    for module in range(7):                    # the row of little tram modules along the top
        rect(left, 0.50 + module * 0.05, 0.54 + module * 0.05, 1.441, 1.464, "PageLight", lift=0.008)
    # middle: speedometer between two blue bars
    rect(middle, 0.16, 0.84, 1.25, 1.47, "PageDark")
    for key in range(6):                       # soft keys along the bottom
        rect(middle, 0.19 + key * 0.11, 0.27 + key * 0.11, 1.262, 1.290, "CabGrey", lift=0.006)
    rect(middle, 0.16, 0.30, 1.30, 1.47, "PageBlue", lift=0.006)
    rect(middle, 0.70, 0.84, 1.30, 1.47, "PageBlue", lift=0.006)
    rect(middle, 0.40, 0.60, 1.34, 1.45, "CabDash", lift=0.006)
    rect(middle, 0.43, 0.57, 1.36, 1.43, "PageDark", lift=0.008)
    # right: radio screen, and below it the buttons: points, send, close, all doors, pantograph, emergency
    rect(right, 0.18, 0.80, 1.32, 1.48, "PageDark")
    rect(right, 0.18, 0.80, 1.455, 1.48, "CabGrey", lift=0.006)
    for index, button in enumerate(("ButtonWhite", "ButtonGreen", "ButtonYellow", "ButtonWhite", "ButtonYellow", "TramBlack", "ButtonRed")):
        u = 0.14 + index * 0.115
        rect(right, u, u + 0.075, 1.235, 1.285, button, lift=0.012)

    # Left side console: a dark panel of rotary switches with the red emergency stop at the front.
    builder.box(2.05, 3.10, 0.74, 1.16, 0.70, 1.03, "CabDash", faces="xyZ")
    builder.box(2.15, 3.02, 0.80, 1.10, 1.03, 1.036, "TramBlack", faces="xXyYZ")
    for index in range(6):
        x = 2.24 + index * 0.13
        builder.box(x, x + 0.05, 0.86, 0.91, 1.036, 1.062, "TramSteel", faces="xXyYZ")
        builder.box(x, x + 0.05, 0.98, 1.03, 1.036, 1.056, "ButtonWhite", faces="xXyYZ")
    builder.box(2.93, 2.99, 0.84, 0.90, 1.036, 1.085, "ButtonRed", faces="xXyYZ")
    # Right side: storage tray
    builder.box(2.05, 3.10, -1.16, -0.74, 0.70, 1.00, "CabDash", faces="xYZ")
    builder.box(2.30, 2.95, -1.10, -0.82, 1.00, 1.006, "CabGrey", faces="xXyYZ")

    # Seat with two armrests; the master controller, a lever with a ball, stands on the left one.
    builder.box(1.55, 2.08, -0.26, 0.26, 0.62, 0.78, "CabSeat")
    builder.box(1.44, 1.56, -0.26, 0.26, 0.70, 1.55, "CabSeat")
    for sign in (-1, 1):
        y0, y1 = sorted((sign * 0.30, sign * 0.47))
        builder.box(1.62, 2.42, y0, y1, 0.62, 0.98, "CabGrey")
        builder.box(1.62, 2.02, y0, y1, 0.98, 1.03, "CabDash")
    builder.box(2.10, 2.38, 0.31, 0.46, 0.98, 0.995, "TramBlack", faces="xXyYZ")
    builder.beam((2.20, 0.385, 0.99), (2.31, 0.385, 1.13), 0.022, "TramSteel")
    builder.box(2.285, 2.345, 0.355, 0.415, 1.12, 1.18, "TramBlack")
    builder.box(2.12, 2.36, -0.45, -0.32, 0.98, 0.99, "TramBlack", faces="xXyYZ")
    for row in range(3):
        for column in range(2 + row % 2):
            builder.box(2.17 + row * 0.06, 2.20 + row * 0.06, -0.43 + column * 0.04, -0.405 + column * 0.04, 0.99, 0.998, "ButtonWhite", faces="xXyYZ")


def add_pantograph(builder):
    builder.box(-0.9, 0.9, -0.55, 0.55, 3.45, 3.53, "TramSteel")
    for y in (-0.42, 0.42):
        builder.beam((-0.75, y, 3.53), (0.55, y * 0.6, 4.55), 0.05, "TramSteel")       # lower arm
        builder.beam((0.55, y * 0.6, 4.55), (-0.15, y * 0.5, 5.58), 0.04, "TramSteel")  # upper arm
    builder.beam((0.55, -0.26, 4.55), (0.55, 0.26, 4.55), 0.04, "TramSteel")
    # collector head with two carbon strips
    for x in (-0.30, 0.0):
        builder.box(x - 0.025, x + 0.025, -0.80, 0.80, 5.585, 5.63, "TramBlack")
    builder.beam((-0.30, -0.5, 5.60), (0.0, -0.5, 5.60), 0.03, "TramSteel")
    builder.beam((-0.30, 0.5, 5.60), (0.0, 0.5, 5.60), 0.03, "TramSteel")


# --------------------------------------------------------------------------- modules

def build_long(name):
    """A long module that hangs between two bogie modules: two double doors on the right."""
    builder = Builder(name)
    half = LONG_HALF
    plain = [(-half, -half + 0.15, "panel")] + window_run(-half + 0.15, half - 0.15) + [(half - 0.15, half, "panel")]
    right = ([(-half, -half + 0.15, "panel"), (-half + 0.15, -2.47, "window"), (-2.47, -2.41, "pillar")] + door(-1.62)
             + [(-0.83, -0.77, "pillar")] + window_run(-0.77, 0.77) + [(0.77, 0.83, "pillar")] + door(1.62)
             + [(2.41, 2.47, "pillar"), (2.47, half - 0.15, "window"), (half - 0.15, half, "panel")])
    add_body(builder, -half, half, right, plain)
    add_bellows(builder, half, 1)
    add_bellows(builder, -half, -1)
    add_roof_box(builder, -half + 0.05, half - 0.05)
    for centre in (-1.62, 1.62):
        add_door_details(builder, centre, -1)
    add_side_graphics(builder, -half, half, sign_x=0.0)
    add_passenger_room(builder, -half + 0.02, half - 0.02, right, plain)
    add_underfloor(builder, -half, half)
    return builder.finish()


def build_short(name, with_pantograph):
    """A short module on a bogie: windows only."""
    builder = Builder(name)
    half = SHORT_HALF
    plain = [(-half, -half + 0.15, "panel")] + window_run(-half + 0.15, half - 0.15) + [(half - 0.15, half, "panel")]
    add_body(builder, -half, half, plain, plain)
    add_bellows(builder, half, 1)
    add_bellows(builder, -half, -1)
    add_roof_box(builder, -half + 0.05, half - 0.05)
    if with_pantograph:
        add_pantograph(builder)
    add_bogie(builder, 0.0)
    add_side_graphics(builder, -half, half, logo_x=0.0)
    add_passenger_room(builder, -half + 0.02, half - 0.02, plain, plain)
    add_underfloor(builder, -half, half)
    return builder.finish()


def build_end(name, is_tail):
    """Cab module, or the tail (built the same way and turned round, with its door on the other side)."""
    builder = Builder(name)
    rear = -END_REAR
    start = [(rear, rear + 0.15, "panel")]
    if is_tail:
        # a double door (on the right once the module is turned round)
        left = (start + [(rear + 0.15, -1.45, "window"), (-1.45, -1.39, "pillar")] + door(-0.60) + [(0.19, 0.25, "pillar")]
                + window_run(0.25, NOSE_START))
        right = start + window_run(rear + 0.15, NOSE_START)
    else:
        cab = [(1.55, NOSE_START, "window")]          # the cab's side window
        right = (start + window_run(rear + 0.15, -0.20) + [(-0.20, -0.13, "pillar")] + single_door(0.42)
                 + [(0.97, 1.55, "panel")] + cab)     # the wall between passengers and cab
        left = start + window_run(rear + 0.15, 1.25) + [(1.25, 1.55, "panel")] + cab
    add_body(builder, rear, NOSE_START, right, left)
    add_bellows(builder, rear, -1)
    add_nose(builder, is_tail)
    add_roof_box(builder, rear + 0.05, NOSE_START - 0.3)
    add_bogie(builder, 0.9)
    if is_tail:
        add_door_details(builder, -0.60, 1)
    else:
        add_door_details(builder, 0.42, -1, half=0.48)
    add_side_graphics(builder, rear, NOSE_START, logo_x=-1.1 if is_tail else None, number_x=2.0)
    # black rubber bumper and the fleet number on the front
    builder.box(NOSE_FRONT[2] - 0.05, NOSE_FRONT[2] + 0.035, -0.80, 0.80, 0.36, 0.50, "TramRubber", faces="XyYzZ")
    front = Matrix(((0.0, 0.0, 1.0, NOSE_FRONT[3] + 0.006), (1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.62), (0.0, 0.0, 0.0, 1.0)))
    builder.text(FLEET_NUMBER, 0.10, front, "TramWhite")
    # camera pods instead of mirrors
    builder.box(1.85, 2.05, 1.19, 1.33, 2.36, 2.50, "TramBlack")
    add_underfloor(builder, rear, NOSE_START + 0.9)
    if is_tail:
        add_passenger_room(builder, rear + 0.02, NOSE_START, right, left)
    else:
        add_passenger_room(builder, rear + 0.02, 0.97, right, left)
        # the wall between the passengers and the cab
        builder.box(1.25, 1.31, -1.16, 1.16, 0.37, 3.0, "TramLining", faces="xX")
        add_cab_interior(builder, right, left)
        builder.box(1.85, 2.05, -1.33, -1.19, 2.36, 2.50, "TramBlack")
    return builder.finish(rotate_z=math.pi if is_tail else 0.0, shift_x=END_SHIFT)


# --------------------------------------------------------------------------- scene, preview, export

def export_fbx(obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.fbx(
        filepath=os.path.join(OUT_DIR, obj.name + ".fbx"),
        use_selection=True,
        object_types={"MESH"},
        mesh_smooth_type="FACE",
        use_mesh_modifiers=True,
        apply_unit_scale=True,
        apply_scale_options="FBX_SCALE_NONE",
        axis_forward="-Z",
        axis_up="Y",
        bake_space_transform=False,
    )


def render_preview(modules):
    """Lines the five modules up as in the game and renders a picture to check the shape."""
    scene = bpy.context.scene
    order = [modules[name] for name, _ in TRAIN]
    copies = []
    for index, source in enumerate(order):
        copy = bpy.data.objects.new(f"Preview_{index}", source.data)
        copy.location = (17.5 - index * 8.75, 0.0, 0.0)
        scene.collection.objects.link(copy)
        copies.append(copy)
    for source in modules.values():
        source.hide_render = True

    ground = bpy.data.meshes.new("PreviewGround")
    ground.from_pydata([(-80, -80, 0), (80, -80, 0), (80, 80, 0), (-80, 80, 0)], [], [(0, 1, 2, 3)])
    ground_material = bpy.data.materials.new("PreviewGround")
    ground_material.diffuse_color = (0.25, 0.25, 0.26, 1.0)
    ground.materials.append(ground_material)
    ground_object = bpy.data.objects.new("PreviewGround", ground)
    scene.collection.objects.link(ground_object)

    sun_data = bpy.data.lights.new("PreviewSun", "SUN")
    sun_data.energy = 4.0
    sun = bpy.data.objects.new("PreviewSun", sun_data)
    sun.rotation_euler = (math.radians(50), 0.0, math.radians(-60))
    scene.collection.objects.link(sun)

    world = bpy.data.worlds.new("PreviewWorld")
    try:
        world.use_nodes = True
    except Exception:
        pass
    background = world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (0.55, 0.70, 0.95, 1.0)
    background.inputs["Strength"].default_value = 1.2
    scene.world = world

    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 48
    scene.render.resolution_x = 1600
    scene.render.resolution_y = 800
    extras = [ground_object, sun]
    views = {
        "preview-front": ((30.5, -9.5, 3.4), (16.5, 0.0, 1.9), 38.0),
        "preview-side": ((2.0, -30.0, 5.0), (2.0, 0.0, 1.8), 85.0),
        "preview-rear": ((-31.0, -9.0, 4.5), (-14.0, 0.0, 1.8), 38.0),
        "preview-cab": ((19.9, 0.0, 2.0), (30.0, 0.0, 0.6), 80.0),
    }
    for name, (position, target, fov) in views.items():
        camera_data = bpy.data.cameras.new(name)
        camera_data.sensor_fit = "HORIZONTAL"
        camera_data.angle = math.radians(fov)
        camera_data.clip_start = 0.05
        camera = bpy.data.objects.new(name, camera_data)
        camera.location = position
        direction = Vector(target) - Vector(position)
        camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(camera)
        scene.camera = camera
        scene.render.filepath = os.path.join(OUT_DIR, name + ".png")
        bpy.ops.render.render(write_still=True)
        extras.append(camera)

    for obj in copies + extras:
        bpy.data.objects.remove(obj)
    for source in modules.values():
        source.hide_render = False


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    make_materials()
    modules = {
        "SM_Tram_Door": build_door_leaf(),
        "SM_Tram_DoorSingle": build_door_leaf("SM_Tram_DoorSingle", 0.96),
        "SM_Tram_Cab": build_end("SM_Tram_Cab", is_tail=False),
        "SM_Tram_Long": build_long("SM_Tram_Long"),
        "SM_Tram_Short": build_short("SM_Tram_Short", with_pantograph=False),
        "SM_Tram_ShortPanto": build_short("SM_Tram_ShortPanto", with_pantograph=True),
        "SM_Tram_Tail": build_end("SM_Tram_Tail", is_tail=True),
    }
    for obj in modules.values():
        mesh = obj.data
        print(f"build-tram: {obj.name}: {len(mesh.polygons)} faces, {len(mesh.vertices)} vertices, "
              f"size {tuple(round(v, 2) for v in obj.dimensions)}")
    if "--no-preview" not in sys.argv:
        render_preview(modules)
    for obj in modules.values():
        export_fbx(obj)
    # Material values for Tools/import-tram.py, which builds matching Unreal material instances.
    with open(os.path.join(OUT_DIR, "materials.json"), "w", encoding="utf-8") as handle:
        json.dump({name: {"color": colour, "roughness": roughness, "metallic": metallic,
                          "emissive": emission[0] if emission else None,
                          "emissive_strength": emission[1] if emission else 0.0}
                   for name, (colour, roughness, metallic, emission) in MATERIALS.items()}, handle, indent=1)
    # Where passengers sit, for the game: centimetres in the module's own frame as Unreal sees it (+X forward, +Y right).
    with open(DATA_FILE, "w", encoding="utf-8") as handle:
        json.dump({"about": "Places to sit in the tram modules (Tools/build-tram.py): forward, right, up in centimetres from the "
                            "module's origin, to the middle of the cushion's top; 1 if the seat looks backwards. doors: the middle "
                            "of every door opening on the body's side at the threshold; two leaves (SM_Tram_Door, the second "
                            "mirrored) close it.",
                   "seat_above_floor": 45.0,
                   # the train from the front: mesh and length of each module in centimetres
                   "train": [[name, round(length * 100.0, 1)] for name, length in TRAIN],
                   # the last number is 1 for a door with a single leaf (SM_Tram_DoorSingle)
                   "doors": {name: [[round(x * 100.0, 1), round(-y * 100.0, 1), round(z * 100.0, 1), 1 if single else 0]
                             for x, y, z, single in doors] for name, doors in DOORS.items() if doors},
                   "modules": {name: [[round(x * 100.0, 1), round(-y * 100.0, 1), round(z * 100.0, 1), 1 if back else 0]
                                      for x, y, z, back in seats] for name, seats in SEATS.items()}}, handle, indent=1)
    print(f"build-tram: {sum(len(v) for v in SEATS.values())} seats in the kinds of module -> {DATA_FILE}")
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT_DIR, "tram.blend"))
    print("build-tram: done ->", OUT_DIR)


main()
