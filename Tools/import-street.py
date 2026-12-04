# Imports the tree models built by Tools/build-trees.py into /Game/Street with leaf and bark materials.
#
#   UnrealEditor-Cmd.exe C:\Dev\Trampilot\Trampilot.uproject -run=pythonscript -script=C:\Dev\Trampilot\Tools\import-street.py
#
# Textures: CC0 sets LeafSet024 and Bark012 from ambientCG in RawData/textures (Tools/fetch-textures.ps1).
# ATrampilotRoute places one instance per tree of the city's tree register.
import os
import traceback

import unreal

PROJECT_DIR = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
RAW_TEXTURES = os.path.join(PROJECT_DIR, "RawData", "textures")
SOURCE_DIR = os.path.join(PROJECT_DIR, "RawData", "street")
STREET_DIR = "/Game/Street"

ASSET_TOOLS = unreal.AssetToolsHelpers.get_asset_tools()
MEL = unreal.MaterialEditingLibrary
SET_USAGE = getattr(MEL, "set_base_material_usage", None) or MEL.set_material_usage   # renamed in UE 5.8
EAL = unreal.EditorAssetLibrary
MP = unreal.MaterialProperty
TC = unreal.TextureCompressionSettings


def import_file(source, name):
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", source)
    task.set_editor_property("destination_path", STREET_DIR)
    task.set_editor_property("destination_name", name)
    task.set_editor_property("automated", True)
    task.set_editor_property("replace_existing", True)
    task.set_editor_property("save", True)
    ASSET_TOOLS.import_asset_tasks([task])
    return unreal.load_asset(f"{STREET_DIR}/{name}")


def texture(asset_id, suffix, resolution, srgb, compression):
    name = f"T_{asset_id}_{suffix}"
    path = f"{STREET_DIR}/{name}"
    source = os.path.join(RAW_TEXTURES, asset_id, f"{asset_id}_{resolution}-JPG_{'NormalDX' if suffix == 'Normal' else suffix}.jpg")
    if not os.path.isfile(source):
        raise RuntimeError(f"Missing {source} - run Tools/fetch-textures.ps1")
    result = unreal.load_asset(path) if EAL.does_asset_exist(path) else import_file(source, name)
    if result.get_editor_property("srgb") != srgb or result.get_editor_property("compression_settings") != compression:
        result.set_editor_property("srgb", srgb)
        result.set_editor_property("compression_settings", compression)
        EAL.save_loaded_asset(result)
    return result


def open_material(name):
    path = f"{STREET_DIR}/{name}"
    if EAL.does_asset_exist(path):
        material = unreal.load_asset(path)
        MEL.delete_all_material_expressions(material)
        return material
    return ASSET_TOOLS.create_asset(name, STREET_DIR, unreal.Material, unreal.MaterialFactoryNew())


def sample(material, asset):
    expression = MEL.create_material_expression(material, unreal.MaterialExpressionTextureSample, 0, 0)
    expression.set_editor_property("texture", asset)
    return expression


def multiply(material, a, b_value):
    constant = MEL.create_material_expression(material, unreal.MaterialExpressionConstant3Vector, 0, 0)
    constant.set_editor_property("constant", unreal.LinearColor(*b_value, 1.0))
    expression = MEL.create_material_expression(material, unreal.MaterialExpressionMultiply, 0, 0)
    MEL.connect_material_expressions(a, "", expression, "A")
    MEL.connect_material_expressions(constant, "", expression, "B")
    return expression


def season_parameter(material, name, default):
    """A value ATrampilotWeather sets from the date. Adds the parameter to MPC_Weather if it is new."""
    collection = unreal.load_asset("/Game/Materials/MPC_Weather")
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
    expression = MEL.create_material_expression(material, unreal.MaterialExpressionCollectionParameter, 0, 0)
    expression.set_editor_property("collection", collection)
    expression.set_editor_property("parameter_name", name)
    return expression


