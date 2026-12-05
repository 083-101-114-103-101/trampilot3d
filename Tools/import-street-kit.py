# Imports the street furniture kit built by Tools/build-street-kit.py into /Game/Street/Kit and gives every material
# slot a material instance.
#
#   UnrealEditor-Cmd.exe C:\Dev\Trampilot\Trampilot.uproject -run=pythonscript -script=C:\Dev\Trampilot\Tools\import-street-kit.py -unattended -nosplash
#
# Meshes: SM_Kit_Bench, SM_Kit_Bin, SM_Kit_Hydrant, SM_Kit_Signal, SM_Kit_BikeHoop, SM_Kit_Container and at the tram
# stops SM_Kit_TicketMachine, SM_Kit_Display, SM_Kit_PosterCase, SM_Kit_StopPole, SM_Kit_ShelterBay, SM_Kit_ShelterPost (whatever
# RawData/street_kit/SM_Kit_*.fbx holds). No generated lightmap UVs (the kit writes its own UVs and the game has no
# baked light), no collision, no Nanite: they are small, drawn by the thousand as instanced static meshes.
#
# Materials: two parents, both with the instanced-static-mesh usage.
#   M_Kit       a plain painted / metal / wooden surface: Colour, Roughness, Metallic, Specular, Grain (streaks along
#               the texture's u, i.e. along the bench slats). Rain (MPC_Weather.Wetness) darkens it and makes it shine.
#   M_KitLens   a traffic-light lens: dark tinted glass that glows in GlowColour when lit. Which lamps are lit comes
#               from the instance's custom data 0, a sum of 1 (red), 2 (amber) and 4 (green): 1 red, 3 red and amber,
#               4 green, 2 amber, 0 dark. With no custom data the red lamp is lit. The parameter Force overrides it on a
#               material instance (-1 follow the custom data, 0 off, 1 on). DayGlow / NightGlow: emissive strength by
#               day and at night (MPC_Weather.WindowLight, 0 by day, 0.022 at night).
#   M_KitScreen the screens and the poster (KioskScreen, DfiScreen, AdFace): the picture T_Kit_<slot> (parameter
#               Face, Tools/build-kit-faces.py -> RawData/street_kit/T_Kit_*.png) behind glass, glowing in it times
#               GlowColour * DayGlow by day and * NightGlow at night (see SCREENS). Without the picture they fall back
#               to M_KitLens with Force = 1 (always lit, plain GlowColour).
# One instance per slot, MI_Kit_<Slot>; the slots are matched by the start of their names, as in the other importers.
import glob
import os
import traceback

import unreal

PROJECT_DIR = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
SOURCE_DIR = os.path.join(PROJECT_DIR, "RawData", "street_kit")
KIT_DIR = "/Game/Street/Kit"
MPC_PATH = "/Game/Materials/MPC_Weather"

ASSET_TOOLS = unreal.AssetToolsHelpers.get_asset_tools()
MEL = unreal.MaterialEditingLibrary
SET_USAGE = getattr(MEL, "set_base_material_usage", None) or MEL.set_material_usage   # renamed in UE 5.8
EAL = unreal.EditorAssetLibrary
MP = unreal.MaterialProperty
CMOT = unreal.CustomMaterialOutputType

