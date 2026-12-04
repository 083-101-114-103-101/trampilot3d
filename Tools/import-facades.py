# Builds the facade materials and imports the facade parts built by Tools/build-facade-kit.py into /Game/Facade.
#
#   UnrealEditor-Cmd.exe C:\Dev\Trampilot\Trampilot.uproject -run=pythonscript -script=C:\Dev\Trampilot\Tools\import-facades.py
#
# Run Tools/setup-graphics.py once before (it imports the plaster and concrete textures used here).
#
# Wall materials (/Game/Materials/M_Wall_*): the clean surfaces of the building shells. The colour of each
# building comes with the mesh as vertex colour (see Tools/zurich/build_facades.py); the fine detail repeats
# along the wall in world space, so it is equally sharp on every building.
# Part materials (/Game/Facade/M_Facade*): frames and trims take their colour from the instance, glass shows
# small differences from window to window (curtains, blinds) and can light up at night.
# Per-instance data: 0-2 primary colour, 3 random number, 4-6 secondary colour, 7 kind of glass.
import os
import traceback

import unreal

PROJECT_DIR = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
SOURCE_DIR = os.path.join(PROJECT_DIR, "RawData", "facade")
FACADE_DIR = "/Game/Facade"
MAT_DIR = "/Game/Materials"
TEX_DIR = "/Game/Textures"
PARTS = ("SM_Window_Classic", "SM_Window_Plain", "SM_Curtain_Panel", "SM_Shopfront", "SM_Door", "SM_Band", "SM_Cornice",
         "SM_Shutters", "SM_Balcony", "SM_Awning", "SM_Window_Arched", "SM_Window_Deep", "SM_Oculus", "SM_Plinth")

ASSET_TOOLS = unreal.AssetToolsHelpers.get_asset_tools()
MEL = unreal.MaterialEditingLibrary
SET_USAGE = getattr(MEL, "set_base_material_usage", None) or MEL.set_material_usage   # renamed in UE 5.8
EAL = unreal.EditorAssetLibrary
MP = unreal.MaterialProperty
CMOT = unreal.CustomMaterialOutputType


# --------------------------------------------------------------------------- material helpers

def open_material(folder, name):
    path = f"{folder}/{name}"
    if EAL.does_asset_exist(path):
        material = unreal.load_asset(path)
        MEL.delete_all_material_expressions(material)
    else:
        material = ASSET_TOOLS.create_asset(name, folder, unreal.Material, unreal.MaterialFactoryNew())
    if material is None:
        raise RuntimeError(f"Could not create material {path}")
    return material


def close_material(material, instanced):
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_NANITE)
    if instanced:
        SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    unreal.log(f"import-facades: built {material.get_name()}")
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


def constant(material, value):
    return node(material, unreal.MaterialExpressionConstant, r=value)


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


def weather_parameter(material, name, default):
    """A value ATrampilotWeather sets at run time. Adds the parameter to MPC_Weather if it is new."""
    collection = unreal.load_asset(f"{MAT_DIR}/MPC_Weather")
    if collection is None:
        raise RuntimeError("MPC_Weather is missing - run Tools/setup-graphics.py first")
    parameters = list(collection.get_editor_property("scalar_parameters"))
    if not any(str(p.get_editor_property("parameter_name")) == name for p in parameters):
        parameter = unreal.CollectionScalarParameter()
        parameter.set_editor_property("parameter_name", name)
        parameter.set_editor_property("default_value", default)
        parameters.append(parameter)
        collection.set_editor_property("scalar_parameters", parameters)
        EAL.save_loaded_asset(collection)
    expression = node(material, unreal.MaterialExpressionCollectionParameter)
    expression.set_editor_property("collection", collection)
    expression.set_editor_property("parameter_name", name)
    return expression


