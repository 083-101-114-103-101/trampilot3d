# Builds the street furniture kit (bench, litter bin, hydrant, traffic-light post, bicycle hoop, glass container,
# and at the tram stops the ticket machine, the departure display, the poster case, the stop pole and the two modules
# of the stop shelter) and exports it as FBX, one mesh per asset, to stand in for the boxes the city cells draw today
# (Source/Trampilot/TrampilotCityCells.cpp, AddTram, kinds 6, 7, 20, 21, 22, 23 and 8, 9, 10 / default; the shelters
# of the VBZ layer haltestellen_wartehalle in Source/Trampilot/TrampilotRoute.cpp).
#
#   blender --background --factory-startup --python Tools/build-street-kit.py [-- --no-preview] [-- --views DIR]
#
# Output: RawData/street_kit/SM_Kit_<Name>.fbx and preview.png (all twelve side by side, the shelter modules put
# together as a 3 m shelter). --views DIR also renders a close-up of every asset and of that shelter
# (SM_Kit_Shelter-*.png) into DIR. Import with Tools/import-street-kit.py (into /Game/Street/Kit).
#
# Axes. Metres, real sizes, Z up, every asset's origin on the ground at the centre of its footprint (the box round
# everything it has, seen from above). The export maps Blender (x, y, z) to Unreal (x, -y, z): X stays X, Blender
# -Y becomes Unreal +Y. Everything below is said in UNREAL axes (Blender's Y is the opposite way). Placed with the
# rotation the cells already use, FRotationMatrix::MakeFromXZ(Along, Up) (X = Along, Y = Up x Along, the right
# of Along), each mesh lands where the boxes it replaces stand:
#
#   Bench      the bench runs along X (1.80 m, two cast-iron frames 1.44 m apart). The seated person looks to +Y,
#              the backrest is on the -Y side (as the box backrest at Y = -19 cm). Seat top 0.45 m, backrest top
#              0.85 m. The seat runs from Y = -9 to +30 cm (front edge), the back slats from Y = -12 to -24 cm;
#              the footprint (front feet to the top of the frames behind the backrest) is Y = -30.5 .. +30.5 cm.
#              For the cells' benches of other lengths scale X by length / 1.8 m.
#   Bin        the opening (the "mouth" under the slanted lid) looks to +Y; the post stands behind it, on the -Y
#              side (as the box post at Y = -18 cm). The bin body's middle is at Y = +4 cm, the post at Y = -17 cm.
#   Hydrant    round column, the two outlets point to +X and -X (along the kerb, as the box outlets), the
#              operating nut on top.
#   Signal     post at the origin; one signal head looks to +X, the other to -X, back to back on the post (as
#              the box heads at X = +-14 cm). Lenses from the top: red, amber, green.
#   BikeHoop   the hoop stands in the Y-Z plane: its two legs at Y = -35 and +35 cm, so hoops placed along X
#              (80 cm apart, as kind 21 does) form a row and bicycles park beside them along X.
#   Container  1.5 x 1.5 m, the two insertion holes and the label face +Y; containers of a recycling point stand
#              side by side along X (1.6 m apart). Roof (the lighter "Lid") 1.40-1.57 m, lifting knob to 1.73 m.
#   TicketMachine  0.64 x 0.42 x 1.67 m (kind 8). The user stands on +Y: touch screen (tilted back 5 degrees, centre
#              1.25 m up), coin and card panel (0.76-0.99 m) and the ticket tray (0.40-0.58 m) are on the +Y face. The
#              body runs Y = -0.21 .. +0.13 m, the visor on top overhangs the front to Y = +0.21 m.
#   Display    the departure display (DFI) on one post (kind 9): post at the origin, Y = 0; the display box
#              1.15 x 0.12 x 0.46 m sits on the post's top, 2.39-2.85 m, its screen (1.05 x 0.36 m, centre 2.62 m)
#              looks to +Y. The box is closed and plain at the back (-Y).
#   PosterCase an illuminated poster case (kind 10 and the cells' default): case 1.30 x 0.12 x 1.96 m from 0.24 to
#              2.20 m (as the box) on two slim legs at X = +-0.58 m; a poster face (1.20 x 1.785 m, 0.37-2.155 m) on
#              BOTH sides, +Y and -Y.
#   StopPole   the stop pole (no kind yet): grey pole 2.62 m, standing at X = -0.19, Y = -0.0125 m from the origin
#              (the footprint's centre: the flag reaches to X = +0.55, the timetable case to Y = +0.085 m). The flag,
#              beside the pole on its +X side on three clamps: the square sign (0.50 x 0.48 m, X = +0.05 .. +0.55,
#              2.06-2.54 m, a raised H on a green field with a white rim) and the blank white name plate under it
#              (1.90-2.03 m), both readable from +Y and from -Y; the timetable case (0.34 x 0.44 m, 1.18-1.62 m) on
#              the pole's +Y side.
#   ShelterBay one 1 m bay of a stop shelter, repeated along it: X = -0.5 .. +0.5 (along the shelter), Y = -1.0 .. +1.0
#              (2 m deep), the open side towards the track at +Y, the glass back wall at -Y. Roof slab 2.44-2.56 m
#              (galvanised top, lighter grey underside) between two anthracite fascia bands 2.40-2.60 m, 2.5 cm thick,
#              at Y = +0.975 .. +1.0 and -1.0 .. -0.975. Back wall: rails 0.10-0.16 and 2.24-2.30 m at Y = -0.995 ..
#              -0.955, the glass (8 mm, 0.16-2.24 m) at Y = -0.979 .. -0.971. No post or mullion: bays 1 m apart
#              tile without a seam; scale X by 0.9-1.1 to fit a length, Y by real depth / 2 m (only the fascias and the
#              back wall lie in the outer 6 cm, so they stay slim).
#   ShelterPost  a square post 10 x 10 cm at the origin from the ground (on a foot plate 18 x 18 cm) to the roof's
#              underside, 2.44 m; at its top a T-bracket along X (0.30 m) and a head plate 0.32 x 0.10 m, 2.425-2.44 m.
#              Placed 5 cm in from the roof's back edge (its back face flush with it), the glass passes through it;
#              the end posts at least 0.16 m in from the shelter's ends, so the head plate stays under the roof.
#
# Surfaces (material slots; no name is the start of another, the importer matches slots by prefix):
#   Bench: Wood, Iron. Bin: BinBody, Dark (the opening), Steel (post, brackets, ash plate). Hydrant: Red, Alloy (the
#   outlet caps). Signal: Post, Housing, LensRed, LensAmber, LensGreen (each lens slot shared by both heads).
#   BikeHoop: Steel. Container: Green, Lid, Dark (rubber collars, feet), Label, Steel (lifting knob).
#   TicketMachine: Anthracite (body), KioskPanel (black glass round the screen, card terminal), KioskScreen (the
#   touch screen and the card terminal's small display, LIT), KioskHeader (the blue band under the visor), Satin
#   (visor, coin entry, button), Steel (payment panel, ticket tray), Dark (plinth, coin slit, keypad, tray floor).
#   Display: Post, Anthracite (the box), DfiScreen (the departures, LIT), Dark (grille at the back).
#   PosterCase: Satin (frame and legs), AdFace (both poster faces, LIT), Dark (foot plates).
#   StopPole: Post, SignGreen, SignWhite (rim, H, name plate), Anthracite (timetable case), Label (its paper).
#   ShelterBay: Steel (the roof's top and ends), Post (its underside), Anthracite (fascias, rails), ShelterGlass (the
#   back wall's glass, dark and opaque). ShelterPost: Anthracite (post, bracket, head plate), Dark (foot plate).
#   WallLantern: Iron (bracket, roof, frame), LampLens (the glass, glowing at night like the street lamps).
#   Bollard: Anthracite, SignWhite (the reflective band).
#   Mast: Post (the tube), Anthracite (the collar at its foot).
#   SpanLamp, ArmLamp: Post (housing), LampLens (the diffuser: the game gives it the street lamps' own glowing material).
#   The LIT slots get material instances of M_KitLens forced on (see Tools/import-street-kit.py).
# Texture coordinates: box-projected in metres (u along X on faces looking along Y or Z, so wood grain runs
# along the slats); the LIT faces instead get 0..1 over each face (u left to right and v bottom to top as seen
# from in front of it), ready for a texture. Edges sharper than 42 degrees are split (hard), the rest is smooth.
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

OUT_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "RawData", "street_kit"))
SHARP = math.radians(42.0)
UNIT_UV = {"KioskScreen", "DfiScreen", "AdFace", "StopName", "StreetName", "SignFace", "SignRear", "HouseNumber"}     # the lit faces and the stop poles' name: 0..1 over each face


def frame(origin, x_axis, y_axis, z_axis):
    """Local -> world matrix; the axes must keep handedness (determinant +1), so windings stay outward."""
    m = Matrix.Identity(4)
    for row in range(3):
        m[row][0], m[row][1], m[row][2], m[row][3] = x_axis[row], y_axis[row], z_axis[row], origin[row]
    assert m.to_3x3().determinant() > 0.0
    return m


# profiles drawn in Blender's (y, z) plane and extruded along x
YZ = frame((0, 0, 0), (0, 1, 0), (0, 0, 1), (1, 0, 0))


def newell(points):
    n = Vector((0.0, 0.0, 0.0))
    for a, b in zip(points, points[1:] + points[:1]):
        n.x += (a.y - b.y) * (a.z + b.z)
        n.y += (a.z - b.z) * (a.x + b.x)
        n.z += (a.x - b.x) * (a.y + b.y)
    return n


def signed_area(poly):
    return 0.5 * sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))