# slot: (colour (linear), roughness, metallic, specular, grain)
SURFACES = {
    "Wood": ((0.20, 0.105, 0.05), 0.65, 0.0, 0.4, 0.45),       # oiled hardwood slats
    "Iron": ((0.022, 0.024, 0.026), 0.5, 0.4, 0.5, 0.05),      # dark painted cast iron
    "BinBody": ((0.15, 0.175, 0.13), 0.45, 0.15, 0.5, 0.04),   # grey-green powder-coated steel
    "Dark": ((0.012, 0.012, 0.013), 0.8, 0.0, 0.3, 0.0),       # openings, rubber, feet
    "Steel": ((0.50, 0.51, 0.52), 0.32, 0.9, 0.5, 0.06),       # galvanised / stainless steel
    "Red": ((0.50, 0.018, 0.012), 0.38, 0.0, 0.5, 0.03),       # hydrant red (RAL 3000)
    "Alloy": ((0.60, 0.60, 0.61), 0.35, 1.0, 0.5, 0.0),        # aluminium outlet caps
    "Post": ((0.24, 0.25, 0.25), 0.45, 0.5, 0.5, 0.04),        # grey signal post and clamps
    "Housing": ((0.014, 0.014, 0.015), 0.45, 0.0, 0.5, 0.0),   # black signal housing and hoods
    "Green": ((0.022, 0.060, 0.035), 0.5, 0.15, 0.5, 0.04),    # dark green container
    "Lid": ((0.07, 0.17, 0.08), 0.5, 0.15, 0.5, 0.04),         # the container's lighter roof
    "Label": ((0.72, 0.72, 0.69), 0.5, 0.0, 0.5, 0.0),         # the container's sign, the timetable's paper
    "Anthracite": ((0.040, 0.046, 0.052), 0.45, 0.3, 0.5, 0.03),   # ticket machine, departure display (RAL 7016)
    "KioskPanel": ((0.010, 0.011, 0.012), 0.2, 0.0, 0.6, 0.0),     # black glass round the screen, card terminal
    "KioskHeader": ((0.0, 0.085, 0.36), 0.4, 0.0, 0.5, 0.0),       # the blue band under the ticket machine's visor
    "Satin": ((0.52, 0.53, 0.54), 0.38, 0.9, 0.5, 0.05),           # satin aluminium: visor, poster case, coin entry
    "SignGreen": ((0.0, 0.17, 0.07), 0.4, 0.0, 0.5, 0.0),          # the stop sign's field
    "SignWhite": ((0.80, 0.80, 0.78), 0.4, 0.0, 0.5, 0.0),         # its rim and H, the name plate
    "SignBlue": ((0.0, 0.07, 0.32), 0.4, 0.0, 0.5, 0.0),           # signal 4.11 at the pedestrian crossings
    "CastIron": ((0.035, 0.032, 0.029), 0.55, 0.6, 0.5, 0.12),     # gratings and manhole covers, worn by the traffic
}
# slot: (unlit colour, glow colour, lamp bit)
LENSES = {
    "LensRed": ((0.12, 0.004, 0.002), (1.0, 0.03, 0.01), 1.0),
    "LensAmber": ((0.14, 0.06, 0.0), (1.0, 0.42, 0.02), 2.0),
    "LensGreen": ((0.0, 0.07, 0.045), (0.05, 1.0, 0.6), 4.0),
}
# Screens and posters: instances of M_KitLens with Force = 1 (always lit, the instance's custom data is ignored), so
# they glow GlowColour * DayGlow by day and GlowColour * NightGlow at night. M_KitLens shows LensColour * 2.5 when
# lit, so LensColour is the lit base colour / 2.5. Roughness 0.12 (glass in front of them).
# slot: (lit base colour, glow colour, day glow, night glow)
SCREENS = {
    "KioskScreen": ((0.012, 0.03, 0.07), (0.25, 0.55, 1.0), 1.2, 0.5),     # ticket machine's touch screen (cool blue)
    "DfiScreen": ((0.012, 0.005, 0.001), (1.0, 0.30, 0.0), 1.2, 0.6),      # departure display (amber LEDs)
    "AdFace": ((0.62, 0.62, 0.60), (1.0, 0.98, 0.92), 0.6, 0.5),          # poster, lit from behind (neutral, no ad)
    "LampLens": ((0.30, 0.29, 0.27), (1.0, 0.86, 0.66), 0.0, 3.0),         # street lamp diffuser (the game swaps in the lamp head material)
}

# with a picture (M_KitScreen) the glow colour tints the picture: white keeps its own colours
FACE_GLOW = {"KioskScreen": (0.9, 0.95, 1.0), "DfiScreen": (1.0, 0.85, 0.6), "AdFace": (1.0, 0.98, 0.94)}


# --------------------------------------------------------------------------- material helpers

def open_material(name):
    path = f"{KIT_DIR}/{name}"
    if EAL.does_asset_exist(path):
        material = unreal.load_asset(path)
        MEL.delete_all_material_expressions(material)
    else:
        material = ASSET_TOOLS.create_asset(name, KIT_DIR, unreal.Material, unreal.MaterialFactoryNew())
    if material is None:
        raise RuntimeError(f"Could not create material {path}")
    return material


def node(material, cls, **props):
    expression = MEL.create_material_expression(material, cls, 0, 0)
    for key, value in props.items():
        expression.set_editor_property(key, value)
    return expression