def wet(material, colour, colour_output, roughness, roughness_output, darkest=0.72, shiniest=0.3):
    """Rain makes surfaces darker and shinier. Returns (colour, roughness) expressions."""
    code = "Rough = R * lerp(1.0, Shine, W);\nreturn C * lerp(1.0, Dark, W);"
    expression = custom(material, code, CMOT.CMOT_FLOAT3, ["C", "R", "W", "Dark", "Shine"], [("Rough", CMOT.CMOT_FLOAT1)])
    link(colour, colour_output, expression, "C")
    link(roughness, roughness_output, expression, "R")
    link(weather_parameter(material, "Wetness", 0.0), "", expression, "W")
    link(constant(material, darkest), "", expression, "Dark")
    link(constant(material, shiniest), "", expression, "Shine")
    return expression


# --------------------------------------------------------------------------- wall materials

WALL_UV_CODE = """
// metres along the wall and metres up, from the position and the direction the wall faces; on a level surface
// (the underside of a canopy, a bridge deck or a vault) metres east and north instead, else it streaks
if (abs(N.z) > 0.7)
{
    return P.xy * 0.01;
}
float3 t = normalize(cross(float3(0.0, 0.0, 1.0), N) + float3(1e-4, 0.0, 0.0));
return float2(dot(P, t), P.z) * 0.01;
"""

WALL_CODE = """
// Tint: the building's colour as sRGB vertex colour. Detail / Mean: the surface texture and its average.
float3 tint = pow(max(Tint, 0.0), 2.2);
float d = dot(Detail, float3(0.3, 0.59, 0.11)) / max(dot(Mean, float3(0.3, 0.59, 0.11)), 0.02);
float3 col = tint * lerp(1.0, d, Strength);
if (Brick > 0.5)
{
    // Brick 1: bricks of 26 x 7.7 cm in stretcher bond; Brick 2: large clay facing tiles of 40 x 25 cm stacked;
    // Brick 3: masonry of squared stone blocks about 60 x 32 cm in courses (the railway viaducts)
    float stone = step(2.5, Brick);
    float tile = step(1.5, Brick) * (1.0 - stone);
    float2 b = M / lerp(lerp(float2(0.26, 0.077), float2(0.40, 0.25), tile), float2(0.62, 0.33), stone);
    b.x += (0.5 * (1.0 - tile) + 0.23 * stone) * fmod(floor(b.y), 2.0);
    float2 cell = floor(b);
    float2 f = b - cell;
    float h = frac(sin(dot(cell, float2(12.9898, 78.233))) * 43758.5453);
    float joint = saturate(step(f.x, lerp(lerp(0.04, 0.02, tile), 0.035, stone)) + step(f.y, lerp(lerp(0.13, 0.035, tile), 0.06, stone)));
    float h2 = frac(sin(dot(cell, float2(39.3468, 11.135))) * 24634.6345);
    float3 face = col * lerp(lerp(lerp(0.72, 0.88, tile), lerp(1.22, 1.10, tile), h), lerp(0.70, 1.18, h) * lerp(float3(1.0, 1.0, 1.0), float3(1.04, 1.0, 0.92), h2), stone);
    // a squared stone is a little domed: lighter in the middle, darker at its edges
    face *= lerp(1.0, 0.86 + 0.14 * saturate(min(min(f.x, 1.0 - f.x) * 6.0, min(f.y, 1.0 - f.y) * 4.0)), stone);
    float3 bricks = lerp(face, lerp(lerp(float3(0.30, 0.29, 0.27), col * 0.55, tile), col * 0.62, stone), joint);
    float fw = max(fwidth(b.x), fwidth(b.y));    // too small to see: fade to the average
    col = lerp(bricks, col * 0.93, saturate((fw - 0.3) * 2.5));
}
// large soft patches and faint vertical streaks: no wall is one flat colour
col *= lerp(0.91, 1.05, Macro) * lerp(0.95, 1.03, Streak);
// Height: metres above the street / 25.5 (vertex alpha). Splash water and dirt darken the first half metre,
// and the wall stays a touch darker up to the first floor.
float h = Height * 25.5;
col *= lerp(0.74, 1.0, saturate(h / 0.6 + (Streak - 0.5) * 0.5)) * lerp(0.94, 1.0, saturate(h / 3.5));
return col;
"""


