# Imports the photo-based textures and (re)builds the materials and level lighting.
#
# Run with the editor closed:
#   UnrealEditor-Cmd.exe C:\Dev\Trampilot\Trampilot.uproject -run=pythonscript -script=C:\Dev\Trampilot\Tools\setup-graphics.py
#
# Textures: CC0 sets from https://ambientcg.com, unpacked to RawData/textures/<AssetId>/ (see README).
# The script is safe to run again: textures are imported once, materials are rebuilt in place.
import os
import traceback

import unreal

PROJECT_DIR = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
RAW_DIR = os.path.join(PROJECT_DIR, "RawData", "textures")
TEX_DIR = "/Game/Textures"
MAT_DIR = "/Game/Materials"
LEVEL = "/Game/Maps/Limmatstrasse"

ASSET_TOOLS = unreal.AssetToolsHelpers.get_asset_tools()
MEL = unreal.MaterialEditingLibrary
SET_USAGE = getattr(MEL, "set_base_material_usage", None) or MEL.set_material_usage   # renamed in UE 5.8
EAL = unreal.EditorAssetLibrary
MP = unreal.MaterialProperty
TC = unreal.TextureCompressionSettings
CMOT = unreal.CustomMaterialOutputType

# map suffix in the download -> (asset suffix, sRGB, compression)
TEXTURE_MAPS = {
    "Color": ("Color", True, TC.TC_DEFAULT),
    "NormalDX": ("Normal", False, TC.TC_NORMALMAP),
    "Roughness": ("Roughness", False, TC.TC_MASKS),
}


def setp(obj, name, value):
    """Sets an editor property, logging instead of failing if the engine version names it differently."""
    try:
        obj.set_editor_property(name, value)
        return True
    except Exception as exc:  # noqa: BLE001
        unreal.log_warning(f"setup-graphics: could not set {type(obj).__name__}.{name}: {exc}")
        return False


# --------------------------------------------------------------------------- textures

def import_texture_set(asset_id):
    result = {}
    for source_suffix, (suffix, srgb, compression) in TEXTURE_MAPS.items():
        name = f"T_{asset_id}_{suffix}"
        path = f"{TEX_DIR}/{name}"
        if not EAL.does_asset_exist(path):
            source = os.path.join(RAW_DIR, asset_id, f"{asset_id}_2K-JPG_{source_suffix}.jpg")
            if not os.path.isfile(source):
                raise RuntimeError(f"Missing texture file {source} (download {asset_id}_2K-JPG.zip from ambientcg.com)")
            task = unreal.AssetImportTask()
            task.set_editor_property("filename", source)
            task.set_editor_property("destination_path", TEX_DIR)
            task.set_editor_property("destination_name", name)
            task.set_editor_property("automated", True)
            task.set_editor_property("replace_existing", True)
            task.set_editor_property("save", True)
            ASSET_TOOLS.import_asset_tasks([task])
        texture = unreal.load_asset(path)
        if texture is None:
            raise RuntimeError(f"Import of {path} failed")
        if texture.get_editor_property("srgb") != srgb or texture.get_editor_property("compression_settings") != compression:
            texture.set_editor_property("srgb", srgb)
            texture.set_editor_property("compression_settings", compression)
            EAL.save_loaded_asset(texture)
        result[suffix] = texture
    return result


# --------------------------------------------------------------------------- material helpers

def open_material(name):
    path = f"{MAT_DIR}/{name}"
    if EAL.does_asset_exist(path):
        material = unreal.load_asset(path)
        MEL.delete_all_material_expressions(material)
    else:
        material = ASSET_TOOLS.create_asset(name, MAT_DIR, unreal.Material, unreal.MaterialFactoryNew())
    if material is None:
        raise RuntimeError(f"Could not create material {path}")
    return material


def close_material(material):
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_NANITE)   # imported meshes use Nanite
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    unreal.log(f"setup-graphics: built {material.get_name()}")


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


def sample(material, texture, uv_source=None):
    expression = node(material, unreal.MaterialExpressionTextureSample)
    expression.set_editor_property("texture", texture)  # also picks the matching sampler type
    if uv_source is not None:
        link(uv_source, "", expression, "UVs")
    return expression


def constant(material, value):
    return node(material, unreal.MaterialExpressionConstant, r=value)


def color(material, r, g, b):
    return node(material, unreal.MaterialExpressionConstant3Vector, constant=unreal.LinearColor(r, g, b, 1.0))


def binary(material, cls, a, b, a_out="", b_out=""):
    expression = node(material, cls)
    link(a, a_out, expression, "A")
    link(b, b_out, expression, "B")
    return expression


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


# --------------------------------------------------------------------------- materials

