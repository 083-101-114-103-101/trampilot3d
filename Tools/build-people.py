# Builds the people of the street from MakeHuman characters and exports them as rigid body parts.
#
#   blender --background --python Tools/build-people.py [-- --no-preview]
#   (not --factory-startup: the script needs the MPFB add-on, https://static.makehumancommunity.org/mpfb.html)
#
# Needs the CC0 asset pack "makehuman_system_assets" (bodies' skins, clothes, hair, shoes, eyes), unpacked to
# RawData/downloads/makehuman_system_assets/pack:
#   https://files.makehumancommunity.org/asset_packs/makehuman_system_assets/makehuman_system_assets_cc0.zip
#
# Output: RawData/people/SM_<person>_<part>.fbx, people.json (what Tools/import-people.py needs: textures per
# surface), preview-*.png, and Content/Data/People.json (the measures of every person's joints, read by the game).
#
# Why parts: the game moves a few hundred people as instanced static meshes and poses them in code
# (ATrampilotTraffic::PoseFigure). So every character is cut where its skeleton bends - torso, hips, head, and
# left and right upper arm, forearm with hand, thigh, shin with foot - and every part is exported hanging
# straight down from its joint. Faces near a joint go to both neighbours, and the cuts are closed with a cap, so
# that a bent knee or elbow shows cloth and not a hole.
#
# Conventions of the exported parts (metres): +X forward, -Y the person's right, +Z up, origin at the joint.
import json
import math
import os
import sys
import traceback

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PACK = os.path.join(PROJECT, "RawData", "downloads", "makehuman_system_assets", "pack")
OUT_DIR = os.path.join(PROJECT, "RawData", "people")
DATA_FILE = os.path.join(PROJECT, "Content", "Data", "People.json")

# MakeHuman looks along -Y with its left hand at +X; the game's figure looks along +X with its left at +Y.
TO_FIGURE = Matrix(((0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)))
PARTS = ["Torso", "Hips", "Head", "UpperArmL", "UpperArmR", "ForearmL", "ForearmR", "ThighL", "ThighR", "ShinL", "ShinR"]
SHARE = 0.25          # a face whose corners belong this much to a second part goes to that part as well
UNDER = 0.004         # metres such a doubled face lies under the surface
ARM_SPLAY = 0.11      # radians the arms hang away from the body (the same value is in People.json for the game)
ELBOW_REST = 0.15     # radians the forearm points forward of the upper arm when someone stands (as in the game)

