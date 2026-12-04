# Imports the orthophoto of the land round the section (Tools/zurich/fetch_ortho.py) and builds M_Hinterland:
# the photo draped over the terrain ring by world position, the old flat colour beyond it, fading into the haze.
#
#   UnrealEditor-Cmd.exe Trampilot.uproject -run=pythonscript -script=C:\Dev\Trampilot\Tools\import-hinterland.py
import json
import os

import unreal

PROJECT_DIR = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
PHOTO = os.path.join(PROJECT_DIR, "RawData", "zurich", "ortho", "swissimage_1m.png")
DATA = os.path.join(PROJECT_DIR, "Content", "Data", "Hinterland_EscherWyss_Limmatplatz.json")
MAT_DIR = "/Game/Materials"
ASSET_TOOLS = unreal.AssetToolsHelpers.get_asset_tools()
MEL = unreal.MaterialEditingLibrary
EAL = unreal.EditorAssetLibrary
MP = unreal.MaterialProperty


def main():
    with open(DATA, encoding="utf-8") as handle:
        ortho = json.load(handle)["ortho"]
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", PHOTO)
    task.set_editor_property("destination_path", MAT_DIR)
    task.set_editor_property("destination_name", "T_Hinterland")
    task.set_editor_property("automated", True)
    task.set_editor_property("replace_existing", True)
    task.set_editor_property("save", True)
    ASSET_TOOLS.import_asset_tasks([task])
    texture = unreal.load_asset(f"{MAT_DIR}/T_Hinterland")
    texture.set_editor_property("address_x", unreal.TextureAddress.TA_CLAMP)
    texture.set_editor_property("address_y", unreal.TextureAddress.TA_CLAMP)
    texture.set_editor_property("mip_gen_settings", unreal.TextureMipGenSettings.TMGS_FROM_TEXTURE_GROUP)
    EAL.save_loaded_asset(texture)

    path = f"{MAT_DIR}/M_Hinterland"
    if EAL.does_asset_exist(path):
        material = unreal.load_asset(path)
        MEL.delete_all_material_expressions(material)
    else:
        material = ASSET_TOOLS.create_asset("M_Hinterland", MAT_DIR, unreal.Material, unreal.MaterialFactoryNew())
    uv = MEL.create_material_expression(material, unreal.MaterialExpressionCustom, -700, 0)
    # world cm -> local metres (y north = -Unreal Y) -> 0..1 across the photo
    uv.set_editor_property("code", f"float x = P.x / 100.0, y = -P.y / 100.0; "
                                   f"return float2((x - ({ortho['x0']})) / {ortho['width']}, (({ortho['y1']}) - y) / {ortho['height']});")
    uv.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT2)
    custom_input = unreal.CustomInput()
    custom_input.set_editor_property("input_name", "P")
    uv.set_editor_property("inputs", [custom_input])
    MEL.connect_material_expressions(MEL.create_material_expression(material, unreal.MaterialExpressionWorldPosition, -1000, 0), "", uv, "P")
    photo = MEL.create_material_expression(material, unreal.MaterialExpressionTextureSample, -400, 0)
    photo.set_editor_property("texture", texture)
    MEL.connect_material_expressions(uv, "", photo, "UVs")
    mix = MEL.create_material_expression(material, unreal.MaterialExpressionCustom, -150, 0)
    # inside the photo the ground as photographed (a little darker: the photo carries the sun of its flight);
    # outside it the vertex colour of the ring, blended over 150 m
    mix.set_editor_property("code", "float2 e = min(UV, 1.0 - UV); float inside = saturate(min(e.x * W, e.y * H) / 150.0); "
                                    "return lerp(V, C * 0.85, inside);")
    mix.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    inputs = []
    for name in ("UV", "C", "V", "W", "H"):
        custom_input = unreal.CustomInput()
        custom_input.set_editor_property("input_name", name)
        inputs.append(custom_input)
    mix.set_editor_property("inputs", inputs)
    MEL.connect_material_expressions(uv, "", mix, "UV")
    MEL.connect_material_expressions(photo, "RGB", mix, "C")
    MEL.connect_material_expressions(MEL.create_material_expression(material, unreal.MaterialExpressionVertexColor, -400, 250), "", mix, "V")
    for index, (name, value) in enumerate((("W", ortho["width"]), ("H", ortho["height"]))):
        constant = MEL.create_material_expression(material, unreal.MaterialExpressionConstant, -400, 350 + index * 60)
        constant.set_editor_property("r", float(value))
        MEL.connect_material_expressions(constant, "", mix, name)
    MEL.connect_material_property(mix, "", MP.MP_BASE_COLOR)
    rough = MEL.create_material_expression(material, unreal.MaterialExpressionConstant, -150, 200)
    rough.set_editor_property("r", 0.9)
    MEL.connect_material_property(rough, "", MP.MP_ROUGHNESS)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    unreal.log("import-hinterland: done")


main()