def link(source, output, target, target_input):
    if not MEL.connect_material_expressions(source, output, target, target_input):
        raise RuntimeError(f"Cannot connect {source.get_name()}.{output} -> {target.get_name()}.{target_input}")


def output(source, output_name, material_property):
    if not MEL.connect_material_property(source, output_name, material_property):
        raise RuntimeError(f"Cannot connect {source.get_name()}.{output_name} to {material_property}")


def custom(material, code, output_type, inputs, extra_outputs=()):
    expression = node(material, unreal.MaterialExpressionCustom)
    expression.set_editor_property("code", code)
    expression.set_editor_property("output_type", output_type)
    custom_inputs = []
    for name in inputs:
        custom_input = unreal.CustomInput()
        custom_input.set_editor_property("input_name", name)
        custom_inputs.append(custom_input)
    expression.set_editor_property("inputs", custom_inputs)
    if extra_outputs:
        custom_outputs = []
        for name, kind in extra_outputs:
            custom_output = unreal.CustomOutput()
            custom_output.set_editor_property("output_name", name)
            custom_output.set_editor_property("output_type", kind)
            custom_outputs.append(custom_output)
        expression.set_editor_property("additional_outputs", custom_outputs)
    return expression


def scalar_parameter(material, name, default):
    return node(material, unreal.MaterialExpressionScalarParameter, parameter_name=name, default_value=default)


def vector_parameter(material, name, default):
    return node(material, unreal.MaterialExpressionVectorParameter, parameter_name=name,
                default_value=unreal.LinearColor(*default, 1.0))


def weather(material, name):
    """A value of MPC_Weather set by ATrampilotWeather; 0 if the collection or the value is missing."""
    collection = unreal.load_asset(MPC_PATH) if EAL.does_asset_exist(MPC_PATH) else None
    if collection is not None and any(str(p.get_editor_property("parameter_name")) == name
                                      for p in collection.get_editor_property("scalar_parameters")):
        return node(material, unreal.MaterialExpressionCollectionParameter, collection=collection, parameter_name=name)
    unreal.log_warning(f"import-street-kit: {MPC_PATH}.{name} not found, using 0 (run Tools/setup-graphics.py)")
    return node(material, unreal.MaterialExpressionConstant, r=0.0)


def close_material(material):
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)    # the cells draw the kit as instances
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    unreal.log(f"import-street-kit: built {material.get_name()}")
    return material


SURFACE_CODE = """
// Grain: streaks along u (metres), from the engine's noise; rain darkens the surface and makes it shine.
float g = lerp(1.0, 0.55 + 0.9 * N, Grain);
Rough = saturate(R * lerp(1.0, 0.45, W));
return C * g * lerp(1.0, 0.72, W);
"""


def build_surface():
    material = open_material("M_Kit")
    noise = node(material, unreal.MaterialExpressionTextureSample,
                 texture=unreal.load_asset("/Engine/EngineMaterials/Good64x64TilingNoiseHighFreq"))
    link(node(material, unreal.MaterialExpressionTextureCoordinate, coordinate_index=0, u_tiling=0.25, v_tiling=12.0), "", noise, "UVs")
    surface = custom(material, SURFACE_CODE, CMOT.CMOT_FLOAT3, ["C", "R", "N", "Grain", "W"], [("Rough", CMOT.CMOT_FLOAT1)])
    link(vector_parameter(material, "Colour", (0.5, 0.5, 0.5)), "", surface, "C")
    link(scalar_parameter(material, "Roughness", 0.5), "", surface, "R")
    link(noise, "R", surface, "N")
    link(scalar_parameter(material, "Grain", 0.0), "", surface, "Grain")
    link(weather(material, "Wetness"), "", surface, "W")
    output(surface, "return", MP.MP_BASE_COLOR)
    output(surface, "Rough", MP.MP_ROUGHNESS)
    output(scalar_parameter(material, "Metallic", 0.0), "", MP.MP_METALLIC)
    output(scalar_parameter(material, "Specular", 0.5), "", MP.MP_SPECULAR)
    return close_material(material)


LENS_CODE = """
// Data: the lit lamps of this instance (1 red + 2 amber + 4 green); Force >= 0 overrides it (0 off, 1 on).
float mask = Force >= 0.0 ? Force * Bit : Data;
float on = step(0.5, fmod(floor((mask + 0.25) / Bit), 2.0));
float night = saturate(Night / 0.022);
Glow = G * on * lerp(Day, NightGlow, night);
return C * lerp(1.0, 2.5, on);
"""