# The cast. macro: MakeHuman's sliders (gender 0 woman .. 1 man, age 0.5 = 25 years, 0.75 = about 55, 1 = 90).
#  name   macro values                                                    skin folder                  suit                    hair          shoes      eyes
CAST = [
    ("M01", dict(gender=1.0, age=0.50, weight=0.50, muscle=0.55, height=0.55), (0, 1, 0), "young_caucasian_male",     "male_casualsuit01",    "short02",    "shoes01", "brown"),
    ("M02", dict(gender=1.0, age=0.68, weight=0.62, muscle=0.45, height=0.50), (0, 1, 0), "middleage_caucasian_male", "male_casualsuit02",    "short01",    "shoes02", "blue"),
    ("M03", dict(gender=1.0, age=0.48, weight=0.45, muscle=0.60, height=0.53), (0, 0, 1), "young_african_male",       "male_casualsuit03",    "short04",    "shoes03", "brown"),
    ("M04", dict(gender=1.0, age=0.90, weight=0.60, muscle=0.35, height=0.47), (0, 1, 0), "old_caucasian_male",       "male_casualsuit04",    "short03",    "shoes04", "grey"),
    ("M05", dict(gender=1.0, age=0.52, weight=0.48, muscle=0.50, height=0.52), (1, 0, 0), "young_asian_male",         "male_casualsuit05",    "short04",    "shoes05", "brown"),
    ("M06", dict(gender=1.0, age=0.70, weight=0.55, muscle=0.50, height=0.55), (0, 1, 0), "middleage_caucasian_male", "male_elegantsuit01",   "short01",    "shoes06", "bluegreen"),
    ("M07", dict(gender=1.0, age=0.56, weight=0.70, muscle=0.50, height=0.50), (0, 1, 0), "young_caucasian_male2",    "male_casualsuit06",    "short03",    "shoes02", "green"),
    ("F01", dict(gender=0.0, age=0.50, weight=0.45, muscle=0.45, height=0.50), (0, 1, 0), "young_caucasian_female",   "female_casualsuit01",  "long01",     "shoes03", "blue"),
    ("F02", dict(gender=0.0, age=0.70, weight=0.60, muscle=0.40, height=0.52), (0, 1, 0), "middleage_caucasian_female", "female_casualsuit01", "bob01",     "shoes04", "brown"),
    ("F03", dict(gender=0.0, age=0.48, weight=0.48, muscle=0.55, height=0.55), (0, 0, 1), "young_african_female",     "female_sportsuit01",   "ponytail01", "shoes05", "brown"),
    ("F04", dict(gender=0.0, age=0.90, weight=0.55, muscle=0.35, height=0.50), (0, 1, 0), "old_caucasian_female",     "female_elegantsuit01", "bob02",      "shoes06", "grey"),
    ("F05", dict(gender=0.0, age=0.52, weight=0.42, muscle=0.45, height=0.56), (1, 0, 0), "young_asian_female",       "female_casualsuit02",  "ponytail01", "shoes01", "brown"),
]


# Several outfits of the pack come with the same blue shirt. Whoever is named here gets the upper half of the
# outfit in another colour: (turn of the hue as a share of the colour circle, saturation factor, brightness factor).
SHIRTS = {
    "M02": (0.38, 0.90, 0.70),     # burgundy
    "M04": (0.00, 0.12, 0.80),     # grey
    "F01": (0.73, 0.80, 0.70),     # dark green
    "F02": (0.52, 0.25, 1.50),     # cream
    "F05": (0.32, 0.60, 1.20),     # pink
}
UPPER = ("Torso", "Head", "UpperArmL", "UpperArmR", "ForearmL", "ForearmR")


def rgb_to_hsv(rgb):
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    high, low = rgb.max(axis=1), rgb.min(axis=1)
    spread = high - low
    safe = np.where(spread > 1e-6, spread, 1.0)
    rc, gc, bc = (high - r) / safe, (high - g) / safe, (high - b) / safe
    hue = np.where(r == high, bc - gc, np.where(g == high, 2.0 + rc - bc, 4.0 + gc - rc))
    hue = np.where(spread > 1e-6, (hue / 6.0) % 1.0, 0.0)
    saturation = np.where(high > 1e-6, spread / np.where(high > 1e-6, high, 1.0), 0.0)
    return np.column_stack([hue, saturation, high])


def hsv_to_rgb(hsv):
    h, s, v = hsv[:, 0], hsv[:, 1], hsv[:, 2]
    sector = np.floor(h * 6.0)
    f = h * 6.0 - sector
    i = sector.astype(np.int64) % 6
    p, q, t = v * (1.0 - s), v * (1.0 - s * f), v * (1.0 - s * (1.0 - f))
    return np.column_stack([np.choose(i, [v, q, p, p, t, v]), np.choose(i, [t, v, v, q, p, p]), np.choose(i, [p, p, t, v, v, q])])


