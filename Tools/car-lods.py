"""Gives the car models (Content/Street/SM_Car_*) reduced levels of detail.

The cars are not Nanite (M_CarBeam is additive, which Nanite cannot draw) and came with one level of detail, some
10 000 triangles each. With the city cells' parked cars (a few thousand within ParkedRadius of the camera) every car
was drawn in full, in the main pass and in each shadow cascade: about 8 fps in the cab. Here each model gets two
reduced levels: about a third of the triangles from a screen size of 0.25, about a tenth from 0.08.
Tools/import-street.py does the same when it imports the cars.

    UnrealEditor-Cmd Trampilot.uproject -run=pythonscript -script=Tools/car-lods.py -unattended -nosplash
"""
import unreal

STREET_DIR = "/Game/Street"
CARS = ("SM_Car_Hatch", "SM_Car_Estate", "SM_Car_Van", "SM_Car_Sedan", "SM_Car_City", "SM_Car_Suv", "SM_Car_Coupe",
        "SM_Car_Mpv", "SM_Car_Taxi", "SM_Car_Box", "SM_Car_Micro", "SM_Car_Fastback", "SM_Car_Sprinter",
        "SM_Car_LargeSuv", "SM_Car_Bus", "SM_Car_Refuse")
LODS = ((1.0, 1.0), (0.35, 0.25), (0.10, 0.08))     # (share of the triangles, screen size)


def set_car_lods(mesh):
    """Two reduced levels of detail on a car model (and saves nothing)."""
    options = unreal.StaticMeshReductionOptions()
    settings = []
    for share, screen in LODS:
        setting = unreal.StaticMeshReductionSettings()
        setting.set_editor_property("percent_triangles", share)
        setting.set_editor_property("screen_size", screen)
        settings.append(setting)
    options.set_editor_property("reduction_settings", settings)
    options.set_editor_property("auto_compute_lod_screen_size", False)
    subsystem = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem) or unreal.StaticMeshEditorSubsystem()
    return subsystem.set_lods(mesh, options)


def main():
    for name in CARS:
        path = f"{STREET_DIR}/{name}"
        mesh = unreal.EditorAssetLibrary.load_asset(path)
        if not isinstance(mesh, unreal.StaticMesh):
            unreal.log_warning(f"car-lods: {path} missing")
            continue
        count = set_car_lods(mesh)
        unreal.EditorAssetLibrary.save_loaded_asset(mesh)
        try:
            triangles = [mesh.get_num_triangles(lod) for lod in range(mesh.get_num_lods())]
        except AttributeError:
            triangles = "?"
        unreal.log(f"car-lods: {name}: {count} levels, triangles {triangles}")
    unreal.log("car-lods: done")


if __name__ == "__main__":
    main()