def build_lens():
    material = open_material("M_KitLens")
    lens = custom(material, LENS_CODE, CMOT.CMOT_FLOAT3, ["C", "G", "Bit", "Force", "Data", "Night", "Day", "NightGlow"],
                  [("Glow", CMOT.CMOT_FLOAT3)])
    link(vector_parameter(material, "LensColour", (0.1, 0.01, 0.01)), "", lens, "C")
    link(vector_parameter(material, "GlowColour", (1.0, 0.03, 0.01)), "", lens, "G")
    link(scalar_parameter(material, "LampBit", 1.0), "", lens, "Bit")
    link(scalar_parameter(material, "Force", -1.0), "", lens, "Force")
    link(node(material, unreal.MaterialExpressionPerInstanceCustomData, data_index=0, const_default_value=1.0), "", lens, "Data")
    link(weather(material, "WindowLight"), "", lens, "Night")
    link(scalar_parameter(material, "DayGlow", 6.0), "", lens, "Day")
    link(scalar_parameter(material, "NightGlow", 2.5), "", lens, "NightGlow")
    output(lens, "return", MP.MP_BASE_COLOR)
    output(lens, "Glow", MP.MP_EMISSIVE_COLOR)
    output(node(material, unreal.MaterialExpressionConstant, r=0.12), "", MP.MP_ROUGHNESS)
    output(node(material, unreal.MaterialExpressionConstant, r=0.6), "", MP.MP_SPECULAR)
    return close_material(material)


GLASS = {"ShelterGlass": ((0.06, 0.08, 0.085), 0.22)}     # slot: (tint, opacity): the stop shelter's back wall, clear glass


def build_glass():
    """M_KitGlass: thin clear glass, translucent and lit per pixel (it shows the sky's reflection), darkening a little
    in the rain as the drops scatter; two-sided, so a pane reads the same from the track and from behind."""
    material = open_material("M_KitGlass")
    material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    material.set_editor_property("translucency_lighting_mode", unreal.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING)
    material.set_editor_property("two_sided", True)
    output(vector_parameter(material, "Colour", (0.06, 0.08, 0.085)), "", MP.MP_BASE_COLOR)
    rain = node(material, unreal.MaterialExpressionLinearInterpolate)
    link(scalar_parameter(material, "Opacity", 0.22), "", rain, "A")
    link(node(material, unreal.MaterialExpressionConstant, r=0.45), "", rain, "B")
    link(weather(material, "Wetness"), "", rain, "Alpha")
    output(rain, "", MP.MP_OPACITY)
    output(node(material, unreal.MaterialExpressionConstant, r=0.04), "", MP.MP_ROUGHNESS)
    output(node(material, unreal.MaterialExpressionConstant, r=0.0), "", MP.MP_METALLIC)
    output(node(material, unreal.MaterialExpressionConstant, r=0.5), "", MP.MP_SPECULAR)
    return close_material(material)


