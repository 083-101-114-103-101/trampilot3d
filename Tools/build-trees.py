# Builds the tree models (round broadleaf, conifer, plane, lime, columnar, birch, ornamental, maple, chestnut, hornbeam, robinia, oak) and exports them as FBX.
#
#   blender --background --factory-startup --python Tools/build-trees.py
#
# Output: RawData/street/SM_Tree_Broadleaf.fbx, SM_Tree_Conifer.fbx. Import with Tools/import-street.py.
# Each tree is 10 m tall with a 6 m wide crown and stands on the origin; the game scales every instance
# to the height and crown width recorded in the city's tree register.
# The crown is made of a few hundred small cards carrying a leaf texture, the usual way to draw foliage.
import math
import os
import random

import bmesh
import bpy
from mathutils import Vector

OUT_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "RawData", "street"))


def add_limb(bm, start, end, r0, r1, sides, material, uv_layer):
    """Tapered tube between two points, with bark texture coordinates (the radii times WOOD_SCALE)."""
    r0, r1 = r0 * WOOD_SCALE, r1 * WOOD_SCALE
    start, end = Vector(start), Vector(end)
    axis = (end - start).normalized()
    side = axis.cross(Vector((0, 0, 1)))
    if side.length < 1e-4:
        side = Vector((1, 0, 0))
    side.normalize()
    other = axis.cross(side).normalized()
    length = (end - start).length
    rings = []
    for centre, radius in ((start, r0), (end, r1)):
        rings.append([bm.verts.new(centre + (side * math.cos(a) + other * math.sin(a)) * radius)
                      for a in (2 * math.pi * i / sides for i in range(sides))])
    for i in range(sides):
        j = (i + 1) % sides
        face = bm.faces.new((rings[0][i], rings[0][j], rings[1][j], rings[1][i]))
        face.material_index = material
        face.smooth = True
        for loop, (u, v) in zip(face.loops, ((i / sides, 0.0), ((i + 1) / sides, 0.0),
                                             ((i + 1) / sides, length / 1.5), (i / sides, length / 1.5))):
            loop[uv_layer].uv = (u * 2.0, v)


def add_card(bm, centre, normal, size, material, uv_layer, rng):
    """One leaf card: a square facing roughly along `normal`, turned at random about it."""
    normal = normal.normalized()
    side = normal.cross(Vector((0, 0, 1)))
    if side.length < 1e-4:
        side = Vector((1, 0, 0))
    side.normalize()
    up = normal.cross(side).normalized()
    angle = rng.uniform(0, 2 * math.pi)
    a = side * math.cos(angle) + up * math.sin(angle)
    b = normal.cross(a)
    half = size / 2
    corners = [centre - a * half - b * half, centre + a * half - b * half, centre + a * half + b * half, centre - a * half + b * half]
    face = bm.faces.new([bm.verts.new(c) for c in corners])
    face.material_index = material
    face.smooth = True
    for loop, uv in zip(face.loops, ((0, 0), (1, 0), (1, 1), (0, 1))):
        loop[uv_layer].uv = uv
    if CARD_SHADE is not None:
        # this card's colour: its own brightness and a touch of hue, darker the deeper it sits in the crown
        layer = bm.loops.layers.color.get("Col") or bm.loops.layers.color.new("Col")
        b_, g_ = CARD_SHADE
        shade = (b_ * rng.uniform(0.97, 1.03), b_ * g_, b_ * rng.uniform(0.9, 1.05), 1.0)
        for loop in face.loops:
            loop[layer] = shade
    return face


# set by the crown builders before each card: (brightness, green factor); None leaves a card white
CARD_SHADE = None


def finish(bm, name, crown_centre, bark="TreeBark"):
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for material_name in (bark, "TreeLeaves"):
        mesh.materials.append(bpy.data.materials.get(material_name) or bpy.data.materials.new(material_name))
    # Leaves are shaded as if they lay on a ball around the crown centre: the crown reads as one soft volume
    # instead of hundreds of flat cards.
    leaf_loops = set()
    for polygon in mesh.polygons:
        if polygon.material_index == 1:
            leaf_loops.update(polygon.loop_indices)
    custom = []
    for index, loop in enumerate(mesh.loops):
        vertex = mesh.vertices[loop.vertex_index]
        if index in leaf_loops:
            direction = vertex.co - crown_centre
            direction.z += 1.5   # a little upwards, so the top of the crown catches the light
            custom.append(direction.normalized())
        else:
            custom.append(vertex.normal.copy())
    mesh.normals_split_custom_set(custom)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


# Leaf card size and count for the large variants (the game scales a tree up to 2.3x; their cards are half as big
# and four times as many, so the leaves keep their size).
LEAF_SCALE = 1.0
# Trunk and branch thickness of the large variants: the game scales a tree evenly, so a 2.5x crown had a 2.5x trunk
# (1.2 m across where the register's big plane trees and chestnuts are 0.6-0.9 m); the large variants' wood is
# thinner by this much.
WOOD_SCALE = 1.0