def recolour(picture, mesh, faces, change, out_path, size=1024):
    """Writes a copy of the picture in which the texels the given faces use have another colour."""
    image = bpy.data.images.load(picture, check_existing=False)
    image.scale(size, size)
    pixels = np.empty(size * size * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    pixels = pixels.reshape(size, size, 4)
    bpy.data.images.remove(image)
    mask = np.zeros((size, size), dtype=bool)
    uv = mesh.uv_layers.active.data
    for polygon in faces:
        points = np.array([uv[index].uv[:] for index in polygon.loop_indices]) * size
        for k in range(1, len(points) - 1):
            a, b, c = points[0], points[k], points[k + 1]
            x0, x1 = int(max(0.0, min(a[0], b[0], c[0]) - 1)), int(min(size - 1.0, max(a[0], b[0], c[0]) + 1))
            y0, y1 = int(max(0.0, min(a[1], b[1], c[1]) - 1)), int(min(size - 1.0, max(a[1], b[1], c[1]) + 1))
            d = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
            if x1 < x0 or y1 < y0 or abs(d) < 1e-9:
                continue
            xs, ys = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
            w0 = ((b[1] - c[1]) * (xs - c[0]) + (c[0] - b[0]) * (ys - c[1])) / d
            w1 = ((c[1] - a[1]) * (xs - c[0]) + (a[0] - c[0]) * (ys - c[1])) / d
            mask[y0:y1 + 1, x0:x1 + 1] |= (w0 >= -0.02) & (w1 >= -0.02) & (w0 + w1 <= 1.02)
    for _ in range(2):      # two texels more, so that no seam keeps the old colour
        grown = mask.copy()
        grown[1:] |= mask[:-1]
        grown[:-1] |= mask[1:]
        grown[:, 1:] |= mask[:, :-1]
        grown[:, :-1] |= mask[:, 1:]
        mask = grown
    hsv = rgb_to_hsv(pixels[:, :, :3][mask].astype(np.float64))
    hsv[:, 0] = (hsv[:, 0] + change[0]) % 1.0
    hsv[:, 1] = np.clip(hsv[:, 1] * change[1], 0.0, 1.0)
    hsv[:, 2] = np.clip(hsv[:, 2] * change[2], 0.0, 1.0)
    pixels[:, :, :3][mask] = hsv_to_rgb(hsv)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    out = bpy.data.images.new(os.path.basename(out_path), size, size, alpha=True)
    out.pixels.foreach_set(pixels.ravel())
    out.filepath_raw = out_path
    out.file_format = "PNG"
    out.save()
    bpy.data.images.remove(out)
    return out_path


def log(message):
    print("build-people: " + message, flush=True)


def first_file(folder, extension):
    names = sorted(n for n in os.listdir(folder) if n.lower().endswith(extension))
    if not names:
        raise RuntimeError(f"No {extension} file in {folder}")
    return os.path.join(folder, names[0])


def diffuse_texture(mhmat):
    """The picture a MakeHuman material file names as its colour."""
    with open(mhmat, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            words = line.split()
            if len(words) >= 2 and words[0] == "diffuseTexture":
                return os.path.normpath(os.path.join(os.path.dirname(mhmat), " ".join(words[1:])))
    raise RuntimeError(f"{mhmat} names no diffuseTexture")


def part_of_bone(name):
    side = "L" if name.endswith("_l") else "R" if name.endswith("_r") else ""
    base = name[:-2] if side else name
    if side and base.startswith(("lowerarm", "hand", "thumb", "index", "middle", "ring", "pinky")):
        return "Forearm" + side
    if side and base.startswith("upperarm"):
        return "UpperArm" + side
    if side and base.startswith("thigh"):
        return "Thigh" + side
    if side and base.startswith(("calf", "foot", "ball", "toe")):
        return "Shin" + side
    if base in ("pelvis", "Root", "root"):
        return "Hips"
    if base.startswith(("neck", "head", "jaw", "eye", "tongue")):
        return "Head"
    return "Torso"      # spine, clavicles, anything else on the trunk


def build_person(name, macro, race, skin, suit, hair, shoes, eyes, services):
    HumanService, TargetService = services
    bpy.ops.wm.read_homefile(use_empty=True)
    details = TargetService.get_default_macro_info_dict()
    details.update(macro)
    details["race"] = {"asian": float(race[0]), "caucasian": float(race[1]), "african": float(race[2])}
    body = HumanService.create_human(macro_detail_dict=details)
    HumanService.add_builtin_rig(body, "game_engine", import_weights=True)
    armature = body.parent
    if armature is None or armature.type != "ARMATURE":
        raise RuntimeError("The human has no rig")

    def wear(folder, kind):
        return HumanService.add_mhclo_asset(first_file(os.path.join(PACK, *folder), ".mhclo"), body, asset_type=kind, subdiv_levels=0)

    sources = [
        # object, surface, the picture on it, capped where it is cut
        (body, "Skin", diffuse_texture(first_file(os.path.join(PACK, "skins", skin), ".mhmat")), True),
        (wear(("clothes", suit), "Clothes"), "Suit", diffuse_texture(first_file(os.path.join(PACK, "clothes", suit), ".mhmat")), True),
        (wear(("clothes", shoes), "Clothes"), "Shoes", diffuse_texture(first_file(os.path.join(PACK, "clothes", shoes), ".mhmat")), True),
        (wear(("hair", hair), "Hair"), "Hair", diffuse_texture(first_file(os.path.join(PACK, "hair", hair), ".mhmat")), False),
        (wear(("eyes", "low-poly"), "Eyes"), "Eyes", os.path.join(PACK, "eyes", "materials", eyes + "_eye.png"), False),
    ]
    surfaces = [surface for _, surface, _, _ in sources]
    textures = {surface: picture for _, surface, picture, _ in sources}
    for picture in textures.values():
        if not os.path.isfile(picture):
            raise RuntimeError(f"Missing texture {picture}")

    # ---- from the pose it was modelled in (arms and legs spread) to someone standing: arms hanging at the
    # sides, a little away from the body, forearms slightly forward, legs straight down. The skin and the clothes
    # follow the skeleton smoothly here; only afterwards is the figure cut into rigid parts.
    bones = armature.data.bones
    to_rig = (armature.matrix_world.to_3x3().inverted() @ TO_FIGURE.transposed())      # figure directions -> rig space
    for side, sign, suffix in (("L", 1.0, "_l"), ("R", -1.0, "_r")):                   # +Y is the person's left
        hanging = Vector((0.0, sign * math.sin(ARM_SPLAY), -math.cos(ARM_SPLAY)))
        forward = (hanging + Vector((math.sin(ELBOW_REST), 0.0, 0.0))).normalized()
        for bone, target in (("upperarm", hanging), ("lowerarm", forward), ("hand", forward),
                             ("thigh", Vector((0.0, 0.0, -1.0))), ("calf", Vector((0.0, 0.0, -1.0)))):
            pose_bone = armature.pose.bones[bone + suffix]
            matrix = pose_bone.matrix.copy()
            head = matrix.to_translation()
            turn = matrix.to_3x3().col[1].normalized().rotation_difference((to_rig @ target).normalized()).to_matrix().to_4x4()
            pose_bone.matrix = Matrix.Translation(head) @ turn @ Matrix.Translation(-head) @ matrix
            bpy.context.view_layer.update()

    def joint(bone, end="head"):
        point = armature.pose.bones[bone].head if end == "head" else armature.pose.bones[bone].tail
        return TO_FIGURE @ (armature.matrix_world @ point)

    pivot = joint("spine_01")          # where the trunk leans and turns over the hips
    frames = {"Torso": (pivot, Matrix.Identity(3)), "Hips": (pivot, Matrix.Identity(3)), "Head": (joint("neck_01"), Matrix.Identity(3))}
    for side, suffix in (("L", "_l"), ("R", "_r")):
        for part, bone in (("UpperArm", "upperarm"), ("Forearm", "lowerarm"), ("Thigh", "thigh"), ("Shin", "calf")):
            head, tail = joint(bone + suffix), joint(bone + suffix, "tail")
            # the smallest turn that lets the limb hang straight down
            turn = (tail - head).normalized().rotation_difference(Vector((0.0, 0.0, -1.0))).to_matrix()
            frames[part + side] = (head, turn)
    part_of_group = {bone.name: part_of_bone(bone.name) for bone in bones}

    # ---- cut every mesh into the parts
    builders = {part: bmesh.new() for part in PARTS}
    uv_layers = {part: builders[part].loops.layers.uv.new("UVMap") for part in PARTS}
    depsgraph = bpy.context.evaluated_depsgraph_get()
    counts = {}
    for obj, surface, _, capped in sources:
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        world = obj.matrix_world
        group_part = {group.index: part_of_group.get(group.name) for group in obj.vertex_groups}
        uv = mesh.uv_layers.active.data if mesh.uv_layers.active else None
        shares = []
        for vertex in mesh.vertices:
            share = {}
            if surface in ("Hair", "Eyes"):
                share["Head"] = 1.0          # hair and eyes ride on the head, whatever the hair was weighted to
            else:
                for element in vertex.groups:
                    part = group_part.get(element.group)
                    if part and element.weight > 0.0:
                        share[part] = share.get(part, 0.0) + element.weight
                total = sum(share.values())
                share = {part: value / total for part, value in share.items()} if total > 0.0 else {"Torso": 1.0}
            shares.append(share)
        edge_faces = {}
        for polygon in mesh.polygons:
            for key in polygon.edge_keys:
                edge_faces[key] = edge_faces.get(key, 0) + 1
        chosen = {part: [] for part in PARTS}      # (face, lent): lent = the face belongs to a neighbouring part first
        upper = []
        for polygon in mesh.polygons:
            share = {}
            for index in polygon.vertices:
                for part, value in shares[index].items():
                    share[part] = share.get(part, 0.0) + value / len(polygon.vertices)
            best = max(share, key=share.get)
            if sum(share.get(part, 0.0) for part in UPPER) >= 0.5:
                upper.append(polygon)
            for part, value in share.items():
                # no doubling at the shoulder: a flap of the chest that swung with the arm would stand out
                shoulder = {part[:8], best[:8]} == {"Torso", "UpperArm"}
                if part == best:
                    chosen[part].append((polygon, False))
                elif value >= SHARE and not shoulder:
                    chosen[part].append((polygon, True))
        if surface == "Suit" and name in SHIRTS and uv is not None:
            # The whole shirt, down to its hem over the hips: the pieces of the outfit (shirt, trousers) are
            # separate islands of the mesh, and a piece counts as upper wear if most of its faces are on the trunk or arms.
            root = list(range(len(mesh.vertices)))

            def find(index):
                while root[index] != index:
                    root[index] = root[root[index]]
                    index = root[index]
                return index

            for polygon in mesh.polygons:
                first = find(polygon.vertices[0])
                for index in polygon.vertices[1:]:
                    root[find(index)] = first
            upper_faces = {polygon.index for polygon in upper}
            pieces = {}
            for polygon in mesh.polygons:
                piece = pieces.setdefault(find(polygon.vertices[0]), [0, []])
                piece[0] += polygon.index in upper_faces
                piece[1].append(polygon)
            shirt = [polygon for count, faces in pieces.values() if count >= 0.5 * len(faces) for polygon in faces]
            textures["Suit"] = recolour(textures["Suit"], mesh, shirt, SHIRTS[name], os.path.join(OUT_DIR, "textures", f"{name}_suit.png"))
        slot = surfaces.index(surface)
        turn_world = world.to_3x3()
        for part in PARTS:
            if not chosen[part]:
                continue
            bm, layer = builders[part], uv_layers[part]
            origin, turn = frames[part]
            own, lent_verts, made = {}, {}, 0
            edge_count, edge_owner = {}, {}
            for polygon, lent in chosen[part]:
                pool = lent_verts if lent else own
                corners = []
                for index in polygon.vertices:
                    if index not in pool:
                        point = TO_FIGURE @ (world @ mesh.vertices[index].co)
                        if lent:
                            # A face doubled from the neighbour lies a hair under the surface: nothing flickers
                            # while the joint is straight, and cloth shows when it bends and the neighbour turns away.
                            point -= (TO_FIGURE @ (turn_world @ mesh.vertices[index].normal)).normalized() * UNDER
                        pool[index] = bm.verts.new(turn @ (point - origin))
                    corners.append(pool[index])
                try:
                    face = bm.faces.new(corners)
                except ValueError:
                    continue        # a face that already exists (doubled geometry in the source)
                face.material_index = slot
                face.smooth = True
                if uv is not None:
                    for loop, loop_index in zip(face.loops, polygon.loop_indices):
                        loop[layer].uv = uv[loop_index].uv
                made += 1
                for key in polygon.edge_keys:
                    edge_count[key] = edge_count.get(key, 0) + 1
                    edge_owner[key] = (face, pool)
            counts[part] = counts.get(part, 0) + made
            if not capped:
                continue
            # Close the cuts: edges that have lost a neighbour, where they form a closed ring.
            cut = [key for key, count in edge_count.items() if count == 1 and edge_faces.get(key, 0) >= 2]
            degree, links = {}, {}
            for key in cut:
                for index in key:
                    degree[index] = degree.get(index, 0) + 1
                    links.setdefault(index, []).append(key)
            seen = set()
            for key in cut:
                if key in seen:
                    continue
                ring, stack, closed = [], [key], True
                while stack:
                    current = stack.pop()
                    if current in seen:
                        continue
                    seen.add(current)
                    ring.append(current)
                    for index in current:
                        if degree[index] != 2:
                            closed = False
                        stack.extend(k for k in links[index] if k not in seen)
                if not closed or len(ring) < 3:
                    continue
                # The cap: a shallow cone from the ring to its middle, in the colour of the cloth at the cut.
                points = [edge_owner[k][1][index].co for k in ring for index in k]
                middle = bm.verts.new(sum(points, Vector()) / len(points))
                for k in ring:
                    neighbour, pool = edge_owner[k]
                    first, second = pool[k[0]], pool[k[1]]
                    colour = sum((loop[layer].uv for loop in neighbour.loops), Vector((0.0, 0.0))) / len(neighbour.loops)
                    # wind against the neighbour along the shared edge, so that both face outwards
                    for loop in neighbour.loops:
                        if loop.vert == second and loop.link_loop_next.vert == first:
                            first, second = second, first
                            break
                    try:
                        cap = bm.faces.new((second, first, middle))
                    except ValueError:
                        continue
                    cap.material_index = slot
                    cap.smooth = False
                    for loop in cap.loops:
                        loop[layer].uv = colour
        evaluated.to_mesh_clear()

    # ---- measures for the game (centimetres, at the person's own size)
    def lowest(part):
        builders[part].verts.ensure_lookup_table()
        return min((v.co.z for v in builders[part].verts), default=0.0)

    def highest(part):
        return max((v.co.z for v in builders[part].verts), default=0.0)

    hip, shoulder, neck = frames["ThighR"][0], frames["UpperArmR"][0], frames["Head"][0]
    thigh = (joint("thigh_r", "tail") - joint("thigh_r")).length
    shin = -min(lowest("ShinL"), lowest("ShinR"))
    measures = {
        "name": name, "woman": macro["gender"] < 0.5,
        "pivot_above_hip": (pivot.z - hip.z) * 100.0, "hip_half": abs(hip.y) * 100.0, "hip_forward": (hip.x - pivot.x) * 100.0,
        "thigh": thigh * 100.0, "shin": shin * 100.0,
        "shoulder_rise": (shoulder.z - pivot.z) * 100.0, "shoulder_half": abs(shoulder.y) * 100.0,
        "shoulder_forward": (shoulder.x - pivot.x) * 100.0,
        "upper_arm": (joint("upperarm_r", "tail") - joint("upperarm_r")).length * 100.0,
        "neck_rise": (neck.z - pivot.z) * 100.0, "neck_forward": (neck.x - pivot.x) * 100.0,
        "arm_splay": ARM_SPLAY, "elbow_rest": ELBOW_REST,
    }
    measures["height"] = (thigh + shin) * 100.0 + measures["pivot_above_hip"] + measures["neck_rise"] + highest("Head") * 100.0
    measures = {key: (round(value, 2) if isinstance(value, float) else value) for key, value in measures.items()}

    # ---- objects
    materials = []
    for surface in surfaces:
        material = bpy.data.materials.new(surface)
        material.use_nodes = True
        tree = material.node_tree
        picture = tree.nodes.new("ShaderNodeTexImage")
        picture.image = bpy.data.images.load(textures[surface], check_existing=True)
        bsdf = tree.nodes.get("Principled BSDF")
        tree.links.new(picture.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = 0.8
        if surface == "Hair":
            tree.links.new(picture.outputs["Alpha"], bsdf.inputs["Alpha"])
        materials.append(material)
    objects = {}
    for part in PARTS:
        bm = builders[part]
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
        mesh = bpy.data.meshes.new(f"SM_{name}_{part}")
        bm.to_mesh(mesh)
        bm.free()
        for material in materials:
            mesh.materials.append(material)
        obj = bpy.data.objects.new(mesh.name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        objects[part] = obj
    for obj in [o for o in bpy.context.scene.collection.objects if o not in objects.values()]:
        obj.hide_render = True
    log(f"{name}: {measures['height']:.0f} cm, {sum(counts.values())} faces in {len(PARTS)} parts "
        f"(thigh {measures['thigh']:.0f}, shin {measures['shin']:.0f}, shoulders {2 * measures['shoulder_half']:.0f} cm)")
    return objects, measures, textures


def stand(objects, measures, at):
    """Puts the parts together as the game does for someone standing; returns the height of the pivot."""
    m = {key: value / 100.0 for key, value in measures.items() if isinstance(value, float) and key not in ("arm_splay", "elbow_rest")}
    hip_height = m["thigh"] + m["shin"]
    pivot = Vector((at[0], at[1], hip_height + m["pivot_above_hip"]))
    for part in ("Torso", "Hips"):
        objects[part].location = pivot
    objects["Head"].location = pivot + Vector((m["neck_forward"], 0.0, m["neck_rise"]))
    for side, sign in (("L", 1.0), ("R", -1.0)):          # +Y is the person's left
        hip = Vector((at[0] + m["hip_forward"], at[1] + sign * m["hip_half"], hip_height))
        objects["Thigh" + side].location = hip
        objects["Shin" + side].location = hip - Vector((0.0, 0.0, m["thigh"]))
        shoulder = pivot + Vector((m["shoulder_forward"], sign * m["shoulder_half"], m["shoulder_rise"]))
        hanging = Vector((0.0, sign * math.sin(ARM_SPLAY), -math.cos(ARM_SPLAY)))
        forward = (hanging + Vector((math.sin(ELBOW_REST), 0.0, 0.0))).normalized()
        down = Vector((0.0, 0.0, -1.0))
        objects["UpperArm" + side].location = shoulder
        objects["UpperArm" + side].rotation_euler = down.rotation_difference(hanging).to_euler()
        objects["Forearm" + side].location = shoulder + hanging * m["upper_arm"]
        objects["Forearm" + side].rotation_euler = down.rotation_difference(forward).to_euler()


def export(obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    location, rotation = obj.location.copy(), obj.rotation_euler.copy()
    obj.location, obj.rotation_euler = (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    bpy.ops.export_scene.fbx(
        filepath=os.path.join(OUT_DIR, obj.name + ".fbx"), use_selection=True, object_types={"MESH"},
        mesh_smooth_type="FACE", apply_unit_scale=True, apply_scale_options="FBX_SCALE_NONE",
        axis_forward="-Z", axis_up="Y", bake_space_transform=False, path_mode="AUTO", embed_textures=False)
    obj.location, obj.rotation_euler = location, rotation


def render(name, people):
    """A picture of one person put together, from the front quarter and from the side."""
    scene = bpy.context.scene
    world = bpy.data.worlds.new("PreviewWorld")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.75, 0.8, 0.9, 1.0)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 1.0
    scene.world = world
    sun_data = bpy.data.lights.new("PreviewSun", "SUN")
    sun_data.energy = 3.0
    sun = bpy.data.objects.new("PreviewSun", sun_data)
    sun.rotation_euler = (math.radians(55), 0.0, math.radians(120))
    scene.collection.objects.link(sun)
    ground = bpy.data.meshes.new("PreviewGround")
    ground.from_pydata([(-20, -20, 0), (20, -20, 0), (20, 20, 0), (-20, 20, 0)], [], [(0, 1, 2, 3)])
    ground_object = bpy.data.objects.new("PreviewGround", ground)
    scene.collection.objects.link(ground_object)
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 16
    scene.render.resolution_x, scene.render.resolution_y = 900, 900
    for view, position in (("front", (3.2, 1.4, 1.5)), ("side", (0.3, -3.6, 1.3))):
        camera_data = bpy.data.cameras.new(view)
        camera_data.angle = math.radians(34.0)
        camera = bpy.data.objects.new(view, camera_data)
        camera.location = position
        camera.rotation_euler = (Vector((0.0, 0.0, 0.9)) - Vector(position)).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(camera)
        scene.camera = camera
        scene.render.filepath = os.path.join(OUT_DIR, f"preview-{name}-{view}.png")
        bpy.ops.render.render(write_still=True)


def main():
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    only = [a.split("=", 1)[1] for a in arguments if a.startswith("--only=")]
    import addon_utils
    if not addon_utils.check("bl_ext.blender_org.mpfb")[1]:
        addon_utils.enable("bl_ext.blender_org.mpfb", default_set=False)
    from bl_ext.blender_org.mpfb.services.humanservice import HumanService
    from bl_ext.blender_org.mpfb.services.targetservice import TargetService
    if not os.path.isdir(PACK):
        raise RuntimeError(f"{PACK} is missing - see the top of this file for the download")
    os.makedirs(OUT_DIR, exist_ok=True)
    manifest, all_measures = {}, []
    for name, macro, race, skin, suit, hair, shoes, eyes in CAST:
        if only and name not in only:
            continue
        objects, measures, textures = build_person(name, macro, race, skin, suit, hair, shoes, eyes, (HumanService, TargetService))
        stand(objects, measures, (0.0, 0.0))
        if "--no-preview" not in arguments:
            render(name, objects)
        # The game's materials get their pictures from Tools/import-people.py; the models carry none.
        for material in {m for obj in objects.values() for m in obj.data.materials}:
            material.node_tree.links.clear()
        for obj in objects.values():
            export(obj)
        manifest[name] = {"textures": textures, "parts": PARTS}
        all_measures.append(measures)
    with open(os.path.join(OUT_DIR, "people.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=1)
    if not only:
        document = {
            "about": "The people of the street (Tools/build-people.py, from MakeHuman characters, CC0). Lengths in centimetres at the "
                     "person's own size: the trunk turns about a pivot pivot_above_hip above the hip joints; hip joints hip_half to "
                     "either side and hip_forward in front of it; shoulders and neck are given from the pivot. Meshes: "
                     "/Game/People/SM_<name>_<part>, each hanging down from its joint.",
            "parts": PARTS,
            "people": all_measures,
        }
        with open(DATA_FILE, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=1)
    log(f"done -> {OUT_DIR}")


try:
    main()
except Exception:  # noqa: BLE001
    print("build-people: FAILED")
    traceback.print_exc()
    raise
