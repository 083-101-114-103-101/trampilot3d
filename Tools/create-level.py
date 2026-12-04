# Creates the Limmatstrasse level with lighting and the generated route.
# Run (editor closed):
#   UnrealEditor-Cmd.exe C:\Dev\Trampilot\Trampilot.uproject -run=pythonscript -script=C:\Dev\Trampilot\Tools\create-level.py
import unreal

LEVEL = "/Game/Maps/Limmatstrasse"

level_subsystem = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)

if unreal.EditorAssetLibrary.does_asset_exist(LEVEL):
    unreal.log_warning(f"{LEVEL} already exists, leaving it unchanged")
else:
    if not level_subsystem.new_level(LEVEL):
        raise RuntimeError(f"Could not create {LEVEL}")

    def spawn(cls, location=(0, 0, 0), rotation=(0, 0, 0), label=None):
        actor = actors.spawn_actor_from_class(cls, unreal.Vector(*location), unreal.Rotator(*rotation))
        if label:
            actor.set_actor_label(label)
        return actor

    # Late-morning sun from the south-east (Rotator takes roll, pitch, yaw).
    sun = spawn(unreal.DirectionalLight, (0, 0, 5000), (0, -42, 125), "Sun")
    sun_light = sun.get_component_by_class(unreal.DirectionalLightComponent)
    sun_light.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
    sun_light.set_editor_property("intensity", 9.0)
    sun_light.set_editor_property("atmosphere_sun_light", True)

    spawn(unreal.SkyAtmosphere, label="SkyAtmosphere")

    sky = spawn(unreal.SkyLight, (0, 0, 1000), label="SkyLight")
    sky_light = sky.get_component_by_class(unreal.SkyLightComponent)
    sky_light.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
    sky_light.set_editor_property("real_time_capture", True)

    spawn(unreal.ExponentialHeightFog, label="HeightFog")
    spawn(unreal.PlayerStart, (0, 0, 300), label="PlayerStart")
    spawn(unreal.TrampilotRoute, label="Route_EscherWyss_Limmatplatz")

    if not level_subsystem.save_current_level():
        raise RuntimeError("Saving the level failed")
    unreal.log(f"Created {LEVEL}")