def build_solid():
    """Flat colour with Color / Roughness / Metallic parameters (signs, steel, wires, placeholder tram)."""
    material = open_material("M_Solid")
    base = node(material, unreal.MaterialExpressionVectorParameter, parameter_name="Color",
                default_value=unreal.LinearColor(0.5, 0.5, 0.5, 1.0))
    roughness = node(material, unreal.MaterialExpressionScalarParameter, parameter_name="Roughness", default_value=0.8)
    metallic = node(material, unreal.MaterialExpressionScalarParameter, parameter_name="Metallic", default_value=0.0)
    glow = node(material, unreal.MaterialExpressionVectorParameter, parameter_name="Emissive",
                default_value=unreal.LinearColor(0.0, 0.0, 0.0, 1.0))
    glow_strength = node(material, unreal.MaterialExpressionScalarParameter, parameter_name="EmissiveStrength", default_value=0.0)
    emissive = binary(material, unreal.MaterialExpressionMultiply, glow, glow_strength)
    output(base, "", MP.MP_BASE_COLOR)
    output(roughness, "", MP.MP_ROUGHNESS)
    output(metallic, "", MP.MP_METALLIC)
    output(emissive, "", MP.MP_EMISSIVE_COLOR)
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)   # the city cells draw lamps and masts as instances
    close_material(material)


def build_surface(name, textures, tile_m, tint, roughness_scale=1.0, variation=(0.8, 1.12)):
    """Horizontal surface mapped by world position, so generated meshes need no UVs.

    A very low-frequency noise breaks up the visible repetition of the texture over long distances.
    """
    material = open_material(name)
    world = node(material, unreal.MaterialExpressionWorldPosition)
    world_xy = node(material, unreal.MaterialExpressionComponentMask, r=True, g=True, b=False, a=False)
    link(world, "", world_xy, "")
    uv = binary(material, unreal.MaterialExpressionDivide, world_xy, constant(material, tile_m * 100.0))
    macro_uv = binary(material, unreal.MaterialExpressionDivide, world_xy, constant(material, 9000.0))

    base = sample(material, textures["Color"], uv)
    normal = sample(material, textures["Normal"], uv)
    rough = sample(material, textures["Roughness"], uv)
    noise = sample(material, unreal.load_asset("/Engine/EngineMaterials/Good64x64TilingNoiseHighFreq"), macro_uv)

    shade = node(material, unreal.MaterialExpressionLinearInterpolate)
    link(constant(material, variation[0]), "", shade, "A")
    link(constant(material, variation[1]), "", shade, "B")
    link(noise, "R", shade, "Alpha")

    tinted = binary(material, unreal.MaterialExpressionMultiply, base, color(material, *tint))
    shaded = binary(material, unreal.MaterialExpressionMultiply, tinted, shade)
    rough_scaled = binary(material, unreal.MaterialExpressionMultiply, rough, constant(material, roughness_scale), a_out="R")
    wet_colour, wet_roughness = wet_surface(material, shaded, rough_scaled)

    output(wet_colour, "", MP.MP_BASE_COLOR)
    output(wet_roughness, "", MP.MP_ROUGHNESS)
    output(normal, "", MP.MP_NORMAL)
    close_material(material)


def weather_collection():
    """Global material parameters set by ATrampilotWeather at run time (Wetness: 0 dry .. 1 soaked)."""
    path = f"{MAT_DIR}/MPC_Weather"
    if EAL.does_asset_exist(path):
        return unreal.load_asset(path)   # keep it: materials refer to its parameters by id
    collection = ASSET_TOOLS.create_asset("MPC_Weather", MAT_DIR, unreal.MaterialParameterCollection,
                                          unreal.MaterialParameterCollectionFactoryNew())
    wetness = unreal.CollectionScalarParameter()
    wetness.set_editor_property("parameter_name", "Wetness")
    wetness.set_editor_property("default_value", 0.0)
    collection.set_editor_property("scalar_parameters", [wetness])
    EAL.save_loaded_asset(collection)
    return collection


def weather_scalar(material, name, default=0.0):
    """A scalar of MPC_Weather in this material, adding the parameter to the collection if it is new."""
    collection = weather_collection()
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


def wet_surface(material, base_colour, roughness, colour_output="", roughness_output=""):
    """Rain makes surfaces darker and shinier. Returns (colour, roughness) expressions."""
    wetness = node(material, unreal.MaterialExpressionCollectionParameter)
    wetness.set_editor_property("collection", weather_collection())
    wetness.set_editor_property("parameter_name", "Wetness")

    darkening = node(material, unreal.MaterialExpressionLinearInterpolate)
    link(constant(material, 1.0), "", darkening, "A")
    link(constant(material, 0.68), "", darkening, "B")
    link(wetness, "", darkening, "Alpha")
    colour = binary(material, unreal.MaterialExpressionMultiply, base_colour, darkening, a_out=colour_output)

    shine = node(material, unreal.MaterialExpressionLinearInterpolate)
    link(constant(material, 1.0), "", shine, "A")
    link(constant(material, 0.22), "", shine, "B")
    link(wetness, "", shine, "Alpha")
    wet_roughness = binary(material, unreal.MaterialExpressionMultiply, roughness, shine, a_out=roughness_output)
    return colour, wet_roughness