class Kit:
    """One asset being built: a bmesh and its material slots."""

    def __init__(self, name, slots):
        self.name = name
        self.slots = list(slots)
        self.bm = bmesh.new()

    def vert(self, co):
        return self.bm.verts.new(co)

    def face(self, verts, slot, hint=None):
        """A face from BMVerts or points. slot: a slot name, or f(centre, normal) -> slot name. hint: a direction the
        face should look to (its winding is flipped if it does not)."""
        vs = []
        for v in verts:
            v = v if isinstance(v, bmesh.types.BMVert) else self.vert(v)
            if v not in vs:
                vs.append(v)
        if len(vs) < 3:
            return None
        normal = newell([v.co for v in vs])
        if hint is not None and normal.dot(Vector(hint)) < 0.0:
            vs.reverse()
            normal = -normal
        if callable(slot):
            centre = sum((v.co for v in vs), Vector()) / len(vs)
            slot = slot(centre, normal.normalized() if normal.length > 0 else normal)
        f = self.bm.faces.new(vs)
        f.material_index = self.slots.index(slot)
        f.smooth = True
        return f

    def loft(self, rings, slot, closed=True):
        """Quads between consecutive rings of BMVerts. A ring wound counter-clockwise about the direction the rings
        advance in gives outward faces. A ring may repeat one vertex (an apex)."""
        for a, b in zip(rings[:-1], rings[1:]):
            n = len(a)
            for k in range(n if closed else n - 1):
                j = (k + 1) % n
                self.face((a[k], a[j], b[j], b[k]), slot)

    def lathe(self, profile, segments, slot, matrix=Matrix.Identity(4), phase=0.0):
        """Turn an (r, z) profile about local Z. The profile runs along the outside with the solid on its left
        (bottom to top for a column); r = 0 makes an apex."""
        rings = []
        for r, z in profile:
            if r < 1e-6:
                apex = self.vert(matrix @ Vector((0.0, 0.0, z)))
                rings.append([apex] * segments)
            else:
                rings.append([self.vert(matrix @ Vector((r * math.cos(phase + 2 * math.pi * k / segments),
                                                         r * math.sin(phase + 2 * math.pi * k / segments), z)))
                              for k in range(segments)])
        self.loft(rings, slot)

    def prism(self, poly, w0, w1, matrix, slot, cap0=True, cap1=True):
        """Extrude a 2D polygon (local x, y) from local z = w0 to w1."""
        if signed_area(poly) < 0.0:
            poly = list(reversed(poly))
        low = [self.vert(matrix @ Vector((u, v, w0))) for u, v in poly]
        high = [self.vert(matrix @ Vector((u, v, w1))) for u, v in poly]
        self.loft([low, high], slot)
        if cap1:
            self.face(high, slot)
        if cap0:
            self.face(list(reversed(low)), slot)

    def box(self, x0, x1, y0, y1, z0, z1, slot, bottom=True):
        self.prism([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], z0, z1, Matrix.Identity(4), slot, cap0=bottom)

    def bar(self, points, width, x0, x1, slot):
        """A flat bar of cast iron following a polyline in the (y, z) plane, `width` across, from x0 to x1."""
        points = [Vector(p) for p in points]
        left, right = [], []
        for i, p in enumerate(points):
            dirs = []
            if i > 0:
                dirs.append((p - points[i - 1]).normalized())
            if i < len(points) - 1:
                dirs.append((points[i + 1] - p).normalized())
            t = sum(dirs, Vector((0.0, 0.0))).normalized()
            n = Vector((-t.y, t.x))
            miter = 1.0 / max(0.5, n.dot(Vector((-dirs[-1].y, dirs[-1].x))))
            left.append(p + n * width / 2 * miter)
            right.append(p - n * width / 2 * miter)
        poly = [tuple(v) for v in left + list(reversed(right))]
        self.prism(poly, x0, x1, YZ, slot)

    def tube(self, path, radius, sides, slot):
        """A round tube along a path (parallel-transported rings), open at both ends."""
        path = [Vector(p) for p in path]
        tangents = []
        for i in range(len(path)):
            d = Vector((0.0, 0.0, 0.0))
            if i > 0:
                d += (path[i] - path[i - 1]).normalized()
            if i < len(path) - 1:
                d += (path[i + 1] - path[i]).normalized()
            tangents.append(d.normalized())
        n = tangents[0].orthogonal().normalized()
        rings = []
        for p, t in zip(path, tangents):
            n = (n - t * n.dot(t)).normalized()
            b = t.cross(n)
            rings.append([self.vert(p + (n * math.cos(2 * math.pi * k / sides) + b * math.sin(2 * math.pi * k / sides)) * radius)
                          for k in range(sides)])
        self.loft(rings, slot)

    def finish(self):
        bm = self.bm
        # origin on the ground at the middle of the footprint
        xs = [v.co.x for v in bm.verts]
        ys = [v.co.y for v in bm.verts]
        shift = Vector(((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, 0.0))
        for v in bm.verts:
            v.co -= shift
        self.shift = shift
        bm.normal_update()
        sharp = [e for e in bm.edges if len(e.link_faces) == 2 and e.calc_face_angle(0.0) > SHARP]
        for e in sharp:
            e.smooth = False
        bmesh.ops.split_edges(bm, edges=sharp)
        # box-projected texture coordinates in metres
        uv = bm.loops.layers.uv.new("UVMap")
        for f in bm.faces:
            n = f.normal
            axis = max(range(3), key=lambda i: abs(n[i]))
            for loop in f.loops:
                c = loop.vert.co
                if axis == 0:
                    loop[uv].uv = (c.y * (1 if n.x > 0 else -1), c.z)
                elif axis == 1:
                    loop[uv].uv = (c.x * (-1 if n.y > 0 else 1), c.z)
                else:
                    loop[uv].uv = (c.x, c.y * (1 if n.z > 0 else -1))
            if self.slots[f.material_index] in UNIT_UV:
                # a screen or poster: 0..1 over the face, for a texture later
                us = [loop[uv].uv.x for loop in f.loops]
                vs = [loop[uv].uv.y for loop in f.loops]
                for loop in f.loops:
                    loop[uv].uv = ((loop[uv].uv.x - min(us)) / max(max(us) - min(us), 1e-6),
                                   (loop[uv].uv.y - min(vs)) / max(max(vs) - min(vs), 1e-6))
                if self.slots[f.material_index] == "SignRear":
                    for loop in f.loops:
                        loop[uv].uv = (loop[uv].uv.x + 2.0, loop[uv].uv.y)
        bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="EAR_CLIP")
        mesh = bpy.data.meshes.new(self.name)
        bm.to_mesh(mesh)
        bm.free()
        for slot in self.slots:
            mesh.materials.append(bpy.data.materials.get(slot) or bpy.data.materials.new(slot))
        obj = bpy.data.objects.new(self.name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj


def octagon(hw, ht, chamfer):
    """A rectangle 2hw x 2ht with its corners cut by `chamfer`, counter-clockwise."""
    c = chamfer
    return [(-hw + c, -ht), (hw - c, -ht), (hw, -ht + c), (hw, ht - c), (hw - c, ht), (-hw + c, ht), (-hw, ht - c), (-hw, -ht + c)]


def place(poly, centre, along):
    """Turn a 2D polygon so its local x runs along `along` and move it to `centre` (keeps its winding)."""
    a = Vector(along).normalized()
    p = Vector((-a.y, a.x))
    return [tuple(Vector(centre) + a * u + p * v) for u, v in poly]


def rounded_rect(hx, hy, r, steps=4, cx=0.0, cy=0.0):
    """Counter-clockwise outline of a rectangle with round corners."""
    points = []
    for qx, qy, a0 in ((1, -1, -90), (1, 1, 0), (-1, 1, 90), (-1, -1, 180)):
        ox, oy = cx + qx * (hx - r), cy + qy * (hy - r)
        for s in range(steps + 1):
            a = math.radians(a0 + 90.0 * s / steps)
            points.append((ox + r * math.cos(a), oy + r * math.sin(a)))
    return points


# --------------------------------------------------------------------------- bench

def bench():
    """Zurich park bench with backrest: five seat and four back slats of oiled hardwood with chamfered edges on two
    dark cast-iron side frames, a flat steel stretcher under the seat. 1.80 m long, seat 0.45 m, back 0.85 m."""
    k = Kit("SM_Kit_Bench", ("Wood", "Iron"))
    half_len = 0.90
    # Blender -Y is the seated person's side (Unreal +Y), the backrest is towards Blender +Y.
    # seat slats: (y, top) of each slat across the seat, front to back; the seat dishes a little towards the back
    seat = [(-0.200, 0.440), (-0.122, 0.450), (-0.044, 0.447), (0.034, 0.438), (0.112, 0.426)]
    t_seat = 0.016
    for i, (y, top) in enumerate(seat):
        a = seat[max(i - 1, 0)]
        b = seat[min(i + 1, len(seat) - 1)]
        along = (b[0] - a[0], b[1] - a[1])
        n = Vector((-along[1], along[0])).normalized()
        centre = Vector((y, top)) - n * t_seat
        k.prism(place(octagon(0.035, t_seat, 0.006), centre, along), -half_len, half_len, YZ, "Wood")
    # back slats along a gently curved line leaning back by 21 degrees
    def back_line(s):
        return Vector((0.180 + 0.125 * s - 0.012 * math.sin(math.pi * s), 0.52 + 0.33 * s))
    t_back = 0.014
    for s in (0.12, 0.38, 0.64, 0.90):
        along = back_line(s + 0.01) - back_line(s - 0.01)
        k.prism(place(octagon(0.040, t_back, 0.006), back_line(s), along), -half_len, half_len, YZ, "Wood")
    # cast-iron frames, 18 cm in from the ends
    bw = 0.045
    rail = [(-0.232, seat[0][1] - 0.008 - 2 * t_seat - 0.02)] + \
           [(y, top - 2 * t_seat - 0.02) for y, top in seat] + [(0.160, seat[-1][1] - 0.006 - 2 * t_seat - 0.02)]
    front_leg = [(-0.215, 0.0), (-0.206, 0.12), (-0.195, 0.25), (-0.186, 0.385)]
    behind = []
    for s in (0.0, 0.25, 0.5, 0.75, 1.0, 1.03):
        p = back_line(s)
        d = (back_line(s + 0.01) - back_line(s - 0.01)).normalized()
        towards_front = Vector((-d.y, d.x))
        behind.append(tuple(p - towards_front * (t_back + bw / 2)))
    rear_leg = [(0.250, 0.0), (0.226, 0.12), (0.198, 0.24), (0.178, 0.33), (0.172, 0.41)] + behind
    for x in (-0.72, 0.72):
        x0, x1 = x - 0.02, x + 0.02
        k.bar(rail, 0.040, x0 + 0.004, x1 - 0.004, "Iron")
        k.bar(front_leg, 0.050, x0, x1, "Iron")
        k.bar(rear_leg, 0.050, x0, x1, "Iron")
        # feet: cast pads a little wider than the legs
        k.box(x0 - 0.012, x1 + 0.012, -0.245, -0.180, 0.0, 0.018, "Iron", bottom=False)
        k.box(x0 - 0.012, x1 + 0.012, 0.212, 0.285, 0.0, 0.018, "Iron", bottom=False)
    # flat stretcher between the frames under the seat, and a second one behind the backrest
    k.box(-0.70, 0.70, -0.040, -0.030, 0.330, 0.375, "Iron")
    p = back_line(0.5) - Vector((-0.935, 0.354)) * (t_back + bw + 0.004)
    k.box(-0.70, 0.70, p.x - 0.005, p.x + 0.005, p.y - 0.022, p.y + 0.022, "Iron")
    return k.finish()


# --------------------------------------------------------------------------- litter bin

def litter_bin():
    """Zurich litter bin of the 'Abfallhai' kind: a grey-green steel body with round corners hung on a galvanised
    post, a slanted lid overhanging a wide mouth that faces the pavement, an ash plate on the lid."""
    k = Kit("SM_Kit_Bin", ("BinBody", "Dark", "Steel"))
    hx, hy, r = 0.20, 0.16, 0.07
    front = -hy                         # Blender -Y: the pavement side (Unreal +Y)
    cut = front + 0.055                  # how far the mouth is set back

    def ring(z, grow=0.0, mouth=False):
        pts = rounded_rect(hx + grow, hy + grow, r + grow)
        if mouth:
            pts = [(x, max(y, cut)) if y < cut and abs(x) < hx - 0.05 else (x, y) for x, y in pts]
        return [k.vert((x, y, z)) for x, y in pts]

    def body_slot(c, n):
        if 0.705 < c.z < 0.795 and n.y < -0.2 and c.y > front + 0.01 and abs(c.x) < hx - 0.02:
            return "Dark"
        return "BinBody"

    shared = ring(0.700)
    mouth_low = [k.vert((v.co.x, max(v.co.y, cut), v.co.z)) if (v.co.y < cut and abs(v.co.x) < hx - 0.05) else v for v in shared]
    rings = [ring(0.300, -0.030), ring(0.312, -0.012), ring(0.335), shared, mouth_low, ring(0.800, 0.0, True)]
    k.loft(rings, body_slot)
    k.face(list(reversed(rings[0])), "BinBody")                 # the bottom
    # lid: overhangs the body by 2 cm, its top slants down towards the mouth
    def slant(y):
        return 0.872 + 0.030 * y / hy

    lid_out = rounded_rect(hx + 0.02, hy + 0.02, r + 0.02)
    lid_top = rounded_rect(hx + 0.008, hy + 0.008, r + 0.008)
    lid_rings = [[k.vert((x, y, 0.788)) for x, y in rounded_rect(hx + 0.004, hy + 0.004, r + 0.004)],
                 [k.vert((x, y, 0.788)) for x, y in lid_out],
                 [k.vert((x, y, slant(y) - 0.014)) for x, y in lid_out],
                 [k.vert((x, y, slant(y))) for x, y in lid_top]]
    k.loft(lid_rings, "BinBody")
    k.face(lid_rings[-1], "BinBody")
    k.face(list(reversed(lid_rings[0])), "BinBody")
    # ash plate on the lid, towards the back
    for y0, y1 in ((0.03, 0.13),):
        corners = [(-0.09, y0), (0.09, y0), (0.09, y1), (-0.09, y1)]
        low = [k.vert((x, y, slant(y) - 0.002)) for x, y in corners]
        high = [k.vert((x, y, slant(y) + 0.006)) for x, y in corners]
        k.loft([low, high], "Steel")
        k.face(high, "Steel")
    # galvanised post behind the bin with a collar at its foot, two brackets
    post_y = hy + 0.045
    post = frame((0.0, post_y, 0.0), (1, 0, 0), (0, 1, 0), (0, 0, 1))
    k.lathe([(0.048, 0.0), (0.048, 0.025), (0.031, 0.034), (0.030, 0.97), (0.033, 0.975), (0.033, 0.99), (0.02, 1.0), (0.0, 1.003)],
            12, "Steel", post)
    for z in (0.42, 0.72):
        k.box(-0.045, 0.045, hy - 0.01, post_y - 0.02, z - 0.025, z + 0.025, "Steel")
        k.box(-0.040, 0.040, post_y - 0.036, post_y + 0.036, z - 0.03, z + 0.03, "Steel")       # clamp round the post
    return k.finish()


# --------------------------------------------------------------------------- hydrant

def hydrant():
    """Swiss above-ground hydrant (Oberflurhydrant): a red cast column on a base flange, a wider band with two
    Storz outlets with aluminium caps pointing along X, a domed hood with the pentagonal operating nut."""
    k = Kit("SM_Kit_Hydrant", ("Red", "Alloy"))
    k.lathe([(0.150, 0.0), (0.150, 0.022), (0.118, 0.042), (0.100, 0.052), (0.097, 0.090), (0.091, 0.50), (0.094, 0.555),
             (0.110, 0.580), (0.110, 0.740), (0.094, 0.765), (0.089, 0.800), (0.117, 0.812), (0.120, 0.832),
             (0.112, 0.868), (0.091, 0.902), (0.056, 0.927), (0.0, 0.936)], 20, "Red")
    # operating nut
    nut = [(0.028 * math.cos(2 * math.pi * i / 5 + 0.3), 0.028 * math.sin(2 * math.pi * i / 5 + 0.3)) for i in range(5)]
    k.prism(nut, 0.925, 0.962, Matrix.Identity(4), "Red", cap0=False)
    # outlets: neck (red), Storz coupling and cap (aluminium), the cap's two lugs
    for sign in (1, -1):
        m = frame((0.0, 0.0, 0.662), (0, sign, 0), (0, 0, 1), (sign, 0, 0))

        def outlet_slot(c, n, sign=sign):
            return "Red" if abs(c.x) < 0.128 else "Alloy"

        k.lathe([(0.0, 0.06), (0.048, 0.06), (0.048, 0.128), (0.064, 0.133), (0.064, 0.172), (0.058, 0.176),
                 (0.058, 0.200), (0.046, 0.211), (0.0, 0.214)], 14, outlet_slot, m)
        for side in (1, -1):
            lug = frame((sign * 0.185, side * 0.062, 0.662), (1, 0, 0), (0, 1, 0), (0, 0, 1))
            k.prism([(-0.012, -0.008), (0.012, -0.008), (0.012, 0.008), (-0.012, 0.008)], -0.016, 0.016, lug, "Alloy")
    return k.finish()


# --------------------------------------------------------------------------- traffic light

def signal():
    """Swiss traffic-light post: a grey round post 3.3 m high, two three-lens heads back to back on it (black
    housings with chamfered edges, a hood over every lens), lenses red, amber, green from the top."""
    k = Kit("SM_Kit_Signal", ("Post", "Housing", "LensRed", "LensAmber", "LensGreen"))
    k.lathe([(0.085, 0.0), (0.085, 0.055), (0.062, 0.072), (0.057, 0.080), (0.057, 3.265), (0.061, 3.272),
             (0.061, 3.300), (0.040, 3.316), (0.0, 3.322)], 12, "Post")
    mid = 2.66
    for way in (1, -1):
        # local +X is the way this head looks
        m = frame((0, 0, 0), (way, 0, 0), (0, way, 0), (0, 0, 1))
        k.prism(octagon(0.15, 0.11, 0.025), mid - 0.43, mid + 0.43, m @ Matrix.Translation((0.19, 0.0, 0.0)) @
                frame((0, 0, 0), (0, 1, 0), (-1, 0, 0), (0, 0, 1)), "Housing")
        front = 0.30
        for slot, dz in (("LensRed", 0.27), ("LensAmber", 0.0), ("LensGreen", -0.27)):
            zc = mid + dz
            # the lens: a shallow dome of 16 triangles, just proud of the housing front
            rim = [k.vert(m @ Vector((front + 0.002, 0.096 * math.cos(2 * math.pi * i / 16), zc + 0.096 * math.sin(2 * math.pi * i / 16))))
                   for i in range(16)]
            apex = k.vert(m @ Vector((front + 0.016, 0.0, zc)))
            for i in range(16):
                k.face((apex, rim[i], rim[(i + 1) % 16]), slot, hint=m.to_3x3() @ Vector((1, 0, 0)))
            # a dark ring round the lens
            ring_in = [k.vert(m @ Vector((front + 0.003, 0.098 * math.cos(2 * math.pi * i / 16), zc + 0.098 * math.sin(2 * math.pi * i / 16))))
                       for i in range(16)]
            ring_out = [k.vert(m @ Vector((front + 0.003, 0.118 * math.cos(2 * math.pi * i / 16), zc + 0.118 * math.sin(2 * math.pi * i / 16))))
                        for i in range(16)]
            for i in range(16):
                j = (i + 1) % 16
                k.face((ring_in[i], ring_out[i], ring_out[j], ring_in[j]), "Housing", hint=m.to_3x3() @ Vector((1, 0, 0)))
            # the hood: a thick shell over the top and sides of the lens, longest on top
            steps = 12
            r_out, r_in = 0.122, 0.114
            angles = [math.radians(-25.0 + 230.0 * i / steps) for i in range(steps + 1)]

            def at(radius, a, x):
                return m @ Vector((x, radius * math.cos(a), zc + radius * math.sin(a)))

            def length(a):
                return 0.11 + 0.10 * max(math.sin(a), 0.0)

            outer = [(k.vert(at(r_out, a, front)), k.vert(at(r_out, a, front + length(a)))) for a in angles]
            inner = [(k.vert(at(r_in, a, front)), k.vert(at(r_in, a, front + length(a) - 0.002))) for a in angles]
            rot = m.to_3x3()
            for i in range(steps):
                a = (angles[i] + angles[i + 1]) / 2
                radial = rot @ Vector((0.0, math.cos(a), math.sin(a)))
                k.face((outer[i][0], outer[i + 1][0], outer[i + 1][1], outer[i][1]), "Housing", hint=radial)
                k.face((inner[i][0], inner[i + 1][0], inner[i + 1][1], inner[i][1]), "Housing", hint=-radial)
                k.face((outer[i][1], outer[i + 1][1], inner[i + 1][1], inner[i][1]), "Housing", hint=rot @ Vector((1, 0, 0)))
            for i, sgn in ((0, -1), (steps, 1)):
                a = angles[i]
                tangent = rot @ Vector((0.0, -math.sin(a), math.cos(a))) * sgn
                k.face((outer[i][0], outer[i][1], inner[i][1], inner[i][0]), "Housing", hint=tangent)
        # two arms from the back of the housing to the clamps round the post
        for zc in (mid - 0.30, mid + 0.30):
            k.prism([(0.03, -0.035), (0.085, -0.035), (0.085, 0.035), (0.03, 0.035)], zc - 0.035, zc + 0.035, m, "Post")
    for zc in (mid - 0.30, mid + 0.30):
        k.prism(octagon(0.072, 0.072, 0.02), zc - 0.04, zc + 0.04, Matrix.Identity(4), "Post")
    return k.finish()


# --------------------------------------------------------------------------- bicycle hoop

def bike_hoop():
    """Bicycle stand: one hoop of bent steel tube (5 cm), 0.80 m high and 0.70 m wide between the legs' centres,
    in the Y-Z plane, on two round base plates."""
    k = Kit("SM_Kit_BikeHoop", ("Steel",))
    radius, half_w, top, bend = 0.025, 0.35, 0.80 - 0.025, 0.13
    path = [(0.0, -half_w, -0.01)]
    for side, a0, a1 in ((-1, math.pi, math.pi / 2), (1, math.pi / 2, 0.0)):
        cy, cz = side * (half_w - bend), top - bend
        for s in range(8):
            a = a0 + (a1 - a0) * s / 7
            path.append((0.0, cy + bend * math.cos(a), cz + bend * math.sin(a)))
    path.append((0.0, half_w, -0.01))
    k.tube(path, radius, 10, "Steel")
    for y in (-half_w, half_w):
        k.lathe([(0.062, 0.0), (0.062, 0.007), (0.040, 0.014), (0.0265, 0.017)], 10, "Steel",
                frame((0.0, y, 0.0), (1, 0, 0), (0, 1, 0), (0, 0, 1)), phase=math.pi / 10)
    return k.finish()


# --------------------------------------------------------------------------- glass container

def container():
    """Recycling container for glass, 1.5 x 1.5 x 1.57 m: dark green steel box with cut corners on four feet, a
    reinforcing band, a lighter roof with the crane's lifting knob; on the front a lighter band with two round
    insertion holes in black rubber collars, and a sign below."""
    k = Kit("SM_Kit_Container", ("Green", "Lid", "Dark", "Label", "Steel"))
    h, c = 0.75, 0.05
    z0, z1 = 0.06, 1.40
    front = -h                              # Blender -Y: the holes' side (Unreal +Y)
    outline = octagon(h, h, c)              # starts with the front edge
    low = [k.vert((x, y, z0)) for x, y in outline]
    high = [k.vert((x, y, z1)) for x, y in outline]
    for i in range(1, 8):                   # every side but the front
        j = (i + 1) % 8
        k.face((low[i], low[j], high[j], high[i]), "Green")
    k.face(list(reversed(low)), "Dark")
    # the front with the two holes: a ring of quads from a square round each hole to the hole's edge
    hole_x, hole_z = 0.36, 1.17
    holes = [(-hole_x, hole_z), (hole_x, hole_z)]
    s, rh, seg = 0.17, 0.118, 16
    hint = (0, -1, 0)
    for hx, hz in holes:
        for i in range(seg):
            a0, a1 = 2 * math.pi * i / seg, 2 * math.pi * (i + 1) / seg
            sq = []
            for a in (a0, a1):
                d = max(abs(math.cos(a)), abs(math.sin(a)))
                sq.append((hx + s * math.cos(a) / d, front, hz + s * math.sin(a) / d))
            ci = [(hx + rh * math.cos(a), front, hz + rh * math.sin(a)) for a in (a0, a1)]
            k.face((sq[0], sq[1], ci[1], ci[0]), "Lid", hint=hint)
        # rubber collar standing out 2.5 cm, a short throat and the black flap at its end
        m = frame((hx, front, hz), (1, 0, 0), (0, 0, 1), (0, -1, 0))
        k.lathe([(0.148, 0.0), (0.148, 0.018), (0.140, 0.026), (0.104, 0.026), (0.100, 0.020), (0.100, -0.10), (0.0, -0.10)],
                seg, "Dark", m)
    x_in = h - c
    for xa, xb, za, zb in ((-x_in, x_in, z0, hole_z - s), (-x_in, x_in, hole_z + s, z1), (-x_in, -hole_x - s, hole_z - s, hole_z + s),
                           (-hole_x + s, hole_x - s, hole_z - s, hole_z + s), (hole_x + s, x_in, hole_z - s, hole_z + s)):
        # the band with the holes in the roof's lighter colour, the rest of the front dark green
        k.face(((xa, front, za), (xb, front, za), (xb, front, zb), (xa, front, zb)), "Lid" if za > z0 + 0.1 and zb < z1 - 0.01 else "Green",
               hint=hint)
    for z in (hole_z - s, hole_z + s):      # pressed edges above and below the band
        k.box(-x_in, x_in, front - 0.010, front, z - 0.012, z + 0.012, "Green", bottom=True)
    # the sign (what goes in: white, brown or green glass), off to one side below the holes
    k.prism([(-0.56, 0.64), (-0.18, 0.64), (-0.18, 0.88), (-0.56, 0.88)], 0.0, 0.006,
            frame((0, front, 0), (1, 0, 0), (0, 0, 1), (0, -1, 0)), "Label", cap0=False)
    # reinforcing band round the box
    band_lo, band_hi = 0.30, 0.37
    out = octagon(h + 0.014, h + 0.014, c + 0.006)
    rings = [[k.vert((x, y, band_lo)) for x, y in outline], [k.vert((x, y, band_lo)) for x, y in out],
             [k.vert((x, y, band_hi)) for x, y in out], [k.vert((x, y, band_hi)) for x, y in outline]]
    k.loft(rings, "Green")
    # vertical ribs at the corners of the front and back
    for x in (-x_in + 0.06, x_in - 0.06):
        for y0, y1 in ((front - 0.012, front), (h, h + 0.012)):
            k.box(x - 0.025, x + 0.025, y0, y1, z0 + 0.02, z1 - 0.02, "Green", bottom=False)
    # roof: a lip overhanging 2.5 cm, then sloping up to a flat top with the lifting knob
    roof = [[k.vert((x, y, z1)) for x, y in outline],
            [k.vert((x, y, z1)) for x, y in octagon(h + 0.025, h + 0.025, c + 0.01)],
            [k.vert((x, y, z1 + 0.05)) for x, y in octagon(h + 0.025, h + 0.025, c + 0.01)],
            [k.vert((x, y, z1 + 0.06)) for x, y in octagon(h + 0.005, h + 0.005, c)],
            [k.vert((x, y, z1 + 0.17)) for x, y in octagon(0.40, 0.40, 0.03)]]
    k.loft(roof, "Lid")
    k.face(roof[-1], "Lid")
    k.lathe([(0.05, z1 + 0.165), (0.05, z1 + 0.27), (0.105, z1 + 0.282), (0.105, z1 + 0.31), (0.065, z1 + 0.328), (0.0, z1 + 0.333)],
            12, "Steel")
    # feet
    for x in (-h + 0.10, h - 0.10):
        for y in (-h + 0.10, h - 0.10):
            k.box(x - 0.07, x + 0.07, y - 0.07, y + 0.07, 0.0, z0, "Dark", bottom=False)
    return k.finish()


# --------------------------------------------------------------------------- tram-stop furniture: helpers

def facing(x=0.0, y=0.0, z=0.0, back=False):
    """Local frame for things on the user's side, said in UNREAL axes: local u = X, v = Z (up), w = towards the user
    (Unreal +Y, Blender -Y), origin at Unreal (x, y, z). back=True turns it round to look to Unreal -Y."""
    s = -1.0 if back else 1.0
    return frame((x, -y, z), (s, 0, 0), (0, 0, 1), (0, -s, 0))


def side(y=0.0):
    """Local frame for profiles seen from the side: local a = Unreal +Y (towards the user), b = Z, c = -X."""
    return frame((0.0, -y, 0.0), (0, -1, 0), (0, 0, 1), (-1, 0, 0))


def panel(k, m, u0, u1, v0, v1, w0, w1, slot, back=False):
    """A box in a facing() frame, from w0 to w1; its back face (at w0) only if asked (it is usually against a wall)."""
    k.prism([(u0, v0), (u1, v0), (u1, v1), (u0, v1)], w0, w1, m, slot, cap0=back)


def quad(k, m, u0, u1, v0, v1, w, slot):
    """A flat rectangle in a facing() frame at w, looking towards +w."""
    k.face([m @ Vector((u, v, w)) for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))], slot,
           hint=m.to_3x3() @ Vector((0, 0, 1)))