def build_leaves():
    """Masked two-sided foliage: light shines through the leaves. The season comes from MPC_Weather:
    Autumn (0 green .. 1 yellow-brown) and LeafAmount (1 full crown .. 0 bare branches)."""
    material = open_material("M_Leaves")
    material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
    material.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_TWO_SIDED_FOLIAGE)
    material.set_editor_property("two_sided", True)
    colour = sample(material, texture("LeafSet024", "Color", "1K", True, TC.TC_DEFAULT))
    opacity = sample(material, texture("LeafSet024", "Opacity", "1K", False, TC.TC_MASKS))

    def constant3(value):
        expression = MEL.create_material_expression(material, unreal.MaterialExpressionConstant3Vector, 0, 0)
        expression.set_editor_property("constant", unreal.LinearColor(*value, 1.0))
        return expression

    def blend(a, b, alpha):
        expression = MEL.create_material_expression(material, unreal.MaterialExpressionLinearInterpolate, 0, 0)
        MEL.connect_material_expressions(a, "", expression, "A")
        MEL.connect_material_expressions(b, "", expression, "B")
        MEL.connect_material_expressions(alpha, "", expression, "Alpha")
        return expression

    def times(a, b, a_output=""):
        expression = MEL.create_material_expression(material, unreal.MaterialExpressionMultiply, 0, 0)
        MEL.connect_material_expressions(a, a_output, expression, "A")
        MEL.connect_material_expressions(b, "", expression, "B")
        return expression

    autumn = season_parameter(material, "Autumn", 0.0)
    amount = season_parameter(material, "LeafAmount", 1.0)
    # the scanned leaves are spring-fresh green; the tints calm them down in summer and turn them in autumn
    base = times(colour, blend(constant3((0.22, 0.29, 0.15)), constant3((0.75, 0.42, 0.10)), autumn))
    through = times(colour, blend(constant3((0.14, 0.21, 0.06)), constant3((0.6, 0.30, 0.05)), autumn))
    # per card: its own brightness and a touch of hue, darker deep inside the crown (vertex colour, Tools/build-trees.py)
    vertex = MEL.create_material_expression(material, unreal.MaterialExpressionVertexColor, 0, 0)
    base = times(base, vertex)
    through = times(through, vertex)
    # fewer leaves: a noise over the crown decides which clusters have fallen; at 0 only the branches are left
    def custom(code, output_type, inputs):
        expression = MEL.create_material_expression(material, unreal.MaterialExpressionCustom, 0, 0)
        expression.set_editor_property("code", code)
        expression.set_editor_property("output_type", output_type)
        custom_inputs = []
        for name in inputs:
            custom_input = unreal.CustomInput()
            custom_input.set_editor_property("input_name", name)
            custom_inputs.append(custom_input)
        expression.set_editor_property("inputs", custom_inputs)
        return expression

    position = MEL.create_material_expression(material, unreal.MaterialExpressionWorldPosition, 0, 0)
    where = custom("return (P.xy + P.z * float2(0.7, 0.3)) / 260.0;", unreal.CustomMaterialOutputType.CMOT_FLOAT2, ["P"])
    MEL.connect_material_expressions(position, "", where, "P")
    noise = MEL.create_material_expression(material, unreal.MaterialExpressionTextureSample, 0, 0)
    noise.set_editor_property("texture", unreal.load_asset("/Engine/EngineMaterials/Good64x64TilingNoiseHighFreq"))
    MEL.connect_material_expressions(where, "", noise, "UVs")
    thinned = custom("return O * (N < A ? 1.0 : 0.0);", unreal.CustomMaterialOutputType.CMOT_FLOAT1, ["O", "N", "A"])
    MEL.connect_material_expressions(opacity, "R", thinned, "O")
    MEL.connect_material_expressions(noise, "R", thinned, "N")
    MEL.connect_material_expressions(amount, "", thinned, "A")
    opacity = thinned
    roughness = MEL.create_material_expression(material, unreal.MaterialExpressionConstant, 0, 0)
    roughness.set_editor_property("r", 0.55)
    MEL.connect_material_property(base, "", MP.MP_BASE_COLOR)
    MEL.connect_material_property(through, "", MP.MP_SUBSURFACE_COLOR)
    MEL.connect_material_property(opacity, "", MP.MP_OPACITY_MASK)
    MEL.connect_material_property(roughness, "", MP.MP_ROUGHNESS)
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)   # trees are instances
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_NANITE)                  # trees are Nanite (cheap shadows)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    return material