ROOF_TILE_CODE = """
float3 n = normalize(N);
float pitched = saturate((n.z - 0.30) * 6.0) * saturate((0.97 - n.z) * 12.0);
if (pitched <= 0.0) { return C; }
float3 across = normalize(float3(-n.y, n.x, 0.0) + float3(1e-4, 0.0, 0.0));
float3 upslope = normalize(cross(n, across));
float2 m = float2(dot(P, across), dot(P, upslope)) * 0.01;           // metres along and up the roof
float2 t = m / float2(0.22, 0.33);
t.x += 0.5 * fmod(floor(t.y), 2.0);
float2 f = frac(t);
float edge = smoothstep(0.0, 0.18, f.y) * (0.82 + 0.18 * smoothstep(0.0, 0.06, min(f.x, 1.0 - f.x)));
float shade = lerp(0.62, 1.06, edge);
float fw = max(fwidth(t.x), fwidth(t.y));
return C * lerp(shade, 0.93, saturate(saturate((fw - 0.25) * 2.0) + (1.0 - pitched)));
"""


def build_city_photo():
    """Buildings and ground of the real city: the baked photo texture as base colour (see Tools/zurich/build_city.py)."""
    material = open_material("M_CityPhoto")
    texture = node(material, unreal.MaterialExpressionTextureSampleParameter2D, parameter_name="Texture")
    brightness = node(material, unreal.MaterialExpressionScalarParameter, parameter_name="Brightness", default_value=1.0)
    roughness = node(material, unreal.MaterialExpressionScalarParameter, parameter_name="Roughness", default_value=0.85)
    colour = binary(material, unreal.MaterialExpressionMultiply, texture, brightness)
    # Pitched roofs: the photo gives the colour, rows of tiles give the surface seen up close (a course every
    # 33 cm up the slope, tiles 22 cm wide, every other course shifted), fading out where they get too fine.
    tiled = custom(material, ROOF_TILE_CODE, CMOT.CMOT_FLOAT3, ["C", "N", "P"])
    link(colour, "", tiled, "C")
    link(node(material, unreal.MaterialExpressionVertexNormalWS), "", tiled, "N")
    link(node(material, unreal.MaterialExpressionWorldPosition), "", tiled, "P")
    snowed = custom(material, "float up = saturate((N.z - 0.35) * 2.5); return lerp(C, float3(0.80, 0.82, 0.86), saturate(Snow * 1.3) * up);",
                    CMOT.CMOT_FLOAT3, ["C", "N", "Snow"])
    link(tiled, "", snowed, "C")
    link(node(material, unreal.MaterialExpressionVertexNormalWS), "", snowed, "N")
    link(weather_scalar(material, "Snow"), "", snowed, "Snow")
    colour = snowed
    wet_colour, wet_roughness = wet_surface(material, colour, roughness)
    output(wet_colour, "", MP.MP_BASE_COLOR)
    output(wet_roughness, "", MP.MP_ROUGHNESS)
    output(constant(material, 0.3), "", MP.MP_SPECULAR)
    close_material(material)


GROUND_CODE = """
// Cover: what the land survey says is here (r carriageway, g pavement, b planting, all three water).
// Road / Paved: tiling asphalt and concrete, mapped by world position. Macro: slow noise.
float road = Cover.r, walk = Cover.g, green = Cover.b;
float water = saturate(min(road, min(walk, green)) * 3.0 - 1.0);
float3 col = Paved * float3(0.50, 0.49, 0.47);                       // yards and squares
col = lerp(col, Road * float3(0.62, 0.61, 0.60), saturate(walk));     // pavement: lighter, worn asphalt
col = lerp(col, Road * float3(0.30, 0.30, 0.31), saturate(road));     // carriageway (darker: aged asphalt reads ~0.15 in Zurich)
// (the kerb stones themselves are geometry: ATrampilotRoute builds raised pavements)
float3 grass = float3(0.055, 0.095, 0.030) * lerp(0.7, 1.35, Fine) * lerp(1.0, float3(1.35, 1.05, 0.6), Autumn * 0.6);
col = lerp(col, grass, saturate(green) * (1.0 - water));
col = lerp(col, float3(0.018, 0.04, 0.035) * lerp(0.8, 1.2, Macro), water);   // the Limmat: deep green-grey
col *= lerp(0.86, 1.10, Macro);
Rough = lerp(lerp(RoadRough, 0.95, saturate(green)), 0.16 + 0.08 * Fine, water);   // moving water: a blurred mirror
Flat = saturate(green + water);
// Snow (MPC_Weather.Snow, 0..1): lying white on grass, trodden grey-white on pavements and squares, grey slush in
// patches on the carriageway, where the traffic and the salt keep the wheel tracks dark.
float lie = saturate(Snow * 1.4 - (1.0 - saturate(green + (1.0 - road) * 0.8)) * 0.5);
float slush = saturate(road) * saturate(Snow * 1.2) * saturate((Macro - 0.35) * 2.5 + Fine * 0.4);
float3 snow = float3(0.82, 0.84, 0.88) * lerp(0.86, 1.0, Fine);
col = lerp(col, snow, lie * (1.0 - water) * (1.0 - saturate(road) * 0.85));
col = lerp(col, float3(0.30, 0.31, 0.32), slush * 0.7);
Rough = lerp(Rough, 0.55, lie);
Flat = saturate(Flat + lie);
// Puddles in rain: in the shallow dips of the asphalt (where the slow noise is low), growing the longer and
// harder it rains; standing water is a near-perfect mirror, darker than the wet asphalt round it.
float dip = 0.18 - Macro * 0.75 - Fine * 0.10 + Wet * 0.16;      // the slow noise makes a few large shallow dips
float puddle = saturate(dip * 9.0) * saturate(Wet * 1.5) * (1.0 - saturate(green)) * (1.0 - lie) * (1.0 - water);
col = lerp(col, col * 0.55, puddle);
Rough = lerp(Rough, 0.09, puddle);
Flat = saturate(Flat + puddle);
return col;
"""