def window_slab(k, m, outer, inner, w0, w1, recess, rim, face, both=False, back=True, walls=None):
    """A slab of outline `outer` (local u, v of the frame m) from w0 to w1, with the window `inner` sunk `recess`
    into its front face (w1): a rim between the outlines, walls down into the window, the window's face. both=True
    sinks a window into the back (w0) as well; else the back is closed (back=True) or left open (against a wall).
    outer and inner must have the same number of points (rounded_rect with the same steps)."""
    rot = m.to_3x3()

    def ring(poly, w):
        return [k.vert(m @ Vector((u, v, w))) for u, v in poly]

    o0, o1 = ring(outer, w0), ring(outer, w1)
    k.loft([o0, o1], rim)
    centre = Vector((sum(u for u, v in inner) / len(inner), sum(v for u, v in inner) / len(inner)))
    n = len(outer)
    for o, w, s in [(o1, w1, 1.0)] + ([(o0, w0, -1.0)] if both else []):
        i_out, i_in = ring(inner, w), ring(inner, w - s * recess)
        hint = rot @ Vector((0.0, 0.0, s))
        for a in range(n):
            b = (a + 1) % n
            k.face((o[a], o[b], i_out[b], i_out[a]), rim, hint=hint)
            mid = (Vector(inner[a]) + Vector(inner[b])) / 2
            k.face((i_out[a], i_out[b], i_in[b], i_in[a]), walls or rim, hint=rot @ Vector((*(centre - mid), 0.0)))
        k.face(i_in, face, hint=hint)
    if not both and back:
        k.face(o0, rim, hint=rot @ Vector((0.0, 0.0, -1.0)))