def build_wall(name, texture_set, tile_m, strength, brick=False, roughness_scale=1.0, flat_normal=0.4, tiles=False, stones=False):
    material = open_material(MAT_DIR, name)
    position = node(material, unreal.MaterialExpressionWorldPosition)
    normal_ws = node(material, unreal.MaterialExpressionVertexNormalWS)
    metres = custom(material, WALL_UV_CODE, CMOT.CMOT_FLOAT2, ["P", "N"])
    link(position, "", metres, "P")
    link(normal_ws, "", metres, "N")

    def scaled(divisor_u, divisor_v):
        expression = custom(material, f"return M / float2({divisor_u}, {divisor_v});", CMOT.CMOT_FLOAT2, ["M"])
        link(metres, "", expression, "M")
        return expression

    uv = scaled(tile_m, tile_m)
    textures = {suffix: unreal.load_asset(f"{TEX_DIR}/T_{texture_set}_{suffix}") for suffix in ("Color", "Normal", "Roughness")}
    if any(t is None for t in textures.values()):
        raise RuntimeError(f"Textures of {texture_set} are missing - run Tools/setup-graphics.py first")
    detail = node(material, unreal.MaterialExpressionTextureSample, texture=textures["Color"])
    link(uv, "", detail, "UVs")
    mean = node(material, unreal.MaterialExpressionTextureSample, texture=textures["Color"],
                mip_value_mode=unreal.TextureMipValueMode.TMVM_MIP_LEVEL, const_mip_value=9)
    link(uv, "", mean, "UVs")
    noise_texture = unreal.load_asset("/Engine/EngineMaterials/Good64x64TilingNoiseHighFreq")
    # The noise texture has 64 texels a side: one texel becomes a soft patch about 3 m wide, or a streak about
    # 1.2 m wide and 12 m tall. Anything finer reads as planks.
    macro = node(material, unreal.MaterialExpressionTextureSample, texture=noise_texture)
    link(scaled(190.0, 190.0), "", macro, "UVs")
    streak = node(material, unreal.MaterialExpressionTextureSample, texture=noise_texture)
    link(scaled(77.0, 770.0), "", streak, "UVs")
    vertex_colour = node(material, unreal.MaterialExpressionVertexColor)

    colour = custom(material, WALL_CODE, CMOT.CMOT_FLOAT3,
                    ["Tint", "Detail", "Mean", "Macro", "Streak", "M", "Strength", "Brick", "Height"])
    link(vertex_colour, "", colour, "Tint")
    link(vertex_colour, "A", colour, "Height")
    link(detail, "", colour, "Detail")
    link(mean, "", colour, "Mean")
    link(macro, "R", colour, "Macro")
    link(streak, "R", colour, "Streak")
    link(metres, "", colour, "M")
    link(constant(material, strength), "", colour, "Strength")
    link(constant(material, 3.0 if stones else 2.0 if tiles else 1.0 if brick else 0.0), "", colour, "Brick")

    rough_texture = node(material, unreal.MaterialExpressionTextureSample, texture=textures["Roughness"])
    link(uv, "", rough_texture, "UVs")
    rough = custom(material, "return saturate(R * Scale);", CMOT.CMOT_FLOAT1, ["R", "Scale"])
    link(rough_texture, "R", rough, "R")
    link(constant(material, roughness_scale), "", rough, "Scale")
    wetted = wet(material, colour, "", rough, "")

    normal_texture = node(material, unreal.MaterialExpressionTextureSample, texture=textures["Normal"])
    link(uv, "", normal_texture, "UVs")
    normal = custom(material, "return normalize(lerp(N, float3(0.0, 0.0, 1.0), Flat));", CMOT.CMOT_FLOAT3, ["N", "Flat"])
    link(normal_texture, "", normal, "N")
    link(constant(material, flat_normal), "", normal, "Flat")

    output(wetted, "return", MP.MP_BASE_COLOR)
    output(wetted, "Rough", MP.MP_ROUGHNESS)
    output(normal, "", MP.MP_NORMAL)
    output(constant(material, 0.35), "", MP.MP_SPECULAR)
    return close_material(material, False)


