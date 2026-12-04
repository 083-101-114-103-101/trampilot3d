# Builds the cars for life on the street and exports them as FBX. (The people: Tools/build-people.py.)
#
#   blender --background --factory-startup --python Tools/build-street-life.py
#
# Output: RawData/street/SM_Car_*.fbx. Import with Tools/import-street.py.
#
# Cars: +X is forward, the origin is on the road under the middle of the car. Surfaces: "CarPaint" takes a colour
# per car, "CarGlass", "CarDark" (tyres, bumpers, grille), "CarLamp" (headlights), "CarTail" (rear lights),
# "CarAlloy" (wheel discs).
import math
import os
import sys

import bmesh
import bpy
from mathutils import Vector

OUT_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "RawData", "street"))


def finish(bm, name, slots, smooth=True):
    for face in bm.faces:
        face.smooth = smooth
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for slot in slots:
        mesh.materials.append(bpy.data.materials.get(slot) or bpy.data.materials.new(slot))
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


# --------------------------------------------------------------------------- cars

PAINT, GLASS, DARK, LAMP, TAIL, ALLOY, PLATE, BEAM, BLINK = range(9)
CAR_SLOTS = ("CarPaint", "CarGlass", "CarDark", "CarLamp", "CarTail", "CarAlloy", "CarPlate", "CarBeam", "CarIndicator")


def smooth_curve(points):
    """A smooth function through (x, value) control points: cubic Hermite, flat beyond the ends."""
    points = sorted(points)
    xs = [p[0] for p in points]
    vs = [p[1] for p in points]

    def value(x):
        if x <= xs[0]:
            return vs[0]
        if x >= xs[-1]:
            return vs[-1]
        i = max(k for k in range(len(xs) - 1) if xs[k] <= x)
        h = xs[i + 1] - xs[i]
        t = (x - xs[i]) / h
        p1, p2 = vs[i], vs[i + 1]
        m1 = (vs[i + 1] - vs[i - 1]) / (xs[i + 1] - xs[i - 1]) * h if i > 0 else p2 - p1
        m2 = (vs[i + 2] - vs[i]) / (xs[i + 2] - xs[i]) * h if i + 2 < len(xs) else p2 - p1
        t2, t3 = t * t, t * t * t
        v = (2 * t3 - 3 * t2 + 1) * p1 + (t3 - 2 * t2 + t) * m1 + (-2 * t3 + 3 * t2) * p2 + (t3 - t2) * m2
        return min(max(v, min(p1, p2) - 0.03), max(p1, p2) + 0.03)
    return value