# --------------------------------------------------------------------------- ticket machine

def ticket_machine():
    """ZVV ticket machine at a tram stop: a tall anthracite cabinet with round vertical edges on a dark plinth, a
    satin visor on top over a blue band; on the front a black glass bezel tilted back 5 degrees with the touch screen,
    below it a stainless payment panel (coin entry, card terminal with keypad and small display, a button) and the
    ticket and change tray. 0.64 x 0.42 x 1.67 m."""
    k = Kit("SM_Kit_TicketMachine", ("Anthracite", "KioskPanel", "KioskScreen", "KioskHeader", "Satin", "Steel", "Dark"))
    back, front = -0.21, 0.13                       # the body, in Unreal Y
    yc, hy = (back + front) / 2, (front - back) / 2
    # plinth and body (Blender y = -Unreal y)
    k.prism(rounded_rect(0.285, hy - 0.012, 0.02, 3, 0.0, -yc), 0.0, 0.07, Matrix.Identity(4), "Dark", cap0=False)
    k.prism(rounded_rect(0.300, hy, 0.03, 3, 0.0, -yc), 0.07, 1.605, Matrix.Identity(4), "Anthracite")
    mf = facing(y=front)                            # w = 0 on the body's front
    # blue band under the visor
    panel(k, mf, -0.288, 0.288, 1.478, 1.592, 0.0, 0.004, "KioskHeader")
    # visor: overhangs the front by 8 cm and the sides by 2 cm; top slopes to the front, a lip
    k.prism([(back - 0.002, 1.600), (0.195, 1.600), (0.195, 1.586), (0.212, 1.586), (0.212, 1.634), (0.198, 1.644),
             (back - 0.002, 1.672)], -0.32, 0.32, side(), "Satin")
    # the screen's bezel: a wedge of black glass, 6 cm proud at the bottom, 3 cm at the top
    p0, p1 = Vector((front + 0.060, 1.020)), Vector((front + 0.030, 1.480))
    k.prism([(front, 1.020), tuple(p0), tuple(p1), (front, 1.480)], -0.25, 0.25, side(), "KioskPanel")
    d = (p1 - p0).normalized()
    normal = Vector((d.y, -d.x))                    # out of the bezel, a little upwards
    ms = side()
    corners = []
    for z, c in ((1.115, 0.205), (1.115, -0.205), (1.385, -0.205), (1.385, 0.205)):
        p = p0 + (p1 - p0) * ((z - p0.y) / (p1.y - p0.y)) + normal * 0.002
        corners.append(ms @ Vector((p.x, p.y, c)))
    k.face(corners, "KioskScreen", hint=ms.to_3x3() @ Vector((normal.x, normal.y, 0.0)))
    # payment panel: stainless, 4.5 cm proud, its top edge bevelled
    k.prism([(front, 0.760), (front + 0.045, 0.760), (front + 0.045, 0.958), (front + 0.022, 0.988), (front, 0.988)],
            -0.25, 0.25, side(), "Steel")
    mp = facing(y=front + 0.045)
    panel(k, mp, -0.215, -0.135, 0.835, 0.935, 0.0, 0.014, "Satin")           # coin entry
    quad(k, mp, -0.178, -0.172, 0.860, 0.910, 0.0142, "Dark")                  # its slit
    panel(k, mp, -0.085, 0.075, 0.790, 0.950, 0.0, 0.026, "KioskPanel")         # card terminal
    quad(k, mp, -0.055, 0.045, 0.900, 0.935, 0.0262, "KioskScreen")            # its small display
    panel(k, mp, -0.050, 0.040, 0.808, 0.885, 0.026, 0.029, "Dark")             # keypad
    quad(k, mp, -0.070, 0.060, 0.938, 0.946, 0.0262, "Dark")                   # card slot over the display
    k.lathe([(0.021, 0.0), (0.021, 0.007), (0.016, 0.012), (0.0, 0.013)], 12, "Satin",
            mp @ Matrix.Translation((0.165, 0.885, 0.0)))                      # the button
    # ticket and change tray: a stainless hood with a dark pocket
    window_slab(k, mf, rounded_rect(0.16, 0.09, 0.015, 2, 0.0, 0.49), rounded_rect(0.13, 0.06, 0.008, 2, 0.0, 0.49),
                0.0, 0.035, 0.032, "Steel", "Dark", back=False)
    return k.finish()