def build_wall_panel():
    """Smooth metal or glass cladding behind a curtain wall."""
    material = open_material(MAT_DIR, "M_Wall_Panel")
    vertex_colour = node(material, unreal.MaterialExpressionVertexColor)
    colour = custom(material, "return pow(max(Tint, 0.0), 2.2) * 0.8;", CMOT.CMOT_FLOAT3, ["Tint"])
    link(vertex_colour, "", colour, "Tint")
    wetted = wet(material, colour, "", constant(material, 0.35), "")
    output(wetted, "return", MP.MP_BASE_COLOR)
    output(wetted, "Rough", MP.MP_ROUGHNESS)
    output(constant(material, 0.5), "", MP.MP_METALLIC)
    return close_material(material, False)


# --------------------------------------------------------------------------- part materials

def instance_colour(material, index):
    return node(material, unreal.MaterialExpressionPerInstanceCustomData3Vector, data_index=index,
                const_default_value=unreal.LinearColor(0.5, 0.5, 0.5, 1.0))


def instance_value(material, index, default=0.0):
    return node(material, unreal.MaterialExpressionPerInstanceCustomData, data_index=index, const_default_value=default)


def build_part_colour(name, index, roughness):
    material = open_material(FACADE_DIR, name)
    wetted = wet(material, instance_colour(material, index), "", constant(material, roughness), "", darkest=0.8, shiniest=0.45)
    output(wetted, "return", MP.MP_BASE_COLOR)
    output(wetted, "Rough", MP.MP_ROUGHNESS)
    return close_material(material, True)