def car(name, length, width, height, wheelbase, wheel=0.32, clearance=0.15, nose=0.72, cowl=1.0, belt_front=0.90,
        belt_rear=0.98, roof_front=1.75, roof_rear=0.45, tail=None, deck=None, window_foot=None, side_rear=0.55,
        tumble=0.13, corner=0.38, bpillar=0.5, roof_sign=False, cargo=None, roof_rails=False, pillars=None, doors=(), refuse=False):
    """A car body lofted from about a hundred cross-sections, every 4 cm, so that it reads as smooth pressed
    metal rather than boxes. All lengths in metres. From the front: cowl (foot of the windscreen), roof_front
    (top of the windscreen). From the rear: roof_rear (top of the rear window), side_rear (end of the side
    glass), window_foot (foot of the rear window; a saloon's boot lid starts there). tail: height of the tail
    top (hatchbacks, estates, vans); deck: a saloon's boot lid. corner: how far the plan view rounds in at nose
    and tail. tumble: how much the cabin leans in above the belt line."""
    half = width / 2
    front, rear = length / 2, -length / 2
    cowl_x = front - cowl
    roof_front_x = front - roof_front
    roof_rear_x = rear + roof_rear
    tail = belt_rear + 0.02 if tail is None else tail
    foot_x = rear + (window_foot if window_foot is not None else 0.12)
    overhang = (length - wheelbase) / 2
    axle_front = front - overhang * 0.92
    axle_rear = axle_front - wheelbase

    top_points = [(front, nose), (front - 0.16, nose + 0.06), (cowl_x, belt_front + 0.03), (roof_front_x, height - 0.03), (roof_front_x - 0.35, height),
                  (roof_rear_x + 0.35, height - 0.01), (roof_rear_x, height - 0.05)]
    if deck is not None:
        top_points += [(foot_x, deck + 0.03), (rear + 0.18, deck), (rear, deck - 0.06)]
    else:
        top_points += [(rear + 0.10, tail), (rear, tail - 0.05)]
    top = smooth_curve(top_points)

    def belt(x):
        t = min(max((cowl_x - x) / max(cowl_x - rear, 1e-3), 0.0), 1.0)
        return belt_front + (belt_rear - belt_front) * t

    def half_width(x):
        d = max(0.0, abs(x - (front + rear) / 2) - (length / 2 - corner))
        return half * max(0.0, 1.0 - (d / corner) ** 3.2) ** (1 / 3.2)

    def bottom(x):
        d_front = max(0.0, x - (front - 0.55))
        d_rear = max(0.0, (rear + 0.6) - x)
        return clearance + 0.22 * (d_front / 0.55) ** 2 + 0.18 * (d_rear / 0.6) ** 2

    arch = wheel + 0.055

    def arch_height(x):
        for axle in (axle_front, axle_rear):
            dx = abs(x - axle)
            if dx < arch:
                return wheel + math.sqrt(arch * arch - dx * dx)
        return None

    def profile(x):
        """Half cross-section from the middle of the underside round the side to the middle of the roof."""
        w = max(half_width(x), 0.004)
        zb = bottom(x)
        t = top(x)
        bl = min(belt(x), t - 0.025)
        gh = max(0.0, t - bl)
        s = min(gh / 0.30, 1.0)
        wr = w * (1.0 - tumble * s)
        q = w / half
        lower = [(0.0, zb), (max(w - 0.32 * q, 0.0), zb), (w - 0.07 * q, zb + 0.015),
                 (w - 0.006 * q, zb + 0.10), (w, zb + 0.38 * (bl - zb)), (w, zb + 0.72 * (bl - zb)),
                 (w - 0.018 * q, bl - 0.035), (w - 0.032 * q, bl)]
        a = arch_height(x)
        if a is not None and a > zb:
            lower[2] = (lower[2][0], max(lower[2][1], a - 0.01))
            lower[3] = (lower[3][0], max(lower[3][1], a + 0.012))
            lower[4] = (lower[4][0], max(lower[4][1], a + 0.04))
            lower[5] = (lower[5][0], max(lower[5][1], a + 0.07))
        upper = [(w - 0.05 * q, bl + 0.012 * s),
                 (w * 0.80 + (wr - w * 0.80) * s, bl + max(gh - 0.07, 0.0)),
                 (w * 0.62 + (wr - 0.035 * q - w * 0.62) * s, t - 0.022 * s + 0.012 * (1 - s)),
                 (w * 0.38 + (wr * 0.62 - w * 0.38) * s, t + 0.022 * (1 - s)),
                 (0.0, t + 0.026 * (1 - s) + 0.006 * s)]
        return lower + upper

    tail_lamp = (deck if deck is not None else belt_rear) - 0.03

    def lamp_slot(c, slot):
        """Lamps, grille and intake are the body's own faces at nose and tail, so they wrap round its corners."""
        if slot != PAINT:
            return slot
        y = abs(c.y)
        if c.x > front - corner * 0.9:
            if nose - 0.17 < c.z < nose - 0.05 and half * 0.84 < y < half * 0.98:
                return BLINK                  # the indicator at the outer end of the headlamp
            if nose - 0.17 < c.z < nose - 0.05 and half * 0.48 < y < half * 0.95:
                return LAMP
            if nose - 0.21 < c.z < nose - 0.07 and y <= half * 0.44 and c.x > front - 0.08:
                return DARK
            if clearance + 0.14 < c.z < clearance + 0.27 and y < half * 0.72 and c.x > front - 0.10:
                return DARK
        if c.x < rear + corner * 0.9 and tail_lamp - 0.15 < c.z < tail_lamp - 0.09 and half * 0.86 < y < half * 0.98:
            return BLINK                      # the rear indicator at the bottom outer corner of the cluster
        if c.x < rear + corner * 0.9 and tail_lamp - 0.15 < c.z < tail_lamp and half * 0.52 < y < half * 0.96:
            if y < half * 0.62 and c.z < tail_lamp - 0.06:
                return ALLOY                  # the clear reversing lamp at the inner end of each cluster
            if c.z > tail_lamp - 0.025:
                return DARK                   # the cluster's dark upper rim
            return TAIL
        if c.x < rear + 0.10 and clearance + 0.12 < c.z < clearance + 0.25 and y < half * 0.80:
            return DARK                       # the diffuser in the rear bumper
        return slot

    bm = bmesh.new()
    bm.loops.layers.uv.new("UVMap")
    wheel_uv = bm.loops.layers.uv.new("Wheel")      # where each rim turns: (axle x, radius), metres
    xs = [rear + k * 0.03 for k in range(int(length / 0.03) + 1)]
    if front - xs[-1] > 0.005:
        xs.append(front)
    n = len(profile(0.0))
    rings = []
    for x in xs:
        half_profile = profile(x)
        right = [bm.verts.new((x, y, z)) for y, z in half_profile]
        left = [right[0]] + [bm.verts.new((x, -y, z)) for y, z in half_profile[1:-1]] + [right[-1]]
        rings.append((right, left))
    side_front = roof_front_x - 0.06
    side_back = rear + side_rear
    b_x = side_back + (side_front - side_back) * bpillar
    for index in range(len(xs) - 1):
        xm = (xs[index] + xs[index + 1]) / 2
        gh = top(xm) - min(belt(xm), top(xm) - 0.025)
        in_arch = arch_height(xm) is not None
        for k in range(n - 1):
            slot = PAINT
            if k == 0:
                slot = DARK                       # underside
            elif k in (1, 2) and in_arch:
                slot = DARK                       # wheel well
            elif k == 8 and gh > 0.12 and side_back <= xm <= side_front:
                slot = DARK if abs(xm - b_x) < 0.055 else GLASS       # side glass, black B pillar
                if pillars and (xm - side_back) % pillars < 0.09:
                    slot = PAINT                                      # a bus: a pillar between every pane
            elif k in (9, 10, 11) and gh > 0.06:
                if roof_front_x - 0.02 <= xm <= cowl_x + 0.02:
                    slot = GLASS                  # windscreen
                elif foot_x - 0.02 <= xm <= roof_rear_x + 0.03:
                    slot = GLASS                  # rear window
            for side_index, (ring_a, ring_b) in enumerate(((rings[index][0], rings[index + 1][0]), (rings[index][1], rings[index + 1][1]))):
                try:
                    face = bm.faces.new((ring_a[k], ring_a[k + 1], ring_b[k + 1], ring_b[k]))
                except ValueError:
                    continue
                own = slot
                if side_index == 1 and 3 <= k <= 8:
                    # doors on the right-hand side (-Y): glass leaves from the step to the roof, dark frames
                    for door in doors:
                        dx = abs(xm - (front - door))
                        if dx < 0.65:
                            own = DARK if dx > 0.58 or dx < 0.03 else GLASS
                face.material_index = lamp_slot(face.calc_center_median(), own)
    for right, left in (rings[0], rings[-1]):
        loop = right + list(reversed(left[1:-1]))
        try:
            bm.faces.new(loop).material_index = PAINT
        except ValueError:
            pass

    def body_y(x, z):
        """Half width of the body side at (x, z), for parts that sit on it."""
        w = half_width(x)
        bl = min(belt(x), top(x) - 0.025)
        zb = bottom(x)
        if z <= bl:
            return w - (0.018 if z > zb + 0.72 * (bl - zb) else 0.0)
        return w - 0.04

    def box(x0, x1, y0, y1, z0, z1, slot):
        verts = [bm.verts.new(p) for p in ((x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                                           (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))]
        for quad in ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
            bm.faces.new([verts[i] for i in quad]).material_index = slot

    def end_x(y, at_front):
        """Where the nose (or tail) surface is at half width y."""
        candidates = [x for x in xs if (x > 0) == at_front and half_width(x) >= y]
        if not candidates:
            return front if at_front else rear
        return max(candidates) if at_front else min(candidates)

    def patch(at_front, y0, y1, z0, z1, slot, pieces=6):
        """A lamp or grille following the curve of the nose or tail, a few millimetres proud of it."""
        sign = 1 if at_front else -1
        for side in (-1, 1):
            for q in range(pieces):
                ya, yb = y0 + (y1 - y0) * q / pieces, y0 + (y1 - y0) * (q + 1) / pieces
                xa, xb = end_x(ya, at_front) + sign * 0.008, end_x(yb, at_front) + sign * 0.008
                verts = [bm.verts.new(p) for p in ((xa, side * ya, z0), (xb, side * yb, z0), (xb, side * yb, z1), (xa, side * ya, z1))]
                bm.faces.new(verts).material_index = slot


    # wheels: a tyre turned round the axle with rounded shoulders, a five-spoke alloy rim, a dark well behind
    segments = 28
    for axle in (axle_front, axle_rear):
        for side in (-1, 1):
            outer = half - 0.03
            inner = outer - 0.21
            lathe = [(wheel * 0.64, inner + 0.01), (wheel * 0.93, inner), (wheel, inner + 0.035), (wheel, outer - 0.035),
                     (wheel * 0.93, outer), (wheel * 0.66, outer + 0.004)]

            def ring_at(r, y, count=segments):
                return [bm.verts.new((axle + r * math.cos(2 * math.pi * k / count), side * y,
                                      wheel + r * math.sin(2 * math.pi * k / count))) for k in range(count)]

            loops = [ring_at(r, y) for r, y in lathe]
            for la, lb in zip(loops[:-1], loops[1:]):
                for k in range(segments):
                    m = (k + 1) % segments
                    bm.faces.new((la[k], la[m], lb[m], lb[k])).material_index = DARK
            lip = ring_at(wheel * 0.60, outer - 0.006)
            well = ring_at(wheel * 0.60, outer - 0.08)
            for la, lb in ((loops[-1], lip), (lip, well)):
                for k in range(segments):
                    m = (k + 1) % segments
                    bm.faces.new((la[k], la[m], lb[m], lb[k])).material_index = ALLOY
            bm.faces.new(well).material_index = DARK
            ya, yb = sorted((side * (outer - 0.05), side * (outer - 0.018)))
            for k in range(5):
                angle = 2 * math.pi * k / 5 + 0.3
                c, sn = math.cos(angle), math.sin(angle)
                quad = []
                for r, half_w in ((wheel * 0.13, 0.03), (wheel * 0.59, 0.045)):
                    for off in (-half_w, half_w):
                        quad.append((axle + r * c - off * sn, wheel + r * sn + off * c))
                corners = (quad[0], quad[1], quad[3], quad[2])
                vs = [bm.verts.new((px, yy, pz)) for yy in (ya, yb) for px, pz in corners]
                for face in ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
                    bm.faces.new([vs[f] for f in face]).material_index = ALLOY
            bm.faces.new(ring_at(wheel * 0.15, outer - 0.012, 10)).material_index = ALLOY

    # mirrors on the doors at the foot of the A pillar, door handles, door gaps
    for side in (-1, 1):
        mx = roof_front_x - 0.02
        bl = belt(mx)
        y = body_y(mx, bl)
        y0, y1 = sorted((side * (y - 0.02), side * (y + 0.20)))
        box(mx - 0.13, mx + 0.03, y0, y1, bl + 0.04, bl + 0.17, PAINT)
        y0, y1 = sorted((side * (y + 0.17), side * (y + 0.205)))
        box(mx - 0.12, mx - 0.005, y0, y1, bl + 0.06, bl + 0.15, GLASS)
        for hx in (b_x - 0.06, side_back + 0.25):
            hb = belt(hx) - 0.12
            y = body_y(hx, hb)
            y0, y1 = sorted((side * y, side * (y + 0.014)))
            box(hx - 0.17, hx, y0, y1, hb, hb + 0.03, DARK)
        for gx in (b_x + 0.02, side_front + 0.08, side_back + 0.05):
            for q in range(6):
                za = bottom(gx) + 0.10 + (belt(gx) - bottom(gx) - 0.12) * q / 6
                zb2 = bottom(gx) + 0.10 + (belt(gx) - bottom(gx) - 0.12) * (q + 1) / 6
                ya, yb = body_y(gx, za) + 0.003, body_y(gx, zb2) + 0.003
                verts = [bm.verts.new(p) for p in ((gx - 0.004, side * ya, za), (gx + 0.004, side * ya, za),
                                                    (gx + 0.004, side * yb, zb2), (gx - 0.004, side * yb, zb2))]
                bm.faces.new(verts).material_index = DARK
    if roof_rails:
        # roof rails along both edges of the roof, on two feet each
        for side in (-1, 1):
            for k in range(8):
                xa = roof_rear_x + 0.15 + (roof_front_x - roof_rear_x - 0.30) * k / 8
                xb = roof_rear_x + 0.15 + (roof_front_x - roof_rear_x - 0.30) * (k + 1) / 8
                za, zb = top(xa) + 0.05, top(xb) + 0.05
                y = side * half_width((xa + xb) / 2) * (1.0 - tumble) * 0.80
                y0, y1 = sorted((y - 0.015, y + 0.015))
                box(xa, xb, y0, y1, min(za, zb), max(za, zb) + 0.025, DARK)
            for xf in (roof_rear_x + 0.18, roof_front_x - 0.18):
                y = side * half_width(xf) * (1.0 - tumble) * 0.80
                y0, y1 = sorted((y - 0.02, y + 0.02))
                box(xf - 0.05, xf + 0.05, y0, y1, top(xf) - 0.01, top(xf) + 0.06, DARK)
    if roof_sign:
        # a taxi: the lit sign on the roof
        mid = (roof_front_x + roof_rear_x) / 2
        z = top(mid)
        box(mid - 0.16, mid + 0.16, -0.32, 0.32, z, z + 0.03, DARK)
        box(mid - 0.13, mid + 0.13, -0.29, 0.29, z + 0.03, z + 0.16, LAMP)
    if cargo is not None:
        # a delivery truck: a box body behind the cab, a step bumper under its doors
        box_length, box_height = cargo
        x0, x1 = rear + 0.02, rear + box_length
        box(x0, x1, -half * 1.03, half * 1.03, clearance + 0.32, box_height, PAINT)
        box(x0 - 0.02, x0, -half * 0.98, half * 0.98, clearance + 0.40, box_height - 0.08, DARK)      # door seam
        box(x0 + 0.01, x0 + 0.03, -0.004, 0.004, clearance + 0.40, box_height - 0.08, PAINT)
        box(x0 - 0.06, x0 + 0.25, -half * 0.95, half * 0.95, clearance + 0.12, clearance + 0.25, DARK)
        for side in (-1, 1):
            box(x0 + 0.02, x0 + 0.05, side * half * 0.80 - 0.10, side * half * 0.80 + 0.10, clearance + 0.45, clearance + 0.60, TAIL)
        if refuse:
            # a refuse truck: the body rounded off at the top, the tipping compactor at the back with its
            # loading sill and bin lifters, ribs along the sides, amber beacons on the cab roof
            box(x0 + 0.3, x1 - 0.1, -half * 0.90, half * 0.90, box_height, box_height + 0.12, PAINT)
            box(x0 - 0.55, x0 + 0.02, -half * 1.0, half * 1.0, clearance + 0.55, box_height - 0.15, PAINT)    # compactor
            box(x0 - 0.70, x0 - 0.55, -half * 0.95, half * 0.95, clearance + 0.45, clearance + 0.70, DARK)  # loading sill
            for side in (-1, 1):
                box(x0 - 0.72, x0 - 0.62, side * 0.55 - 0.25, side * 0.55 + 0.25, clearance + 0.70, clearance + 1.10, ALLOY)   # bin lifter
            for rib in range(5):
                rx = x0 + 0.5 + rib * (box_length - 0.8) / 4
                for side in (-1, 1):
                    y0, y1 = sorted((side * half * 1.03, side * (half * 1.03 + 0.03)))
                    box(rx - 0.04, rx + 0.04, y0, y1, clearance + 0.32, box_height, PAINT)
            cab_top = top(front - 0.9)
            for side in (-1, 1):
                box(front - 1.05, front - 0.90, side * half * 0.75 - 0.07, side * half * 0.75 + 0.07, cab_top, cab_top + 0.14, TAIL)
    # the rims turn about their axle in the game (M_CarAlloy rotates them by the distance driven)
    for face in bm.faces:
        if face.material_index != ALLOY:
            continue
        c = face.calc_center_median()
        for axle in (axle_front, axle_rear):
            if abs(c.x - axle) < wheel * 1.05 and c.z < wheel * 2.05:
                for loop in face.loops:
                    loop[wheel_uv].uv = (axle, wheel)
    # Swiss number plates: 30 x 8 cm in front, 50 x 11 cm behind, white, on a dark holder; the characters are
    # drawn by the material (M_CarPlate) from the plate's own UVs, different on every car
    uv_layer = bm.loops.layers.uv["UVMap"]
    for at_front, half_w, height, zc in ((True, 0.15, 0.08, clearance + 0.345), (False, 0.25, 0.11, clearance + 0.38)):
        if cargo is not None and not at_front:
            zc = clearance + 0.30
        sign = 1 if at_front else -1
        x = (end_x(0.0, at_front) if cargo is None or at_front else rear + 0.02 - 0.06) + sign * 0.012
        box(x - sign * 0.012 if at_front else x, x if at_front else x + 0.012, -half_w - 0.01, half_w + 0.01,
            zc - height / 2 - 0.01, zc + height / 2 + 0.01, DARK)
        px = x + sign * 0.002
        corners = [(-half_w, zc - height / 2), (half_w, zc - height / 2), (half_w, zc + height / 2), (-half_w, zc + height / 2)]
        if not at_front:
            corners = [(-y_, z_) for y_, z_ in corners]          # seen from behind, left and right swap
        verts = [bm.verts.new((px, y_, z_)) for y_, z_ in corners]
        face = bm.faces.new(verts if at_front else list(reversed(verts)))
        face.material_index = PLATE
        uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
        if not at_front:
            uvs = list(reversed(uvs))
        for loop, uv in zip(face.loops, uvs):
            loop[uv_layer].uv = uv
    # the pool of headlight on the road ahead: a flat fan just above the asphalt, lit only at night on cars
    # whose lamps are on (M_CarBeam); u runs away from the car, v across
    near, far = front + 0.4, front + 16.0
    rows = 8
    for k in range(rows):
        xa, xb = near + (far - near) * k / rows, near + (far - near) * (k + 1) / rows
        wa, wb = 0.8 + 1.4 * k / rows, 0.8 + 1.4 * (k + 1) / rows
        verts = [bm.verts.new(p) for p in ((xa, -wa, 0.03), (xb, -wb, 0.03), (xb, wb, 0.03), (xa, wa, 0.03))]
        face = bm.faces.new(verts)
        face.material_index = BEAM
        for loop, uv in zip(face.loops, ((k / rows, 0.0), ((k + 1) / rows, 0.0), ((k + 1) / rows, 1.0), (k / rows, 1.0))):
            loop[uv_layer].uv = uv
    return finish(bm, name, CAR_SLOTS)


def bicycle():
    """A city bicycle standing upright, 1.75 m long: two wheels with tyres and spokes, a diamond frame (CarPaint,
    coloured per bike), saddle, handlebar, a basket now and then is left out. Origin on the ground under the
    bottom bracket, +X forward."""
    bm = bmesh.new()

    def tube(a, b, r, slot, sides=6):
        a, b = Vector(a), Vector(b)
        d = (b - a).normalized()
        side = d.cross(Vector((0, 0, 1)))
        if side.length < 1e-4:
            side = Vector((1, 0, 0))
        side.normalize()
        up = d.cross(side).normalized()
        ring_a = [bm.verts.new(a + (side * math.cos(t) + up * math.sin(t)) * r) for t in (2 * math.pi * k / sides for k in range(sides))]
        ring_b = [bm.verts.new(b + (side * math.cos(t) + up * math.sin(t)) * r) for t in (2 * math.pi * k / sides for k in range(sides))]
        for k in range(sides):
            j = (k + 1) % sides
            bm.faces.new((ring_a[k], ring_a[j], ring_b[j], ring_b[k])).material_index = slot

    radius = 0.34
    for cx in (-0.55, 0.55):
        segments = 20
        rim = [(cx + radius * math.cos(2 * math.pi * k / segments), radius + radius * math.sin(2 * math.pi * k / segments)) for k in range(segments)]
        for k in range(segments):
            (x0, z0), (x1, z1) = rim[k], rim[(k + 1) % segments]
            tube((x0, 0.0, z0), (x1, 0.0, z1), 0.018, DARK, 5)                      # tyre
        for k in range(0, segments, 2):
            x, z = rim[k]
            tube((cx, 0.0, radius), (cx + (x - cx) * 0.95, 0.0, radius + (z - radius) * 0.95), 0.002, ALLOY, 3)   # spokes
    hub_r, hub_f = (-0.55, 0.0, radius), (0.55, 0.0, radius)
    bb = (0.0, 0.0, 0.30)
    seat = (-0.15, 0.0, 0.82)
    head = (0.42, 0.0, 0.86)
    for a, b in ((bb, seat), (bb, head), (seat, head), (bb, hub_r), (seat, hub_r), (head, (0.50, 0.0, 0.62)), ((0.50, 0.0, 0.62), hub_f)):
        tube(a, b, 0.017, PAINT)
    tube(seat, (-0.17, 0.0, 0.92), 0.012, ALLOY)
    tube((-0.30, 0.0, 0.94), (-0.05, 0.0, 0.95), 0.04, DARK, 6)               # saddle
    tube(head, (0.40, 0.0, 1.00), 0.013, ALLOY)
    tube((0.40, -0.28, 1.00), (0.40, 0.28, 1.00), 0.012, ALLOY)               # handlebar
    tube((-0.55, 0.0, 0.70), (-0.20, 0.0, 0.70), 0.02, DARK)                   # rear carrier
    return finish(bm, "SM_Bicycle", CAR_SLOTS)


def scooter():
    """A motor scooter, 1.85 m long, as parked by the dozen in Zurich: small wheels, a step-through floor, a
    rounded body over the rear wheel with the seat on it, a leg shield and handlebar with the headlamp.
    Body in CarPaint (coloured per scooter). Origin on the ground under the middle, +X forward."""
    bm = bmesh.new()

    def box(x0, x1, y0, y1, z0, z1, slot):
        verts = [bm.verts.new(p) for p in ((x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                                           (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))]
        for quad in ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
            bm.faces.new([verts[i] for i in quad]).material_index = slot

    def loft(sections, slot, sides=10):
        """A smooth body through (x, half width, z bottom, z top) sections, elliptical in cross-section."""
        rings = []
        for x, hw, zb, zt in sections:
            zc, hz = (zb + zt) / 2, (zt - zb) / 2
            rings.append([bm.verts.new((x, hw * math.cos(2 * math.pi * k / sides), zc + hz * math.sin(2 * math.pi * k / sides)))
                          for k in range(sides)])
        for ra, rb in zip(rings[:-1], rings[1:]):
            for k in range(sides):
                j = (k + 1) % sides
                bm.faces.new((ra[k], ra[j], rb[j], rb[k])).material_index = slot
        bm.faces.new(list(reversed(rings[0]))).material_index = slot
        bm.faces.new(rings[-1]).material_index = slot

    def wheel(cx, r):
        segments = 16
        for width, radius, slot in ((0.06, r, DARK), (0.065, r * 0.62, ALLOY)):
            ring_l = [bm.verts.new((cx + radius * math.cos(2 * math.pi * k / segments), -width, r + radius * math.sin(2 * math.pi * k / segments)))
                      for k in range(segments)]
            ring_r = [bm.verts.new((cx + radius * math.cos(2 * math.pi * k / segments), width, r + radius * math.sin(2 * math.pi * k / segments)))
                      for k in range(segments)]
            for k in range(segments):
                j = (k + 1) % segments
                bm.faces.new((ring_l[k], ring_l[j], ring_r[j], ring_r[k])).material_index = slot
            bm.faces.new(list(reversed(ring_l))).material_index = slot
            bm.faces.new(ring_r).material_index = slot

    wheel(-0.62, 0.20)
    wheel(0.66, 0.20)
    # the rear body round the engine and the seat on top of it
    loft([(-0.95, 0.08, 0.40, 0.62), (-0.80, 0.20, 0.30, 0.76), (-0.40, 0.23, 0.28, 0.80), (-0.05, 0.19, 0.30, 0.74),
          (0.08, 0.12, 0.34, 0.66)], PAINT)
    loft([(-0.78, 0.13, 0.78, 0.86), (-0.55, 0.17, 0.78, 0.90), (-0.15, 0.16, 0.76, 0.88), (0.02, 0.11, 0.74, 0.82)], DARK, 8)
    box(-0.02, 0.48, -0.17, 0.17, 0.22, 0.27, DARK)                        # the floorboard
    # leg shield in front of the knees, steering column, handlebar with the headlamp
    loft([(0.42, 0.20, 0.25, 0.95), (0.52, 0.22, 0.30, 1.00), (0.60, 0.16, 0.35, 0.98)], PAINT)
    box(0.58, 0.68, -0.05, 0.05, 0.30, 1.10, DARK)
    box(0.52, 0.66, -0.36, 0.36, 1.08, 1.13, DARK)                         # handlebar
    loft([(0.56, 0.12, 1.05, 1.20), (0.70, 0.11, 1.05, 1.19), (0.76, 0.08, 1.07, 1.17)], PAINT, 8)   # headset
    box(0.765, 0.78, -0.05, 0.05, 1.09, 1.15, LAMP)                         # headlamp
    loft([(0.50, 0.12, 0.40, 0.52), (0.75, 0.13, 0.42, 0.54), (0.86, 0.08, 0.40, 0.48)], PAINT, 8)   # front mudguard
    box(-0.97, -0.95, -0.06, 0.06, 0.52, 0.58, TAIL)                        # rear lamp
    box(-0.98, -0.955, -0.09, 0.09, 0.36, 0.46, DARK)                       # number plate holder
    return finish(bm, "SM_Scooter", CAR_SLOTS)


def bag():
    """A shopping bag carried at the side: a paper or cloth bag 34 x 14 x 38 cm with two handles. Origin at the
    hand (the top of the handles), the bag hanging below it. Body in CarPaint (coloured per bag)."""
    bm = bmesh.new()

    def box(x0, x1, y0, y1, z0, z1, slot):
        verts = [bm.verts.new(p) for p in ((x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                                           (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))]
        for quad in ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
            bm.faces.new([verts[i] for i in quad]).material_index = slot

    box(-0.17, 0.17, -0.07, 0.07, -0.50, -0.12, PAINT)
    for x in (-0.08, 0.08):
        box(x - 0.01, x + 0.01, -0.004, 0.004, -0.12, 0.0, DARK)
    box(-0.08, 0.08, -0.004, 0.004, -0.01, 0.0, DARK)
    return finish(bm, "SM_Bag", CAR_SLOTS, smooth=False)


def phone():
    """A smartphone held in the hand: 7.2 x 0.9 x 15 cm, dark case, the screen on its -Y face lit (CarLamp
    stands for the screen). Origin at its middle, +Z along its length."""
    bm = bmesh.new()

    def box(x0, x1, y0, y1, z0, z1, slot):
        verts = [bm.verts.new(p) for p in ((x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                                           (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))]
        for quad in ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
            bm.faces.new([verts[i] for i in quad]).material_index = slot

    box(-0.036, 0.036, -0.0045, 0.0045, -0.075, 0.075, DARK)
    box(-0.033, 0.033, -0.0050, -0.0045, -0.070, 0.070, GLASS)
    return finish(bm, "SM_Phone", CAR_SLOTS, smooth=False)


def umbrella():
    """An umbrella held up over the head: eight panels of canopy (CarPaint, coloured per person), shaft, handle.
    The origin is the hand; the canopy's rim is 0.75 m above it, 0.5 m out."""
    bm = bmesh.new()
    ribs, radius = 8, 0.52
    tip = bm.verts.new((0.0, 0.0, 0.95))
    rim = [bm.verts.new((radius * math.cos(2 * math.pi * k / ribs), radius * math.sin(2 * math.pi * k / ribs), 0.72)) for k in range(ribs)]
    mid = [bm.verts.new((radius * 0.62 * math.cos(2 * math.pi * (k + 0.5) / ribs), radius * 0.62 * math.sin(2 * math.pi * (k + 0.5) / ribs), 0.88)) for k in range(ribs)]
    for k in range(ribs):
        j = (k + 1) % ribs
        bm.faces.new((tip, rim[k], mid[k])).material_index = PAINT
        bm.faces.new((tip, mid[k], rim[j])).material_index = PAINT
        bm.faces.new((mid[k], rim[k], rim[j])).material_index = PAINT
    for k in range(ribs):          # the underside, so the canopy is seen from below too
        j = (k + 1) % ribs
        bm.faces.new((rim[j], rim[k], tip)).material_index = DARK
    shaft = [(0.012 * math.cos(a), 0.012 * math.sin(a)) for a in (2 * math.pi * k / 6 for k in range(6))]
    low = [bm.verts.new((x, y, -0.05)) for x, y in shaft]
    high = [bm.verts.new((x, y, 0.95)) for x, y in shaft]
    for k in range(6):
        j = (k + 1) % 6
        bm.faces.new((low[k], low[j], high[j], high[k])).material_index = DARK
    return finish(bm, "SM_Umbrella", CAR_SLOTS)


def export(obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.fbx(
        filepath=os.path.join(OUT_DIR, obj.name + ".fbx"), use_selection=True, object_types={"MESH"},
        mesh_smooth_type="FACE", apply_unit_scale=True, apply_scale_options="FBX_SCALE_NONE",
        axis_forward="-Z", axis_up="Y", bake_space_transform=False)


def render_preview(objects):
    """A picture of the cars side by side, to check their shape (blender ... -- --preview)."""
    from mathutils import Vector
    colours = {"CarPaint": (0.45, 0.05, 0.04), "CarGlass": (0.02, 0.025, 0.03), "CarDark": (0.02, 0.02, 0.02),
               "CarLamp": (0.8, 0.8, 0.75), "CarTail": (0.5, 0.02, 0.02), "CarAlloy": (0.5, 0.5, 0.52)}
    for name, colour in colours.items():
        material = bpy.data.materials.get(name)
        if material:
            material.use_nodes = True
            bsdf = material.node_tree.nodes.get("Principled BSDF")
            bsdf.inputs["Base Color"].default_value = (*colour, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.1 if name == "CarGlass" else 0.35
    scene = bpy.context.scene
    for index, obj in enumerate(objects):
        obj.location = (0.0, (index - 4.5 - float(os.environ.get("PREVIEW_SHIFT", "0"))) * 2.9, 0.0)
        obj.rotation_euler = (0.0, 0.0, float(os.environ.get("PREVIEW_TURN", "0.5")))
    world = bpy.data.worlds.new("PreviewWorld")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.7, 0.78, 0.9, 1.0)
    scene.world = world
    sun_data = bpy.data.lights.new("PreviewSun", "SUN")
    sun_data.energy = 3.5
    sun = bpy.data.objects.new("PreviewSun", sun_data)
    sun.rotation_euler = (math.radians(50), 0.0, math.radians(130))
    scene.collection.objects.link(sun)
    ground = bpy.data.meshes.new("PreviewGround")
    ground.from_pydata([(-30, -30, 0), (30, -30, 0), (30, 30, 0), (-30, 30, 0)], [], [(0, 1, 2, 3)])
    scene.collection.objects.link(bpy.data.objects.new("PreviewGround", ground))
    camera_data = bpy.data.cameras.new("PreviewCamera")
    camera_data.angle = math.radians(38.0)
    camera = bpy.data.objects.new("PreviewCamera", camera_data)
    camera.location = (19.0, -7.0, 4.6)
    camera.rotation_euler = (Vector((0.0, 0.0, 0.6)) - Vector(camera.location)).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 24
    scene.render.resolution_x, scene.render.resolution_y = 1500, 700
    scene.render.filepath = os.path.join(OUT_DIR, "preview-cars.png")
    bpy.ops.render.render(write_still=True)
    for obj in objects:
        obj.location = (0.0, 0.0, 0.0)
        obj.rotation_euler = (0.0, 0.0, 0.0)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    objects = [
        # a Golf-sized hatchback
        car("SM_Car_Hatch", 4.28, 1.79, 1.46, 2.63, wheel=0.315, nose=0.74, cowl=1.12, belt_front=0.93, belt_rear=1.00,
            roof_front=1.95, roof_rear=0.30, tail=1.04, side_rear=0.62),
        # an estate (Octavia or Passat Variant), the commonest car in Zurich
        car("SM_Car_Estate", 4.69, 1.83, 1.49, 2.79, wheel=0.325, nose=0.73, cowl=1.18, belt_front=0.94, belt_rear=1.00,
            roof_front=2.02, roof_rear=0.20, tail=1.12, side_rear=0.34, bpillar=0.55, roof_rails=True),
        # a delivery van (Transporter, Vito)
        car("SM_Car_Van", 5.05, 1.94, 1.97, 3.00, wheel=0.34, clearance=0.18, nose=0.98, cowl=0.70, belt_front=1.10,
            belt_rear=1.14, roof_front=1.25, roof_rear=0.08, tail=1.92, side_rear=2.6, tumble=0.05, corner=0.28, bpillar=0.2),
        # a saloon
        car("SM_Car_Sedan", 4.76, 1.83, 1.44, 2.84, wheel=0.325, nose=0.72, cowl=1.25, belt_front=0.92, belt_rear=1.00,
            roof_front=2.08, roof_rear=1.30, deck=1.02, window_foot=0.75, side_rear=1.12),
        # a small city car
        car("SM_Car_City", 3.62, 1.68, 1.50, 2.30, wheel=0.29, nose=0.75, cowl=0.82, belt_front=0.94, belt_rear=1.00,
            roof_front=1.55, roof_rear=0.22, tail=1.04, side_rear=0.45, corner=0.42),
        # a compact SUV
        car("SM_Car_Suv", 4.52, 1.86, 1.66, 2.68, wheel=0.355, clearance=0.19, nose=0.88, cowl=1.10, belt_front=1.05,
            belt_rear=1.12, roof_front=1.92, roof_rear=0.25, tail=1.18, side_rear=0.45, tumble=0.11, roof_rails=True),
        # a low coupe
        car("SM_Car_Coupe", 4.45, 1.84, 1.34, 2.68, wheel=0.33, clearance=0.12, nose=0.66, cowl=1.30, belt_front=0.86,
            belt_rear=0.92, roof_front=2.30, roof_rear=0.95, deck=0.96, window_foot=0.55, side_rear=1.05, tumble=0.16),
        # a compact people carrier (Touran, Scenic)
        car("SM_Car_Mpv", 4.53, 1.83, 1.67, 2.79, wheel=0.33, nose=0.78, cowl=0.95, belt_front=1.00, belt_rear=1.05,
            roof_front=1.72, roof_rear=0.18, tail=1.18, side_rear=0.32, bpillar=0.48, tumble=0.10),
        # a Zurich taxi: an estate with the sign on the roof
        car("SM_Car_Taxi", 4.69, 1.83, 1.49, 2.79, wheel=0.325, nose=0.73, cowl=1.18, belt_front=0.94, belt_rear=1.00,
            roof_front=2.02, roof_rear=0.20, tail=1.12, side_rear=0.34, bpillar=0.55, roof_sign=True),
        # a delivery truck: cab and box body
        car("SM_Car_Box", 6.60, 2.00, 2.30, 3.90, wheel=0.36, clearance=0.20, nose=1.00, cowl=0.72, belt_front=1.15,
            belt_rear=1.15, roof_front=1.25, roof_rear=4.30, tail=1.15, side_rear=4.70, tumble=0.04, corner=0.30,
            bpillar=0.5, cargo=(4.55, 3.05)),
        # a two-seater micro car (Smart-sized), parked nose to the kerb in the old town
        car("SM_Car_Micro", 2.70, 1.66, 1.55, 1.87, wheel=0.28, nose=0.74, cowl=0.62, belt_front=0.95, belt_rear=1.00,
            roof_front=1.15, roof_rear=0.14, tail=1.06, side_rear=0.25, corner=0.45, bpillar=0.6),
        # an electric liftback: low smooth nose without a grille, long sloping roof
        car("SM_Car_Fastback", 4.72, 1.85, 1.44, 2.88, wheel=0.335, clearance=0.14, nose=0.66, cowl=1.35, belt_front=0.90,
            belt_rear=0.98, roof_front=2.15, roof_rear=1.15, tail=1.02, side_rear=1.0, tumble=0.15, corner=0.42),
        # a high-roof delivery van (Sprinter, Crafter), the parcel services' van
        car("SM_Car_Sprinter", 5.93, 2.02, 2.60, 3.66, wheel=0.36, clearance=0.19, nose=1.00, cowl=0.72, belt_front=1.12,
            belt_rear=1.16, roof_front=1.30, roof_rear=0.08, tail=2.55, side_rear=3.2, tumble=0.04, corner=0.28, bpillar=0.2),
        # a large SUV (Q7, XC90)
        car("SM_Car_LargeSuv", 4.95, 1.97, 1.74, 2.99, wheel=0.37, clearance=0.21, nose=0.95, cowl=1.15, belt_front=1.10,
            belt_rear=1.16, roof_front=2.00, roof_rear=0.22, tail=1.24, side_rear=0.40, tumble=0.10, roof_rails=True),
        # a 12 m city bus (the VBZ lines crossing Limmatstrasse): flat front with a tall windscreen, a long run of
        # side windows, two axles
        car("SM_Car_Bus", 12.0, 2.55, 3.05, 5.9, wheel=0.50, clearance=0.30, nose=1.10, cowl=0.22, belt_front=1.00,
            belt_rear=1.15, roof_front=0.30, roof_rear=0.12, tail=2.85, side_rear=0.55, tumble=0.02, corner=0.22,
            bpillar=0.62, pillars=1.45, doors=(1.25, 5.6, 10.0)),
        # a refuse truck on its round (three axles' length, shown with two): cab, rounded body, rear compactor
        car("SM_Car_Refuse", 9.4, 2.50, 2.95, 4.6, wheel=0.50, clearance=0.30, nose=1.20, cowl=0.55, belt_front=1.45,
            belt_rear=1.45, roof_front=1.15, roof_rear=6.9, tail=1.45, side_rear=7.6, tumble=0.04, corner=0.25,
            bpillar=0.5, cargo=(6.8, 3.05), refuse=True),
    ]
    if "--preview" in sys.argv:
        render_preview(objects)
    objects.append(umbrella())
    objects.append(bicycle())
    objects.append(scooter())
    objects.append(bag())
    objects.append(phone())
    for obj in objects:
        print(f"build-street-life: {obj.name}: {len(obj.data.polygons)} faces, size {tuple(round(v, 2) for v in obj.dimensions)}")
        export(obj)
    print("build-street-life: done ->", OUT_DIR)


main()
