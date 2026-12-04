# Imports the sounds made by Tools/build-sounds.py into /Game/Sound.
#
#   UnrealEditor-Cmd.exe C:\Dev\Trampilot\Trampilot.uproject -run=pythonscript -script=C:\Dev\Trampilot\Tools\import-sounds.py
#
# Safe to run again after changing a sound.
import os
import traceback

import unreal

PROJECT_DIR = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
SOURCE_DIR = os.path.join(PROJECT_DIR, "RawData", "sounds")
SOUND_DIR = "/Game/Sound"
LOOPS = {"tram_motor", "tram_roll", "tram_squeal", "city", "rain_roof", "traffic"}
SOUNDS = ["tram_motor", "tram_roll", "tram_squeal", "tram_bell", "tram_brake", "door_chime", "door_move", "city", "rain_roof", "traffic"]


def main():
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    for name in SOUNDS:
        source = os.path.join(SOURCE_DIR, name + ".wav")
        if not os.path.isfile(source):
            raise RuntimeError(f"{source} is missing - run Tools/build-sounds.py first")
        task = unreal.AssetImportTask()
        task.set_editor_property("filename", source)
        task.set_editor_property("destination_path", SOUND_DIR)
        task.set_editor_property("destination_name", name)
        task.set_editor_property("automated", True)
        task.set_editor_property("replace_existing", True)
        task.set_editor_property("save", True)
        tools.import_asset_tasks([task])
        sound = unreal.load_asset(f"{SOUND_DIR}/{name}")
        if not isinstance(sound, unreal.SoundWave):
            raise RuntimeError(f"Import of {name} did not produce a sound (got {sound})")
        sound.set_editor_property("looping", name in LOOPS)
        unreal.EditorAssetLibrary.save_loaded_asset(sound)
        unreal.log(f"import-sounds: {name}: {sound.get_editor_property('duration'):.1f} s" + (", loop" if name in LOOPS else ""))
    unreal.log("import-sounds: done")


try:
    main()
except Exception:
    unreal.log_error("import-sounds: failed\n" + traceback.format_exc())
    raise