# --------------------------------------------------------------------------- departure display

def departure_display():
    """VBZ dynamic departure display (DFI) on one post: a grey round post 2.37 m with a base collar carries, on an
    adapter, a flat anthracite box 1.15 x 0.12 x 0.46 m with round corners; the screen sits 12 mm deep behind a 5 cm
    rim and looks to +Y; a thin rain cap on top, a ventilation grille at the back."""
    k = Kit("SM_Kit_Display", ("Post", "Anthracite", "DfiScreen", "Dark"))
    k.lathe([(0.075, 0.0), (0.075, 0.035), (0.055, 0.050), (0.0445, 0.065), (0.0445, 2.360), (0.0, 2.360)], 12, "Post")
    k.box(-0.075, 0.075, -0.048, 0.048, 2.345, 2.392, "Post")                  # adapter under the box
    zc = 2.62
    window_slab(k, facing(), rounded_rect(0.575, 0.23, 0.03, 3, 0.0, zc), rounded_rect(0.525, 0.18, 0.008, 3, 0.0, zc),
                -0.06, 0.06, 0.012, "Anthracite", "DfiScreen", walls="Dark")
    k.box(-0.585, 0.585, -0.068, 0.068, 2.848, 2.860, "Anthracite")            # rain cap
    panel(k, facing(back=True), -0.30, 0.30, 2.49, 2.55, 0.06, 0.063, "Dark")   # grille at the back
    return k.finish()


# --------------------------------------------------------------------------- poster case

def poster_case():
    """Free-standing illuminated poster case: a satin aluminium case 1.30 x 0.12 x 1.96 m with round corners, a poster
    face 1.20 x 1.785 m behind glass on each side (1.5 cm deep), on two slim rectangular legs with foot plates."""
    k = Kit("SM_Kit_PosterCase", ("Satin", "AdFace", "Dark"))
    z0, z1 = 0.24, 2.20
    window_slab(k, facing(), rounded_rect(0.65, (z1 - z0) / 2, 0.035, 3, 0.0, (z0 + z1) / 2),
                rounded_rect(0.60, (2.155 - 0.37) / 2, 0.006, 3, 0.0, (0.37 + 2.155) / 2),
                -0.06, 0.06, 0.015, "Satin", "AdFace", both=True)
    for x in (-0.58, 0.58):
        k.box(x - 0.03, x + 0.03, -0.025, 0.025, 0.012, z0 + 0.02, "Satin", bottom=False)
        k.box(x - 0.06, x + 0.06, -0.05, 0.05, 0.0, 0.012, "Dark", bottom=False)
    for turned in (False, True):                    # a lock in the bottom rail on each side
        quad(k, facing(back=turned), -0.018, 0.018, 0.296, 0.312, 0.0602, "Dark")
    return k.finish()


# --------------------------------------------------------------------------- stop pole

def stop_pole():
    """VBZ stop pole: a slim grey pole 2.62 m with a cap; at its top, beside it like a flag on three clamps, a square
    sign seen from both sides (white rim, a green field 3 mm deep, a raised white H) and under it a white plate
    with the stop's name (slot StopName, 0..1 over each face); at eye height a timetable case on the pole's +Y side."""
    k = Kit("SM_Kit_StopPole", ("Post", "SignGreen", "SignWhite", "Anthracite", "Label", "StopName"))
    k.lathe([(0.060, 0.0), (0.060, 0.030), (0.045, 0.045), (0.038, 0.060), (0.038, 2.585), (0.042, 2.590),
             (0.042, 2.605), (0.025, 2.618), (0.0, 2.620)], 12, "Post")
    sx, zc = 0.30, 2.30                             # the flag's middle: 5 cm clear of the pole, on its +X side
    window_slab(k, facing(), rounded_rect(0.25, 0.24, 0.02, 3, sx, zc), rounded_rect(0.222, 0.212, 0.012, 3, sx, zc),
                -0.02, 0.02, 0.003, "SignWhite", "SignGreen", both=True)
    hw, hh, s, t = 0.105, 0.135, 0.052, 0.046
    letter = [(-hw, -hh), (-hw + s, -hh), (-hw + s, -t / 2), (hw - s, -t / 2), (hw - s, -hh), (hw, -hh), (hw, hh),
              (hw - s, hh), (hw - s, t / 2), (-hw + s, t / 2), (-hw + s, hh), (-hw, hh)]
    for turned in (False, True):
        cu = -sx if turned else sx                  # the turned frame's u runs along -X
        k.prism([(u + cu, v + zc) for u, v in letter], 0.017, 0.022, facing(back=turned), "SignWhite", cap0=False)
    k.prism(rounded_rect(0.25, 0.065, 0.012, 2, sx, 1.965), -0.012, 0.012, facing(), "SignWhite")   # name plate
    for turned in (False, True):                # the stop's name on both faces (the game picks it from an atlas)
        cu = -sx if turned else sx
        quad(k, facing(back=turned), cu - 0.24, cu + 0.24, 1.965 - 0.06, 1.965 + 0.06, 0.0125, "StopName")
    # clamps: a collar round the pole and a flat arm to the plate
    for v, arm in ((2.14, 0.016), (2.46, 0.016), (1.965, 0.010)):
        k.prism(octagon(0.046, 0.046, 0.014), v - 0.022, v + 0.022, Matrix.Identity(4), "Post")
        panel(k, facing(), 0.04, sx - 0.24, v - 0.016, v + 0.016, -arm, arm, "Post", back=True)
    # timetable case on the +Y side, on two clamps
    for v in (1.26, 1.54):
        panel(k, facing(), -0.03, 0.03, v - 0.02, v + 0.02, 0.0, 0.046, "Anthracite")
    window_slab(k, facing(), rounded_rect(0.17, 0.22, 0.012, 2, 0.0, 1.40), rounded_rect(0.148, 0.196, 0.004, 2, 0.0, 1.40),
                0.045, 0.085, 0.008, "Anthracite", "Label")
    return k.finish()


# --------------------------------------------------------------------------- stop shelter

def ubox(k, x0, x1, y0, y1, z0, z1, slot, bottom=True):
    """A box said in UNREAL axes (y0 .. y1 is Unreal Y; Blender's y is the opposite way)."""
    k.box(x0, x1, -y1, -y0, z0, z1, slot, bottom=bottom)


def shelter_bay():
    """One 1 m bay of a VBZ stop shelter, to be repeated along the shelter: a flat steel roof slab 12 cm thick
    (galvanised on top, lighter grey underneath) with a 20 cm anthracite fascia band along its front and back edges,
    and the glass back wall (dark tinted, 0.10-2.30 m) between thin anthracite rails at its foot and head. No post or
    mullion: bays 1 m apart tile without a seam (the posts are SM_Kit_ShelterPost)."""
    k = Kit("SM_Kit_ShelterBay", ("Steel", "Post", "Anthracite", "ShelterGlass"))
    hx, hy = 0.5, 1.0                               # half the bay's length (X) and depth (Y)
    fascia = 0.025                                  # the fascia's thickness: inside the front 10 cm, the back 6 cm

    def roof_slot(c, n):
        return "Post" if n.z < -0.5 else "Steel"   # the underside lighter grey

    ubox(k, -hx, hx, -hy + fascia, hy - fascia, 2.44, 2.56, roof_slot)
    for y0, y1 in ((hy - fascia, hy), (-hy, -hy + fascia)):
        ubox(k, -hx, hx, y0, y1, 2.40, 2.60, "Anthracite")
    # the back wall: rails 4 cm deep in the last 6 cm, the glass (8 mm) held between them
    ubox(k, -hx, hx, -0.995, -0.955, 0.10, 0.16, "Anthracite")
    ubox(k, -hx, hx, -0.995, -0.955, 2.24, 2.30, "Anthracite")
    ubox(k, -hx, hx, -0.979, -0.971, 0.16, 2.24, "ShelterGlass", bottom=False)
    return k.finish()