def build_ground_clean(asphalt, concrete):
    """Ground of the real city: clean asphalt, pavement, kerbs and grass laid out by the land survey's ground
    cover (one small picture per ground tile, see GroundCover in Tools/zurich/build_city.py)."""
    material = open_material("M_GroundClean")
    cover = node(material, unreal.MaterialExpressionTextureSampleParameter2D, parameter_name="Texture")
    world = node(material, unreal.MaterialExpressionWorldPosition)
    world_xy = node(material, unreal.MaterialExpressionComponentMask, r=True, g=True, b=False, a=False)
    link(world, "", world_xy, "")
    uv = binary(material, unreal.MaterialExpressionDivide, world_xy, constant(material, 300.0))
    uv_paved = binary(material, unreal.MaterialExpressionDivide, world_xy, constant(material, 350.0))
    road = sample(material, asphalt["Color"], uv)
    road_normal = sample(material, asphalt["Normal"], uv)
    road_rough = sample(material, asphalt["Roughness"], uv)
    paved = sample(material, concrete["Color"], uv_paved)
    noise_texture = unreal.load_asset("/Engine/EngineMaterials/Good64x64TilingNoiseHighFreq")
    macro = sample(material, noise_texture, binary(material, unreal.MaterialExpressionDivide, world_xy, constant(material, 16000.0)))
    fine = sample(material, noise_texture, binary(material, unreal.MaterialExpressionDivide, world_xy, constant(material, 900.0)))
    collection = weather_collection()
    parameters = list(collection.get_editor_property("scalar_parameters"))
    if not any(str(p.get_editor_property("parameter_name")) == "Autumn" for p in parameters):
        parameter = unreal.CollectionScalarParameter()
        parameter.set_editor_property("parameter_name", "Autumn")
        parameter.set_editor_property("default_value", 0.0)
        parameters.append(parameter)
        collection.set_editor_property("scalar_parameters", parameters)
        EAL.save_loaded_asset(collection)
    autumn = node(material, unreal.MaterialExpressionCollectionParameter)
    autumn.set_editor_property("collection", collection)
    autumn.set_editor_property("parameter_name", "Autumn")
    snow = weather_scalar(material, "Snow")
    wet = weather_scalar(material, "Wetness")
    ground = custom(material, GROUND_CODE, CMOT.CMOT_FLOAT3, ["Cover", "Road", "Paved", "Macro", "Fine", "RoadRough", "Autumn", "Snow", "Wet"],
                    [("Rough", CMOT.CMOT_FLOAT1), ("Flat", CMOT.CMOT_FLOAT1)])
    link(cover, "", ground, "Cover")
    link(road, "", ground, "Road")
    link(paved, "", ground, "Paved")
    link(macro, "R", ground, "Macro")
    link(fine, "R", ground, "Fine")
    link(road_rough, "R", ground, "RoadRough")
    link(autumn, "", ground, "Autumn")
    link(snow, "", ground, "Snow")
    link(wet, "", ground, "Wet")
    wet_colour, wet_roughness = wet_surface(material, ground, ground, "return", "Rough")
    normal = node(material, unreal.MaterialExpressionLinearInterpolate)
    link(road_normal, "", normal, "A")
    link(color(material, 0.0, 0.0, 1.0), "", normal, "B")
    link(ground, "Flat", normal, "Alpha")
    output(wet_colour, "", MP.MP_BASE_COLOR)
    output(wet_roughness, "", MP.MP_ROUGHNESS)
    output(normal, "", MP.MP_NORMAL)
    close_material(material)


