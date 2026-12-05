# The name plates of the stop poles: an atlas of the public-transport stops' names (ZVV Haltestellen, canton of
# Zurich OGD, ogd-0140_giszhpub_zvv_haltestellen_p, RawData/zurich/zvv/haltestellen.geojson), black on white as the
# VBZ plates show them, drawn by Blender's own font. Writes
#   RawData/street_kit/T_Kit_StopNames.png      4096 x 4096: 16 columns x 64 rows of 256 x 64 px; cell 0 stays blank
#   RawData/zurich/zvv/stop_names.json          [[index, label, east, north], ...] (LV95) for cell_tram.py
# Cell i is column i % 16, row i // 16, row 0 at the top. Within the city the plate leaves the town out
# ("Zürich, Central" -> "Central"); elsewhere it keeps it ("Kilchberg ZH, Mönchhof").
#
#   blender -b --factory-startup --python Tools/build-stop-names.py
# With "-- --numbers" it draws the house numbers (Tools/zurich/house_numbers.py) into T_Kit_HouseNumbers.png, 64 x 64 cells
# of 64 x 64 px. With "-- --streets" it draws the streets' names instead (Tools/zurich/street_names.py's list) for the blue plates on
# the corner houses: RawData/street_kit/T_Kit_StreetNames.png, 4096 x 4096: 32 columns x 128 rows of 128 x 32 px.
import json
import os
import sys

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, "..", "RawData", "zurich", "zvv", "haltestellen.geojson")
NAMES_OUT = os.path.join(HERE, "..", "RawData", "zurich", "zvv", "stop_names.json")
ATLAS_OUT = os.path.join(HERE, "..", "RawData", "street_kit", "T_Kit_StopNames.png")
STREETS_IN = os.path.join(HERE, "..", "RawData", "zurich", "street_names.json")
STREETS_OUT = os.path.join(HERE, "..", "RawData", "street_kit", "T_Kit_StreetNames.png")
NUMBER_FONT = "C:/Program Files/Blender Foundation/Blender 5.3/5.3/datafiles/fonts/Inter.woff2"  # open font (OFL), ships with Blender
NUMBERS_IN = os.path.join(HERE, "..", "RawData", "zurich", "addresses", "house_numbers.json")
NUMBERS_OUT = os.path.join(HERE, "..", "RawData", "street_kit", "T_Kit_HouseNumbers.png")
COLUMNS, ROWS, CELL_W, CELL_H = 16, 64, 256, 64


def label_of(name):
    town, _, stop = name.partition(", ")
    return stop if town == "Zürich" and stop else name


def stop_rows():
    with open(SOURCE, encoding="utf-8") as handle:
        features = json.load(handle)["features"]
    stops = {}
    for feature in features:
        props = feature["properties"]
        name = str(props.get("chstname") or "").strip()
        if not name or name in stops:
            continue
        east, north = feature["geometry"]["coordinates"][:2]
        stops[name] = (label_of(name), float(east), float(north))
    names = sorted(stops)
    if len(names) >= COLUMNS * ROWS:
        raise RuntimeError(f"{len(names)} names do not fit the atlas")
    rows = [[i + 1, stops[n][0], round(stops[n][1], 1), round(stops[n][2], 1)] for i, n in enumerate(names)]
    with open(NAMES_OUT, "w", encoding="utf-8") as handle:
        json.dump(rows, handle, ensure_ascii=False)
    return rows


def main():
    global COLUMNS, ROWS, CELL_W, CELL_H
    streets = "--streets" in sys.argv
    numbers = "--numbers" in sys.argv
    if numbers:                                  # the house numbers: 64 x 64 cells of 64 x 64 px
        COLUMNS, ROWS, CELL_W, CELL_H = 64, 64, 64, 64
        with open(NUMBERS_IN, encoding="utf-8") as handle:
            rows = [[index, name, 0.0, 0.0] for index, name in json.load(handle)]
        out = NUMBERS_OUT
    elif streets:
        COLUMNS, ROWS, CELL_W, CELL_H = 32, 128, 128, 32
        with open(STREETS_IN, encoding="utf-8") as handle:
            rows = [[index, name, 0.0, 0.0] for index, name in json.load(handle)]
        out = STREETS_OUT
    else:
        rows = stop_rows()
        out = ATLAS_OUT
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    black = bpy.data.materials.new("Ink")
    black.diffuse_color = (0.0, 0.0, 0.0, 1.0)
    # the house numbers in Inter, thickened, whose 1 has its flag (the built-in font's 1 reads as an I on the small plate)
    bold = bpy.data.fonts.load(NUMBER_FONT) if numbers and os.path.exists(NUMBER_FONT) else None
    for index, label, _, _ in rows:
        column, row = index % COLUMNS, index // COLUMNS
        curve = bpy.data.curves.new(f"name{index}", "FONT")
        curve.body = label
        if bold:
            curve.font = bold
            curve.offset = 2.0                      # thickened outline: a bold weight, as on the enamel plates
        curve.align_x, curve.align_y = "CENTER", "CENTER"
        curve.size = 62.0 if numbers else 21.0 if streets else 42.0
        curve.materials.append(black)
        obj = bpy.data.objects.new(f"name{index}", curve)
        scene.collection.objects.link(obj)
        bpy.context.view_layer.update()
        width = obj.dimensions.x
        room = CELL_W - (8 if numbers else 10 if streets else 20)
        if width > room:                            # long names are squeezed to fit the plate
            obj.scale.x = room / width
        # pixel (x, y) from the top left; the camera looks down on the X-Y plane with +Y up
        obj.location = (column * CELL_W + CELL_W / 2, (ROWS - row) * CELL_H - CELL_H / 2 - 1.0, 0.0)
    camera_data = bpy.data.cameras.new("Atlas")
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = COLUMNS * CELL_W
    camera = bpy.data.objects.new("Atlas", camera_data)
    camera.location = (COLUMNS * CELL_W / 2, ROWS * CELL_H / 2, 100.0)
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "FLAT"
    scene.display.shading.color_type = "MATERIAL"
    scene.display.shading.background_type = "VIEWPORT"
    scene.display.shading.background_color = (1.0, 1.0, 1.0)
    scene.world = bpy.data.worlds.new("White")
    scene.world.color = (1.0, 1.0, 1.0)
    scene.view_settings.view_transform = "Standard"
    scene.render.resolution_x, scene.render.resolution_y = COLUMNS * CELL_W, ROWS * CELL_H
    scene.render.film_transparent = False
    scene.display.render_aa = "8"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.filepath = out
    bpy.ops.render.render(write_still=True)
    print(f"build-stop-names: {len(rows)} names -> {out}")


main()