GLASS_CODE = """
// UV runs 0..1 across the pane (y = 0 at the bottom). Rand differs from window to window.
// Kind: 0 house window, 1 shop window, 2 curtain wall (tinted). Night: 0 by day, 1 when lights are on.
float r1 = frac(Rand * 7.13 + 0.17);
float r2 = frac(Rand * 23.71 + 0.61);
float r3 = frac(Rand * 57.37 + 0.33);
float3 glass = lerp(float3(0.012, 0.016, 0.02), float3(0.04, 0.048, 0.055), r1);
float rough = 0.04 + 0.05 * r2;
float3 glow = float3(0.0, 0.0, 0.0);
float lit = 0.0;
// A room behind the pane (interior mapping): a ray from the eye through this point of the glass into a box
// 4 m wide, 4 m deep and 2.5 m high whose floor is 0.9 m below the sill; walls, floor and ceiling in colours
// that differ from flat to flat. Metres: the pane is taken as 1.2 x 1.5 m.
float3 room = float3(0.0, 0.0, 0.0);
{
    // T: the direction to the eye in the pane's own frame (x along the pane, y up it, z out of it)
    float3 tv = normalize(T);
    float3 dir = float3(-tv.x, -tv.y, max(tv.z, 0.02));
    float3 o = float3((UV.x - 0.5) * 1.2, (1.0 - UV.y) * 1.5, 0.0);     // V runs down the pane
    float tb = 4.0 / dir.z;
    float tx = ((dir.x > 0.0 ? 2.0 : -2.0) - o.x) / dir.x;
    float ty = ((dir.y > 0.0 ? 1.7 : -0.5) - o.y) / dir.y;
    float t = min(tb, min(tx, ty));
    float3 hit = o + dir * t;
    float3 wallc = lerp(float3(0.55, 0.52, 0.46), float3(0.42, 0.45, 0.47), r2) * lerp(0.7, 1.0, r1);
    float3 c = wallc;                                              // back wall
    if (t == tx) c = wallc * 0.8;                                  // side walls
    if (t == ty) c = dir.y > 0.0 ? float3(0.85, 0.84, 0.80) : lerp(float3(0.09, 0.055, 0.03), float3(0.13, 0.12, 0.11), r3);
    c *= lerp(1.0, 0.55, saturate(hit.z / 4.0));                   // darker deeper in
    // a picture or a cupboard on the back wall now and then
    if (t == tb && abs(hit.x - (r3 - 0.5) * 2.0) < 0.5 && hit.y > 0.1 && hit.y < 1.2) c *= lerp(0.45, 1.3, r1);
    room = c;
}
float through = 1.0;     // how much of the room's light gets out through curtains and blinds
if (Kind > 1.5)
{
    glass = Tint * lerp(0.7, 1.3, r1);
    if (r2 > 0.82 && (1.0 - UV.y) < 0.25 + 0.5 * r3)
    {
        glass = float3(0.45, 0.45, 0.43) * (0.85 + 0.15 * step(0.5, frac(UV.y * 40.0)));
        rough = 0.6;
        through = 0.3;
    }
    // offices: ceiling lights in rows, a third of the floors still at work
    lit = step(0.66, r3);
    glow = float3(0.95, 0.93, 0.85) * 2.2 * lerp(0.5, 1.0, saturate(UV.y * 1.4));
}
else if (Kind > 0.5)
{
    // shop window: the shop behind it, its own box 6 m wide and 6 m deep with the floor 0.4 m below the pane:
    // shelves of goods along the walls, light panels in the ceiling, a pale floor. What kind of shop it is
    // comes from Rand: a dense grocery, a sparse boutique with white walls, or a café in warm wood.
    float3 tv = normalize(T);
    float3 dir = float3(-tv.x, tv.y, max(tv.z, 0.02));              // the shop part's tangent frame runs the other way up
    float3 o = float3((UV.x - 0.5) * 2.6, (1.0 - UV.y) * 2.3, 0.0);
    float tb = 6.0 / dir.z;
    float tx = ((dir.x > 0.0 ? 3.0 : -3.0) - o.x) / dir.x;
    float ty = ((dir.y > 0.0 ? 2.9 : -0.4) - o.y) / dir.y;
    float t = min(tb, min(tx, ty));
    float3 hit = o + dir * t;
    // what is behind the glass, by chance: grocery, boutique, café, office or restaurant
    float kind = r2;
    bool grocery = kind < 0.25, boutique = kind >= 0.25 && kind < 0.43, cafe = kind >= 0.43 && kind < 0.62;
    bool office = kind >= 0.62 && kind < 0.84, restaurant = kind >= 0.84;
    float3 wallc = grocery ? float3(0.50, 0.50, 0.48) : boutique ? float3(0.58, 0.57, 0.55) : cafe ? float3(0.30, 0.18, 0.10)
                 : office ? float3(0.55, 0.56, 0.56) : float3(0.28, 0.10, 0.07);
    float3 c = wallc;
    float emit = 0.0;
    if (t == ty && dir.y > 0.0)
    {
        c = float3(0.55, 0.55, 0.53);
        if (restaurant)
        {
            // warm pendant lamps over the tables
            float2 g = frac(hit.xz / float2(1.6, 1.8) + r1) - 0.5;
            emit = smoothstep(0.12, 0.05, length(g)) * 5.0;
            c = float3(0.25, 0.14, 0.08);
        }
        else
        {
            // light panels in rows
            float2 g = frac(hit.xz / float2(1.5, 1.6) + r1);
            emit = step(abs(g.x - 0.5), 0.18) * step(abs(g.y - 0.5), 0.10) * 6.0;
        }
    }
    else if (t == ty)
    {
        float2 g = frac(hit.xz / 0.6);
        c = lerp(float3(0.55, 0.54, 0.50), float3(0.42, 0.41, 0.38), step(0.5, frac(floor(hit.x / 0.6) * 0.5 + floor(hit.z / 0.6) * 0.5)));
        if (cafe || restaurant) c = float3(0.22, 0.14, 0.08) * (0.85 + 0.15 * step(0.5, g.x));
        if (office) c = float3(0.20, 0.21, 0.22);                              // carpet
    }
    else
    {
        float along = t == tb ? hit.x : hit.z;
        float h = hit.y + 0.4;                         // height above the floor
        if (office)
        {
            // desks along the walls with screens on them, a pin board above
            float bay = frac(along / 1.6 + r3);
            if (h > 0.70 && h < 0.76) c = float3(0.62, 0.60, 0.56);
            else if (h > 0.80 && h < 1.18 && abs(bay - 0.5) < 0.17) c = float3(0.03, 0.035, 0.04);
            else if (h < 0.70 && abs(bay - 0.5) < 0.30) c = wallc * 0.5;
            else if (h > 1.45 && h < 2.0 && abs(bay - 0.5) < 0.35) c = lerp(float3(0.70, 0.66, 0.55), float3(0.45, 0.52, 0.60), frac(floor(along / 1.6) * 0.61));
        }
        else if (restaurant)
        {
            // panelled lower wall, a picture now and then, a bench along the wall
            float bay = frac(along / 2.2 + r3);
            if (h < 1.0) c = float3(0.18, 0.10, 0.06) * (0.85 + 0.15 * step(0.5, frac(along / 0.5)));
            if (h > 0.40 && h < 0.48) c = float3(0.35, 0.07, 0.05);
            if (h > 1.35 && h < 1.95 && abs(bay - 0.5) < 0.2) c = lerp(float3(0.55, 0.45, 0.30), float3(0.25, 0.32, 0.30), frac(floor(along / 2.2) * 0.73));
        }
        else if (h > 0.15 && h < 2.1)
        {
            // shelves from knee to head height, goods on them
            float density = grocery ? 1.0 : (boutique ? 0.35 : 0.6);
            float shelf = frac(h / 0.42);
            float row = floor(h / 0.42);
            float seg = floor(along / lerp(0.10, 0.28, frac(row * 0.37 + r3)) + row * 3.1);
            float hs = frac(sin(seg * 12.9898 + row * 78.233 + Rand * 37.0) * 43758.5453);
            float3 goods = pow(frac(float3(hs * 3.1, hs * 5.7, hs * 9.3)), 1.8) * float3(0.75, 0.6, 0.5) + 0.03;   // packaging colours
            goods = lerp(goods, float3(0.30, 0.29, 0.27), 0.55) * lerp(0.7, 1.0, frac(hs * 17.0));   // packaging is rarely pure colour
            if (cafe) goods = lerp(float3(0.35, 0.25, 0.15), float3(0.8, 0.75, 0.65), hs);   // cups and jars
            float filled = step(hs, density) * step(0.12, shelf) * step(shelf, 0.12 + 0.75 * (0.6 + 0.4 * hs));
            c = lerp(wallc * 0.75, goods, filled);
            c = shelf < 0.08 ? float3(0.6, 0.6, 0.58) : c;                     // the shelf board
        }
    }
    if ((cafe || restaurant) && t != ty)
    {
        // tables standing in the room: seen as a dark band at table height where the ray passes over them
        float yt = 0.75 - 0.4;                         // table top in the box's frame
        float tt = (yt - o.y) / dir.y;
        if (tt > 0.0 && tt < t)
        {
            float3 p = o + dir * tt;
            float2 cell = frac(float2(p.x / 1.5 + r1, p.z / 1.7)) - 0.5;
            if (length(cell) < 0.28 && p.z > 0.6) { c = float3(0.30, 0.20, 0.12); t = tt; hit = p; }
        }
    }
    c *= lerp(1.0, 0.6, saturate(hit.z / 6.0));
    glass = glass + c * 0.22;
    // shops are lit by day too: their light shows through the glass, dimmer than at night
    lit = step(0.15, r3);
    glow = c * (0.12 + emit * 0.25) * lerp(float3(1.0, 0.92, 0.80), float3(0.95, 0.97, 1.0), r1);
    room = float3(1.0, 1.0, 1.0);
    Night = max(Night, 0.35);
}
else
{
    glass = glass + room * 0.30;
    float side = abs(UV.x - 0.5) * 2.0;
    if (r2 > 0.45 && side > 0.5 + 0.3 * r3)
    {
        // curtains drawn to the sides
        float folds = 0.8 + 0.2 * sin(UV.x * 70.0);
        glass = lerp(glass, float3(0.42, 0.41, 0.37) * folds, 0.8);
        rough = 0.75;
        through = 0.45 * folds;
    }
    else if (r2 < 0.2)
    {
        // net curtain over the whole window
        glass = lerp(glass, float3(0.33, 0.33, 0.31), 0.55);
        rough = 0.5;
        through = 0.7;
    }
    if (r1 > 0.68 && (1.0 - UV.y) < r3 * 0.75)
    {
        // roller blind part of the way down
        float slats = 0.82 + 0.18 * step(0.5, frac(UV.y * 26.0));
        glass = float3(0.47, 0.47, 0.45) * slats;
        rough = 0.65;
        through = 0.12 * slats;
    }
    // flats: every third or fourth window is lit, warm, brightest near the ceiling lamp
    lit = step(0.70, r3);
    glow = lerp(float3(1.0, 0.70, 0.40), float3(1.0, 0.86, 0.66), r1) * 3.0
         * lerp(0.4, 1.0, saturate(UV.y * 1.5)) * (0.8 + 0.2 * sin(UV.x * 4.0 + r2 * 6.28));
}
glass *= lerp(0.55, 1.0, saturate((1.0 - UV.y) * 7.0));   // shade under the lintel
// Seen at a grazing angle, glass turns into a mirror (Fresnel): the room behind fades out and the reflection of
// the sky and the street takes over; the engine's reflections do that part once the colour behind goes dark
// and the surface is smooth. Seen head on, the room shows.
float facing = saturate(abs(normalize(T).z));
float grazing = pow(1.0 - facing, 3.0);
glass = lerp(glass, glass * 0.25, grazing);
rough = lerp(rough, 0.02, grazing);
Spec = lerp(0.5, 1.0, grazing);
Rough = rough;
Glow = glow * room * 1.7 * through * lit * Night * lerp(1.0, 0.45, grazing);
return glass;
"""