ROAD_PAINT_CODE = """
// Road paint as it is after a few winters: the colour worn through to the asphalt in patches where the
// wheels run, a fine grain of grit in it, darker and shinier in rain, buried under snow.
float2 m = P.xy / 100.0;                                    // metres
// smooth value noise: the corners of a 0.7 m grid blended with a smooth step, two octaves
float2 g = m / 0.7, c = floor(g), f = g - c;
f = f * f * (3.0 - 2.0 * f);
float h00 = frac(sin(dot(c, float2(12.9898, 78.233))) * 43758.5453);
float h10 = frac(sin(dot(c + float2(1, 0), float2(12.9898, 78.233))) * 43758.5453);
float h01 = frac(sin(dot(c + float2(0, 1), float2(12.9898, 78.233))) * 43758.5453);
float h11 = frac(sin(dot(c + float2(1, 1), float2(12.9898, 78.233))) * 43758.5453);
float big = lerp(lerp(h00, h10, f.x), lerp(h01, h11, f.x), f.y);
float2 g2 = m / 0.17, c2 = floor(g2), f2 = g2 - c2;
f2 = f2 * f2 * (3.0 - 2.0 * f2);
float k00 = frac(sin(dot(c2, float2(39.346, 11.135))) * 24634.6345);
float k10 = frac(sin(dot(c2 + float2(1, 0), float2(39.346, 11.135))) * 24634.6345);
float k01 = frac(sin(dot(c2 + float2(0, 1), float2(39.346, 11.135))) * 24634.6345);
float k11 = frac(sin(dot(c2 + float2(1, 1), float2(39.346, 11.135))) * 24634.6345);
big = big * 0.7 + lerp(lerp(k00, k10, f2.x), lerp(k01, k11, f2.x), f2.y) * 0.3;
float grain = frac(sin(dot(floor(m / 0.04), float2(39.346, 11.135))) * 24634.6345);
float worn = smoothstep(0.52, 0.78, big) * 0.6 + step(0.93, grain) * 0.15;
float3 asphalt = float3(0.075, 0.075, 0.078);
float3 col = lerp(C, asphalt, worn) * lerp(0.92, 1.04, grain);
col = lerp(col, float3(0.80, 0.82, 0.86), saturate(Snow * 1.3));
Rough = lerp(lerp(0.62, 0.9, worn), 0.12, Wet * (1.0 - saturate(Snow * 1.3)));
return col * lerp(1.0, 0.72, Wet);
"""


def build_road_paint():
    """Lane lines and zebra crossings: the colour comes from the instance (parameter Color)."""
    material = open_material("M_RoadPaint")
    colour = node(material, unreal.MaterialExpressionVectorParameter, parameter_name="Color",
                  default_value=unreal.LinearColor(0.62, 0.62, 0.60, 1.0))
    paint = custom(material, ROAD_PAINT_CODE, CMOT.CMOT_FLOAT3, ["C", "P", "Wet", "Snow"], [("Rough", CMOT.CMOT_FLOAT1)])
    link(colour, "", paint, "C")
    link(node(material, unreal.MaterialExpressionWorldPosition), "", paint, "P")
    link(weather_scalar(material, "Wetness"), "", paint, "Wet")
    link(weather_scalar(material, "Snow"), "", paint, "Snow")
    output(paint, "", MP.MP_BASE_COLOR)
    output(paint, "Rough", MP.MP_ROUGHNESS)
    close_material(material)


def build_shelter_glass():
    """The glass walls of the VBZ stop shelters: clear, slightly green-grey, reflective at grazing angles. As an
    opaque dark solid the shelters read as black boxes from the cab; in Zurich one sees through them."""
    material = open_material("M_ShelterGlass")
    material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    material.set_editor_property("two_sided", True)
    try:
        material.set_editor_property("translucency_lighting_mode", unreal.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING)
    except Exception as exc:  # noqa: BLE001
        unreal.log_warning(f"setup-graphics: M_ShelterGlass lighting mode: {exc}")
    fresnel = node(material, unreal.MaterialExpressionFresnel, exponent=4.0, base_reflect_fraction=0.04)
    opacity = custom(material, "return lerp(0.14, 0.55, F);", CMOT.CMOT_FLOAT1, ["F"])
    link(fresnel, "", opacity, "F")
    colour = node(material, unreal.MaterialExpressionConstant3Vector, constant=unreal.LinearColor(0.10, 0.13, 0.13, 1.0))
    output(colour, "", MP.MP_BASE_COLOR)
    output(opacity, "", MP.MP_OPACITY)
    rough = node(material, unreal.MaterialExpressionConstant, r=0.04)
    output(rough, "", MP.MP_ROUGHNESS)
    spec = node(material, unreal.MaterialExpressionConstant, r=0.9)
    output(spec, "", MP.MP_SPECULAR)
    # the city cells' shelters are instanced (UTrampilotCityCells): without this they drew the default grid
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    unreal.log("setup-graphics: built M_ShelterGlass")


