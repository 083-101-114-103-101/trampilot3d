# Imports the people built by Tools/build-people.py into /Game/People.
#
#   UnrealEditor-Cmd.exe C:\Dev\Trampilot\Trampilot.uproject -run=pythonscript -script=C:\Dev\Trampilot\Tools\import-people.py
#
# For every person: the eleven body parts as static meshes (SM_<person>_<part>) and one material instance per
# surface (skin, suit, shoes, hair, eyes) with the picture MakeHuman's asset pack provides for it.
# ATrampilotTraffic places the parts as instances and poses them. Safe to run again.
import json
import os
import traceback

import unreal

PROJECT_DIR = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
SOURCE_DIR = os.path.join(PROJECT_DIR, "RawData", "people")
PEOPLE_DIR = "/Game/People"

ASSET_TOOLS = unreal.AssetToolsHelpers.get_asset_tools()
MEL = unreal.MaterialEditingLibrary
SET_USAGE = getattr(MEL, "set_base_material_usage", None) or MEL.set_material_usage   # renamed in UE 5.8
EAL = unreal.EditorAssetLibrary
MP = unreal.MaterialProperty

#            longest side of the picture in the game, roughness, how much the shade varies from person to person
SURFACES = {
    "Skin": (1024, 0.55, 0.0),
    "Suit": (1024, 0.85, 1.0),
    "Shoes": (512, 0.55, 0.6),
    "Hair": (1024, 0.75, 0.0),
    "Eyes": (256, 0.25, 0.0),
}


def import_files(sources):
    """sources: [(file, asset name)]; imports them all in one go."""
    tasks = []
    for source, name in sources:
        task = unreal.AssetImportTask()
        task.set_editor_property("filename", source)
        task.set_editor_property("destination_path", PEOPLE_DIR)
        task.set_editor_property("destination_name", name)
        task.set_editor_property("automated", True)
        task.set_editor_property("replace_existing", True)
        task.set_editor_property("save", True)
        tasks.append(task)
    ASSET_TOOLS.import_asset_tasks(tasks)


def open_material(name):
    path = f"{PEOPLE_DIR}/{name}"
    if EAL.does_asset_exist(path):
        material = unreal.load_asset(path)
        MEL.delete_all_material_expressions(material)
        return material
    return ASSET_TOOLS.create_asset(name, PEOPLE_DIR, unreal.Material, unreal.MaterialFactoryNew())


def build_material(name, hair):
    """Picture times a shade. The shade comes from the instance's custom data 3, a random number that all parts
    of one person share, so that two people in the same clothes do not look the same.
    Hair is cut out by the picture's alpha and seen from both sides."""
    material = open_material(name)

    def expression(cls, **properties):
        node = MEL.create_material_expression(material, cls, 0, 0)
        for key, value in properties.items():
            node.set_editor_property(key, value)
        return node

    if hair:
        material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
        material.set_editor_property("two_sided", True)
    picture = expression(unreal.MaterialExpressionTextureSampleParameter2D, parameter_name="Texture")
    picture.set_editor_property("texture", unreal.load_asset("/Engine/EngineResources/DefaultTexture"))
    random = expression(unreal.MaterialExpressionPerInstanceCustomData, data_index=3, const_default_value=0.5)
    vary = expression(unreal.MaterialExpressionScalarParameter, parameter_name="Vary", default_value=0.0)
    tint = expression(unreal.MaterialExpressionVectorParameter, parameter_name="Tint", default_value=unreal.LinearColor(1.0, 1.0, 1.0, 1.0))
    shade = expression(unreal.MaterialExpressionCustom)
    # P (custom data 0-2): the colour of this person's clothes for the season, applied to the clothes only (Vary 1)
    shade.set_editor_property("code", "return C * T * lerp(1.0, lerp(0.55, 1.12, R), V) * lerp(float3(1.0, 1.0, 1.0), P, step(0.99, V));")
    shade.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    inputs = []
    for input_name in ("C", "T", "R", "V", "P"):
        custom_input = unreal.CustomInput()
        custom_input.set_editor_property("input_name", input_name)
        inputs.append(custom_input)
    shade.set_editor_property("inputs", inputs)
    MEL.connect_material_expressions(picture, "RGB", shade, "C")
    MEL.connect_material_expressions(tint, "", shade, "T")
    MEL.connect_material_expressions(random, "", shade, "R")
    MEL.connect_material_expressions(vary, "", shade, "V")
    MEL.connect_material_expressions(expression(unreal.MaterialExpressionPerInstanceCustomData3Vector, data_index=0,
                                                const_default_value=unreal.LinearColor(1.0, 1.0, 1.0, 1.0)), "", shade, "P")
    MEL.connect_material_property(shade, "", MP.MP_BASE_COLOR)
    roughness = expression(unreal.MaterialExpressionScalarParameter, parameter_name="Roughness", default_value=0.8)
    MEL.connect_material_property(roughness, "", MP.MP_ROUGHNESS)
    MEL.connect_material_property(expression(unreal.MaterialExpressionConstant, r=0.3), "", MP.MP_SPECULAR)
    if hair:
        MEL.connect_material_property(picture, "A", MP.MP_OPACITY_MASK)
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_NANITE)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    return material