def build_glass():
    material = open_material(FACADE_DIR, "M_FacadeGlass")
    uv = node(material, unreal.MaterialExpressionTextureCoordinate, coordinate_index=0)
    glass = custom(material, GLASS_CODE, CMOT.CMOT_FLOAT3, ["UV", "Rand", "Tint", "Kind", "Night", "T"],
                   [("Rough", CMOT.CMOT_FLOAT1), ("Glow", CMOT.CMOT_FLOAT3), ("Spec", CMOT.CMOT_FLOAT1)])
    link(uv, "", glass, "UV")
    to_tangent = node(material, unreal.MaterialExpressionTransform, transform_source_type=unreal.MaterialVectorCoordTransformSource.TRANSFORMSOURCE_WORLD,
                      transform_type=unreal.MaterialVectorCoordTransform.TRANSFORM_TANGENT)
    link(node(material, unreal.MaterialExpressionCameraVectorWS), "", to_tangent, "")
    link(to_tangent, "", glass, "T")
    link(instance_value(material, 3, 0.37), "", glass, "Rand")
    link(instance_colour(material, 4), "", glass, "Tint")
    link(instance_value(material, 7, 0.0), "", glass, "Kind")
    link(weather_parameter(material, "WindowLight", 0.0), "", glass, "Night")
    names = [str(n) for n in MEL.get_material_expression_output_names(glass)]
    if "Rough" not in names or "Glow" not in names:
        raise RuntimeError(f"Glass node outputs are {names}; expected Rough and Glow")
    output(glass, "return", MP.MP_BASE_COLOR)
    output(glass, "Rough", MP.MP_ROUGHNESS)
    output(glass, "Glow", MP.MP_EMISSIVE_COLOR)
    output(glass, "Spec", MP.MP_SPECULAR)    # 4 % head-on as real glass, rising to a mirror at a grazing angle
    return close_material(material, True)