def build_bark():
    material = open_material("M_Bark")
    colour = sample(material, texture("Bark012", "Color", "1K", True, TC.TC_DEFAULT))
    normal = sample(material, texture("Bark012", "Normal", "1K", False, TC.TC_NORMALMAP))
    rough = sample(material, texture("Bark012", "Roughness", "1K", False, TC.TC_MASKS))
    # Bark in grey-olive rather than the texture's brown, with the flaking patches of a plane tree: pale
    # cream-olive where the old bark has come off, darker grey-brown where it has not (in patches a hand wide).
    tint = MEL.create_material_expression(material, unreal.MaterialExpressionCustom, -300, 0)
    tint.set_editor_property("code", """
float lum = dot(C, float3(0.3, 0.59, 0.11));
float2 cell = floor(P.xy / 9.0 + float2(P.z / 13.0, P.z / 7.0));
float h = frac(sin(dot(cell, float2(12.9898, 78.233))) * 43758.5453);
float3 dark = float3(0.30, 0.29, 0.25), pale = float3(0.55, 0.54, 0.44), olive = float3(0.36, 0.38, 0.28);
float3 patch = h < 0.45 ? dark : (h < 0.75 ? olive : pale);
return lum * 1.25 * patch;
""")
    tint.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    inputs = []
    for input_name in ("C", "P"):
        custom_input = unreal.CustomInput()
        custom_input.set_editor_property("input_name", input_name)
        inputs.append(custom_input)
    tint.set_editor_property("inputs", inputs)
    MEL.connect_material_expressions(colour, "", tint, "C")
    MEL.connect_material_expressions(MEL.create_material_expression(material, unreal.MaterialExpressionWorldPosition, -600, 100), "", tint, "P")
    MEL.connect_material_property(tint, "", MP.MP_BASE_COLOR)
    MEL.connect_material_property(normal, "", MP.MP_NORMAL)
    MEL.connect_material_property(rough, "R", MP.MP_ROUGHNESS)
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_NANITE)                  # trees are Nanite (cheap shadows)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    return material


def build_birch_bark():
    """Birch bark: chalk white with the dark horizontal lenticels and black diamond patches of Betula pendula,
    darker and rougher at the foot of the trunk."""
    material = open_material("M_BirchBark")
    node = MEL.create_material_expression(material, unreal.MaterialExpressionCustom, -400, 0)
    node.set_editor_property("code", """
float h = P.z;                                         // cm above the ground (instance local)
float2 g = float2(atan2(P.y, P.x) * 6.0, h / 3.0);
float n1 = frac(sin(dot(floor(g * float2(1.0, 1.0)), float2(12.9898, 78.233))) * 43758.5453);
float n2 = frac(sin(dot(floor(g * float2(0.4, 0.25)), float2(39.346, 11.135))) * 24634.6345);
float lenticel = step(0.86, n1) * step(abs(frac(g.y) - 0.5), 0.18);
float patch = step(0.82, n2);
float foot = 1.0 - smoothstep(30.0, 160.0, h);       // the old dark cracked bark at the bottom
float3 white = float3(0.78, 0.76, 0.72);
float3 col = lerp(white, float3(0.06, 0.055, 0.05), saturate(lenticel + patch * 0.85));
col = lerp(col, float3(0.12, 0.11, 0.10), foot * 0.8);
return col;
""")
    node.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    custom_input = unreal.CustomInput()
    custom_input.set_editor_property("input_name", "P")
    node.set_editor_property("inputs", [custom_input])
    MEL.connect_material_expressions(MEL.create_material_expression(material, unreal.MaterialExpressionLocalPosition, -700, 0), "", node, "P")
    MEL.connect_material_property(node, "", MP.MP_BASE_COLOR)
    rough = MEL.create_material_expression(material, unreal.MaterialExpressionConstant, -400, 200)
    rough.set_editor_property("r", 0.7)
    MEL.connect_material_property(rough, "", MP.MP_ROUGHNESS)
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_NANITE)                  # trees are Nanite (cheap shadows)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    return material