def instance(name, parent, scalars, vectors):
    path = f"{KIT_DIR}/{name}"
    if EAL.does_asset_exist(path):
        mi = unreal.load_asset(path)
    else:
        mi = ASSET_TOOLS.create_asset(name, KIT_DIR, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    if mi is None:
        raise RuntimeError(f"Could not create material instance {path}")
    MEL.set_material_instance_parent(mi, parent)
    for key, value in scalars.items():
        if not MEL.set_material_instance_scalar_parameter_value(mi, key, value):
            unreal.log_warning(f"import-street-kit: {name}: setting {key} reported false")
    for key, value in vectors.items():
        if not MEL.set_material_instance_vector_parameter_value(mi, key, unreal.LinearColor(*value, 1.0)):
            unreal.log_warning(f"import-street-kit: {name}: setting {key} reported false")
    MEL.update_material_instance(mi)
    EAL.save_loaded_asset(mi)
    return mi


SCREEN_CODE = """
// the face's picture (sRGB) shows a little by day as a printed / unlit surface and glows in the panel's light
float glow = lerp(Day, NightGlow, saturate(Night * 45.0));
Glow = T * G * glow;
return T * 0.35;
"""


def import_faces():
    """T_Kit_<slot> from RawData/street_kit/T_Kit_<slot>.png, for the slots in SCREENS that have one."""
    tasks = []
    for slot in SCREENS:
        source = os.path.join(SOURCE_DIR, f"T_Kit_{slot}.png")
        if os.path.exists(source):
            task = unreal.AssetImportTask()
            task.set_editor_property("filename", source)
            task.set_editor_property("destination_path", KIT_DIR)
            task.set_editor_property("destination_name", f"T_Kit_{slot}")
            task.set_editor_property("automated", True)
            task.set_editor_property("replace_existing", True)
            task.set_editor_property("save", True)
            tasks.append(task)
    if tasks:
        ASSET_TOOLS.import_asset_tasks(tasks)
    faces = {}
    for slot in SCREENS:
        path = f"{KIT_DIR}/T_Kit_{slot}"
        if EAL.does_asset_exist(path):
            faces[slot] = unreal.load_asset(path)
    return faces


def build_screen(default_face):
    material = open_material("M_KitScreen")
    face = node(material, unreal.MaterialExpressionTextureSampleParameter2D, parameter_name="Face", texture=default_face)
    screen = custom(material, SCREEN_CODE, CMOT.CMOT_FLOAT3, ["T", "G", "Night", "Day", "NightGlow"], [("Glow", CMOT.CMOT_FLOAT3)])
    link(face, "RGB", screen, "T")
    link(vector_parameter(material, "GlowColour", (1.0, 1.0, 1.0)), "", screen, "G")
    link(weather(material, "WindowLight"), "", screen, "Night")
    link(scalar_parameter(material, "DayGlow", 1.0), "", screen, "Day")
    link(scalar_parameter(material, "NightGlow", 0.5), "", screen, "NightGlow")
    output(screen, "return", MP.MP_BASE_COLOR)
    output(screen, "Glow", MP.MP_EMISSIVE_COLOR)
    output(node(material, unreal.MaterialExpressionConstant, r=0.12), "", MP.MP_ROUGHNESS)
    output(node(material, unreal.MaterialExpressionConstant, r=0.6), "", MP.MP_SPECULAR)
    return close_material(material)


NAME_CODE = """
// a name or a sign face from an atlas of Columns x Rows cells (Tools/build-stop-names.py, build-sign-faces.py): cell D
// (per-instance custom data 0; 0 = blank) at column D % Columns, row D / Columns, row 0 at the top. Packed: D holds the
// front's cell + 64 * the back's, and the back's faces have their coordinates 2 to the right (build-street-kit.py)
float side = step(1.5, UV.x);
float d = round(max(D, 0.0));
float idx = Packed > 0.5 ? (side > 0.5 ? floor(d / 64.0) : fmod(d, 64.0)) : d;
float2 inner = clamp(float2(UV.x - side * 2.0, UV.y), 0.01, 0.99);
return float2((fmod(idx, Columns) + inner.x) / Columns, (floor(idx / Columns) + inner.y) / Rows);
"""

# atlas: (instance, columns, rows, ink, paper) - the atlases are black letters on white; the plate shows ink and paper
NAME_ATLASES = {
    "T_Kit_StopNames": ("MI_Kit_StopName", 16.0, 64.0, (0.0, 0.0, 0.0), (0.80, 0.80, 0.78)),      # VBZ stop pole plate
    "T_Kit_StreetNames": ("MI_Kit_StreetName", 32.0, 128.0, (0.80, 0.80, 0.78), (0.0, 0.05, 0.25)),  # the city's blue plates
    "T_Kit_SignFaces": ("MI_Kit_SignFace", 4.0, 4.0, None, None),
    "T_Kit_HouseNumbers": ("MI_Kit_HouseNumber", 64.0, 64.0, (0.80, 0.80, 0.78), (0.0, 0.05, 0.25)),  # house numbers                                   # street signs, in colour
}


def import_atlas(name):
    source = os.path.join(SOURCE_DIR, f"{name}.png")
    if not os.path.exists(source):
        return None
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", source)
    task.set_editor_property("destination_path", KIT_DIR)
    task.set_editor_property("destination_name", name)
    task.set_editor_property("automated", True)
    task.set_editor_property("replace_existing", True)
    task.set_editor_property("save", True)
    ASSET_TOOLS.import_asset_tasks([task])
    return unreal.load_asset(f"{KIT_DIR}/{name}")


def build_names():
    """M_KitName and its instances: name plates printed (not lit), from an atlas picked by per-instance custom data.
    Returns {slot: instance} for the slots StopName and StreetName whose atlas exists."""
    atlases = {name: import_atlas(name) for name in NAME_ATLASES}
    first = next((a for a in atlases.values() if a is not None), None)
    if first is None:
        return {}
    material = open_material("M_KitName")
    uv = custom(material, NAME_CODE, CMOT.CMOT_FLOAT2, ["UV", "D", "Columns", "Rows", "Packed"])
    link(scalar_parameter(material, "Packed", 0.0), "", uv, "Packed")
    link(node(material, unreal.MaterialExpressionTextureCoordinate, coordinate_index=0), "", uv, "UV")
    link(node(material, unreal.MaterialExpressionPerInstanceCustomData, data_index=0, const_default_value=0.0), "", uv, "D")
    link(scalar_parameter(material, "Columns", 16.0), "", uv, "Columns")
    link(scalar_parameter(material, "Rows", 64.0), "", uv, "Rows")
    sample = node(material, unreal.MaterialExpressionTextureSampleParameter2D, parameter_name="Names", texture=first)
    link(uv, "", sample, "UVs")
    colour = node(material, unreal.MaterialExpressionLinearInterpolate)
    link(vector_parameter(material, "Ink", (0.0, 0.0, 0.0)), "", colour, "A")
    link(vector_parameter(material, "Paper", (0.80, 0.80, 0.78)), "", colour, "B")
    link(sample, "R", colour, "Alpha")
    direct = node(material, unreal.MaterialExpressionLinearInterpolate)       # Direct = 1: the atlas' own colours
    link(colour, "", direct, "A")
    link(sample, "RGB", direct, "B")
    link(scalar_parameter(material, "Direct", 0.0), "", direct, "Alpha")
    output(direct, "", MP.MP_BASE_COLOR)
    output(node(material, unreal.MaterialExpressionConstant, r=0.4), "", MP.MP_ROUGHNESS)
    material = close_material(material)
    slots = {}
    for name, (mi_name, columns, rows, ink, paper) in NAME_ATLASES.items():
        if atlases[name] is None:
            continue
        if ink is None:
            mi = instance(mi_name, material, {"Columns": columns, "Rows": rows, "Packed": 1.0, "Direct": 1.0}, {})
        else:
            mi = instance(mi_name, material, {"Columns": columns, "Rows": rows}, {"Ink": ink, "Paper": paper})
        MEL.set_material_instance_texture_parameter_value(mi, "Names", atlases[name])
        MEL.update_material_instance(mi)
        EAL.save_loaded_asset(mi)
        slots[mi_name.replace("MI_Kit_", "")] = mi
        if mi_name == "MI_Kit_SignFace":
            slots["SignRear"] = mi
    return slots


def build_instances():
    surface = build_surface()
    lens = build_lens()
    faces = import_faces()
    screen = build_screen(next(iter(faces.values()))) if faces else None
    by_slot = {}
    for slot, (colour, rough, metal, spec, grain) in SURFACES.items():
        by_slot[slot] = instance(f"MI_Kit_{slot}", surface, {"Roughness": rough, "Metallic": metal, "Specular": spec, "Grain": grain},
                                 {"Colour": colour})
    by_slot.update(build_names())
    glass = build_glass()
    for slot, (colour, opacity) in GLASS.items():
        by_slot[slot] = instance(f"MI_Kit_{slot}", glass, {"Opacity": opacity}, {"Colour": colour})
    for slot, (colour, glow, bit) in LENSES.items():
        by_slot[slot] = instance(f"MI_Kit_{slot}", lens, {"LampBit": bit}, {"LensColour": colour, "GlowColour": glow})
    for slot, (colour, glow, day, night) in SCREENS.items():
        if slot in faces and screen is not None:
            mi = instance(f"MI_Kit_{slot}", screen, {"DayGlow": day, "NightGlow": night}, {"GlowColour": FACE_GLOW.get(slot, (1.0, 1.0, 1.0))})
            MEL.set_material_instance_texture_parameter_value(mi, "Face", faces[slot])
            MEL.update_material_instance(mi)
            EAL.save_loaded_asset(mi)
            by_slot[slot] = mi
            continue
        by_slot[slot] = instance(f"MI_Kit_{slot}", lens, {"LampBit": 1.0, "Force": 1.0, "DayGlow": day, "NightGlow": night},
                                 {"LensColour": tuple(c / 2.5 for c in colour), "GlowColour": glow})
    names = sorted(by_slot)
    for a in names:
        for b in names:
            if a != b and b.startswith(a):
                raise RuntimeError(f"Slot names {a} and {b} share a prefix: the slots could not be told apart")
    return by_slot


# --------------------------------------------------------------------------- meshes

def import_mesh(source, by_slot):
    name = os.path.splitext(os.path.basename(source))[0]
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", source)
    task.set_editor_property("destination_path", KIT_DIR)
    task.set_editor_property("destination_name", name)
    task.set_editor_property("automated", True)
    task.set_editor_property("replace_existing", True)
    task.set_editor_property("save", True)
    ASSET_TOOLS.import_asset_tasks([task])
    mesh = unreal.load_asset(f"{KIT_DIR}/{name}")
    if not isinstance(mesh, unreal.StaticMesh):
        raise RuntimeError(f"Import of {source} did not produce a static mesh")
    # no generated lightmap UVs: the kit has its own UVs and the game no baked light
    # (the editor subsystem is None in a commandlet: the library does the same)
    build = unreal.EditorStaticMeshLibrary.get_lod_build_settings(mesh, 0)
    if build.get_editor_property("generate_lightmap_u_vs"):
        build.set_editor_property("generate_lightmap_u_vs", False)
        unreal.EditorStaticMeshLibrary.set_lod_build_settings(mesh, 0, build)
    try:
        mesh.set_editor_property("light_map_coordinate_index", 0)       # there is no second UV channel
    except Exception as error:  # noqa: BLE001
        unreal.log_warning(f"import-street-kit: {name}: could not set the lightmap UV channel: {error}")
    # no collision: nothing walks into street furniture, and thousands of bodies would cost
    unreal.EditorStaticMeshLibrary.remove_collisions(mesh)
    try:
        body = mesh.get_editor_property("body_setup")
        if body is not None:
            body.set_editor_property("collision_trace_flag", unreal.CollisionTraceFlag.CTF_USE_SIMPLE_AS_COMPLEX)
    except Exception as error:  # noqa: BLE001
        unreal.log_warning(f"import-street-kit: {name}: could not turn off complex collision: {error}")
    settings = mesh.get_editor_property("nanite_settings")
    settings.set_editor_property("enabled", False)
    mesh.modify()
    mesh.set_editor_property("nanite_settings", settings)   # the property change rebuilds the mesh
    slots = [str(slot.get_editor_property("material_slot_name")) for slot in mesh.get_editor_property("static_materials")]
    for index, slot_name in enumerate(slots):
        match = next((key for key in by_slot if slot_name.startswith(key)), None)
        if match is None:
            raise RuntimeError(f"{name}: no material for slot {slot_name}")
        mesh.set_material(index, by_slot[match])
    EAL.save_loaded_asset(mesh)
    box = mesh.get_bounding_box()
    unreal.log(f"import-street-kit: {name}: slots {slots}, x {box.min.x:.0f}..{box.max.x:.0f}, "
               f"y {box.min.y:.0f}..{box.max.y:.0f}, z {box.min.z:.0f}..{box.max.z:.0f} cm")
    return slots


def main():
    sources = sorted(glob.glob(os.path.join(SOURCE_DIR, "SM_Kit_*.fbx")))
    if not sources:
        raise RuntimeError(f"No SM_Kit_*.fbx in {SOURCE_DIR} - run Tools/build-street-kit.py first")
    by_slot = build_instances()
    slot_names = set()
    for source in sources:
        slot_names.update(import_mesh(source, by_slot))
    # plain materials the importer made for the slot names
    for asset_path in EAL.list_assets(KIT_DIR, recursive=False, include_folder=False):
        asset_name = asset_path.split("/")[-1].split(".")[0]
        if asset_name in slot_names or asset_name in by_slot:
            EAL.delete_asset(asset_path.split(".")[0])
    unreal.log(f"import-street-kit: done, {len(sources)} meshes in {KIT_DIR}")


try:
    main()
except Exception:  # noqa: BLE001
    unreal.log_error("import-street-kit failed:\n" + traceback.format_exc())
    raise
