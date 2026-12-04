# Builds the facade parts the game places on the walls of the real city and exports them as FBX.
#
#   blender --background --factory-startup --python Tools/build-facade-kit.py
#
# Output: RawData/facade/SM_*.fbx. Import with Tools/import-facades.py.
#
# Every part stands on the origin: X runs along the wall, Z is up, the wall plane is Y = 0 and the street side is -Y
# (in Unreal: +Y). The part's size (see COMPONENTS in Tools/zurich/build_facades.py) is the clear opening;
# surrounds and sills reach beyond it. The game stretches a part to the size the facade description asks for.
# Three surfaces: "Frame" and "Trim" take a colour per instance, "Glass" is glass with texture coordinates
# running 0..1 across the pane.
import os

import bmesh
import bpy

OUT_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "RawData", "facade"))
FRAME, TRIM, GLASS = 0, 1, 2
REVEAL = 0.18     # depth of the openings in the building shells (OPENING_DEPTH in Tools/zurich/build_facades.py)
SLOTS = ("Frame", "Trim", "Glass")


class Part:
    def __init__(self, name, recess=0.0):
        """recess: how far frames and glass sit behind the face of the wall. The building shells have an
        opening cut for every window, door and shop front with reveals that deep (build_facades.py, OPENINGS);
        the surround and sill (Trim) stay on the face of the wall."""
        self.name = name
        self.recess = recess
        self.bm = bmesh.new()
        self.uv = self.bm.loops.layers.uv.new("UVMap")

    def _face(self, corners, slot, uvs=((0, 0), (1, 0), (1, 1), (0, 1))):
        face = self.bm.faces.new([self.bm.verts.new(c) for c in corners])
        face.material_index = slot
        for loop, uv in zip(face.loops, uvs):
            loop[self.uv].uv = uv

    def box(self, x0, x1, y0, z0, z1, slot, y1=0.0):
        """Box standing out from the wall to y0 (negative = towards the street). No face against the wall."""
        if slot != TRIM:
            y0, y1 = y0 + self.recess, y1 + self.recess
        a, b, c, d = (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)
        e, f, g, h = (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)
        self._face((a, b, f, e), slot)      # front
        self._face((d, a, e, h), slot)      # left
        self._face((b, c, g, f), slot)      # right
        self._face((e, f, g, h), slot)      # top
        self._face((d, c, b, a), slot)      # bottom

    def pane(self, x0, x1, y, z0, z1, slot=GLASS):
        y += self.recess
        self._face(((x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1)), slot)

    def finish(self):
        mesh = bpy.data.meshes.new(self.name)
        self.bm.to_mesh(mesh)
        self.bm.free()
        for slot in SLOTS:
            mesh.materials.append(bpy.data.materials.get(slot) or bpy.data.materials.new(slot))
        obj = bpy.data.objects.new(self.name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj


def window_classic():
    """Tall window of the houses built before 1945: stone surround and sill, timber frame with cross bars."""
    w, h = 1.1, 1.8
    hw = w / 2
    p = Part("SM_Window_Classic", recess=REVEAL - 0.05)
    p.box(-hw - 0.13, -hw, -0.07, -0.02, h + 0.02, TRIM)
    p.box(hw, hw + 0.13, -0.07, -0.02, h + 0.02, TRIM)
    p.box(-hw - 0.16, hw + 0.16, -0.09, h, h + 0.17, TRIM)
    p.box(-hw - 0.17, hw + 0.17, -0.13, -0.09, 0.0, TRIM)
    bar = h * 0.72
    p.box(-hw, -hw + 0.055, -0.05, 0.0, h, FRAME, -0.015)
    p.box(hw - 0.055, hw, -0.05, 0.0, h, FRAME, -0.015)
    p.box(-hw + 0.055, hw - 0.055, -0.05, h - 0.055, h, FRAME, -0.015)
    p.box(-hw + 0.055, hw - 0.055, -0.05, 0.0, 0.07, FRAME, -0.015)
    p.box(-0.03, 0.03, -0.05, 0.07, bar - 0.03, FRAME, -0.015)
    p.box(-hw + 0.055, hw - 0.055, -0.055, bar - 0.03, bar + 0.03, FRAME, -0.015)
    p.pane(-hw + 0.05, hw - 0.05, -0.02, 0.06, h - 0.05)
    return p.finish()


def window_plain():
    """Window of the newer houses: slim frame with two sashes, blind box above, thin metal sill."""
    w, h = 1.4, 1.5
    hw = w / 2
    p = Part("SM_Window_Plain", recess=REVEAL - 0.05)
    p.box(-hw - 0.03, hw + 0.03, -0.05, h, h + 0.13, TRIM)
    p.box(-hw - 0.04, hw + 0.04, -0.08, -0.035, 0.0, TRIM)
    p.box(-hw - 0.03, -hw, -0.03, 0.0, h, TRIM)
    p.box(hw, hw + 0.03, -0.03, 0.0, h, TRIM)
    p.box(-hw, -hw + 0.045, -0.045, 0.0, h, FRAME, -0.012)
    p.box(hw - 0.045, hw, -0.045, 0.0, h, FRAME, -0.012)
    p.box(-hw + 0.045, hw - 0.045, -0.045, h - 0.045, h, FRAME, -0.012)
    p.box(-hw + 0.045, hw - 0.045, -0.045, 0.0, 0.05, FRAME, -0.012)
    p.box(-0.025, 0.025, -0.045, 0.05, h - 0.045, FRAME, -0.012)
    p.pane(-hw + 0.04, hw - 0.04, -0.02, 0.045, h - 0.04)
    return p.finish()


def curtain_panel():
    """One field of a glass facade: half a mullion on each edge, a spandrel panel below the glass."""
    w, h = 1.35, 3.2
    hw = w / 2
    p = Part("SM_Curtain_Panel")
    p.box(-hw, -hw + 0.03, -0.11, 0.0, h, FRAME, -0.01)
    p.box(hw - 0.03, hw, -0.11, 0.0, h, FRAME, -0.01)
    p.box(-hw + 0.03, hw - 0.03, -0.09, 0.0, 0.03, FRAME, -0.01)
    p.box(-hw + 0.03, hw - 0.03, -0.09, h - 0.03, h, FRAME, -0.01)
    p.box(-hw + 0.03, hw - 0.03, -0.09, 0.92, 0.98, FRAME, -0.01)
    p.box(-hw + 0.03, hw - 0.03, -0.035, 0.03, 0.92, TRIM, -0.01)
    p.pane(-hw + 0.03, hw - 0.03, -0.03, 0.98, h - 0.03)
    return p.finish()


def shopfront():
    """Shop window: low base, large pane with a transom light, one upright off centre."""
    w, h = 3.0, 3.0
    hw = w / 2
    p = Part("SM_Shopfront", recess=REVEAL - 0.05)
    p.box(-hw, hw, -0.06, 0.0, 0.32, TRIM)
    p.box(-hw, -hw + 0.07, -0.07, 0.32, h, FRAME, -0.012)
    p.box(hw - 0.07, hw, -0.07, 0.32, h, FRAME, -0.012)
    p.box(-hw + 0.07, hw - 0.07, -0.07, h - 0.07, h, FRAME, -0.012)
    p.box(-hw + 0.07, hw - 0.07, -0.07, 0.32, 0.40, FRAME, -0.012)
    p.box(-hw + 0.07, hw - 0.07, -0.07, h - 0.62, h - 0.56, FRAME, -0.012)
    p.box(hw * 0.33 - 0.03, hw * 0.33 + 0.03, -0.07, 0.40, h - 0.62, FRAME, -0.012)
    p.pane(-hw + 0.06, hw - 0.06, -0.025, 0.39, h - 0.06)
    return p.finish()


def door():
    """House door: stone surround and step, panelled leaf, fanlight above."""
    w, h = 1.3, 2.5
    hw = w / 2
    bar = h * 0.82
    p = Part("SM_Door", recess=REVEAL - 0.05)
    p.box(-hw - 0.12, -hw, -0.08, 0.0, h + 0.02, TRIM)
    p.box(hw, hw + 0.12, -0.08, 0.0, h + 0.02, TRIM)
    p.box(-hw - 0.15, hw + 0.15, -0.10, h, h + 0.17, TRIM)
    p.box(-hw - 0.12, hw + 0.12, -0.28, 0.0, 0.07, TRIM)
    p.box(-hw, -hw + 0.06, -0.05, 0.07, h, FRAME, -0.012)
    p.box(hw - 0.06, hw, -0.05, 0.07, h, FRAME, -0.012)
    p.box(-hw + 0.06, hw - 0.06, -0.05, h - 0.06, h, FRAME, -0.012)
    p.box(-hw + 0.06, hw - 0.06, -0.055, bar - 0.03, bar + 0.03, FRAME, -0.012)
    p.box(-hw + 0.06, hw - 0.06, -0.04, 0.07, bar - 0.03, FRAME, -0.012)
    p.box(-hw + 0.17, hw - 0.17, -0.055, 0.25, 0.95, FRAME, -0.04)
    p.box(-hw + 0.17, hw - 0.17, -0.055, 1.10, bar - 0.18, FRAME, -0.04)
    p.box(hw - 0.15, hw - 0.11, -0.085, 0.98, 1.08, TRIM, -0.055)     # handle
    p.pane(-hw + 0.06, hw - 0.06, -0.02, bar + 0.03, h - 0.06)
    return p.finish()


def band():
    """Flat band along a facade: plinth, fascia above the shops, string course."""
    p = Part("SM_Band")
    p.box(-0.5, 0.5, -0.045, 0.0, 0.3, FRAME)
    return p.finish()


def plinth():
    """Stone cladding of a ground floor (granite slabs on the 1930s houses at Limmatplatz), 1 m high, stretched to
    the wall's length and the storey's height. It stays behind the shop windows and doors (their glass is 2.5 cm
    out, the slabs 1.4 cm), so they show through it. Eight courses with sunk joints between them."""
    p = Part("SM_Plinth")
    p.box(-0.5, 0.5, -0.006, 0.0, 1.0, TRIM)
    for course in range(8):
        p.box(-0.5, 0.5, -0.014, course / 8 + 0.004, (course + 1) / 8 - 0.004, FRAME, -0.006)
    return p.finish()


def cornice():
    """Stepped cornice under the eaves of the older houses."""
    p = Part("SM_Cornice")
    p.box(-0.5, 0.5, -0.08, 0.0, 0.15, FRAME)
    p.box(-0.5, 0.5, -0.17, 0.15, 0.30, FRAME)
    p.box(-0.5, 0.5, -0.28, 0.30, 0.45, FRAME)
    return p.finish()


def shutters():
    """A pair of louvred shutters folded back against the wall, left and right of a window of 1.1 x 1.8 m."""
    w, h = 1.1, 1.8
    hw = w / 2
    p = Part("SM_Shutters")
    for sign in (-1, 1):
        x0, x1 = sorted((sign * (hw + 0.07), sign * (hw + 0.07 + 0.50)))
        p.box(x0, x1, -0.035, 0.0, h, FRAME)
        # louvres: slats standing a little proud of the frame
        slat = 0.0
        while slat < h - 0.2:
            p.box(x0 + 0.05, x1 - 0.05, -0.05, 0.08 + slat, 0.13 + slat, FRAME, -0.03)
            slat += 0.09
        p.box(x0, x1, -0.045, h * 0.48, h * 0.48 + 0.06, FRAME, -0.03)
    return p.finish()


def balcony():
    """Balcony 1 m wide and 1 m high (the game stretches it): slab on two brackets, railing of upright bars."""
    p = Part("SM_Balcony")
    depth = -1.05
    p.box(-0.5, 0.5, depth, 0.0, 0.14, TRIM)
    for x in (-0.42, 0.36):
        p.box(x, x + 0.06, -0.55, -0.22, 0.0, TRIM)
    # railing: top rail, bottom rail, bars along the front and the two sides
    p.box(-0.5, 0.5, depth, 0.98, 1.03, FRAME, depth + 0.04)
    p.box(-0.5, 0.5, depth, 0.20, 0.23, FRAME, depth + 0.03)
    for x in (-0.5, 0.47):
        p.box(x, x + 0.03, depth, 0.98, 1.03, FRAME)
        p.box(x, x + 0.03, depth, 0.20, 0.23, FRAME)
    bar = -0.5
    while bar < 0.5:
        p.box(bar, bar + 0.014, depth + 0.012, 0.14, 0.98, FRAME, depth + 0.028)
        bar += 0.0625
    for x in (-0.5, 0.486):
        y = depth + 0.1
        while y < -0.02:
            p.box(x, x + 0.014, y, 0.14, 0.98, FRAME, y + 0.014)
            y += 0.13
    return p.finish()


def awning():
    """Canvas blind over a shop window, 1 m wide (stretched): the cloth slopes out from the wall and ends in a valance."""
    p = Part("SM_Awning")
    top, out, drop = 1.0, -1.25, 0.52
    # cloth: upper and under side
    p._face(((-0.5, 0.0, top), (0.5, 0.0, top), (0.5, out, drop), (-0.5, out, drop)), FRAME)
    p._face(((-0.5, out, drop - 0.012), (0.5, out, drop - 0.012), (0.5, 0.0, top - 0.012), (-0.5, 0.0, top - 0.012)), FRAME)
    # valance hanging from the front edge, and the box the blind rolls into
    p._face(((-0.5, out, drop - 0.20), (0.5, out, drop - 0.20), (0.5, out, drop), (-0.5, out, drop)), FRAME)
    p._face(((0.5, out - 0.004, drop - 0.20), (-0.5, out - 0.004, drop - 0.20), (-0.5, out - 0.004, drop), (0.5, out - 0.004, drop)), FRAME)
    p.box(-0.5, 0.5, -0.10, top - 0.04, top + 0.08, TRIM)
    for x in (-0.47, 0.45):     # folding arms
        p.box(x, x + 0.02, out, drop - 0.04, drop - 0.015, TRIM, -0.02)
    return p.finish()


def window_arched():
    """Round-headed window of churches and brick industrial buildings: stone surround that follows the arch,
    keystone, sill; the frame splits the pane in two with a transom below the arch. 1.2 x 2.4 m."""
    import math
    w, h = 1.2, 2.4
    hw = w / 2
    spring = h - hw                     # where the arch begins
    p = Part("SM_Window_Arched")
    p.box(-hw - 0.14, -hw, -0.08, -0.03, spring, TRIM)
    p.box(hw, hw + 0.14, -0.08, -0.03, spring, TRIM)
    p.box(-hw - 0.18, hw + 0.18, -0.13, -0.10, 0.0, TRIM)
    steps = 10
    for k in range(steps):              # the arch: short straight pieces of stone and frame
        a0, a1 = math.pi * k / steps, math.pi * (k + 1) / steps
        for r0, r1, slot, depth in ((hw, hw + 0.14, TRIM, -0.08), (hw - 0.05, hw, FRAME, -0.05)):
            x0, z0 = math.cos(a0), math.sin(a0)
            x1, z1 = math.cos(a1), math.sin(a1)
            corners = [(r0 * x0, depth, spring + r0 * z0), (r0 * x1, depth, spring + r0 * z1),
                       (r1 * x1, depth, spring + r1 * z1), (r1 * x0, depth, spring + r1 * z0)]
            p._face(corners, slot)
    p.box(-0.09, 0.09, -0.10, h - 0.02, h + 0.17, TRIM)                       # keystone
    p.box(-hw, -hw + 0.05, -0.05, 0.0, spring, FRAME, -0.015)
    p.box(hw - 0.05, hw, -0.05, 0.0, spring, FRAME, -0.015)
    p.box(-hw + 0.05, hw - 0.05, -0.05, 0.0, 0.06, FRAME, -0.015)
    p.box(-0.025, 0.025, -0.05, 0.06, spring, FRAME, -0.015)
    p.box(-hw + 0.05, hw - 0.05, -0.055, spring - 0.03, spring + 0.03, FRAME, -0.015)
    p.pane(-hw + 0.04, hw - 0.04, -0.02, 0.05, spring)
    for k in range(steps):              # the pane under the arch, as a fan of triangles
        a0, a1 = math.pi * k / steps, math.pi * (k + 1) / steps
        r = hw - 0.04
        p._face([(0.0, -0.02, spring), (r * math.cos(a0), -0.02, spring + r * math.sin(a0)),
                 (r * math.cos(a1), -0.02, spring + r * math.sin(a1))], GLASS, ((0.5, 0), (1, 1), (0, 1)))
    return p.finish()


def window_deep():
    """Square window set deep into a dark panel facade (the Loewenbraeu tower): a light metal frame in a deep
    reveal, one fixed pane. 1.5 x 1.5 m."""
    w, h = 1.5, 1.5
    hw = w / 2
    p = Part("SM_Window_Deep")
    for x0, x1, z0, z1 in ((-hw - 0.06, hw + 0.06, -0.06, 0.0), (-hw - 0.06, hw + 0.06, h, h + 0.06),
                           (-hw - 0.06, -hw, 0.0, h), (hw, hw + 0.06, 0.0, h)):
        p.box(x0, x1, -0.03, z0, z1, FRAME)
    for x0, x1, z0, z1 in ((-hw, hw, 0.0, 0.04), (-hw, hw, h - 0.04, h), (-hw, -hw + 0.04, 0.0, h), (hw - 0.04, hw, 0.0, h)):
        p.box(x0, x1, 0.12, z0, z1, FRAME, 0.10)          # the frame sits back in the reveal
    p.pane(-hw + 0.04, hw - 0.04, 0.11, 0.04, h - 0.04)
    return p.finish()


def oculus():
    """Round window with a stone ring, as in church gables. 1 m across."""
    import math
    p = Part("SM_Oculus")
    steps = 16
    for k in range(steps):
        a0, a1 = 2 * math.pi * k / steps, 2 * math.pi * (k + 1) / steps
        for r0, r1, slot, depth in ((0.5, 0.64, TRIM, -0.07), (0.45, 0.5, FRAME, -0.04)):
            p._face([(r0 * math.cos(a0), depth, 0.64 + r0 * math.sin(a0)), (r0 * math.cos(a1), depth, 0.64 + r0 * math.sin(a1)),
                     (r1 * math.cos(a1), depth, 0.64 + r1 * math.sin(a1)), (r1 * math.cos(a0), depth, 0.64 + r1 * math.sin(a0))], slot)
        p._face([(0.0, -0.02, 0.64), (0.45 * math.cos(a0), -0.02, 0.64 + 0.45 * math.sin(a0)),
                 (0.45 * math.cos(a1), -0.02, 0.64 + 0.45 * math.sin(a1))], GLASS, ((0.5, 0.5), (1, 0), (1, 1)))
    return p.finish()


def export(obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.fbx(
        filepath=os.path.join(OUT_DIR, obj.name + ".fbx"), use_selection=True, object_types={"MESH"},
        mesh_smooth_type="FACE", apply_unit_scale=True, apply_scale_options="FBX_SCALE_NONE",
        axis_forward="-Z", axis_up="Y", bake_space_transform=False)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for build in (window_classic, window_plain, curtain_panel, shopfront, door, band, cornice, shutters, balcony, awning,
                  window_arched, window_deep, oculus, plinth):
        obj = build()
        print(f"build-facade-kit: {obj.name}: {len(obj.data.polygons)} faces, size {tuple(round(v, 2) for v in obj.dimensions)}")
        export(obj)
    print("build-facade-kit: done ->", OUT_DIR)


main()