def build_instance_material(name, colour=None, colour_index=None, roughness=0.6, metallic=0.0, specular=0.5, glow=None, brake_glow=0.0, day_glow=0.0, snow=False, rolling=False):
    """A plain surface for instanced street models.

    colour: fixed (r, g, b), or colour_index: where the instance's colour starts in its custom data (0 or 4).
    glow: (r, g, b) the surface emits at night when the instance's custom data 7 is 1 (lights of driving cars).
    """
    material = open_material(name)

    def expression(cls, **properties):
        node = MEL.create_material_expression(material, cls, 0, 0)
        for key, value in properties.items():
            node.set_editor_property(key, value)
        return node

    if colour_index is not None:
        base = expression(unreal.MaterialExpressionPerInstanceCustomData3Vector, data_index=colour_index,
                          const_default_value=unreal.LinearColor(0.4, 0.4, 0.4, 1.0))
    else:
        base = expression(unreal.MaterialExpressionConstant3Vector, constant=unreal.LinearColor(*colour, 1.0))
    if snow:
        # snow settles on roofs, bonnets and boot lids when it snows (MPC_Weather.Snow), thicker on parked cars
        # (lamps off, custom data 7 = 0) than on those driving
        snowed = expression(unreal.MaterialExpressionCustom)
        snowed.set_editor_property("code", "float up = saturate((N.z - 0.55) * 3.0); float lie = saturate(Snow * 1.4) * lerp(1.0, 0.35, saturate(Lamps)); "
                                           "float speck = frac(sin(dot(floor(P.xy / 4.0), float2(12.9898, 78.233))) * 43758.5453); "
                                           "float3 wetc = C * lerp(1.0, 0.85, Wet); "
                                           "return lerp(wetc, float3(0.80, 0.82, 0.86) * lerp(0.9, 1.0, speck), up * lie);")
        snowed.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
        inputs = []
        for input_name in ("C", "N", "Snow", "Lamps", "P", "Wet"):
            custom_input = unreal.CustomInput()
            custom_input.set_editor_property("input_name", input_name)
            inputs.append(custom_input)
        snowed.set_editor_property("inputs", inputs)
        MEL.connect_material_expressions(base, "", snowed, "C")
        MEL.connect_material_expressions(expression(unreal.MaterialExpressionVertexNormalWS), "", snowed, "N")
        weather = expression(unreal.MaterialExpressionCollectionParameter)
        weather.set_editor_property("collection", unreal.load_asset("/Game/Materials/MPC_Weather"))
        weather.set_editor_property("parameter_name", "Snow")
        MEL.connect_material_expressions(weather, "", snowed, "Snow")
        MEL.connect_material_expressions(expression(unreal.MaterialExpressionPerInstanceCustomData, data_index=7, const_default_value=0.0), "", snowed, "Lamps")
        MEL.connect_material_expressions(expression(unreal.MaterialExpressionWorldPosition), "", snowed, "P")
        wetness = expression(unreal.MaterialExpressionCollectionParameter)
        wetness.set_editor_property("collection", unreal.load_asset("/Game/Materials/MPC_Weather"))
        wetness.set_editor_property("parameter_name", "Wetness")
        MEL.connect_material_expressions(wetness, "", snowed, "Wet")
        base = snowed
    MEL.connect_material_property(base, "", MP.MP_BASE_COLOR)
    MEL.connect_material_property(expression(unreal.MaterialExpressionConstant, r=roughness), "", MP.MP_ROUGHNESS)
    MEL.connect_material_property(expression(unreal.MaterialExpressionConstant, r=metallic), "", MP.MP_METALLIC)
    MEL.connect_material_property(expression(unreal.MaterialExpressionConstant, r=specular), "", MP.MP_SPECULAR)
    if glow:
        collection = unreal.load_asset("/Game/Materials/MPC_Weather")
        night = expression(unreal.MaterialExpressionCollectionParameter)
        night.set_editor_property("collection", collection)
        night.set_editor_property("parameter_name", "WindowLight")      # 0 by day; see ATrampilotWeather
        switched = expression(unreal.MaterialExpressionPerInstanceCustomData, data_index=7, const_default_value=0.0)
        # lit at night when the lamps are on (1), and by day too when they are brake lamps and the car brakes (2)
        strength = expression(unreal.MaterialExpressionCustom)
        strength.set_editor_property("code", f"return max(Night, {day_glow}) * saturate(Lamps) + {brake_glow} * saturate(Lamps - 1.0);")
        strength.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT1)
        inputs = []
        for input_name in ("Night", "Lamps"):
            custom_input = unreal.CustomInput()
            custom_input.set_editor_property("input_name", input_name)
            inputs.append(custom_input)
        strength.set_editor_property("inputs", inputs)
        MEL.connect_material_expressions(night, "", strength, "Night")
        MEL.connect_material_expressions(switched, "", strength, "Lamps")
        emitted = expression(unreal.MaterialExpressionMultiply)
        MEL.connect_material_expressions(expression(unreal.MaterialExpressionConstant3Vector,
                                                    constant=unreal.LinearColor(*glow, 1.0)), "", emitted, "A")
        MEL.connect_material_expressions(strength, "", emitted, "B")
        MEL.connect_material_property(emitted, "", MP.MP_EMISSIVE_COLOR)
    if rolling:
        # The rims roll: every vertex turns about its wheel's axle (second UV channel: axle x and radius in
        # metres, from Tools/build-street-life.py) by the distance the car has driven (custom data 5, metres).
        roll = expression(unreal.MaterialExpressionCustom)
        roll.set_editor_property("code", """
float r = W.y;
if (r < 0.05) return float3(0.0, 0.0, 0.0);
float a = -Odo / r;
float2 c = float2(W.x * 100.0, r * 100.0);
float2 p = float2(L.x, L.z) - c;
float cs = cos(a), sn = sin(a);
float2 q = float2(p.x * cs - p.y * sn, p.x * sn + p.y * cs);
return float3(q.x - p.x, 0.0, q.y - p.y);
""")
        roll.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
        inputs = []
        for input_name in ("W", "Odo", "L"):
            custom_input = unreal.CustomInput()
            custom_input.set_editor_property("input_name", input_name)
            inputs.append(custom_input)
        roll.set_editor_property("inputs", inputs)
        MEL.connect_material_expressions(expression(unreal.MaterialExpressionTextureCoordinate, coordinate_index=1), "", roll, "W")
        MEL.connect_material_expressions(expression(unreal.MaterialExpressionPerInstanceCustomData, data_index=5, const_default_value=0.0), "", roll, "Odo")
        MEL.connect_material_expressions(expression(unreal.MaterialExpressionLocalPosition), "", roll, "L")
        to_world = expression(unreal.MaterialExpressionTransform)
        to_world.set_editor_property("transform_source_type", unreal.MaterialVectorCoordTransformSource.TRANSFORMSOURCE_LOCAL)
        to_world.set_editor_property("transform_type", unreal.MaterialVectorCoordTransform.TRANSFORM_WORLD)
        MEL.connect_material_expressions(roll, "", to_world, "")
        MEL.connect_material_property(to_world, "", MP.MP_WORLD_POSITION_OFFSET)
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    return material


