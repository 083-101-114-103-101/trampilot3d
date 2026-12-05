# The faces of the street signs on posts (Tools/build-street-kit.py SM_Kit_SignRect, SM_Kit_SignRound, SM_Kit_SignSquare,
# slots SignFace / SignRear), drawn by Blender (flat shapes and its own font) into one atlas:
#   RawData/street_kit/T_Kit_SignFaces.png   2048 x 2048: 4 x 4 cells of 512 x 512, cell i at column i % 4, row i // 4
# Each face is drawn in its sign's own measure (mm: the tall zone signs 600 x 900, the others 600 x 600) and squeezed
# into its square cell; the kit's plates map 0..1 over each face. Swiss signals (SSV) in their plain form, no lettering
# beyond the signal's own:
#   1 zone 30 (2.59.1)          2 end of the zone 30 (2.59.2)       3 Begegnungszone 20 (2.59.5)    4 its end (2.59.6)
#   5 one-way street (4.08)     6 no entry (2.02)                   7 no vehicles (2.01)            15 a plain grey back
# cell_tram.py places them (kinds 33 tall, 34 round, 35 square; value: front + 64 * back).
#
#   blender -b --factory-startup --python Tools/build-sign-faces.py
import math
import os

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "RawData", "street_kit", "T_Kit_SignFaces.png")
COLUMNS, ROWS, CELL = 4, 4, 512


def linear(c):
    return tuple(((v + 0.055) / 1.055) ** 2.4 if v > 0.04045 else v / 12.92 for v in c)


COLOURS = {"white": (0.95, 0.95, 0.94), "red": (0.80, 0.07, 0.10), "black": (0.06, 0.06, 0.06),
           "blue": (0.0, 0.30, 0.65), "grey": (0.62, 0.63, 0.64), "back": (0.55, 0.56, 0.57)}
MATERIALS = {}


def material(name):
    if name not in MATERIALS:
        m = bpy.data.materials.new(name)
        m.diffuse_color = (*linear(COLOURS[name]), 1.0)
        MATERIALS[name] = m
    return MATERIALS[name]


class Face:
    """Drawing on one cell: coordinates in mm from the face's bottom left, w x h mm squeezed into the cell."""

    def __init__(self, index, w, h):
        self.x0 = (index % COLUMNS) * CELL
        self.y0 = (ROWS - 1 - index // COLUMNS) * CELL
        self.sx, self.sy = CELL / w, CELL / h
        self.w, self.h = w, h
        self.z = 0.0

    def _link(self, obj, colour):
        obj.data.materials.append(material(colour))
        self.z += 0.01
        obj.location = (self.x0, self.y0, self.z)
        obj.scale = (self.sx, self.sy, 1.0)
        bpy.context.scene.collection.objects.link(obj)

    def poly(self, points, colour):
        mesh = bpy.data.meshes.new("poly")
        mesh.from_pydata([(x, y, 0.0) for x, y in points], [], [list(range(len(points)))])
        self._link(bpy.data.objects.new("poly", mesh), colour)

    def rect(self, x0, y0, x1, y1, colour):
        self.poly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], colour)

    def disc(self, cx, cy, r, colour, n=96):
        self.poly([(cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n)) for k in range(n)], colour)

    def text(self, body, cx, cy, size, colour, width=None):
        curve = bpy.data.curves.new("text", "FONT")
        curve.body = body
        curve.align_x, curve.align_y = "CENTER", "CENTER"
        curve.size = size
        obj = bpy.data.objects.new("text", curve)
        self._link(obj, colour)
        obj.location = (self.x0 + cx * self.sx, self.y0 + cy * self.sy, self.z)
        bpy.context.view_layer.update()
        stretch = 1.0
        if width and obj.dimensions.x / self.sx > width:
            stretch = width / (obj.dimensions.x / self.sx)
        obj.scale = (self.sx * stretch, self.sy, 1.0)

    def stripes(self, colour, count=5):
        """The end-of-zone sign's diagonal bars, from bottom left to top right, clipped to the face (in strips)."""
        for k in range(count):
            off = (k - (count - 1) / 2.0) * 95.0
            band = []
            for t in range(0, 41):
                y = self.h * t / 40.0
                x = self.w / 2.0 + (y - self.h / 2.0) * (self.w / self.h) + off
                band.append((x, y))
            left = [(max(0.0, min(self.w, x - 16.0)), y) for x, y in band]
            right = [(max(0.0, min(self.w, x + 16.0)), y) for x, y in reversed(band)]
            self.poly(left + right, colour)


def zone(index, number, label, ended):
    f = Face(index, 600.0, 900.0)
    ink = "grey" if ended else "black"
    ring = "grey" if ended else "red"
    f.rect(0, 0, 600, 900, "black" if not ended else "grey")
    f.rect(12, 12, 588, 888, "white")
    f.disc(300, 590, 225, ring)
    f.disc(300, 590, 172, "white")
    f.text(number, 300, 590, 210, ink)
    f.text(label, 300, 230, 120 if len(label) <= 5 else 60, ink, width=520)
    if ended:
        f.stripes("black")


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    zone(1, "30", "ZONE", False)
    zone(2, "30", "ZONE", True)
    zone(3, "20", "Begegnungszone", False)
    zone(4, "20", "Begegnungszone", True)
    one_way = Face(5, 600.0, 600.0)
    one_way.rect(0, 0, 600, 600, "white")
    one_way.rect(14, 14, 586, 586, "blue")
    one_way.poly([(240, 90), (360, 90), (360, 330), (450, 330), (300, 520), (150, 330), (240, 330)], "white")
    no_entry = Face(6, 600.0, 600.0)
    no_entry.disc(300, 300, 300, "white")
    no_entry.disc(300, 300, 288, "red")
    no_entry.rect(80, 245, 520, 355, "white")
    no_vehicles = Face(7, 600.0, 600.0)
    no_vehicles.disc(300, 300, 300, "red")
    no_vehicles.disc(300, 300, 228, "white")
    back = Face(15, 600.0, 600.0)
    back.rect(0, 0, 600, 600, "back")
    camera_data = bpy.data.cameras.new("Atlas")
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = COLUMNS * CELL
    camera = bpy.data.objects.new("Atlas", camera_data)
    camera.location = (COLUMNS * CELL / 2, ROWS * CELL / 2, 100.0)
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "FLAT"
    scene.display.shading.color_type = "MATERIAL"
    scene.display.shading.background_type = "VIEWPORT"
    scene.display.shading.background_color = linear(COLOURS["white"])
    scene.world = bpy.data.worlds.new("White")
    scene.view_settings.view_transform = "Standard"
    scene.render.resolution_x, scene.render.resolution_y = COLUMNS * CELL, ROWS * CELL
    scene.render.film_transparent = False
    scene.display.render_aa = "8"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.filepath = OUT
    bpy.ops.render.render(write_still=True)
    print(f"build-sign-faces: -> {OUT}")


main()