def build_poster_case():
    """The posters in the lit cases at the stops: generic, no real advertising. Per case (a hash of its position) a
    background colour, a picture area of soft colour blobs, a light band with dark 'text' lines and a logo-like
    block; lit from behind, so they read at night and stay a little bright by day."""
    material = open_material("M_PosterCase")
    material.set_editor_property("two_sided", True)
    uv = node(material, unreal.MaterialExpressionTextureCoordinate, coordinate_index=0)
    where = node(material, unreal.MaterialExpressionWorldPosition)
    art = custom(material, """
float2 cell = floor(P.xy / 300.0);
float h = frac(sin(dot(cell, float2(12.9898, 78.233))) * 43758.5453);
float h2 = frac(h * 7.31 + 0.17), h3 = frac(h * 13.7 + 0.53);
float3 hue = saturate(abs(frac(h + float3(0.0, 0.333, 0.667)) * 6.0 - 3.0) - 1.0);
float3 back = lerp(float3(0.78, 0.76, 0.72), hue * 0.5 + 0.12, step(0.35, h2));
float2 q = UV;
// picture: two soft blobs in the upper two thirds
float2 c1 = float2(0.3 + 0.4 * h3, 0.3), c2 = float2(0.7 - 0.3 * h2, 0.45);
float blob = saturate(1.0 - length((q - c1) * float2(1.0, 1.4)) * 3.0) + saturate(1.0 - length((q - c2) * float2(1.2, 1.0)) * 3.5);
float3 hue2 = saturate(abs(frac(h3 + float3(0.0, 0.333, 0.667)) * 6.0 - 3.0) - 1.0);
float3 col = lerp(back, hue2 * 0.6 + 0.06, saturate(blob) * step(q.y, 0.66));
// text band and lines in the lower third
float band = step(0.7, q.y) * step(q.y, 0.95);
col = lerp(col, float3(0.95, 0.94, 0.92), band * step(0.5, h));
float lines = band * step(0.1, q.x) * step(q.x, 0.75) * step(0.5, frac(q.y * 28.0)) * step(0.72, q.y) * step(q.y, 0.86);
col = lerp(col, float3(0.08, 0.08, 0.1), lines * 0.85);
// a small block near the bottom right
float logo = step(0.78, q.x) * step(q.x, 0.92) * step(0.86, q.y) * step(q.y, 0.94);
col = lerp(col, hue * 0.6, logo);
return col;
""", CMOT.CMOT_FLOAT3, ["UV", "P"])
    link(uv, "", art, "UV")
    link(where, "", art, "P")
    output(art, "", MP.MP_BASE_COLOR)
    glow = node(material, unreal.MaterialExpressionMultiply, const_b=0.1)     # 0.9 and 0.3 outshone the daylight
    link(art, "", glow, "A")
    output(glow, "", MP.MP_EMISSIVE_COLOR)
    rough = node(material, unreal.MaterialExpressionConstant, r=0.15)
    output(rough, "", MP.MP_ROUGHNESS)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    unreal.log("setup-graphics: built M_PosterCase")


def build_rain():
    """Scrolling streaks on the cylinders ATrampilotWeather keeps around the camera."""
    material = open_material("M_Rain")
    material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    material.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    material.set_editor_property("two_sided", True)
    # one noise texel becomes a streak about 1 cm wide and 2 m long
    uv = node(material, unreal.MaterialExpressionTextureCoordinate, u_tiling=1.0, v_tiling=1.0)
    snow_mode = node(material, unreal.MaterialExpressionScalarParameter, parameter_name="Snow", default_value=0.0)
    # rain: falls fast, one noise texel stretched into a streak; snow: falls slowly and sways, round flakes
    moved = custom(material, "float2 r = float2(UV.x, UV.y * 0.1 - T * 0.09); "
                             "float2 f = float2(UV.x * 1.0 + 0.004 * sin(T * 0.9 + UV.y * 30.0), UV.y * 0.9 - T * 0.012); "
                             "return lerp(r, f, step(0.5, S));", CMOT.CMOT_FLOAT2, ["UV", "T", "S"])
    link(uv, "", moved, "UV")
    link(node(material, unreal.MaterialExpressionTime), "", moved, "T")
    link(snow_mode, "", moved, "S")
    noise = sample(material, unreal.load_asset("/Engine/EngineMaterials/Good64x64TilingNoiseHighFreq"), moved)
    streaks = custom(material, "return lerp(saturate((N - 0.86) * 7.0) * 0.3, saturate((N - 0.90) * 12.0) * 0.9, step(0.5, S)) * Intensity;",
                     CMOT.CMOT_FLOAT1, ["N", "Intensity", "S"])
    intensity = node(material, unreal.MaterialExpressionScalarParameter, parameter_name="Intensity", default_value=0.5)
    slant = node(material, unreal.MaterialExpressionScalarParameter, parameter_name="Slant", default_value=0.0)
    link(noise, "R", streaks, "N")
    link(intensity, "", streaks, "Intensity")
    link(snow_mode, "", streaks, "S")
    output(color(material, 0.75, 0.8, 0.86), "", MP.MP_EMISSIVE_COLOR)
    output(streaks, "", MP.MP_OPACITY)
    del slant   # reserved for wind-driven rain
    close_material(material)