PLATE_CODE = """
// A Swiss number plate on UVs 0..1 (u left to right, v bottom to top): white, a thin black rim, the Swiss
// shield, ZH, six digits that differ from car to car (Rand), the Zurich shield.
float2 p = float2(UV.x, 1.0 - UV.y);          // Unreal turns the exported V upside down
float3 col = float3(0.80, 0.80, 0.78);
float rim = step(p.x, 0.012) + step(0.988, p.x) + step(p.y, 0.05) + step(0.95, p.y);
float ink = saturate(rim);
// 7-segment glyphs: bit 0 top, 1 upper right, 2 lower right, 3 bottom, 4 lower left, 5 upper left, 6 middle
int masks[10] = {63, 6, 91, 79, 102, 109, 125, 7, 127, 111};
float2 cells[9] = {float2(0.125, 0.075), float2(0.215, 0.075), float2(0.34, 0.08), float2(0.435, 0.08),
                   float2(0.53, 0.08), float2(0.625, 0.08), float2(0.72, 0.08), float2(0.815, 0.08), float2(0.0, 0.0)};
for (int i = 0; i < 8; i++)
{
    int m;
    if (i == 0) m = 91;                         // Z drawn like a 2
    else if (i == 1) m = 118;                   // H
    else m = masks[(int)floor(frac(Rand * pow(10.0, i - 1) * 7.31 + i * 0.137) * 10.0)];
    float2 q = (p - float2(cells[i].x - 0.035, 0.2)) / float2(0.07, 0.6);
    if (q.x < 0.0 || q.x > 1.0 || q.y < 0.0 || q.y > 1.0) continue;
    float t = 0.17;
    float hx = step(t * 0.6, q.x) * step(q.x, 1.0 - t * 0.6);
    float vy1 = step(0.5, q.y) * step(q.y, 1.0);
    float vy0 = step(0.0, q.y) * step(q.y, 0.5);
    float seg = 0.0;
    if (m & 1)  seg = max(seg, hx * step(1.0 - t, q.y));
    if (m & 8)  seg = max(seg, hx * step(q.y, t));
    if (m & 64) seg = max(seg, hx * step(abs(q.y - 0.5), t * 0.5));
    if (m & 2)  seg = max(seg, step(1.0 - t, q.x) * vy1);
    if (m & 4)  seg = max(seg, step(1.0 - t, q.x) * vy0);
    if (m & 32) seg = max(seg, step(q.x, t) * vy1);
    if (m & 16) seg = max(seg, step(q.x, t) * vy0);
    ink = max(ink, seg);
}
col = lerp(col, float3(0.02, 0.02, 0.02), ink);
// the Swiss shield (red, white cross) on the left and the Zurich shield (white over blue, diagonal) on the right
float2 s1 = (p - float2(0.035, 0.22)) / float2(0.045, 0.56);
if (s1.x > 0.0 && s1.x < 1.0 && s1.y > 0.0 && s1.y < 1.0 && s1.y > 0.25 * abs(s1.x - 0.5) * 2.0 - 0.0)
{
    float cross = max(step(abs(s1.x - 0.5), 0.1) * step(abs(s1.y - 0.55), 0.3), step(abs(s1.y - 0.55), 0.1) * step(abs(s1.x - 0.5), 0.3));
    col = lerp(float3(0.55, 0.02, 0.02), float3(0.85, 0.85, 0.85), cross);
}
float2 s2 = (p - float2(0.915, 0.22)) / float2(0.045, 0.56);
if (s2.x > 0.0 && s2.x < 1.0 && s2.y > 0.0 && s2.y < 1.0)
    col = s2.y > 1.0 - s2.x ? float3(0.85, 0.85, 0.85) : float3(0.02, 0.18, 0.55);
return col;
"""


