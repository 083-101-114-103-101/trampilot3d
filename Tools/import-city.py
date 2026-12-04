# Imports the real-city meshes built by Tools/zurich/build_city.py into /Game/City.
#
#   UnrealEditor-Cmd.exe C:\Dev\Trampilot\Trampilot.uproject -run=pythonscript -script=C:\Dev\Trampilot\Tools\import-city.py
#
# For every mesh in RawData/zurich/build/city.json: the baked photo texture, the mesh (Nanite) and a
# material instance of M_CityPhoto (created by Tools/setup-graphics.py). Ground tiles show the photo.
# Building shells (Tools/zurich/build_facades.py) show it on the roofs only; their walls use the clean wall
# materials of Tools/import-facades.py, coloured by the mesh's vertex colours. Meshes whose source files
# did not change are skipped; assets that are no longer part of the build are deleted.
# ATrampilotRoute picks up every static mesh in /Game/City when the level starts.
# A shell can hold buildings the city's roof model lacks (Tools/zurich/fresh_buildings.py): they have no roof photo,
# their roofs lie in the slot "Roof" and get M_CellRoof, the roof material of the city cells (Tools/import-cells.py).
# Works while the editor is open (it only touches /Game/City).
import json
import os
import traceback

import unreal

PROJECT_DIR = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
SOURCE_DIR = os.path.join(PROJECT_DIR, "RawData", "zurich", "build")
CITY_DIR = "/Game/City"
STAMP_FILE = os.path.join(SOURCE_DIR, "imported.json")
GROUND_BRIGHTNESS = 0.42
BUILDING_BRIGHTNESS = 0.7
LOOK = f"{GROUND_BRIGHTNESS}-{BUILDING_BRIGHTNESS}-walls2"   # part of the change stamp: new values re-import everything
WALL_MATERIALS = {"Wall_Plaster": "/Game/Materials/M_Wall_Plaster", "Wall_Brick": "/Game/Materials/M_Wall_Brick",
                  "Wall_Concrete": "/Game/Materials/M_Wall_Concrete", "Wall_Panel": "/Game/Materials/M_Wall_Panel",
                  "Wall_Tile": "/Game/Materials/M_Wall_Tile", "Wall_Stone": "/Game/Materials/M_Wall_Stone"}

ROOF_MATERIALS = ("/Game/Materials/M_CellRoof", "/Game/Materials/M_Wall_Concrete")   # the first that exists

ASSET_TOOLS = unreal.AssetToolsHelpers.get_asset_tools()
MEL = unreal.MaterialEditingLibrary
EAL = unreal.EditorAssetLibrary

# -Only=CB_0_0 on the command line imports just the meshes whose name starts with that (for a quick test)
ONLY = next((part.split("=", 1)[1] for part in unreal.SystemLibrary.get_command_line().split() if part.lower().startswith("-only=")), "")


def import_file(source, folder, name):
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", source)
    task.set_editor_property("destination_path", folder)
    task.set_editor_property("destination_name", name)
    task.set_editor_property("automated", True)
    task.set_editor_property("replace_existing", True)
    task.set_editor_property("save", True)
    ASSET_TOOLS.import_asset_tasks([task])
    return unreal.load_asset(f"{folder}/{name}")