def build_broadleaf(name="SM_Tree_Broadleaf", seed=7, centre_z=6.6, half_height=3.4, branch_low=3.0, cards=430,
                    flat_top=0.0, spread=0.75, trunk=1.0, bark="TreeBark"):
    """A broadleaf tree: 10 m tall and 6 m wide crown before the game scales it to the register's numbers. The
    shape parameters make the species: centre_z and half_height place the crown, flat_top squashes its top (the
    broad domes of plane trees), spread sets how far the main branches reach out."""
    rng = random.Random(seed)
    bm = bmesh.new()
    uv = bm.loops.layers.uv.new("UVMap")
    crown_centre = Vector((0.0, 0.0, centre_z))
    radius = 3.0
    # trunk in three slightly leaning pieces
    top = min(9.6, centre_z + half_height * 0.25)
    points = [Vector((0, 0, 0)), Vector((0.06, 0.03, top * 0.3)), Vector((-0.05, 0.08, top * 0.6)), Vector((0.05, -0.04, top))]
    radii = [0.24 * trunk, 0.19 * trunk, 0.14 * trunk, 0.05]
    for i in range(3):
        add_limb(bm, points[i], points[i + 1], radii[i], radii[i + 1], 10, 0, uv)
    # main branches
    for i in range(9):
        angle = 2 * math.pi * i / 9 + rng.uniform(-0.3, 0.3)
        base = Vector((0, 0, rng.uniform(branch_low, branch_low + 2.6)))
        tip = crown_centre + Vector((math.cos(angle) * radius * spread, math.sin(angle) * radius * spread,
                                     rng.uniform(-0.35, 0.5) * half_height))
        middle = base.lerp(tip, 0.5) + Vector((0, 0, 0.35))
        add_limb(bm, base, middle, 0.09, 0.06, 6, 0, uv)
        add_limb(bm, middle, tip, 0.06, 0.02, 6, 0, uv)
        # side branches and twigs, so that a bare crown in winter reads as a fine net, not a fork
        for fork in range(5):
            t = 0.30 + 0.15 * fork
            start = middle.lerp(tip, t) if fork >= 2 else base.lerp(middle, 0.4 + 0.3 * fork)
            out = (tip - base).normalized()
            turn = Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-0.2, 0.9))).normalized()
            end = start + (out * 0.3 + turn).normalized() * rng.uniform(0.5, 0.95)     # inside the crown
            add_limb(bm, start, end, 0.03, 0.012, 5, 0, uv)
            for twig in range(4):
                t0 = start.lerp(end, 0.35 + 0.2 * twig)
                spray = Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(0.0, 1.0))).normalized()
                t1 = t0 + (end - start).normalized() * 0.15 + spray * rng.uniform(0.2, 0.4)
                add_limb(bm, t0, t1, 0.012, 0.004, 4, 0, uv)
                # and the finest shoots at the twig's end: what makes a winter crown a haze rather than sticks
                fine = Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(0.2, 1.0))).normalized()
                add_limb(bm, t1, t1 + (t1 - t0).normalized() * 0.08 + fine * rng.uniform(0.12, 0.25), 0.004, 0.0015, 3, 0, uv)
    # foliage: more cards near the surface of the crown than inside
    # more and smaller cards than before: from the street a crown reads as many small leaves, not big ones
    for _ in range(int(cards * 6.0 / (LEAF_SCALE * LEAF_SCALE))):     # finer still: at 2.4 cards of 0.5-0.8 m the crowns read as big dots
        direction = Vector((rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0, 1))).normalized()
        if direction.z > 0:
            direction.z *= 1.0 - flat_top
        distance = rng.uniform(0.45, 1.0) ** 0.5
        centre = crown_centre + Vector((direction.x * radius, direction.y * radius, direction.z * half_height)) * distance
        if centre.z < branch_low - 0.1 or centre.z > 10.0:
            continue
        facing = (direction + Vector((rng.uniform(-0.6, 0.6), rng.uniform(-0.6, 0.6), rng.uniform(-0.2, 0.8)))).normalized()
        global CARD_SHADE
        # inner cards in the crown's shade (distance 0.67 inside .. 1 at the surface), and from card to card
        CARD_SHADE = ((0.55 + 0.45 * (distance - 0.67) / 0.33) * rng.uniform(0.8, 1.15) * (0.9 + 0.1 * direction.z), rng.uniform(0.93, 1.08))
        add_card(bm, centre, facing, rng.uniform(0.26, 0.44) * LEAF_SCALE, 1, uv, rng)
        CARD_SHADE = None   # leaf size follows the card (LeafSet024 does not tile)
    return finish(bm, name, crown_centre, bark)


def build_birch():
    """Birch (Betula): a slender white trunk to the top, a light, open crown that lets the sky through."""
    return build_broadleaf("SM_Tree_Birch", 57, centre_z=6.8, half_height=3.3, branch_low=2.6, cards=300, spread=0.55,
                           trunk=0.6, bark="TreeBirchBark")