def build_plate():
    material = open_material("M_CarPlate")
    material.set_editor_property("two_sided", True)      # a lone quad: whichever way the export turned it
    node = MEL.create_material_expression(material, unreal.MaterialExpressionCustom, -400, 0)
    node.set_editor_property("code", PLATE_CODE)
    node.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    inputs = []
    for input_name in ("UV", "Rand"):
        custom_input = unreal.CustomInput()
        custom_input.set_editor_property("input_name", input_name)
        inputs.append(custom_input)
    node.set_editor_property("inputs", inputs)
    MEL.connect_material_expressions(MEL.create_material_expression(material, unreal.MaterialExpressionTextureCoordinate, -700, 0), "", node, "UV")
    MEL.connect_material_expressions(MEL.create_material_expression(material, unreal.MaterialExpressionPerInstanceRandom, -700, 100), "", node, "Rand")
    MEL.connect_material_property(node, "", MP.MP_BASE_COLOR)
    rough = MEL.create_material_expression(material, unreal.MaterialExpressionConstant, -400, 200)
    rough.set_editor_property("r", 0.35)
    MEL.connect_material_property(rough, "", MP.MP_ROUGHNESS)
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    return material


def build_indicator():
    """Turn indicators: amber, blinking 1.5 times a second on the side the car turns to (custom data 4: -1
    left, +1 right, 0 off; the mesh's local +Y is the car's right in Unreal)."""
    material = open_material("M_CarIndicator")
    node = MEL.create_material_expression(material, unreal.MaterialExpressionCustom, -400, 0)
    node.set_editor_property("code", """
float side = L.y > 0.0 ? 1.0 : -1.0;
float on = step(0.5, abs(Turn)) * step(0.0, side * Turn) * step(0.5, frac(T * 1.5));
return float3(1.0, 0.42, 0.02) * on * 60.0;
""")
    node.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    inputs = []
    for input_name in ("L", "Turn", "T"):
        custom_input = unreal.CustomInput()
        custom_input.set_editor_property("input_name", input_name)
        inputs.append(custom_input)
    node.set_editor_property("inputs", inputs)
    MEL.connect_material_expressions(MEL.create_material_expression(material, unreal.MaterialExpressionLocalPosition, -700, 0), "", node, "L")
    turn = MEL.create_material_expression(material, unreal.MaterialExpressionPerInstanceCustomData, -700, 100)
    turn.set_editor_property("data_index", 4)
    MEL.connect_material_expressions(turn, "", node, "Turn")
    MEL.connect_material_expressions(MEL.create_material_expression(material, unreal.MaterialExpressionTime, -700, 200), "", node, "T")
    MEL.connect_material_property(node, "", MP.MP_EMISSIVE_COLOR)
    base = MEL.create_material_expression(material, unreal.MaterialExpressionConstant3Vector, -400, 200)
    base.set_editor_property("constant", unreal.LinearColor(0.45, 0.20, 0.02, 1.0))
    MEL.connect_material_property(base, "", MP.MP_BASE_COLOR)
    rough = MEL.create_material_expression(material, unreal.MaterialExpressionConstant, -400, 300)
    rough.set_editor_property("r", 0.25)
    MEL.connect_material_property(rough, "", MP.MP_ROUGHNESS)
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    return material