# --------------------------------------------------------------------------- parts

def import_part(name, materials):
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", os.path.join(SOURCE_DIR, name + ".fbx"))
    task.set_editor_property("destination_path", FACADE_DIR)
    task.set_editor_property("destination_name", name)
    task.set_editor_property("automated", True)
    task.set_editor_property("replace_existing", True)
    task.set_editor_property("save", True)
    ASSET_TOOLS.import_asset_tasks([task])
    mesh = unreal.load_asset(f"{FACADE_DIR}/{name}")
    if not isinstance(mesh, unreal.StaticMesh):
        raise RuntimeError(f"Import of {name} did not produce a static mesh")
    settings = mesh.get_editor_property("nanite_settings")
    settings.set_editor_property("enabled", True)
    mesh.modify()
    mesh.set_editor_property("nanite_settings", settings)
    for index, slot in enumerate(mesh.get_editor_property("static_materials")):
        slot_name = str(slot.get_editor_property("material_slot_name"))
        match = next((key for key in materials if slot_name.startswith(key)), None)
        if match:
            mesh.set_material(index, materials[match])
    EAL.save_loaded_asset(mesh)
    box = mesh.get_bounding_box()
    unreal.log(f"import-facades: {name}: x {box.min.x:.0f}..{box.max.x:.0f}, y {box.min.y:.0f}..{box.max.y:.0f}, "
               f"z {box.min.z:.0f}..{box.max.z:.0f} cm")