FACADE_CODE = r"""
// UV.x = window bay, UV.y = floor (0 at street level, counting upwards).
// Seed: 0 = plain wall, otherwise a per-building random value.
float fw = max(fwidth(UV.x), fwidth(UV.y));
float3 wall = Plaster * Tint;
float3 col = wall;
float rough = PRough;
float smooth = 0.0;

if (Seed > 0.002)
{
    float s = Seed * 255.0;
    float2 cell = floor(UV);
    float2 f = UV - cell;
    float bh = frac(sin(s * 12.9898) * 43758.5453);
    float bh2 = frac(sin(s * 78.233) * 24634.6345);
    float h1 = frac(sin(dot(cell + s, float2(12.9898, 78.233))) * 43758.5453);
    float h2 = frac(sin(dot(cell + s, float2(39.3468, 11.135))) * 24634.6345);

    bool ground = cell.y < 0.5;
    bool shop = ground && bh > 0.4;

    // Ground floor: plinth, darker shop-front render, band under the first floor.
    if (shop) { wall *= lerp(0.5, 0.9, bh2); }
    if (ground && f.y < 0.09) { wall *= 0.5; }
    if (ground && f.y > 0.94) { wall *= 0.78; }
    col = wall;

    float2 lo = float2(0.25, 0.24);
    float2 hi = float2(0.75, 0.80);
    if (shop) { lo = float2(0.05, 0.10); hi = float2(0.95, 0.80); }
    else if (ground) { lo = float2(0.28, 0.32); hi = float2(0.72, 0.80); }

    // Stone surround and sill on some buildings.
    float2 so = min(f - (lo - float2(0.03, 0.04)), (hi + float2(0.03, 0.03)) - f);
    if (so.x > 0.0 && so.y > 0.0 && !shop && bh2 > 0.35)
    {
        col = lerp(wall, float3(0.62, 0.60, 0.56), 0.75);
        rough = 0.7;
    }

    float2 d = min(f - lo, hi - f);
    float inside = min(d.x, d.y);
    if (inside > 0.0)
    {
        smooth = 1.0;
        float frame = shop ? 0.016 : 0.022;
        float mid = abs(f.x - 0.5);
        float top = (hi.y - f.y) / (hi.y - lo.y);   // 0 at the top edge of the window
        bool isFrame = inside < frame || (!shop && mid < 0.008) || (shop && abs(f.y - 0.66) < 0.008);
        if (isFrame)
        {
            col = bh2 > 0.6 ? float3(0.07, 0.07, 0.075) : float3(0.78, 0.77, 0.74);
            rough = 0.45;
        }
        else
        {
            float3 glass = lerp(float3(0.012, 0.016, 0.02), float3(0.05, 0.06, 0.07), h1);
            rough = 0.07;
            if (shop)
            {
                // A hint of a lit interior in the lower part of shop windows.
                glass = lerp(glass, float3(0.10, 0.09, 0.08) * (0.5 + h1), saturate(1.0 - top * 1.4) * 0.5);
            }
            else if (h1 > 0.55 && top < h2 * 0.6)
            {
                // Roller blind partly down.
                glass = lerp(float3(0.62, 0.60, 0.55), float3(0.78, 0.76, 0.70), h2);
                rough = 0.75;
            }
            else if (h2 > 0.7 && mid > 0.12)
            {
                // Curtains at the sides.
                glass = lerp(glass, float3(0.55, 0.53, 0.5), 0.6);
                rough = 0.8;
            }
            // Darker strip under the lintel reads as a recessed window.
            col = glass * lerp(0.35, 1.0, saturate(top * 9.0));
        }
    }

    // Far away the pattern is smaller than a pixel: fade to the average instead of shimmering.
    float fade = saturate((fw - 0.2) * 2.5);
    col = lerp(col, wall * 0.8, fade);
    rough = lerp(rough, 0.6, fade);
    smooth = lerp(smooth, 0.0, fade);
}

Rough = rough;
Smooth = smooth;
return col;
"""


def build_facade(textures, tint_strength=1.0):
    """Plaster wall with a procedural window grid driven by UV1 and the vertex colour (see TrampilotRoute.cpp)."""
    material = open_material("M_Facade")
    uv0 = node(material, unreal.MaterialExpressionTextureCoordinate, coordinate_index=0)
    uv1 = node(material, unreal.MaterialExpressionTextureCoordinate, coordinate_index=1)
    vertex_color = node(material, unreal.MaterialExpressionVertexColor)

    plaster = sample(material, textures["Color"], uv0)
    plaster_normal = sample(material, textures["Normal"], uv0)
    plaster_rough = sample(material, textures["Roughness"], uv0)

    facade = custom(material, FACADE_CODE, CMOT.CMOT_FLOAT3,
                    ["UV", "Tint", "Seed", "Plaster", "PRough"],
                    [("Rough", CMOT.CMOT_FLOAT1), ("Smooth", CMOT.CMOT_FLOAT1)])
    link(uv1, "", facade, "UV")
    link(vertex_color, "", facade, "Tint")
    link(vertex_color, "A", facade, "Seed")
    link(plaster, "", facade, "Plaster")
    link(plaster_rough, "R", facade, "PRough")

    names = [str(n) for n in MEL.get_material_expression_output_names(facade)]
    if "Rough" not in names or "Smooth" not in names:
        raise RuntimeError(f"Facade node outputs are {names}; expected Rough and Smooth")

    normal = node(material, unreal.MaterialExpressionLinearInterpolate)
    link(plaster_normal, "", normal, "A")
    link(color(material, 0.0, 0.0, 1.0), "", normal, "B")
    link(facade, "Smooth", normal, "Alpha")

    output(facade, "return", MP.MP_BASE_COLOR)
    output(facade, "Rough", MP.MP_ROUGHNESS)
    output(normal, "", MP.MP_NORMAL)
    close_material(material)