def shelter_post():
    """A shelter post: a square steel tube 10 x 10 cm with slightly broken edges from the ground to the roof's underside
    (2.44 m) on a foot plate, under the roof a T-shaped bracket along X (along the shelter) and a head plate."""
    k = Kit("SM_Kit_ShelterPost", ("Anthracite", "Dark"))
    k.prism(octagon(0.05, 0.05, 0.006), 0.012, 2.425, Matrix.Identity(4), "Anthracite", cap0=False, cap1=False)
    k.box(-0.09, 0.09, -0.09, 0.09, 0.0, 0.012, "Dark", bottom=False)                  # foot plate
    # the bracket: a 12 mm plate in the X-Z plane, 0.30 m long under the roof, tapering down to the post at 2.30 m
    k.prism([(-0.15, 2.425), (-0.15, 2.408), (-0.05, 2.30), (0.05, 2.30), (0.15, 2.408), (0.15, 2.425)],
            -0.006, 0.006, frame((0, 0, 0), (1, 0, 0), (0, 0, 1), (0, -1, 0)), "Anthracite")
    k.box(-0.16, 0.16, -0.05, 0.05, 2.425, 2.44, "Anthracite")                          # head plate, as wide as the post
    return k.finish()


def span_lamp():
    """Street lamp hung on a span wire over the middle of the street: a flat round luminaire 0.60 m across (grey cast
    housing, a low dome on top, a flat diffuser 0.54 m underneath) on a 24 mm rod. The origin is where the rod meets
    the wire; the lamp hangs below it, the diffuser 0.41 m down."""
    k = Kit("SM_Kit_SpanLamp", ("Post", "LampLens"))

    def slot(c, n):
        return "LampLens" if n.z < -0.9 and c.z < -0.39 else "Post"

    k.lathe([(0.0, -0.41), (0.27, -0.40), (0.30, -0.365), (0.30, -0.335), (0.22, -0.28), (0.07, -0.235), (0.0, -0.228)],
            24, slot)
    k.tube([Vector((0.0, 0.0, 0.0)), Vector((0.0, 0.0, -0.24))], 0.012, 8, "Post")
    k.lathe([(0.0, -0.02), (0.025, -0.01), (0.025, 0.012), (0.0, 0.02)], 8, "Post")      # the clamp on the wire
    return k.finish()


def arm_lamp():
    """The luminaire at the end of a street lamp's arm (or a wall bracket): a slim flat LED head 0.66 m long, 0.26 m
    wide at its widest, 7.5 cm thick, grey, tapering towards the arm, with a flat diffuser 0.40 x 0.17 m underneath.
    The origin is the arm's end on its axis; the head runs along +X (out over the street), from 8 cm back over the arm."""
    k = Kit("SM_Kit_ArmLamp", ("Post", "LampLens"))
    plan = [(-0.08, -0.05), (0.06, -0.10), (0.50, -0.13), (0.58, -0.10), (0.58, 0.10), (0.50, 0.13), (0.06, 0.10), (-0.08, 0.05)]
    # the sides rise straight to 1.5 cm, then the top's edges round off inwards (a band 2 cm high, 2.5 cm in)
    cx = sum(x for x, _ in plan) / len(plan)

    def ring(z, inset):
        return [k.vert(Vector((cx + (x - cx) * (1.0 - inset / 0.33), y * (1.0 - inset / max(abs(y), 0.05)), z)))
                for x, y in plan]

    rings = [ring(-0.040, 0.0), ring(0.015, 0.0), ring(0.028, 0.012), ring(0.035, 0.025)]
    k.loft(rings, "Post")
    k.face(list(reversed(rings[0])), "Post", hint=(0, 0, -1))
    k.face(rings[-1], "Post", hint=(0, 0, 1))

    def slot(c, n):
        return "LampLens" if n.z < -0.9 else "Post"

    k.prism(rounded_rect(0.20, 0.085, 0.03, cx=0.30), -0.050, -0.040, Matrix.Identity(4), slot, cap1=False)
    return k.finish()


def wall_lantern():
    """Old-town wall lantern: a dark iron bracket out of a wall plate, 0.85 m long with a curved brace under it, and
    hanging from its end a square lantern: a low pyramid roof, glass sides 0.40 m tall widening from 0.22 to 0.30 m,
    a short pointed foot. The origin is the bracket's root on the wall; +X points away from the wall."""
    k = Kit("SM_Kit_WallLantern", ("Iron", "LampLens"))
    k.box(-0.02, 0.0, -0.09, 0.09, -0.35, 0.06, "Iron")                                      # wall plate
    k.tube([Vector((0.0, 0.0, 0.0)), Vector((0.88, 0.0, 0.0))], 0.016, 8, "Iron")            # the bracket
    brace = [Vector((0.0, 0.0, -0.30)) + Vector((0.55 * (1 - math.cos(a)), 0.0, 0.30 * math.sin(a)))
             for a in [i * math.pi / 2 / 6 for i in range(7)]]
    k.tube(brace, 0.011, 6, "Iron")
    k.tube([Vector((0.85, 0.0, 0.0)), Vector((0.85, 0.0, -0.10))], 0.010, 6, "Iron")         # the hook
    at = Matrix.Translation((0.85, 0.0, 0.0))
    s2 = math.sqrt(2.0)
    k.lathe([(0.0, -0.10), (0.03 * s2, -0.12), (0.19 * s2, -0.24), (0.17 * s2, -0.26)], 4, "Iron", at, math.pi / 4)
    k.lathe([(0.15 * s2, -0.26), (0.15 * s2, -0.27)], 4, "Iron", at, math.pi / 4)               # the roof's rim
    k.lathe([(0.15 * s2, -0.27), (0.11 * s2, -0.67)], 4, "LampLens", at, math.pi / 4)           # the glass
    k.lathe([(0.115 * s2, -0.67), (0.115 * s2, -0.69), (0.0, -0.78)], 4, "Iron", at, math.pi / 4)  # foot
    return k.finish()


def bollard():
    """Street bollard: an anthracite steel tube 0.11 m across, 0.90 m high with a slightly domed top, on a ground
    collar, and a white reflective band 6 cm wide 12 cm below the top. The origin is its foot."""
    k = Kit("SM_Kit_Bollard", ("Anthracite", "SignWhite"))

    def slot(c, n):
        return "SignWhite" if 0.72 < c.z < 0.78 and abs(n.z) < 0.5 else "Anthracite"

    k.lathe([(0.0, 0.0), (0.075, 0.0), (0.075, 0.02), (0.055, 0.03), (0.055, 0.72), (0.0555, 0.72), (0.0555, 0.78),
             (0.055, 0.78), (0.055, 0.88), (0.035, 0.90), (0.0, 0.905)], 12, slot)
    return k.finish()


def mast():
    """Overhead line mast of the tram network: a round tapered steel tube, grey, 10 m (the game scales it in height to
    the surveyed top), 0.25 m across above a 0.55 m cast collar 0.30 m across at its foot, 0.17 m at the top under a
    low cap. The origin is the foot, on the ground."""
    k = Kit("SM_Kit_Mast", ("Post", "Anthracite"))

    def slot(c, n):
        return "Anthracite" if c.z < 0.56 else "Post"

    k.lathe([(0.0, 0.0), (0.150, 0.0), (0.150, 0.50), (0.140, 0.54), (0.125, 0.56), (0.085, 9.96), (0.07, 10.0),
             (0.0, 10.02)], 16, slot)
    return k.finish()


def crossing_sign():
    """Swiss signal 4.11 "Fussgaengerstreifen" at a pedestrian crossing: a grey pole 2.85 m with a cap, and at its top a
    blue square plate 0.60 m (its foot 2.10 m up, clear over the pavement) seen from both sides, in its middle a white
    triangle with a black walking figure over three black zebra bars. The plate stands just in front of the pole (+Y)
    and faces +-Y; the game turns the kit so it looks along the street (X runs along the crossing). Origin: the foot."""
    k = Kit("SM_Kit_CrossingSign", ("Post", "SignBlue", "SignWhite", "Dark"))
    k.lathe([(0.045, 0.0), (0.045, 0.03), (0.030, 0.045), (0.030, 2.83), (0.034, 2.835), (0.022, 2.848), (0.0, 2.85)],
            10, "Post")
    zc, h, y0, y1 = 2.40, 0.30, 0.034, 0.046
    k.prism(rounded_rect(h, h, 0.015, 2, 0.0, zc), y0, y1, facing(), "SignBlue")              # the plate, 12 mm thick
    for v in (2.18, 2.62):                                                                  # two clamps round the pole
        k.prism(octagon(0.038, 0.038, 0.011), v - 0.02, v + 0.02, Matrix.Identity(4), "Post")
    triangle = [(-0.24, zc - 0.20), (0.24, zc - 0.20), (0.0, zc + 0.23)]
    figure = [(-0.010, 2.400), (0.030, 2.395), (0.060, 2.360), (0.075, 2.295), (0.055, 2.290), (0.040, 2.340),
              (0.025, 2.330), (0.035, 2.270), (0.060, 2.235), (0.040, 2.225), (0.010, 2.270), (-0.020, 2.235),
              (-0.055, 2.225), (-0.050, 2.245), (-0.025, 2.270), (-0.020, 2.335), (-0.045, 2.315), (-0.060, 2.285),
              (-0.075, 2.295), (-0.055, 2.340)]
    head = [(0.012 + 0.024 * math.cos(a), 2.432 + 0.024 * math.sin(a)) for a in [i * math.pi / 4 for i in range(8)]]
    bars = [[(x - 0.022, 2.212), (x + 0.022, 2.212), (x + 0.012, 2.222), (x - 0.032, 2.222)] for x in (-0.09, 0.0, 0.09)]
    # the turned frame's w runs along -Y: the plate's back face is at w = -y0
    for m, w in ((facing(), y1), (facing(back=True), -y0)):
        k.prism(triangle, w, w + 0.002, m, "SignWhite", cap0=False)
        for poly in [figure, head] + bars:
            k.prism(poly, w + 0.002, w + 0.003, m, "Dark", cap0=False)
    return k.finish()


def street_plate():
    """The city's street-name plate on a house corner: a flat enamelled plate 0.72 x 0.19 m, 12 mm thick, a thin white
    rim round a dark blue field with the street's name in white (slot StreetName, 0..1 over each face: the game picks the
    name from an atlas). It hangs 2.60 m up (its middle); the plate lies in the X-Z plane, the origin on the ground
    under its middle (the game puts that 3 cm out from the wall)."""
    k = Kit("SM_Kit_StreetPlate", ("SignWhite", "StreetName"))
    zc = 2.60
    k.prism(rounded_rect(0.36, 0.095, 0.01, 2, 0.0, zc), -0.006, 0.006, facing(), "SignWhite")
    for turned in (False, True):
        quad(k, facing(back=turned), -0.34, 0.34, zc - 0.085, zc + 0.085, 0.0065, "StreetName")
    return k.finish()