def main():
    build_wall("M_Wall_Plaster", "PaintedPlaster017", 2.4, 0.55)
    build_wall("M_Wall_Brick", "PaintedPlaster017", 1.6, 0.35, brick=True)
    build_wall("M_Wall_Concrete", "Concrete034", 3.0, 0.7, roughness_scale=0.95, flat_normal=0.2)
    build_wall("M_Wall_Tile", "PaintedPlaster017", 1.6, 0.25, tiles=True, roughness_scale=0.7)
    build_wall("M_Wall_Stone", "Concrete034", 2.0, 0.6, stones=True, flat_normal=0.15)
    build_wall_panel()
    materials = {"Frame": build_part_colour("M_FacadeFrame", 0, 0.5),
                 "Trim": build_part_colour("M_FacadeTrim", 4, 0.82),
                 "Glass": build_glass()}
    if not os.path.isdir(SOURCE_DIR):
        raise RuntimeError(f"{SOURCE_DIR} is missing - run Tools/build-facade-kit.py first")
    for name in PARTS:
        import_part(name, materials)
    # plain materials the importer creates for the slot names
    for asset_path in EAL.list_assets(FACADE_DIR, recursive=True, include_folder=False):
        if asset_path.split("/")[-1].split(".")[0] in materials:
            EAL.delete_asset(asset_path.split(".")[0])
    unreal.log("import-facades: done")


try:
    main()
except Exception:  # noqa: BLE001
    unreal.log_error("import-facades failed:\n" + traceback.format_exc())
    raise