def texture_asset(source, size, wanted):
    name = "T_" + os.path.splitext(os.path.basename(source))[0].replace("-", "_").replace(" ", "_")
    path = f"{PEOPLE_DIR}/{name}"
    wanted.add(name)
    if not EAL.does_asset_exist(path):
        import_files([(source, name)])
    texture = unreal.load_asset(path)
    if texture is None:
        raise RuntimeError(f"Import of {source} failed")
    if texture.get_editor_property("max_texture_size") != size:
        texture.set_editor_property("max_texture_size", size)
        EAL.save_loaded_asset(texture)
    return texture


def material_instance(name, parent, texture, roughness, vary):
    path = f"{PEOPLE_DIR}/{name}"
    instance = unreal.load_asset(path) if EAL.does_asset_exist(path) else ASSET_TOOLS.create_asset(
        name, PEOPLE_DIR, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    MEL.set_material_instance_parent(instance, parent)
    MEL.set_material_instance_texture_parameter_value(instance, "Texture", texture)
    MEL.set_material_instance_scalar_parameter_value(instance, "Roughness", roughness)
    MEL.set_material_instance_scalar_parameter_value(instance, "Vary", vary)
    MEL.update_material_instance(instance)
    EAL.save_loaded_asset(instance)
    return instance


def main():
    manifest_file = os.path.join(SOURCE_DIR, "people.json")
    if not os.path.isfile(manifest_file):
        raise RuntimeError(f"{manifest_file} is missing - run Tools/build-people.py in Blender first")
    with open(manifest_file, encoding="utf-8") as handle:
        manifest = json.load(handle)
    surface_material = build_material("M_Person", hair=False)
    hair_material = build_material("M_PersonHair", hair=True)
    wanted = {"M_Person", "M_PersonHair"}
    for person, entry in manifest.items():
        materials = {}
        for surface, source in entry["textures"].items():
            size, roughness, vary = SURFACES[surface]
            texture = texture_asset(source, size, wanted)
            name = f"MI_{person}_{surface}"
            wanted.add(name)
            materials[surface] = material_instance(name, hair_material if surface == "Hair" else surface_material, texture, roughness, vary)
        names = [f"SM_{person}_{part}" for part in entry["parts"]]
        import_files([(os.path.join(SOURCE_DIR, name + ".fbx"), name) for name in names])
        triangles = 0
        for name in names:
            wanted.add(name)
            mesh = unreal.load_asset(f"{PEOPLE_DIR}/{name}")
            if not isinstance(mesh, unreal.StaticMesh):
                raise RuntimeError(f"Import of {name} did not produce a static mesh")
            settings = mesh.get_editor_property("nanite_settings")
            settings.set_editor_property("enabled", True)      # a few hundred people of 30 000 triangles each
            mesh.modify()
            mesh.set_editor_property("nanite_settings", settings)   # the property change rebuilds the mesh
            for index, slot in enumerate(mesh.get_editor_property("static_materials")):
                slot_name = str(slot.get_editor_property("material_slot_name"))
                match = next((key for key in materials if slot_name.startswith(key)), None)
                if match:
                    mesh.set_material(index, materials[match])
            EAL.save_loaded_asset(mesh)
            triangles += mesh.get_num_triangles(0)
        unreal.log(f"import-people: {person}: {len(names)} parts, {triangles} triangles")
    # plain materials and pictures the importer made on the way
    for asset_path in EAL.list_assets(PEOPLE_DIR, recursive=True, include_folder=False):
        if asset_path.split("/")[-1].split(".")[0] not in wanted:
            EAL.delete_asset(asset_path.split(".")[0])
    unreal.log("import-people: done")


try:
    main()
except Exception:  # noqa: BLE001
    unreal.log_error("import-people failed:\n" + traceback.format_exc())
    raise
