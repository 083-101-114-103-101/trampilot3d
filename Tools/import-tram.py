# Imports the tram modules built by Tools/build-tram.py into /Game/Tram and gives them
# material instances of M_Solid with the colours from RawData/tram/materials.json.
#
#   UnrealEditor-Cmd.exe C:\Dev\Trampilot\Trampilot.uproject -run=pythonscript -script=C:\Dev\Trampilot\Tools\import-tram.py
#
# Safe to run again after changing the model. Works while the editor is open (it only touches /Game/Tram).
import json
import os
import traceback

import unreal

PROJECT_DIR = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
SOURCE_DIR = os.path.join(PROJECT_DIR, "RawData", "tram")
TRAM_DIR = "/Game/Tram"
MODULES = ["SM_Tram_Cab", "SM_Tram_Long", "SM_Tram_Short", "SM_Tram_ShortPanto", "SM_Tram_Tail", "SM_Tram_Door", "SM_Tram_DoorSingle"]

ASSET_TOOLS = unreal.AssetToolsHelpers.get_asset_tools()
MEL = unreal.MaterialEditingLibrary
EAL = unreal.EditorAssetLibrary


def material_instance(name, spec, parent):
    path = f"{TRAM_DIR}/MI_{name}"
    instance = unreal.load_asset(path) if EAL.does_asset_exist(path) else ASSET_TOOLS.create_asset(
        f"MI_{name}", TRAM_DIR, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    MEL.set_material_instance_parent(instance, parent)
    MEL.set_material_instance_vector_parameter_value(instance, "Color", unreal.LinearColor(*spec["color"], 1.0))
    MEL.set_material_instance_scalar_parameter_value(instance, "Roughness", spec["roughness"])
    MEL.set_material_instance_scalar_parameter_value(instance, "Metallic", spec["metallic"])
    if spec["emissive"]:
        MEL.set_material_instance_vector_parameter_value(instance, "Emissive", unreal.LinearColor(*spec["emissive"], 1.0))
        MEL.set_material_instance_scalar_parameter_value(instance, "EmissiveStrength", spec["emissive_strength"])
    MEL.update_material_instance(instance)
    EAL.save_loaded_asset(instance)
    return instance


def build_glass():
    """Tinted window glass one can look through: more of a mirror the flatter one looks at it."""
    path = f"{TRAM_DIR}/M_TramGlass"
    if EAL.does_asset_exist(path):
        material = unreal.load_asset(path)
        MEL.delete_all_material_expressions(material)
    else:
        material = ASSET_TOOLS.create_asset("M_TramGlass", TRAM_DIR, unreal.Material, unreal.MaterialFactoryNew())
    for key, value in (("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT),
                       ("translucency_lighting_mode", unreal.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING),
                       ("screen_space_reflections", True)):
        try:
            material.set_editor_property(key, value)
        except Exception as exc:  # noqa: BLE001
            unreal.log_warning(f"import-tram: could not set M_TramGlass.{key}: {exc}")

    def expression(cls, **properties):
        node = MEL.create_material_expression(material, cls, 0, 0)
        for key, value in properties.items():
            node.set_editor_property(key, value)
        return node

    MP = unreal.MaterialProperty
    # A dark tint that lets the passenger room show through dimly, nearly opaque seen at a flat angle, with the
    # sun's glint and the sky on it. (The Fresnel node gave no tint at all here, so the rim is worked out by hand.)
    MEL.connect_material_property(expression(unreal.MaterialExpressionConstant3Vector, constant=unreal.LinearColor(0.010, 0.013, 0.016, 1.0)), "", MP.MP_BASE_COLOR)
    MEL.connect_material_property(expression(unreal.MaterialExpressionConstant, r=0.05), "", MP.MP_ROUGHNESS)
    MEL.connect_material_property(expression(unreal.MaterialExpressionConstant, r=0.6), "", MP.MP_SPECULAR)
    tint = expression(unreal.MaterialExpressionCustom)
    tint.set_editor_property("code", "float rim = 1.0 - saturate(abs(dot(normalize(N), normalize(V)))); return 0.66 + 0.30 * rim * rim;")
    tint.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT1)
    inputs = []
    for input_name in ("N", "V"):
        custom_input = unreal.CustomInput()
        custom_input.set_editor_property("input_name", input_name)
        inputs.append(custom_input)
    tint.set_editor_property("inputs", inputs)
    MEL.connect_material_expressions(expression(unreal.MaterialExpressionVertexNormalWS), "", tint, "N")
    MEL.connect_material_expressions(expression(unreal.MaterialExpressionCameraVectorWS), "", tint, "V")
    if not MEL.connect_material_property(tint, "", MP.MP_OPACITY):
        raise RuntimeError("Cannot connect the glass tint to the opacity")
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    return material


def build_floor():
    """The saloon floor: grey rubber sheet with light and dark flecks a few millimetres across (the Flexity's
    floor covering), a little sheen, and the grain of the flecks shifting with distance so it never shimmers."""
    path = f"{TRAM_DIR}/M_TramFloor"
    if EAL.does_asset_exist(path):
        material = unreal.load_asset(path)
        MEL.delete_all_material_expressions(material)
    else:
        material = ASSET_TOOLS.create_asset("M_TramFloor", TRAM_DIR, unreal.Material, unreal.MaterialFactoryNew())
    MP = unreal.MaterialProperty
    code = """
float2 p = WP.xy / 0.45;                       // flecks about 4.5 mm across (world units are cm)
float2 c = floor(p);
float h = frac(sin(dot(c, float2(127.1, 311.7))) * 43758.5453);
float g = frac(sin(dot(c, float2(269.5, 183.3))) * 43758.5453);
float2 big = floor(WP.xy / 7.0);
float mottle = frac(sin(dot(big, float2(12.9898, 78.233))) * 43758.5453);
float3 base = float3(0.085, 0.088, 0.092) * lerp(0.92, 1.06, mottle);
float3 col = base * lerp(0.85, 1.12, g);
col = lerp(col, float3(0.30, 0.30, 0.29), step(0.955, h));     // light grey flecks
col = lerp(col, float3(0.025, 0.025, 0.027), step(h, 0.05));   // black flecks
float fade = saturate(Dist / 900.0);                             // far away: the average colour
return lerp(col, base * 1.08, fade);
"""
    node = MEL.create_material_expression(material, unreal.MaterialExpressionCustom, -400, 0)
    node.set_editor_property("code", code)
    node.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    inputs = []
    for input_name in ("WP", "Dist"):
        custom_input = unreal.CustomInput()
        custom_input.set_editor_property("input_name", input_name)
        inputs.append(custom_input)
    node.set_editor_property("inputs", inputs)
    MEL.connect_material_expressions(MEL.create_material_expression(material, unreal.MaterialExpressionWorldPosition, -700, 0), "", node, "WP")
    MEL.connect_material_expressions(MEL.create_material_expression(material, unreal.MaterialExpressionPixelDepth, -700, 100), "", node, "Dist")
    MEL.connect_material_property(node, "", MP.MP_BASE_COLOR)
    rough = MEL.create_material_expression(material, unreal.MaterialExpressionConstant, -400, 200)
    rough.set_editor_property("r", 0.62)
    MEL.connect_material_property(rough, "", MP.MP_ROUGHNESS)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    return material


def build_rain_glass():
    """Raindrops on the windscreen: a see-through sheet in front of the glass. Drops of a few sizes appear one by
    one the longer the wiper has not passed (parameter Age, seconds) and the harder it rains (Wet, 0..1)."""
    path = f"{TRAM_DIR}/M_TramRainGlass"
    if EAL.does_asset_exist(path):
        material = unreal.load_asset(path)
        MEL.delete_all_material_expressions(material)
    else:
        material = ASSET_TOOLS.create_asset("M_TramRainGlass", TRAM_DIR, unreal.Material, unreal.MaterialFactoryNew())
    for key, value in (("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT),
                       ("translucency_lighting_mode", unreal.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING),
                       ("two_sided", True)):
        material.set_editor_property(key, value)
    MP = unreal.MaterialProperty
    def drops_code(colour):
        # each drop: a dark rim and a bright spot off centre (the lit street and sky seen upside down through it)
        return """
float total = 0.0;
float light = 0.0;
for (int layer = 0; layer < 3; layer++)
{
    float scale = 26.0 + layer * 21.0;
    float2 p = UV * float2(scale, scale * 0.76) + layer * 17.3;
    float2 c = floor(p);
    float2 f = frac(p) - 0.5;
    float h = frac(sin(dot(c, float2(127.1, 311.7))) * 43758.5453);
    float h2 = frac(sin(dot(c, float2(269.5, 183.3))) * 43758.5453);
    float2 off = (float2(frac(h * 13.7), frac(h2 * 7.3)) - 0.5) * 0.5;
    float r = lerp(0.10, 0.26, h2);
    float on = step(h * 3.0 + layer * 0.4, Age * Wet) * step(0.25, h2 + 0.3);
    float2 q = (f - off) * float2(1.0, 0.85);
    float d = length(q);
    float drop = on * smoothstep(r, r * 0.6, d);
    float spot = on * smoothstep(r * 0.55, r * 0.1, length(q - float2(0.0, r * 0.35)));
    total = max(total, drop);
    light = max(light, spot);
}
""" + ("return lerp(float3(0.07, 0.075, 0.08), float3(0.75, 0.78, 0.82), light);" if colour else "return total * lerp(0.55, 0.85, light);")

    nodes = []
    for index, colour in enumerate((False, True)):
        node = MEL.create_material_expression(material, unreal.MaterialExpressionCustom, -400, index * 200)
        node.set_editor_property("code", drops_code(colour))
        node.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3 if colour else unreal.CustomMaterialOutputType.CMOT_FLOAT1)
        inputs = []
        for input_name in ("UV", "Age", "Wet"):
            custom_input = unreal.CustomInput()
            custom_input.set_editor_property("input_name", input_name)
            inputs.append(custom_input)
        node.set_editor_property("inputs", inputs)
        nodes.append(node)
    uv = MEL.create_material_expression(material, unreal.MaterialExpressionTextureCoordinate, -700, 0)
    parameters = []
    for index, name in enumerate(("Age", "Wet")):
        parameter = MEL.create_material_expression(material, unreal.MaterialExpressionScalarParameter, -700, 100 + index * 80)
        parameter.set_editor_property("parameter_name", name)
        parameter.set_editor_property("default_value", 0.0)
        parameters.append(parameter)
    for node in nodes:
        MEL.connect_material_expressions(uv, "", node, "UV")
        for parameter, name in zip(parameters, ("Age", "Wet")):
            MEL.connect_material_expressions(parameter, "", node, name)
    MEL.connect_material_property(nodes[0], "", MP.MP_OPACITY)
    MEL.connect_material_property(nodes[1], "", MP.MP_BASE_COLOR)
    rough = MEL.create_material_expression(material, unreal.MaterialExpressionConstant, -150, 250)
    rough.set_editor_property("r", 0.08)
    MEL.connect_material_property(rough, "", MP.MP_ROUGHNESS)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    return material


def build_paint():
    """The body paint: the colour of the instance, with the road grime a tram picks up low on its sides (spray
    from the wheels and the street, densest just above the skirt, gone by the window sill) and fine streaks
    running down from the window corners."""
    path = f"{TRAM_DIR}/M_TramPaint"
    if EAL.does_asset_exist(path):
        material = unreal.load_asset(path)
        MEL.delete_all_material_expressions(material)
    else:
        material = ASSET_TOOLS.create_asset("M_TramPaint", TRAM_DIR, unreal.Material, unreal.MaterialFactoryNew())
    MP = unreal.MaterialProperty

    def expression(cls, x, y, **properties):
        node = MEL.create_material_expression(material, cls, x, y)
        for key, value in properties.items():
            node.set_editor_property(key, value)
        return node

    colour = expression(unreal.MaterialExpressionVectorParameter, -900, 0, parameter_name="Color",
                        default_value=unreal.LinearColor(0.5, 0.5, 0.5, 1.0))
    rough = expression(unreal.MaterialExpressionScalarParameter, -900, 200, parameter_name="Roughness", default_value=0.4)
    metal = expression(unreal.MaterialExpressionScalarParameter, -900, 300, parameter_name="Metallic", default_value=0.0)
    grime = expression(unreal.MaterialExpressionCustom, -500, 0)
    grime.set_editor_property("code", """
float z = L.z;                                     // cm above the rail in the module's own frame
float low = 1.0 - smoothstep(30.0, 95.0, z);
float n = frac(sin(dot(floor(L.xy / 9.0), float2(12.9898, 78.233))) * 43758.5453);
float streak = step(0.93, frac(L.x / 37.0 + n * 0.1)) * (1.0 - smoothstep(95.0, 200.0, z)) * step(95.0, z) * 0.5;
float dirt = saturate(low * (0.75 + 0.25 * n) + streak * 0.35);
Rough = lerp(R, 0.75, dirt * 0.8);
// in rain the paint is wet: water on it makes it glossy and a little deeper in colour, the grime most of all
Rough = lerp(Rough, 0.07, Wet * 0.9);
float3 painted = lerp(C, C * float3(0.62, 0.60, 0.56) + float3(0.012, 0.011, 0.009), dirt);
return painted * lerp(1.0, 0.86 - 0.1 * dirt, Wet);
""")
    grime.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    inputs = []
    for input_name in ("C", "R", "L", "Wet"):
        custom_input = unreal.CustomInput()
        custom_input.set_editor_property("input_name", input_name)
        inputs.append(custom_input)
    grime.set_editor_property("inputs", inputs)
    outputs = []
    extra = unreal.CustomOutput()
    extra.set_editor_property("output_name", "Rough")
    extra.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT1)
    outputs.append(extra)
    grime.set_editor_property("additional_outputs", outputs)
    MEL.connect_material_expressions(colour, "", grime, "C")
    MEL.connect_material_expressions(rough, "", grime, "R")
    MEL.connect_material_expressions(expression(unreal.MaterialExpressionLocalPosition, -900, 400), "", grime, "L")
    wet = expression(unreal.MaterialExpressionCollectionParameter, -900, 500)
    wet.set_editor_property("collection", unreal.load_asset("/Game/Materials/MPC_Weather"))
    wet.set_editor_property("parameter_name", "Wetness")
    MEL.connect_material_expressions(wet, "", grime, "Wet")
    MEL.connect_material_property(grime, "", MP.MP_BASE_COLOR)
    MEL.connect_material_property(grime, "Rough", MP.MP_ROUGHNESS)
    MEL.connect_material_property(metal, "", MP.MP_METALLIC)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    return material