def build_beam():
    """Headlight on the road: added light, brightest a few metres ahead and in the middle, fading to the sides
    and into the distance; only at night and only on cars with their lamps on (custom data 7)."""
    material = open_material("M_CarBeam")
    for key, value in (("blend_mode", unreal.BlendMode.BLEND_ADDITIVE), ("shading_model", unreal.MaterialShadingModel.MSM_UNLIT),
                       ("two_sided", True)):
        material.set_editor_property(key, value)
    node = MEL.create_material_expression(material, unreal.MaterialExpressionCustom, -400, 0)
    node.set_editor_property("code", """
float along = UV.x;                                 // 0 at the bumper, 1 sixteen metres ahead
float across = abs(UV.y - 0.5) * 2.0;
float reach = smoothstep(0.0, 0.08, along) * pow(1.0 - along, 1.6);
float spread = 1.0 - smoothstep(0.35, 1.0, across);
// two lamps: a little brighter in front of each
float lobes = 0.8 + 0.2 * cos(across * 6.2832);
return float3(1.0, 0.92, 0.78) * reach * spread * lobes * Night * saturate(Lamps) * 30.0;   // WindowLight is 0.022 at night
""")
    node.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    inputs = []
    for input_name in ("UV", "Night", "Lamps"):
        custom_input = unreal.CustomInput()
        custom_input.set_editor_property("input_name", input_name)
        inputs.append(custom_input)
    node.set_editor_property("inputs", inputs)
    MEL.connect_material_expressions(MEL.create_material_expression(material, unreal.MaterialExpressionTextureCoordinate, -700, 0), "", node, "UV")
    night = MEL.create_material_expression(material, unreal.MaterialExpressionCollectionParameter, -700, 100)
    night.set_editor_property("collection", unreal.load_asset("/Game/Materials/MPC_Weather"))
    night.set_editor_property("parameter_name", "WindowLight")
    MEL.connect_material_expressions(night, "", node, "Night")
    lamps = MEL.create_material_expression(material, unreal.MaterialExpressionPerInstanceCustomData, -700, 200)
    lamps.set_editor_property("data_index", 7)
    MEL.connect_material_expressions(lamps, "", node, "Lamps")
    MEL.connect_material_property(node, "", MP.MP_EMISSIVE_COLOR)
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    return material


def import_model(name, materials, nanite):
    mesh = import_file(os.path.join(SOURCE_DIR, name + ".fbx"), name)
    if not isinstance(mesh, unreal.StaticMesh):
        raise RuntimeError(f"Import of {name} did not produce a static mesh")
    settings = mesh.get_editor_property("nanite_settings")
    settings.set_editor_property("enabled", nanite)
    mesh.modify()
    mesh.set_editor_property("nanite_settings", settings)   # the property change rebuilds the mesh
    for index, slot in enumerate(mesh.get_editor_property("static_materials")):
        slot_name = str(slot.get_editor_property("material_slot_name"))
        match = next((key for key in materials if slot_name.startswith(key)), None)
        if match:
            mesh.set_material(index, materials[match])
    EAL.save_loaded_asset(mesh)
    box = mesh.get_bounding_box()
    unreal.log(f"import-street: {name}: x {box.min.x:.0f}..{box.max.x:.0f}, y {box.min.y:.0f}..{box.max.y:.0f}, z {box.min.z:.0f}..{box.max.z:.0f}")