def main():
    with open(os.path.join(SOURCE_DIR, "city.json"), encoding="utf-8") as handle:
        meshes = json.load(handle)["meshes"]
    stamps = {}
    if os.path.isfile(STAMP_FILE):
        with open(STAMP_FILE, encoding="utf-8") as handle:
            stamps = json.load(handle)
    parent = unreal.load_asset("/Game/Materials/M_CityPhoto")
    if parent is None:
        raise RuntimeError("/Game/Materials/M_CityPhoto is missing - run Tools/setup-graphics.py first")

    ground_parent = unreal.load_asset("/Game/Materials/M_GroundClean")
    if ground_parent is None:
        raise RuntimeError("/Game/Materials/M_GroundClean is missing - run Tools/setup-graphics.py first")
    wanted = set()
    imported = 0
    for entry in meshes:
        name = entry["name"]
        folder = f"{CITY_DIR}/{'Ground' if entry['kind'] == 'ground' else 'Buildings'}"
        mesh_name, texture_name, material_name = f"SM_{name}", f"T_{name}", f"MI_{name}"
        wanted.update((mesh_name, texture_name, material_name))
        fbx = os.path.join(SOURCE_DIR, name + ".fbx")
        jpg = os.path.join(SOURCE_DIR, name + ".jpg")
        if ONLY and not name.startswith(ONLY):
            continue
        ground = entry["kind"] == "ground"
        photo_stamp = f"{os.path.getsize(fbx)}-{os.path.getsize(jpg)}-{GROUND_BRIGHTNESS}-{BUILDING_BRIGHTNESS}"
        # a building shell changes with the facade description even when its size on disk stays the same
        stamp = photo_stamp + "-cover" if ground else f"{photo_stamp}-{int(os.path.getmtime(fbx))}-{LOOK}"
        if stamps.get(name) == stamp and EAL.does_asset_exist(f"{folder}/{mesh_name}"):
            continue

        # the photo itself only changes with a new bake
        texture_stamp = f"{os.path.getsize(jpg)}"
        known = stamps.get(name + ".jpg")
        if known is None and name in stamps:
            known = (stamps[name].split("-") + [""])[1]     # older stamps: mesh size, photo size, ...
        if known == texture_stamp and EAL.does_asset_exist(f"{folder}/{texture_name}"):
            texture = unreal.load_asset(f"{folder}/{texture_name}")
        else:
            texture = import_file(jpg, folder, texture_name)
        stamps[name + ".jpg"] = texture_stamp
        material_path = f"{folder}/{material_name}"
        material = unreal.load_asset(material_path) if EAL.does_asset_exist(material_path) else ASSET_TOOLS.create_asset(
            material_name, folder, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
        MEL.set_material_instance_parent(material, ground_parent if ground else parent)
        MEL.set_material_instance_texture_parameter_value(material, "Texture", texture)
        # The photos show surfaces lit by the sun of the flight day. The game lights them again, so they are
        # darkened to something closer to the bare surface colour; asphalt needs more of that than facades.
        MEL.set_material_instance_scalar_parameter_value(material, "Brightness", GROUND_BRIGHTNESS if ground else BUILDING_BRIGHTNESS)
        MEL.set_material_instance_scalar_parameter_value(material, "Roughness", 0.8 if ground else 0.85)
        MEL.update_material_instance(material)
        EAL.save_loaded_asset(material)

        mesh = import_file(fbx, folder, mesh_name)
        if not isinstance(mesh, unreal.StaticMesh):
            raise RuntimeError(f"Import of {fbx} did not produce a static mesh")
        # Ground: one surface with the photo. Buildings (Tools/zurich/build_facades.py): roofs in the slot
        # "Photo", walls in a slot per wall material ("Wall_Plaster", ...) with clean shared materials.
        slots = mesh.get_editor_property("static_materials")
        for index, slot in enumerate(slots):
            slot_name = str(slot.get_editor_property("material_slot_name"))
            wall = next((key for key in WALL_MATERIALS if slot_name.startswith(key)), None)
            if wall:
                wall_material = unreal.load_asset(WALL_MATERIALS[wall])
                if wall_material is None:
                    raise RuntimeError(f"{WALL_MATERIALS[wall]} is missing - run Tools/import-facades.py first")
                mesh.set_material(index, wall_material)
            elif slot_name.startswith("Roof"):
                # the roof colour comes with the vertex colour
                mesh.set_material(index, next(unreal.load_asset(path) for path in ROOF_MATERIALS if EAL.does_asset_exist(path)))
            else:
                mesh.set_material(index, material)
        EAL.save_loaded_asset(mesh)
        if imported == 0:
            box = mesh.get_bounding_box()
            unreal.log(f"import-city: {mesh_name}: slots {[str(s.get_editor_property('material_slot_name')) for s in slots]}, "
                       f"x {box.min.x:.0f}..{box.max.x:.0f}, y {box.min.y:.0f}..{box.max.y:.0f} cm "
                       f"(expected x {entry['min'][0] * 100:.0f}..{entry['max'][0] * 100:.0f}, "
                       f"y {-entry['max'][1] * 100:.0f}..{-entry['min'][1] * 100:.0f})")
        stamps[name] = stamp
        imported += 1
        if imported % 10 == 0:
            unreal.log(f"import-city: {imported} meshes imported")
            with open(STAMP_FILE, "w", encoding="utf-8") as handle:
                json.dump(stamps, handle)

    # Structures rebuilt by hand-written generators (Tools/zurich/build_viaduct.py): SX_*.fbx in the same frame.
    solid = unreal.load_asset("/Game/Materials/M_Solid")
    def solid_instance(name, colour, roughness, metallic=0.0):
        path = f"{CITY_DIR}/Structures/{name}"
        instance = unreal.load_asset(path) if EAL.does_asset_exist(path) else ASSET_TOOLS.create_asset(
            name, f"{CITY_DIR}/Structures", unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
        MEL.set_material_instance_parent(instance, solid)
        MEL.set_material_instance_vector_parameter_value(instance, "Color", unreal.LinearColor(*colour, 1.0))
        MEL.set_material_instance_scalar_parameter_value(instance, "Roughness", roughness)
        MEL.set_material_instance_scalar_parameter_value(instance, "Metallic", metallic)
        MEL.update_material_instance(instance)
        EAL.save_loaded_asset(instance)
        wanted.add(name)
        return instance
    structure_materials = {"Steel": solid_instance("MI_StructureSteel", (0.09, 0.11, 0.10), 0.5, 0.6),
                           # shop windows: the lit shops behind them show as a warm grey, less of a mirror
                           "Glass": solid_instance("MI_StructureGlass", (0.045, 0.045, 0.043), 0.08),
                           "Sign": solid_instance("MI_StructureSign", (0.70, 0.70, 0.68), 0.6)}
    for key, path in WALL_MATERIALS.items():
        structure_materials[key] = unreal.load_asset(path)
    for file_name in sorted(os.listdir(SOURCE_DIR)):
        if not (file_name.startswith("SX_") and file_name.endswith(".fbx")):
            continue
        name = file_name[:-4]
        wanted.add(name)
        stamp = f"{os.path.getsize(os.path.join(SOURCE_DIR, file_name))}-{int(os.path.getmtime(os.path.join(SOURCE_DIR, file_name)))}"
        if stamps.get(name) == stamp and EAL.does_asset_exist(f"{CITY_DIR}/Structures/{name}"):
            continue
        mesh = import_file(os.path.join(SOURCE_DIR, file_name), f"{CITY_DIR}/Structures", name)
        if not isinstance(mesh, unreal.StaticMesh):
            raise RuntimeError(f"Import of {name} did not produce a static mesh")
        for index, slot in enumerate(mesh.get_editor_property("static_materials")):
            slot_name = str(slot.get_editor_property("material_slot_name"))
            match = next((key for key in structure_materials if slot_name.startswith(key)), None)
            if match:
                mesh.set_material(index, structure_materials[match])
        EAL.save_loaded_asset(mesh)
        stamps[name] = stamp
        imported += 1
        unreal.log(f"import-city: structure {name}")

    # Remove what is no longer part of the build, including the plain materials the importer creates.
    removed = 0
    for asset_path in EAL.list_assets(CITY_DIR, recursive=True, include_folder=False):
        if asset_path.startswith(f"{CITY_DIR}/Cells/"):
            continue                                  # the city cells belong to Tools/import-cells.py
        if asset_path.split("/")[-1].split(".")[0] not in wanted:
            EAL.delete_asset(asset_path.split(".")[0])
            removed += 1
    with open(STAMP_FILE, "w", encoding="utf-8") as handle:
        json.dump({name: stamp for name, stamp in stamps.items() if f"SM_{name.replace('.jpg', '')}" in wanted or name in wanted}, handle)
    unreal.log(f"import-city: done, {imported} imported, {len(meshes) - imported} unchanged, {removed} old assets removed")


try:
    main()
except Exception:  # noqa: BLE001
    unreal.log_error("import-city failed:\n" + traceback.format_exc())
    raise