def build_ornamental():
    """Small flowering and ornamental trees (Prunus, Malus, Koelreuteria): a short trunk, a low wide crown."""
    return build_broadleaf("SM_Tree_Ornamental", 69, centre_z=6.3, half_height=3.6, branch_low=2.0, cards=400, flat_top=0.2,
                           spread=0.95, trunk=0.8)


def build_plane():
    """Plane tree (Platanus), the big trees of Limmatplatz: a high clear trunk, a broad flattened dome."""
    return build_broadleaf("SM_Tree_Plane", 21, centre_z=6.9, half_height=3.0, branch_low=3.8, cards=470, flat_top=0.35, spread=0.95)


def build_lime():
    """Lime tree (Tilia) and the like: a dense, tall egg-shaped crown reaching low."""
    return build_broadleaf("SM_Tree_Lime", 33, centre_z=6.0, half_height=3.9, branch_low=2.2, cards=480, spread=0.6)


def build_columnar():
    """Columnar trees (fastigiate oaks and hornbeams, Lombardy poplars): a narrow crown from low to the top."""
    return build_broadleaf("SM_Tree_Columnar", 45, centre_z=5.6, half_height=4.4, branch_low=1.4, cards=420, spread=0.45)


def build_maple():
    """Norway and sycamore maple (Acer, the commonest street tree here): a dense, round, slightly wider crown
    starting fairly low, thick with leaves."""
    return build_broadleaf("SM_Tree_Maple", 81, centre_z=6.3, half_height=3.6, branch_low=2.4, cards=520, spread=0.82)


def build_chestnut():
    """Horse chestnut (Aesculus): a big, heavy dome, broad and dense to low down, on a stout trunk."""
    return build_broadleaf("SM_Tree_Chestnut", 93, centre_z=6.1, half_height=3.8, branch_low=2.2, cards=580, flat_top=0.12,
                           spread=0.92, trunk=1.25)


def build_hornbeam():
    """Hornbeam (Carpinus, often the upright 'Fastigiata'-like street form): an oval, upright crown, fine twigs."""
    return build_broadleaf("SM_Tree_Hornbeam", 105, centre_z=6.0, half_height=4.0, branch_low=1.8, cards=470, spread=0.58)


def build_robinia():
    """Robinia and Sophora (Japanese pagoda tree): a light, open, irregular crown of few leaves, sky showing
    through, on a trunk that forks early."""
    return build_broadleaf("SM_Tree_Robinia", 117, centre_z=6.5, half_height=3.3, branch_low=2.0, cards=300, spread=0.9)


def build_oak():
    """Oak (Quercus): a broad, spreading crown on a thick trunk, branches reaching far out."""
    return build_broadleaf("SM_Tree_Oak", 129, centre_z=6.2, half_height=3.5, branch_low=2.6, cards=520, flat_top=0.08,
                           spread=1.0, trunk=1.4)


def build_conifer():
    rng = random.Random(11)
    bm = bmesh.new()
    uv = bm.loops.layers.uv.new("UVMap")
    add_limb(bm, (0, 0, 0), (0, 0, 5.0), 0.2, 0.11, 10, 0, uv)
    add_limb(bm, (0, 0, 5.0), (0, 0, 9.8), 0.11, 0.02, 8, 0, uv)
    for _ in range(900):
        t = rng.uniform(0.0, 1.0) ** 0.8             # 0 at the bottom of the crown, 1 at the tip
        z = 1.6 + t * 8.2
        ring = 3.0 * (1.0 - t) ** 0.9 + 0.15
        angle = rng.uniform(0, 2 * math.pi)
        reach = ring * rng.uniform(0.55, 1.0)
        centre = Vector((math.cos(angle) * reach, math.sin(angle) * reach, z - reach * 0.12))
        facing = Vector((math.cos(angle), math.sin(angle), rng.uniform(0.5, 1.2))).normalized()
        add_card(bm, centre, facing, rng.uniform(0.42, 0.68), 1, uv, rng)
    return finish(bm, "SM_Tree_Conifer", Vector((0.0, 0.0, 5.0)))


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
    for obj in (build_broadleaf(), build_conifer(), build_plane(), build_lime(), build_columnar(), build_birch(), build_ornamental(),
                build_maple(), build_chestnut(), build_hornbeam(), build_robinia(), build_oak()):
        print(f"build-trees: {obj.name}: {len(obj.data.polygons)} faces, size {tuple(round(v, 1) for v in obj.dimensions)}")
        export(obj)
    # large variants of the broadleaf kinds, for trees the game scales up more than 1.5x (named <mesh>_L)
    global LEAF_SCALE, WOOD_SCALE
    LEAF_SCALE = 0.5
    WOOD_SCALE = 0.62
    for build in (build_broadleaf, build_plane, build_lime, build_maple, build_chestnut, build_hornbeam, build_robinia, build_oak):
        obj = build()
        obj.name = obj.data.name = obj.name.split(".")[0] + "_L"
        print(f"build-trees: {obj.name}: {len(obj.data.polygons)} faces")
        export(obj)
    LEAF_SCALE = WOOD_SCALE = 1.0
    print("build-trees: done ->", OUT_DIR)


main()