def import_street_life():
    """The cars (Tools/build-street-life.py), placed and moved by ATrampilotTraffic."""
    if not os.path.isfile(os.path.join(SOURCE_DIR, "SM_Car_Hatch.fbx")):
        unreal.log("import-street: no car models found - run Tools/build-street-life.py for life on the street")
        return {}
    # light levels at night are relative to MPC_Weather.WindowLight, which is small (see TrampilotWeather.cpp)
    materials = {
        "CarPaint": build_instance_material("M_CarPaint", colour_index=0, roughness=0.17, metallic=0.3, specular=0.8, snow=True),
        "CarGlass": build_instance_material("M_CarGlass", colour=(0.012, 0.016, 0.02), roughness=0.06, specular=1.0, snow=True),
        "CarDark": build_instance_material("M_CarDark", colour=(0.018, 0.018, 0.02), roughness=0.65),
        "CarLamp": build_instance_material("M_CarLamp", colour=(0.55, 0.55, 0.52), roughness=0.2, metallic=0.5, glow=(90.0, 84.0, 70.0), day_glow=0.02),
        "CarTail": build_instance_material("M_CarTail", colour=(0.22, 0.008, 0.008), roughness=0.3, glow=(40.0, 1.5, 1.0), brake_glow=0.12),
        "CarAlloy": build_instance_material("M_CarAlloy", colour=(0.42, 0.43, 0.44), roughness=0.35, metallic=0.8, rolling=True),
        "CarPlate": build_plate(),
        "CarBeam": build_beam(),
        "CarIndicator": build_indicator(),
    }
    for name in ("SM_Car_Hatch", "SM_Car_Estate", "SM_Car_Van", "SM_Car_Sedan", "SM_Car_City", "SM_Car_Suv",
                 "SM_Car_Coupe", "SM_Car_Mpv", "SM_Car_Taxi", "SM_Car_Box", "SM_Car_Micro", "SM_Car_Fastback",
                 "SM_Car_Sprinter", "SM_Car_LargeSuv", "SM_Car_Bus", "SM_Car_Refuse", "SM_Umbrella", "SM_Bicycle", "SM_Scooter", "SM_Bag", "SM_Phone"):
        import_model(name, materials, False)
        if name.startswith("SM_Car_"):
            # reduced levels of detail (Tools/car-lods.py): the city cells park thousands of these
            import importlib.util
            spec = importlib.util.spec_from_file_location("car_lods", os.path.join(os.path.dirname(os.path.abspath(__file__)), "car-lods.py"))
            car_lods = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(car_lods)
            mesh = unreal.EditorAssetLibrary.load_asset(f"{STREET_DIR}/{name}")
            car_lods.set_car_lods(mesh)
            EAL.save_loaded_asset(mesh)
    # the first, simple figures: the people now come from Tools/build-people.py and live in /Game/People
    for name in ("SM_Person_Torso", "SM_Person_Hips", "SM_Person_Head", "SM_Person_UpperArm", "SM_Person_Forearm",
                 "SM_Person_Thigh", "SM_Person_Shin", "M_PersonCloth", "M_PersonSkin"):
        if EAL.does_asset_exist(f"{STREET_DIR}/{name}"):
            EAL.delete_asset(f"{STREET_DIR}/{name}")
    return materials


def main():
    materials = {"TreeLeaves": build_leaves(), "TreeBark": build_bark(), "TreeBirchBark": build_birch_bark()}
    materials.update(import_street_life())
    for name in ("SM_Tree_Broadleaf", "SM_Tree_Conifer", "SM_Tree_Plane", "SM_Tree_Lime", "SM_Tree_Columnar", "SM_Tree_Birch", "SM_Tree_Ornamental",
                 "SM_Tree_Maple", "SM_Tree_Chestnut", "SM_Tree_Hornbeam", "SM_Tree_Robinia", "SM_Tree_Oak",
                 "SM_Tree_Broadleaf_L", "SM_Tree_Plane_L", "SM_Tree_Lime_L", "SM_Tree_Maple_L", "SM_Tree_Chestnut_L",
                 "SM_Tree_Hornbeam_L", "SM_Tree_Robinia_L", "SM_Tree_Oak_L"):
        mesh = import_file(os.path.join(SOURCE_DIR, name + ".fbx"), name)
        if not isinstance(mesh, unreal.StaticMesh):
            raise RuntimeError(f"Import of {name} did not produce a static mesh")
        # Nanite, cut-out leaf cards included (UE 5.8 rasterises masked materials in Nanite): with ~2900 trees on
        # the 3.3 km route the leaf cards cost 6 ms a frame in the virtual shadow maps as ordinary meshes.
        settings = mesh.get_editor_property("nanite_settings")
        settings.set_editor_property("enabled", True)
        # Nanite thins far leaf cards away: a tree 300 m off was bare branches in summer. Preserve area grows the
        # cards that are left as it drops others, so a far crown keeps its mass.
        settings.set_editor_property("shape_preservation", unreal.NaniteShapePreservation.PRESERVE_AREA)
        mesh.modify()
        mesh.set_editor_property("nanite_settings", settings)   # the property change rebuilds the mesh
        for index, slot in enumerate(mesh.get_editor_property("static_materials")):
            slot_name = str(slot.get_editor_property("material_slot_name"))
            match = next((key for key in materials if slot_name.startswith(key)), None)
            if match:
                mesh.set_material(index, materials[match])
        EAL.save_loaded_asset(mesh)
        box = mesh.get_bounding_box()
        unreal.log(f"import-street: {name}: bounds z {box.min.z:.0f}..{box.max.z:.0f}, x {box.min.x:.0f}..{box.max.x:.0f}")
    for asset_path in EAL.list_assets(STREET_DIR, recursive=True, include_folder=False):
        if asset_path.split("/")[-1].split(".")[0] in materials:
            EAL.delete_asset(asset_path.split(".")[0])   # plain materials created by the importer
    unreal.log("import-street: done")


try:
    main()
except Exception:  # noqa: BLE001
    unreal.log_error("import-street failed:\n" + traceback.format_exc())
    raise