def grating():
    """Drain grating in the gutter: a cast-iron frame 0.54 x 0.34 m, 12 mm over the road, its middle open in seven slots
    across (dark, 15 mm down) between bars 3 cm wide, along X (the kerb). The origin is its middle on the road."""
    k = Kit("SM_Kit_Grating", ("CastIron", "Dark"))
    k.box(-0.27, 0.27, -0.17, 0.17, 0.0, 0.004, "CastIron", bottom=False)
    for x0, x1 in ((-0.27, -0.235), (0.235, 0.27)):
        k.box(x0, x1, -0.17, 0.17, 0.004, 0.012, "CastIron", bottom=False)
    for y0, y1 in ((-0.17, -0.135), (0.135, 0.17)):
        k.box(-0.235, 0.235, y0, y1, 0.004, 0.012, "CastIron", bottom=False)
    slots = 7
    for i in range(slots + 1):
        x = -0.235 + i * 0.47 / slots
        k.box(x - 0.012, x + 0.012, -0.135, 0.135, 0.004, 0.011, "CastIron", bottom=False)
    for i in range(slots):
        x0 = -0.235 + i * 0.47 / slots + 0.012
        k.box(x0, x0 + 0.47 / slots - 0.024, -0.135, 0.135, 0.004, 0.0045, "Dark", bottom=False)
    return k.finish()


def manhole():
    """Round manhole cover in the road: cast iron 0.66 m across in its frame, 10 mm over the road, with three raised
    concentric rings and a cross-hatched middle disc. The origin is its middle on the road."""
    k = Kit("SM_Kit_Manhole", ("CastIron", "Dark"))
    def slot(c, n):                                 # the gap between the cover and its frame dark
        return "Dark" if 0.292 < math.hypot(c.x, c.y) < 0.299 else "CastIron"

    k.lathe([(0.345, 0.0), (0.33, 0.007), (0.30, 0.007), (0.297, 0.003), (0.293, 0.003), (0.290, 0.006), (0.0, 0.006)],
            28, slot)
    for r in (0.09, 0.17, 0.25):
        k.lathe([(r + 0.012, 0.006), (r + 0.010, 0.010), (r - 0.010, 0.010), (r - 0.012, 0.006)], 28, "CastIron")
    for a in range(6):
        ang = a * math.pi / 6
        c, s_ = math.cos(ang), math.sin(ang)
        k.prism([(-0.075 * c - 0.006 * s_, -0.075 * s_ + 0.006 * c), (0.075 * c - 0.006 * s_, 0.075 * s_ + 0.006 * c),
                 (0.075 * c + 0.006 * s_, 0.075 * s_ - 0.006 * c), (-0.075 * c + 0.006 * s_, -0.075 * s_ - 0.006 * c)],
                0.006, 0.009, Matrix.Identity(4), "CastIron", cap0=False)
    return k.finish()


def sign_post(name, outline, zc, top):
    """A street sign on its own grey pole (top m high with a cap): a plate 10 mm thick standing just in front of the pole
    (+Y), its front face slot SignFace and its back face slot SignRear, both 0..1 over the face (the game picks the
    faces from the atlas T_Kit_SignFaces; the rear's coordinates sit 2 to the right so the material can tell them
    apart). outline: the plate's shape about (0, zc) in the X-Z plane. Two clamps round the pole. Origin: the foot."""
    k = Kit(name, ("Post", "SignFace", "SignRear"))
    k.lathe([(0.045, 0.0), (0.045, 0.03), (0.030, 0.045), (0.030, top - 0.02), (0.034, top - 0.015), (0.022, top - 0.002),
             (0.0, top)], 10, "Post")
    y0, y1 = 0.034, 0.044

    def slot(c, n):
        return "SignFace" if n.y < -0.9 else ("SignRear" if n.y > 0.9 else "Post")   # Blender -Y is Unreal +Y (front)

    k.prism([(u, v + zc) for u, v in outline], y0, y1, facing(), slot)
    half = max(abs(v) for _, v in outline)
    for v in (zc - half * 0.6, zc + half * 0.6):
        k.prism(octagon(0.038, 0.038, 0.011), v - 0.02, v + 0.02, Matrix.Identity(4), "Post")
    return k.finish()


def sign_rect():
    """The tall zone signs (2.59.x): a plate 0.60 x 0.90 m, its foot 2.00 m up."""
    return sign_post("SM_Kit_SignRect", rounded_rect(0.30, 0.45, 0.012, 2), 2.45, 2.92)


def sign_square():
    """The square signs (4.08 one-way): 0.60 x 0.60 m, its foot 2.10 m up."""
    return sign_post("SM_Kit_SignSquare", rounded_rect(0.30, 0.30, 0.012, 2), 2.40, 2.72)


def sign_round():
    """The round signs (2.01, 2.02): 0.60 m across, its foot 2.10 m up."""
    return sign_post("SM_Kit_SignRound", [(0.30 * math.cos(2 * math.pi * k / 40), 0.30 * math.sin(2 * math.pi * k / 40))
                                          for k in range(40)], 2.40, 2.72)


def house_plate():
    """The small blue enamel house-number plate beside an entrance: 0.15 x 0.14 m, 8 mm thick, a thin white rim round
    the blue field with the white number (slot HouseNumber, 0..1 over each face, picked from an atlas by the game);
    its middle 2.00 m up, the plate in the X-Z plane, the origin on the ground under it."""
    k = Kit("SM_Kit_HousePlate", ("SignWhite", "HouseNumber"))
    zc = 2.0
    k.prism(rounded_rect(0.075, 0.07, 0.012, 2, 0.0, zc), -0.004, 0.004, facing(), "SignWhite")
    for turned in (False, True):
        quad(k, facing(back=turned), -0.064, 0.064, zc - 0.06, zc + 0.06, 0.0045, "HouseNumber")
    return k.finish()


def tensioner():
    """Spring tensioner of the overhead line (VBZ type C+ 900/800, layer fahrleitungen_nachspanner) where a wire is
    anchored at a mast: a grey housing 0.9 m long and 0.2 m across with tapered ends, held 5.8 m up on a short bracket
    off the mast's side, and beyond it the pull rod with a dark insulator towards the wire. Along +X from the mast's
    axis (the game turns X along the anchored wire); the origin is the mast's foot on the ground."""
    k = Kit("SM_Kit_Tensioner", ("Post", "Anthracite", "Dark"))
    zc = 5.8
    along = Matrix.Translation((0.0, 0.0, zc)) @ Matrix.Rotation(math.radians(90.0), 4, "Y")
    k.lathe([(0.0, 0.10), (0.022, 0.10), (0.022, 0.46), (0.0, 0.47)], 8, "Anthracite", along)          # bracket
    k.lathe([(0.0, 0.44), (0.07, 0.46), (0.10, 0.52), (0.10, 1.30), (0.07, 1.36), (0.0, 1.38)], 14, "Post", along)
    k.lathe([(0.0, 1.36), (0.013, 1.37), (0.013, 1.92), (0.0, 1.93)], 6, "Anthracite", along)          # pull rod
    k.lathe([(0.0, 1.90), (0.024, 1.91), (0.034, 1.96), (0.024, 2.01), (0.034, 2.06), (0.024, 2.11), (0.0, 2.13)],
            10, "Dark", along)                                                                      # insulator
    return k.finish()


def tree_grate():
    """Cast-iron tree grate round a street tree in a paved pavement: 1.6 m square, its frame 6 cm wide, nested square
    rings of bars 3.5 cm wide joined by eight spokes, round the trunk's opening 0.64 m across; under the bars the dark
    soil of the tree pit. Lies flat, 2 cm over the paving; X along the kerb, the origin its middle (the trunk)."""
    k = Kit("SM_Kit_TreeGrate", ("CastIron", "Dark"))
    h, top = 0.80, 0.020
    k.box(-h, h, -h, h, 0.0, 0.004, "Dark", bottom=False)

    def ring(half, width):
        k.box(-half, half, half - width, half, 0.004, top, "CastIron", bottom=False)
        k.box(-half, half, -half, -half + width, 0.004, top, "CastIron", bottom=False)
        k.box(-half, -half + width, -half + width, half - width, 0.004, top, "CastIron", bottom=False)
        k.box(half - width, half, -half + width, half - width, 0.004, top, "CastIron", bottom=False)

    ring(h, 0.06)
    half = 0.32
    while half < h - 0.07:
        ring(half, 0.035)
        half += 0.085
    for x0, x1, y0, y1 in ((-0.02, 0.02, 0.32, h - 0.06), (-0.02, 0.02, -h + 0.06, -0.32),
                           (0.32, h - 0.06, -0.02, 0.02), (-h + 0.06, -0.32, -0.02, 0.02)):
        k.box(x0, x1, y0, y1, 0.004, top - 0.002, "CastIron", bottom=False)
    for sx in (-1.0, 1.0):                           # the four diagonal spokes
        for sy in (-1.0, 1.0):
            poly = [(sx * 0.30, sy * 0.33), (sx * 0.33, sy * 0.30), (sx * (h - 0.05), sy * (h - 0.08)),
                    (sx * (h - 0.08), sy * (h - 0.05))]
            k.prism(poly, 0.004, top - 0.002, Matrix.Identity(4), "CastIron", cap0=False)
    return k.finish()


# --------------------------------------------------------------------------- export and preview