def build_materials():
    asphalt = import_texture_set("Asphalt031")
    paving = import_texture_set("PavingStones128")
    plaster = import_texture_set("PaintedPlaster017")
    concrete = import_texture_set("Concrete034")
    gravel = import_texture_set("Gravel041")

    build_solid()
    build_surface("M_Asphalt", asphalt, 3.0, (0.42, 0.42, 0.44))
    build_surface("M_Ground", asphalt, 2.2, (0.78, 0.76, 0.73), variation=(0.85, 1.1))
    build_surface("M_TrackBed", asphalt, 2.6, (0.33, 0.33, 0.35), variation=(0.85, 1.1))
    build_surface("M_Paving", paving, 1.7, (0.5, 0.5, 0.5))
    build_surface("M_Concrete", concrete, 3.0, (0.7, 0.69, 0.67))
    build_surface("M_Roof", gravel, 2.0, (0.55, 0.53, 0.5))
    build_facade(plaster)
    build_city_photo()
    build_ground_clean(asphalt, concrete)
    build_road_paint()
    build_rain()
    build_shelter_glass()
    build_poster_case()


# --------------------------------------------------------------------------- level lighting

def find_or_spawn(actors, cls, label, location=(0.0, 0.0, 0.0)):
    for actor in actors.get_all_level_actors():
        if isinstance(actor, cls):
            return actor
    actor = actors.spawn_actor_from_class(cls, unreal.Vector(*location), unreal.Rotator(0.0, 0.0, 0.0))
    actor.set_actor_label(label)
    return actor


def setup_level():
    levels = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    if not levels.load_level(LEVEL):
        raise RuntimeError(f"Cannot load {LEVEL}")

    # Early-afternoon summer sun from the south, so the tram drives towards the light on the way to Limmatplatz.
    sun = find_or_spawn(actors, unreal.DirectionalLight, "Sun", (0.0, 0.0, 5000.0))
    sun.set_actor_rotation(unreal.Rotator(0.0, -46.0, -90.0), False)  # roll, pitch, yaw
    sun_light = sun.get_component_by_class(unreal.DirectionalLightComponent)
    setp(sun_light, "mobility", unreal.ComponentMobility.MOVABLE)
    setp(sun_light, "intensity", 8.0)
    setp(sun_light, "light_source_angle", 0.6)
    setp(sun_light, "atmosphere_sun_light", True)
    setp(sun_light, "cast_cloud_shadows", True)

    find_or_spawn(actors, unreal.SkyAtmosphere, "SkyAtmosphere")

    sky = find_or_spawn(actors, unreal.SkyLight, "SkyLight", (0.0, 0.0, 1000.0))
    sky_light = sky.get_component_by_class(unreal.SkyLightComponent)
    setp(sky_light, "mobility", unreal.ComponentMobility.MOVABLE)
    setp(sky_light, "real_time_capture", True)

    find_or_spawn(actors, unreal.VolumetricCloud, "Clouds")

    fog = find_or_spawn(actors, unreal.ExponentialHeightFog, "HeightFog")
    fog_component = fog.get_component_by_class(unreal.ExponentialHeightFogComponent)
    setp(fog_component, "fog_density", 0.006)
    setp(fog_component, "fog_height_falloff", 0.15)
    # Black inscattering lets the sky atmosphere colour the haze instead of a fixed blue.
    setp(fog_component, "fog_inscattering_luminance", unreal.LinearColor(0.0, 0.0, 0.0, 1.0))

    post = find_or_spawn(actors, unreal.PostProcessVolume, "PostProcess")
    setp(post, "unbound", True)
    settings = post.get_editor_property("settings")
    for name, value in (
        ("auto_exposure_bias", -0.2),             # outside views (chase, street cams); the cab camera sets its own
        ("auto_exposure_min_brightness", 0.08),   # lets the camera adapt to a dark overcast day
        ("auto_exposure_max_brightness", 16.0),   # and to sunlit streets
        ("bloom_intensity", 0.35),
        ("vignette_intensity", 0.25),
        ("motion_blur_amount", 0.25),
        ("lens_flare_intensity", 0.15),
        ("ambient_occlusion_intensity", 0.6),
        ("film_slope", 0.9),
        ("film_toe", 0.5),
    ):
        if setp(settings, "override_" + name, True):
            setp(settings, name, value)
    post.set_editor_property("settings", settings)

    if not levels.save_current_level():
        raise RuntimeError("Saving the level failed")
    unreal.log("setup-graphics: level lighting updated")


try:
    build_materials()
    # -SkipLevel: only rebuild textures and materials (use it while the level is open in the editor)
    if "-skiplevel" in unreal.SystemLibrary.get_command_line().lower():
        unreal.log("setup-graphics: level left unchanged (-SkipLevel)")
    else:
        setup_level()
    unreal.log("setup-graphics: done")
except Exception:  # noqa: BLE001
    unreal.log_error("setup-graphics failed:\n" + traceback.format_exc())
    raise