def import_module(name):
    source = os.path.join(SOURCE_DIR, name + ".fbx")
    if not os.path.isfile(source):
        raise RuntimeError(f"{source} is missing - run Tools/build-tram.py in Blender first")
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", source)
    task.set_editor_property("destination_path", TRAM_DIR)
    task.set_editor_property("destination_name", name)
    task.set_editor_property("automated", True)
    task.set_editor_property("replace_existing", True)
    task.set_editor_property("save", True)
    ASSET_TOOLS.import_asset_tasks([task])
    mesh = unreal.load_asset(f"{TRAM_DIR}/{name}")
    if not isinstance(mesh, unreal.StaticMesh):
        raise RuntimeError(f"Import of {name} did not produce a static mesh (got {mesh})")
    return mesh


def main():
    with open(os.path.join(SOURCE_DIR, "materials.json"), encoding="utf-8") as handle:
        specs = json.load(handle)
    parent = unreal.load_asset("/Game/Materials/M_Solid")
    if parent is None:
        raise RuntimeError("/Game/Materials/M_Solid is missing - run Tools/setup-graphics.py first")
    paint = build_paint()
    # the outside of the body takes the paint with road grime; everything else the plain solid material
    instances = {name: material_instance(name, spec, paint if name in ("TramBlue", "TramWhite") else parent)
                 for name, spec in specs.items()}
    instances["TramGlass"] = build_glass()
    instances["TramFloor"] = build_floor()
    build_rain_glass()

    for name in MODULES:
        mesh = import_module(name)
        slots = mesh.get_editor_property("static_materials")
        for index, slot in enumerate(slots):
            slot_name = str(slot.get_editor_property("material_slot_name"))
            match = next((key for key in instances if slot_name.startswith(key)), None)
            if match is None:
                unreal.log_warning(f"import-tram: {name} slot {index} '{slot_name}' has no matching material")
                continue
            mesh.set_material(index, instances[match])
        # see-through glass is not for Nanite, and the modules are small
        settings = mesh.get_editor_property("nanite_settings")
        settings.set_editor_property("enabled", False)
        mesh.modify()
        mesh.set_editor_property("nanite_settings", settings)
        EAL.save_loaded_asset(mesh)
        box = mesh.get_bounding_box()
        unreal.log(f"import-tram: {name}: {len(slots)} materials, bounds "
                   f"min=({box.min.x:.1f}, {box.min.y:.1f}, {box.min.z:.1f}) max=({box.max.x:.1f}, {box.max.y:.1f}, {box.max.z:.1f})")

    # The importer also creates one plain material per Blender material; they are not used.
    for asset_path in EAL.list_assets(TRAM_DIR, recursive=True, include_folder=False):
        asset_name = asset_path.split("/")[-1].split(".")[0]
        if asset_name in specs:
            EAL.delete_asset(asset_path.split(".")[0])
    unreal.log("import-tram: done")


try:
    main()
except Exception:  # noqa: BLE001
    unreal.log_error("import-tram failed:\n" + traceback.format_exc())
    raise