def export(obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.fbx(
        filepath=os.path.join(OUT_DIR, obj.name + ".fbx"), use_selection=True, object_types={"MESH"},
        mesh_smooth_type="FACE", apply_unit_scale=True, apply_scale_options="FBX_SCALE_NONE",
        axis_forward="-Z", axis_up="Y", bake_space_transform=False)


# colours as the importer sets them (linear), for the preview
LOOKS = {
    "Wood": ((0.20, 0.105, 0.05), 0.65, 0.0), "Iron": ((0.022, 0.024, 0.026), 0.5, 0.4),
    "BinBody": ((0.15, 0.175, 0.13), 0.45, 0.15), "Dark": ((0.012, 0.012, 0.013), 0.8, 0.0),
    "Steel": ((0.50, 0.51, 0.52), 0.32, 0.9), "Red": ((0.50, 0.018, 0.012), 0.38, 0.0),
    "Alloy": ((0.60, 0.60, 0.61), 0.35, 1.0), "Post": ((0.24, 0.25, 0.25), 0.45, 0.5),
    "Housing": ((0.014, 0.014, 0.015), 0.45, 0.0), "LensRed": ((0.30, 0.01, 0.005), 0.15, 0.0),
    "LensAmber": ((0.32, 0.12, 0.0), 0.15, 0.0), "LensGreen": ((0.0, 0.16, 0.10), 0.15, 0.0),
    "Green": ((0.022, 0.060, 0.035), 0.5, 0.15), "Lid": ((0.07, 0.17, 0.08), 0.5, 0.15),
    "Label": ((0.72, 0.72, 0.69), 0.5, 0.0),
    "Anthracite": ((0.040, 0.046, 0.052), 0.45, 0.3), "KioskPanel": ((0.010, 0.011, 0.012), 0.2, 0.0),
    "KioskHeader": ((0.0, 0.085, 0.36), 0.4, 0.0), "Satin": ((0.52, 0.53, 0.54), 0.38, 0.9),
    "SignGreen": ((0.0, 0.17, 0.07), 0.4, 0.0), "SignWhite": ((0.80, 0.80, 0.78), 0.4, 0.0),
    "StopName": ((0.80, 0.80, 0.78), 0.4, 0.0), "SignBlue": ((0.0, 0.07, 0.32), 0.4, 0.0), "StreetName": ((0.0, 0.05, 0.25), 0.4, 0.0), "CastIron": ((0.035, 0.032, 0.029), 0.55, 0.6), "SignFace": ((0.8, 0.8, 0.8), 0.4, 0.0), "HouseNumber": ((0.0, 0.05, 0.25), 0.4, 0.0), "SignRear": ((0.3, 0.3, 0.3), 0.4, 0.3),
    "ShelterGlass": ((0.03, 0.045, 0.05), 0.06, 0.0),
    # the lit slots as the importer's M_KitLens instances show them (forced on): lit base colour, roughness 0.12
    "KioskScreen": ((0.012, 0.03, 0.07), 0.12, 0.0), "DfiScreen": ((0.012, 0.005, 0.001), 0.12, 0.0),
    "AdFace": ((0.62, 0.62, 0.60), 0.12, 0.0), "LampLens": ((0.80, 0.78, 0.72), 0.3, 0.0),
}
# the lit slots' glow in the preview: (colour, strength); the importer's DayGlow / NightGlow set it in the game
GLOWS = {"KioskScreen": ((0.25, 0.55, 1.0), 0.9), "DfiScreen": ((1.0, 0.30, 0.0), 0.4), "AdFace": ((1.0, 0.98, 0.92), 0.6)}


def preview(objects, views_dir):
    scene = bpy.context.scene
    for name, (colour, rough, metal) in LOOKS.items():
        material = bpy.data.materials.get(name)
        if material is None:
            continue
        if material.node_tree is None:
            material.use_nodes = True
        bsdf = material.node_tree.nodes.get("Principled BSDF")
        bsdf.inputs["Base Color"].default_value = (*colour, 1.0)
        bsdf.inputs["Roughness"].default_value = rough
        bsdf.inputs["Metallic"].default_value = metal
        if name == "LensRed":            # one lens lit, as the game would
            bsdf.inputs["Emission Color"].default_value = (1.0, 0.05, 0.02, 1.0)
            bsdf.inputs["Emission Strength"].default_value = 6.0
        if name in GLOWS:
            bsdf.inputs["Emission Color"].default_value = (*GLOWS[name][0], 1.0)
            bsdf.inputs["Emission Strength"].default_value = GLOWS[name][1]
    world = bpy.data.worlds.new("PreviewWorld")
    if world.node_tree is None:
        world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.55, 0.65, 0.80, 1.0)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.8
    scene.world = world
    sun_data = bpy.data.lights.new("PreviewSun", "SUN")
    sun_data.energy = 3.2
    sun_data.angle = math.radians(2.0)
    sun = bpy.data.objects.new("PreviewSun", sun_data)
    sun.rotation_euler = (math.radians(48), 0.0, math.radians(-35))
    scene.collection.objects.link(sun)
    ground_mat = bpy.data.materials.new("PreviewGround")
    if ground_mat.node_tree is None:
        ground_mat.use_nodes = True
    ground_mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.20, 0.20, 0.19, 1.0)
    ground = bpy.data.meshes.new("PreviewGround")
    ground.from_pydata([(-40, -40, 0), (40, -40, 0), (40, 40, 0), (-40, 40, 0)], [], [(0, 1, 2, 3)])
    ground.materials.append(ground_mat)
    scene.collection.objects.link(bpy.data.objects.new("PreviewGround", ground))
    camera_data = bpy.data.cameras.new("PreviewCamera")
    camera = bpy.data.objects.new("PreviewCamera", camera_data)
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 48
    scene.render.film_transparent = False

    def shoot(path, eye, target, lens, size):
        camera.location = eye
        camera.rotation_euler = (Vector(target) - Vector(eye)).to_track_quat("-Z", "Y").to_euler()
        camera_data.lens = lens
        scene.render.resolution_x, scene.render.resolution_y = size
        scene.render.filepath = path
        bpy.ops.render.render(write_still=True)

    # all in a row along X, the side people use (Unreal +Y = Blender -Y) towards the camera
    # (the hoop and the signal heads look along X: they stand at the far end, where the camera sees them from +X);
    # at the near end a 3 m shelter: three bays (9.0-12.0), a post 0.2 m in from each end, 5 cm in from the back edge
    spots = {"SM_Kit_BikeHoop": -7.6, "SM_Kit_Signal": -6.2, "SM_Kit_Container": -4.2, "SM_Kit_Bench": -1.9,
             "SM_Kit_Bin": -0.1, "SM_Kit_Hydrant": 1.1, "SM_Kit_TicketMachine": 2.3, "SM_Kit_Display": 3.8,
             "SM_Kit_PosterCase": 5.6, "SM_Kit_StopPole": 7.0, "SM_Kit_ShelterBay": 9.5, "SM_Kit_ShelterPost": 9.2,
             "SM_Kit_SpanLamp": 0.5, "SM_Kit_ArmLamp": 4.6, "SM_Kit_Mast": -9.0, "SM_Kit_Bollard": -8.4, "SM_Kit_WallLantern": 6.5,
             "SM_Kit_CrossingSign": -10.0, "SM_Kit_StreetPlate": -10.8, "SM_Kit_Grating": -11.6, "SM_Kit_Manhole": -12.6,
             "SM_Kit_SignRect": -13.6, "SM_Kit_SignSquare": -14.6, "SM_Kit_SignRound": -15.6, "SM_Kit_HousePlate": -16.4, "SM_Kit_Tensioner": -17.6, "SM_Kit_TreeGrate": -19.6}
    spot_y = {"SM_Kit_ShelterPost": 0.95, "SM_Kit_SpanLamp": 2.5, "SM_Kit_ArmLamp": 2.5, "SM_Kit_WallLantern": 2.5}  # Blender y: Unreal Y = -0.95, at the back wall
    spot_z = {"SM_Kit_SpanLamp": 3.2, "SM_Kit_ArmLamp": 2.9, "SM_Kit_WallLantern": 3.0}    # the lamps in the air behind the row
    for obj in objects:
        obj.location = (spots[obj.name], spot_y.get(obj.name, 0.0), spot_z.get(obj.name, 0.0))
    by_name = {obj.name: obj for obj in objects}
    extras = []                                                 # the shelter's other bays and post, for the preview
    for name, x in (("SM_Kit_ShelterBay", 10.5), ("SM_Kit_ShelterBay", 11.5), ("SM_Kit_ShelterPost", 11.8)):
        copy = bpy.data.objects.new(name + "-copy", by_name[name].data)
        copy.location = (x, spot_y.get(name, 0.0), 0.0)
        scene.collection.objects.link(copy)
        extras.append(copy)
    shoot(os.path.join(OUT_DIR, "preview.png"), (5.2, -13.6, 2.0), (3.4, 0.0, 1.3), 22.0, (2700, 820))
    if views_dir:
        os.makedirs(views_dir, exist_ok=True)
        for extra in extras:
            extra.hide_render = True
        for obj in objects:
            for other in objects:
                other.hide_render = other is not obj
            x, y = spots[obj.name], spot_y.get(obj.name, 0.0)
            size = max(obj.dimensions.x, obj.dimensions.y)
            height = obj.dimensions.z
            z0 = spot_z.get(obj.name, 0.0) + (obj.bound_box[0][2] if obj.name in spot_z else 0.0)   # the lamps: their bottom
            for view, (dx, dy) in (("front", (0.6, -1.0)), ("back", (-0.7, 1.0)), ("side", (1.0, -0.15))):
                d = Vector((dx, dy)).normalized() * (size * 1.2 + height * 0.9 + 0.3)
                shoot(os.path.join(views_dir, f"{obj.name}-{view}.png"), (x + d.x, y + d.y, z0 + height * 0.6 + 0.35),
                      (x, y, z0 + height * 0.45), 40.0, (800, 800))
        shelter = [by_name["SM_Kit_ShelterBay"], by_name["SM_Kit_ShelterPost"]] + extras
        for other in objects + extras:
            other.hide_render = other not in shelter
        for view, eye, target, lens in (("front", (13.6, -5.2, 2.2), (10.5, 0.0, 1.3), 30.0),
                                        ("back", (7.2, 5.0, 2.4), (10.5, 0.0, 1.3), 30.0),
                                        ("under", (9.6, -0.6, 1.5), (11.6, 0.9, 2.35), 24.0),
                                        ("end", (12.7, -0.2, 2.2), (11.8, 0.9, 2.3), 30.0)):
            shoot(os.path.join(views_dir, f"SM_Kit_Shelter-{view}.png"), eye, target, lens, (800, 800))
        for extra in extras:
            extra.hide_render = False
        sig = next(o for o in objects if o.name == "SM_Kit_Signal")
        for other in objects:
            other.hide_render = other is not sig
        shoot(os.path.join(views_dir, "SM_Kit_Signal-heads.png"), (sig.location.x + 1.4, -1.1, 2.4),
              (sig.location.x, 0.0, 2.65), 45.0, (800, 800))
        for other in objects:
            other.hide_render = False
    for obj in objects:
        obj.location = (0.0, 0.0, 0.0)
    for extra in extras:
        bpy.data.objects.remove(extra)


def main():
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    os.makedirs(OUT_DIR, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    objects = [build() for build in (bench, litter_bin, hydrant, signal, bike_hoop, container,
                                     ticket_machine, departure_display, poster_case, stop_pole, shelter_bay, shelter_post,
                                     span_lamp, arm_lamp, mast, bollard, wall_lantern, crossing_sign, street_plate, grating, manhole,
                                     sign_rect, sign_square, sign_round, house_plate, tensioner, tree_grate)]
    for obj in objects:
        d = obj.dimensions
        print(f"build-street-kit: {obj.name}: {len(obj.data.polygons)} triangles, {len(obj.data.vertices)} vertices, "
              f"size {d.x:.3f} x {d.y:.3f} x {d.z:.3f} m, slots {[m.name for m in obj.data.materials]}")
        export(obj)
    if "--no-preview" not in arguments:
        views = arguments[arguments.index("--views") + 1] if "--views" in arguments else None
        preview(objects, views)
    print("build-street-kit: done ->", OUT_DIR)


main()
