# Imports city cells of level C0 (Tools/zurich/build_cells.py) into /Game/City/Cells/<id>/.
#
#   UnrealEditor-Cmd.exe C:\Dev\Trampilot\Trampilot.uproject -run=pythonscript -script=C:\Dev\Trampilot\Tools\import-cells.py -CellPilot=16
#   ... -Cells=C_1_2,C_1_1     these cells
#   ... -CellPilot=16          the 16 city cells nearest the route that the route build does not cover (one patch,
#                              the same choice as build_cell.py --pilot)
#   ... -NearRoute=2500        every cell within 2500 m of the route (route_dist of RawData/zurich/cells.json)
#   ... -Materials             build M_CellGround, M_CellRoof, M_CellWall and M_CellFar again (done when missing)
#   ... -WallMaterial          build M_CellWall again
#   ... -ListOnly              import nothing, only write the game's files again
#
# Per cell: SM_GR_<id> (ground; the land survey's cover comes as vertex colour and is shown by M_CellGround with
# the asphalt, pavement, grass and water of M_GroundClean) and SM_CB_<id> (plain LoD2 shells: walls with
# M_CellWall with rows of windows, roofs with M_CellRoof, both coloured per building by the vertex colour). Both Nanite.
# Cells whose files did not change are skipped. The route's own import (Tools/import-city.py) is not touched.
# A cell that lies wholly under the route build's ground has no ground file (build_cell.py), only shells.
# At the end the game's files are written (UTrampilotCityCells reads them and loads cells round the camera):
#   Content/Data/Cells_<route>.json   every cell of the city (all of cells.json), one line each: its square, the
#                                     asset paths where it is imported ("" where not), the number of its trees
#   Content/Data/Cells_<route>.far    the far ground: the far.bin of every cell one after the other (17 x 17
#                                     heights as int16 decimetres, then 17 x 17 x 3 bytes of ground cover); the
#                                     game shows it where a cell is not loaded
#   Content/Data/Cells/<id>.json      the trees of an imported cell (trees.json of the build)
# The buildings of the far city are not imported: Tools/zurich/build_far.py writes them for all cells into
# Content/Data/CellBuildings_<route>.far and the game makes its meshes from that. Their material M_CellFar is built
# here (with -Materials, or when it is missing).
import json
import math
import os
import re
import traceback

import unreal

PROJECT_DIR = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
RAW_DIR = os.path.join(PROJECT_DIR, "RawData", "zurich")
SOURCE_DIR = os.path.join(RAW_DIR, "cells")
STAMP_FILE = os.path.join(SOURCE_DIR, "imported.json")
CELLS_DIR = "/Game/City/Cells"
MAT_DIR = "/Game/Materials"
TEX_DIR = "/Game/Textures"
LOOK = "c0-2"            # part of the change stamp: a new value imports everything again

ASSET_TOOLS = unreal.AssetToolsHelpers.get_asset_tools()
MEL = unreal.MaterialEditingLibrary
SET_USAGE = getattr(MEL, "set_base_material_usage", None) or MEL.set_material_usage
EAL = unreal.EditorAssetLibrary
MP = unreal.MaterialProperty
CMOT = unreal.CustomMaterialOutputType

COMMAND_LINE = unreal.SystemLibrary.get_command_line().split()


def argument(name, default=""):
    return next((part.split("=", 1)[1] for part in COMMAND_LINE if part.lower().startswith(f"-{name.lower()}=")), default)


def flag(name):
    return any(part.lower() == f"-{name.lower()}" for part in COMMAND_LINE)


# --------------------------------------------------------------------------- materials

def node(material, cls, **props):
    expression = MEL.create_material_expression(material, cls, 0, 0)
    for key, value in props.items():
        expression.set_editor_property(key, value)
    return expression


def link(source, output_name, target, target_input):
    if not MEL.connect_material_expressions(source, output_name, target, target_input):
        raise RuntimeError(f"Cannot connect {source.get_name()}.{output_name} -> {target.get_name()}.{target_input}")


def output(source, output_name, material_property):
    if not MEL.connect_material_property(source, output_name, material_property):
        raise RuntimeError(f"Cannot connect {source.get_name()}.{output_name} to {material_property}")


def constant(material, value):
    return node(material, unreal.MaterialExpressionConstant, r=value)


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
    custom_outputs = []
    for name, kind in extra_outputs:
        custom_output = unreal.CustomOutput()
        custom_output.set_editor_property("output_name", name)
        custom_output.set_editor_property("output_type", kind)
        custom_outputs.append(custom_output)
    if custom_outputs:
        expression.set_editor_property("additional_outputs", custom_outputs)
    return expression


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
    SET_USAGE(material, unreal.MaterialUsage.MATUSAGE_NANITE)
    MEL.layout_material_expressions(material)
    MEL.recompile_material(material)
    EAL.save_loaded_asset(material)
    unreal.log(f"import-cells: built {material.get_name()}")


def weather(material, name):
    """A scalar of MPC_Weather (Wetness, Snow, Autumn: made by Tools/setup-graphics.py)."""
    collection = unreal.load_asset(f"{MAT_DIR}/MPC_Weather")
    if collection is None:
        raise RuntimeError("MPC_Weather is missing - run Tools/setup-graphics.py first")
    expression = node(material, unreal.MaterialExpressionCollectionParameter)
    expression.set_editor_property("collection", collection)
    expression.set_editor_property("parameter_name", name)
    return expression


def shared_code(name):
    """A block of material code from Tools/setup-graphics.py, so the cells look like the route's ground and roofs
    and follow them when they change."""
    with open(os.path.join(PROJECT_DIR, "Tools", "setup-graphics.py"), encoding="utf-8") as handle:
        found = re.search(name + r' = """(.*?)"""', handle.read(), re.S)
    if not found:
        raise RuntimeError(f"{name} not found in Tools/setup-graphics.py")
    return found.group(1)


def texture(name):
    found = unreal.load_asset(f"{TEX_DIR}/{name}")
    if found is None:
        raise RuntimeError(f"{TEX_DIR}/{name} is missing - run Tools/setup-graphics.py first")
    return found


def sample(material, tex, uv):
    expression = node(material, unreal.MaterialExpressionTextureSample)
    expression.set_editor_property("texture", tex)
    link(uv, "", expression, "UVs")
    return expression


WET_CODE = "Rough = R * lerp(1.0, 0.22, Wet); return C * lerp(1.0, 0.68, Wet);"     # as wet_surface in setup-graphics.py


def build_cell_ground():
    """M_GroundClean with the cover read from the vertex colour instead of a picture per tile. The colour holds
    the share of each cover in the 2 m round a vertex; it is steepened so a kerb line is about 0.7 m of blend
    and not 2 m."""
    material = open_material("M_CellGround")
    vertex = node(material, unreal.MaterialExpressionVertexColor)
    cover = custom(material, "return saturate((C - 0.5) * 3.0 + 0.5);", CMOT.CMOT_FLOAT3, ["C"])
    link(vertex, "", cover, "C")
    world = node(material, unreal.MaterialExpressionWorldPosition)

    def scaled(divisor):
        expression = custom(material, f"return P.xy / {divisor};", CMOT.CMOT_FLOAT2, ["P"])
        link(world, "", expression, "P")
        return expression

    uv = scaled(300.0)
    road = sample(material, texture("T_Asphalt031_Color"), uv)
    road_normal = sample(material, texture("T_Asphalt031_Normal"), uv)
    road_rough = sample(material, texture("T_Asphalt031_Roughness"), uv)
    paved = sample(material, texture("T_Concrete034_Color"), scaled(350.0))
    noise = unreal.load_asset("/Engine/EngineMaterials/Good64x64TilingNoiseHighFreq")
    macro = sample(material, noise, scaled(16000.0))
    fine = sample(material, noise, scaled(900.0))
    ground = custom(material, shared_code("GROUND_CODE"), CMOT.CMOT_FLOAT3,
                    ["Cover", "Road", "Paved", "Macro", "Fine", "RoadRough", "Autumn", "Snow", "Wet"],
                    [("Rough", CMOT.CMOT_FLOAT1), ("Flat", CMOT.CMOT_FLOAT1)])
    link(cover, "", ground, "Cover")
    link(road, "", ground, "Road")
    link(paved, "", ground, "Paved")
    link(macro, "R", ground, "Macro")
    link(fine, "R", ground, "Fine")
    link(road_rough, "R", ground, "RoadRough")
    link(weather(material, "Autumn"), "", ground, "Autumn")
    link(weather(material, "Snow"), "", ground, "Snow")
    link(weather(material, "Wetness"), "", ground, "Wet")
    wet = custom(material, WET_CODE, CMOT.CMOT_FLOAT3, ["C", "R", "Wet"], [("Rough", CMOT.CMOT_FLOAT1)])
    link(ground, "return", wet, "C")
    link(ground, "Rough", wet, "R")
    link(weather(material, "Wetness"), "", wet, "Wet")
    normal = custom(material, "return normalize(lerp(N, float3(0.0, 0.0, 1.0), Flat));", CMOT.CMOT_FLOAT3, ["N", "Flat"])
    link(road_normal, "", normal, "N")
    link(ground, "Flat", normal, "Flat")
    output(wet, "return", MP.MP_BASE_COLOR)
    output(wet, "Rough", MP.MP_ROUGHNESS)
    output(normal, "", MP.MP_NORMAL)
    close_material(material)


def build_cell_roof():
    """Roofs of the plain shells: the building's roof colour (sRGB vertex colour), rows of tiles on pitched
    roofs as on the route's roofs, snow and rain."""
    material = open_material("M_CellRoof")
    vertex = node(material, unreal.MaterialExpressionVertexColor)
    colour = custom(material, "return pow(max(Tint, 0.0), 2.2);", CMOT.CMOT_FLOAT3, ["Tint"])
    link(vertex, "", colour, "Tint")
    tiled = custom(material, shared_code("ROOF_TILE_CODE"), CMOT.CMOT_FLOAT3, ["C", "N", "P"])
    link(colour, "", tiled, "C")
    link(node(material, unreal.MaterialExpressionVertexNormalWS), "", tiled, "N")
    link(node(material, unreal.MaterialExpressionWorldPosition), "", tiled, "P")
    snowed = custom(material, "float up = saturate((N.z - 0.35) * 2.5); return lerp(C, float3(0.80, 0.82, 0.86), saturate(Snow * 1.3) * up);",
                    CMOT.CMOT_FLOAT3, ["C", "N", "Snow"])
    link(tiled, "", snowed, "C")
    link(node(material, unreal.MaterialExpressionVertexNormalWS), "", snowed, "N")
    link(weather(material, "Snow"), "", snowed, "Snow")
    wet = custom(material, WET_CODE, CMOT.CMOT_FLOAT3, ["C", "R", "Wet"], [("Rough", CMOT.CMOT_FLOAT1)])
    link(snowed, "", wet, "C")
    link(constant(material, 0.85), "", wet, "R")
    link(weather(material, "Wetness"), "", wet, "Wet")
    output(wet, "return", MP.MP_BASE_COLOR)
    output(wet, "Rough", MP.MP_ROUGHNESS)
    output(constant(material, 0.3), "", MP.MP_SPECULAR)
    close_material(material)


def build_cell_far():
    """The far buildings (UTrampilotCityCells, from Tools/zurich/build_far.py): the prism's colour from the vertex
    colour (sRGB, walls darker towards the ground), snow on the tops, rain. One mesh holds the prisms of 4 x 4
    cells; the alpha of the vertex colour says which cell (0..15 / 15), and the component's custom primitive
    data 0 is a bit per cell: the prisms of a cell whose bit is set are folded into one point, so they are not
    drawn while the cell's own shells are shown."""
    material = open_material("M_CellFar")
    vertex = node(material, unreal.MaterialExpressionVertexColor)
    colour = custom(material, "return pow(max(Tint, 0.0), 2.2);", CMOT.CMOT_FLOAT3, ["Tint"])
    link(vertex, "", colour, "Tint")
    snowed = custom(material, "float up = saturate((N.z - 0.35) * 2.5); return lerp(C, float3(0.80, 0.82, 0.86), saturate(Snow * 1.3) * up);",
                    CMOT.CMOT_FLOAT3, ["C", "N", "Snow"])
    link(colour, "", snowed, "C")
    link(node(material, unreal.MaterialExpressionVertexNormalWS), "", snowed, "N")
    link(weather(material, "Snow"), "", snowed, "Snow")
    wet = custom(material, WET_CODE, CMOT.CMOT_FLOAT3, ["C", "R", "Wet"], [("Rough", CMOT.CMOT_FLOAT1)])
    link(snowed, "", wet, "C")
    link(constant(material, 0.9), "", wet, "R")
    link(weather(material, "Wetness"), "", wet, "Wet")
    hidden = node(material, unreal.MaterialExpressionScalarParameter, parameter_name="HiddenCells", default_value=0.0)
    hidden.set_editor_property("use_custom_primitive_data", True)
    hidden.set_editor_property("primitive_data_index", 0)
    fold = custom(material, "uint mask = (uint)(Hidden + 0.5); uint cell = (uint)(Cell * 15.0 + 0.5); "
                            "return ((mask >> cell) & 1u) != 0u ? -P : float3(0.0, 0.0, 0.0);", CMOT.CMOT_FLOAT3, ["Hidden", "Cell", "P"])
    link(hidden, "", fold, "Hidden")
    link(vertex, "A", fold, "Cell")
    link(node(material, unreal.MaterialExpressionWorldPosition), "", fold, "P")
    output(wet, "return", MP.MP_BASE_COLOR)
    output(wet, "Rough", MP.MP_ROUGHNESS)
    output(constant(material, 0.2), "", MP.MP_SPECULAR)
    output(fold, "", MP.MP_WORLD_POSITION_OFFSET)
    close_material(material)


CELL_WALL_CODE = r"""
// Tint: sRGB wall colour of the building; Alpha = (style + 8 * rows) / 255 (build_cell.py facade_grid).
// F: UV 1 "Facade": x in window pitches from the start of the window columns (a window where 0 <= x < Columns
// and frac(x) is near 0.5), y in floors above the ground floor (the ground floor below 0). Columns: UV 2.
// M: metres along the wall (world space), for the plaster.
// Unreal's FBX import turns every V into 1 - V: the grid's floors and the floor height come back upside down
F.y = 1.0 - F.y;
Columns.y = 1.0 - Columns.y;
float3 col = pow(max(Tint, 0.0), 2.2);
float lum = dot(Detail, float3(0.30, 0.59, 0.11));
col *= lerp(0.92, 1.06, saturate(lum * 1.6)) * lerp(0.93, 1.04, Macro);
Rough = 0.88;
Spec = 0.35;
Glow = float3(0.0, 0.0, 0.0);
float2 dF = float2(fwidth(F.x), fwidth(F.y));      // outside the branch: gradients need all pixels
// where two wall pieces meet in one pixel quad their grids jump: the gradient is not the pixel's size there. Within
// the cells' 1.5 km a pixel is at most about one pitch or floor; more is such a seam (it lit dotted lines at night)
dF = min(dF, float2(1.5, 1.5));
int a = (int)round(Alpha * 255.0);
int code = a % 8;
int rows = a / 8;
if (code >= 1 && code <= 5)
{
    // per style: half the window's width as a share of the pitch, the ground floor's height in floors, pitch (m)
    // Columns.y: the floor height in metres (from the register's floors), + 10 where the ground floor is a shop,
    // + 20 where the building has no flats (offices, stores, schools: no shutters)
    bool business = Columns.y >= 20.0;
    float house = Columns.y - (business ? 20.0 : 0.0);
    bool shop = house >= 10.0;
    float hw = code == 1 ? 0.20 : code == 2 ? 0.21 : code == 3 ? 0.24 : code == 4 ? 0.31 : 0.22;
    float pitch = code == 1 ? 2.6 : code == 2 ? 2.4 : code == 3 ? 2.3 : code == 4 ? 2.0 : 2.4;
    float floorh = house - (shop ? 10.0 : 0.0);
    if (floorh < 2.0) floorh = code == 1 ? 3.4 : code == 3 ? 2.8 : 3.0;
    // Columns.x: the number of window columns + (the ground floor's height - 2 m) / 4 m
    float columns = floor(Columns.x);
    float groundh = 2.0 + frac(Columns.x) * 4.0;
    float gfr = groundh / floorh;
    float fx = abs(frac(F.x) - 0.5);
    float t, lo, hi;
    bool row;
    bool front = false;          // this pixel's row is a shopfront
    bool door = false;           // the house door: the middle column of the ground floor of a wall of 3+ columns
    if (F.y >= 0.0)
    {
        t = frac(F.y); lo = 0.28; hi = 0.82;
        row = floor(F.y) < rows;
    }
    else
    {
        t = (F.y + gfr) / gfr; lo = 0.22; hi = 0.86;      // ground floor: taller windows
        row = t > 0.0;
        if (shop) { front = true; lo = 0.04; hi = 0.80; hw = 0.45; }   // shop windows nearly the whole pitch
        else if (columns >= 3.0 && floor(F.x) == floor(columns * 0.5))
        {
            door = true; lo = 0.0; hi = min(0.85, 2.35 / groundh); hw = 0.24;   // 2.35 m high, 1.25 m wide at a 2.6 m pitch
        }
    }
    // distance outside the window in metres (negative inside), smoothed over a pixel
    float dx = (fx - hw) * pitch;
    float dy = max(lo - t, t - hi) * floorh * (F.y >= 0.0 ? 1.0 : gfr);
    float d = max(dx, dy);
    float px = max(dF.x * pitch, dF.y * floorh) + 1e-4;
    bool column = F.x >= 0.0 && F.x < columns;
    float inside = (column && row) ? saturate(0.5 - d / px) : 0.0;
    float glass = (column && row) ? saturate(0.5 - (d + 0.07) / px) : 0.0;   // 7 cm frame
    float sill = (column && row && !front && !door) ? saturate(0.5 - max(dx - 0.04, abs((t - lo) * floorh + 0.04) - 0.04) / px) : 0.0;
    float2 cell = floor(float2(F.x, F.y));
    float h = frac(sin(dot(cell + floor(M.x * 0.01), float2(12.9898, 78.233))) * 43758.5453);
    float3 frame = lerp(float3(0.80, 0.80, 0.78), float3(0.30, 0.24, 0.18), step(0.8, h) * step(code, 2.5));
    if (front) frame = lerp(float3(0.10, 0.10, 0.11), float3(0.45, 0.45, 0.46), step(0.5, h));   // dark or steel
    // glass: dark, some windows with light curtains or a blind half down
    float upper = front ? 0.0 : saturate((t - lerp(hi, lo, h * h)) * 40.0) * step(0.55, h);
    float3 pane = lerp(float3(0.025, 0.03, 0.035), float3(0.35, 0.33, 0.30), upper * 0.6 + step(0.92, h) * 0.25);
    // the reveal: the glass sits back in the wall, its top and one side in the shadow of the opening
    float reveal = saturate(0.5 - (hi - t) * floorh / max(px, 0.02) + 0.10 / max(px, 0.02)) * glass;
    pane *= lerp(1.0, 0.45, reveal);
    if (door)
    {
        // a wooden door, darker or painted, with a glazed upper third
        float3 wood = h > 0.7 ? float3(0.12, 0.16, 0.12) : h > 0.4 ? float3(0.20, 0.12, 0.07) : float3(0.10, 0.07, 0.05);
        pane = lerp(wood, float3(0.03, 0.035, 0.04), step(0.62, t / max(hi, 0.01)));
        frame = wood * 0.8;
    }
    float3 win = lerp(frame, pane, glass);
    // folding shutters beside the windows of many older houses: one colour for the whole house (dark green, grey or
    // brown), on nearly every window of it. The house is told by its floor height to 5 cm (the same on all
    // its walls; the measured wall colour differs from facet to facet); a hash per window gave every window its own
    // colour (green, brown and grey side by side, Bellevue).
    float hb = frac(sin(round(Columns.y * 20.0) * 17.13 + 3.7) * 43758.5453);
    float h2 = frac(sin(dot(cell + floor(M.x * 0.01), float2(39.3468, 11.135))) * 24634.6345);
    bool shutters = code <= 2 && !business && hb > 0.35 && h2 > 0.06 && !front && !door;
    float sd = max(abs(dx - hw * pitch * 0.5) - hw * pitch * 0.5, dy);       // the band beside the window
    float shutter = (shutters && column && row) ? saturate(0.5 - sd / px) * (1.0 - inside) : 0.0;
    float hc = frac(hb * 7.31);
    float3 paint = hc > 0.78 ? float3(0.30, 0.31, 0.30) : hc > 0.6 ? float3(0.24, 0.15, 0.09) : float3(0.07, 0.17, 0.10);
    float slat = 0.8 + 0.2 * step(0.5, frac(t * floorh * 12.0));
    paint *= lerp(slat, 0.9, saturate(px * 8.0));
    // far away the windows are finer than a pixel: fade them to their average
    float fade = saturate((px / (pitch * hw * 2.0) - 0.35) * 2.0);
    float share = (hw * 2.0) * ((hi - lo));
    float3 nearc = lerp(col, win, inside);
    nearc = lerp(nearc, col * 1.15, sill * (1.0 - inside));
    nearc = lerp(nearc, paint, shutter);
    float3 average = lerp(col, pane, share * 0.8);
    if (shutters) average = lerp(average, paint, share * 0.6);
    // weathering: rain runs off the sills and leaves grey streaks under the windows (fading over a metre, broken
    // into lines a few cm wide), and the foot of the wall is darkened by splashes up to half a metre
    float below = (lo - t) * floorh;
    float band = saturate(0.5 - (fx - hw * 0.85) * pitch / px);
    float lines = frac(sin(floor(M.x * 14.0) * 91.7 + cell.x * 7.1) * 4375.5);
    float streak = (column && F.y >= 0.0 && floor(F.y) < rows && !shutters) ? band * step(0.0, below) * (1.0 - saturate(below / 1.1))
                   * lerp(0.35, 1.0, step(0.45, lines)) * 0.13 : 0.0;
    float zg = (F.y + gfr) * floorh;
    float splash = (1.0 - smoothstep(0.0, 0.55, zg)) * 0.17;
    nearc *= 1.0 - streak * (1.0 - inside);
    col = lerp(nearc, average, fade) * (1.0 - splash * (1.0 - inside));
    Rough = lerp(lerp(0.88, 0.5, inside), 0.05, glass * (1.0 - fade));
    Spec = lerp(0.35, 0.5, glass * (1.0 - fade));
    // at night every third or fourth window is lit, warm, as the route's facades (Night: MPC WindowLight)
    float lit = step(0.70, frac(h * 7.31 + h2 * 3.17)) * (1.0 - upper * 0.7);
    if (door) lit = 0.0;
    float3 warm = lerp(float3(1.0, 0.70, 0.40), float3(1.0, 0.86, 0.66), h2) * 3.0 * 1.7;
    // shop windows: half are lit after closing (displays), and softly: as bright as a flat window they burned white
    if (front) { lit = step(0.5, h2); warm = lerp(float3(1.0, 0.60, 0.30), float3(0.70, 0.82, 1.0), step(0.6, frac(h * 13.7))) * 0.8; }   // warm or cool display light
    Glow = warm * Night * lerp(glass * lit * lerp(0.45, 0.85, saturate((t - lo) / max(hi - lo, 0.01))), share * 0.3 * ((column && row) ? 1.0 : 0.0), fade);   // brightest near the ceiling lamp
}
return col;
"""


def build_cell_wall():
    """Walls of the plain shells: the building's wall colour (sRGB vertex colour) on plaster, and rows of windows
    drawn from the facade grid of build_cell.py (UV 1 and the colour's alpha), rain. Shells built before the grid
    have alpha 1 (code 7): plain walls."""
    material = open_material("M_CellWall")
    vertex = node(material, unreal.MaterialExpressionVertexColor)
    # metres along and up the wall in world space (as the route's walls): UV 0 holds them too, but at half
    # precision a few km from the origin they come in steps of a metre or more
    metres = custom(material, "float2 h = normalize(float2(-N.y, N.x) + 1e-5); return float2(dot(P.xy, h), P.z) / 100.0;",
                    CMOT.CMOT_FLOAT2, ["P", "N"])
    link(node(material, unreal.MaterialExpressionWorldPosition), "", metres, "P")
    link(node(material, unreal.MaterialExpressionVertexNormalWS), "", metres, "N")
    facade = node(material, unreal.MaterialExpressionTextureCoordinate, coordinate_index=1)
    size = node(material, unreal.MaterialExpressionTextureCoordinate, coordinate_index=2)
    detail_uv = custom(material, "return M / 2.4;", CMOT.CMOT_FLOAT2, ["M"])
    link(metres, "", detail_uv, "M")
    detail = sample(material, texture("T_PaintedPlaster017_Color"), detail_uv)
    macro_uv = custom(material, "return M / 9.0;", CMOT.CMOT_FLOAT2, ["M"])
    link(metres, "", macro_uv, "M")
    macro = sample(material, unreal.load_asset("/Engine/EngineMaterials/Good64x64TilingNoiseHighFreq"), macro_uv)
    wall = custom(material, CELL_WALL_CODE, CMOT.CMOT_FLOAT3, ["Tint", "Alpha", "F", "Columns", "M", "Detail", "Macro", "Night"],
                  [("Rough", CMOT.CMOT_FLOAT1), ("Spec", CMOT.CMOT_FLOAT1), ("Glow", CMOT.CMOT_FLOAT3)])
    link(vertex, "", wall, "Tint")
    link(vertex, "A", wall, "Alpha")
    link(facade, "", wall, "F")
    link(size, "", wall, "Columns")
    link(metres, "", wall, "M")
    link(detail, "RGB", wall, "Detail")
    link(macro, "R", wall, "Macro")
    link(weather(material, "WindowLight"), "", wall, "Night")
    wet = custom(material, WET_CODE, CMOT.CMOT_FLOAT3, ["C", "R", "Wet"], [("Rough", CMOT.CMOT_FLOAT1)])
    link(wall, "return", wet, "C")
    link(wall, "Rough", wet, "R")
    link(weather(material, "Wetness"), "", wet, "Wet")
    output(wet, "return", MP.MP_BASE_COLOR)
    output(wet, "Rough", MP.MP_ROUGHNESS)
    output(wall, "Spec", MP.MP_SPECULAR)
    output(wall, "Glow", MP.MP_EMISSIVE_COLOR)
    close_material(material)


def materials():
    rebuild = flag("Materials")
    if rebuild or not EAL.does_asset_exist(f"{MAT_DIR}/M_CellFar"):
        build_cell_far()
    if rebuild or not EAL.does_asset_exist(f"{MAT_DIR}/M_CellGround"):
        build_cell_ground()
    if rebuild or not EAL.does_asset_exist(f"{MAT_DIR}/M_CellRoof"):
        build_cell_roof()
    if rebuild or flag("WallMaterial") or not EAL.does_asset_exist(f"{MAT_DIR}/M_CellWall"):
        build_cell_wall()
    # the slot keeps the name "Wall_Plaster" of the shells' FBX; the cells' walls use M_CellWall (windows)
    return {"Ground": unreal.load_asset(f"{MAT_DIR}/M_CellGround"), "Roof": unreal.load_asset(f"{MAT_DIR}/M_CellRoof"),
            "Wall_Plaster": unreal.load_asset(f"{MAT_DIR}/M_CellWall")}


# --------------------------------------------------------------------------- which cells

def pilot_cells(count):
    """As build_cell.pilot_cells: the city cells nearest the route outside the route build, as one patch."""
    with open(os.path.join(RAW_DIR, "cells.json"), encoding="utf-8") as handle:
        document = json.load(handle)
    with open(os.path.join(RAW_DIR, "build", "city.json"), encoding="utf-8") as handle:
        meshes = json.load(handle)["meshes"]
    size = document["grid"]["cell"]
    covered = {(math.floor((m["min"][0] + 1.0) / size), math.floor((m["min"][1] + 1.0) / size))
               for m in meshes if m.get("kind") == "ground"}
    free = [c for c in document["cells"] if c["zone"] == "city" and c["city_fraction"] >= 0.999
            and (c["ix"], c["iy"]) not in covered]
    chosen = free[:1]
    while len(chosen) < count:
        have = {(c["ix"], c["iy"]) for c in chosen}
        following = next((c for c in free if (c["ix"], c["iy"]) not in have and any(
            (c["ix"] + dx, c["iy"] + dy) in have for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))), None)
        if following is None:
            break
        chosen.append(following)
    return [c["id"] for c in chosen]


# --------------------------------------------------------------------------- import

def near_route_cells(reach):
    with open(os.path.join(RAW_DIR, "cells.json"), encoding="utf-8") as handle:
        return [c["id"] for c in json.load(handle)["cells"] if 0.0 <= c["route_dist"] <= reach]


def import_mesh(source, folder, name, by_slot):
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", source)
    task.set_editor_property("destination_path", folder)
    task.set_editor_property("destination_name", name)
    task.set_editor_property("automated", True)
    task.set_editor_property("replace_existing", True)
    task.set_editor_property("save", True)
    ASSET_TOOLS.import_asset_tasks([task])
    mesh = unreal.load_asset(f"{folder}/{name}")
    if not isinstance(mesh, unreal.StaticMesh):
        raise RuntimeError(f"Import of {source} did not produce a static mesh")
    # no generated lightmap UVs (the game has no baked light): they would overwrite UV 1, the shells' facade grid
    # (the editor subsystem is None in a commandlet: the library does the same)
    build = unreal.EditorStaticMeshLibrary.get_lod_build_settings(mesh, 0)
    # and full-precision UVs: the facade grid counts pitches and floors, half floats would blur its far end
    if build.get_editor_property("generate_lightmap_u_vs") or not build.get_editor_property("use_full_precision_u_vs"):
        build.set_editor_property("generate_lightmap_u_vs", False)
        build.set_editor_property("use_full_precision_u_vs", True)
        unreal.EditorStaticMeshLibrary.set_lod_build_settings(mesh, 0, build)
    settings = mesh.get_editor_property("nanite_settings")
    if not settings.get_editor_property("enabled"):
        settings.set_editor_property("enabled", True)
        mesh.modify()
        mesh.set_editor_property("nanite_settings", settings)
    slots = [str(slot.get_editor_property("material_slot_name")) for slot in mesh.get_editor_property("static_materials")]
    for index, slot_name in enumerate(slots):
        match = next((key for key in by_slot if slot_name.startswith(key)), None)
        if match is None:
            raise RuntimeError(f"{name}: no material for slot {slot_name}")
        mesh.set_material(index, by_slot[match])
    EAL.save_loaded_asset(mesh)
    return mesh, slots


FAR_POINTS = 17                              # far.bin of build_cell.py: 17 x 17 points 16 m apart
FAR_BYTES = FAR_POINTS * FAR_POINTS * 5      # int16 height + 3 bytes of cover each


def file_stamp(path):
    return f"{os.path.getsize(path)}-{int(os.path.getmtime(path))}" if os.path.isfile(path) else "none"


def main():
    names = [name for name in argument("Cells").split(",") if name]
    pilot = int(argument("CellPilot", "0"))
    if pilot:
        names += [name for name in pilot_cells(pilot) if name not in names]
    reach = float(argument("NearRoute", "0"))
    if reach > 0.0:
        names += [name for name in near_route_cells(reach) if name not in names]
    if flag("ListOnly"):
        names = []
    route = argument("Route", "EscherWyss_Limmatplatz")
    by_slot = materials()
    stamps = {}
    if os.path.isfile(STAMP_FILE):
        with open(STAMP_FILE, encoding="utf-8") as handle:
            stamps = json.load(handle)

    imported = unchanged = 0
    for name in names:
        source = os.path.join(SOURCE_DIR, name)
        ground_fbx, shells_fbx = os.path.join(source, f"GR_{name}.fbx"), os.path.join(source, f"CB_{name}.fbx")
        if not os.path.isfile(os.path.join(source, "cell.json")):
            raise RuntimeError(f"{source} is not built - build the cell first (Tools/zurich/build_cells.py)")
        folder = f"{CELLS_DIR}/{name}"
        has_ground, has_shells = os.path.isfile(ground_fbx), os.path.isfile(shells_fbx)
        stamp = f"{file_stamp(ground_fbx)}-{file_stamp(shells_fbx)}-{LOOK}"
        if (stamps.get(name) == stamp and (not has_ground or EAL.does_asset_exist(f"{folder}/SM_GR_{name}"))
                and (not has_shells or EAL.does_asset_exist(f"{folder}/SM_CB_{name}"))):
            unchanged += 1
            continue
        wanted = set()
        if has_ground:
            mesh, slots = import_mesh(ground_fbx, folder, f"SM_GR_{name}", by_slot)
            wanted.add(f"SM_GR_{name}")
            box = mesh.get_bounding_box()
            with open(os.path.join(source, "cell.json"), encoding="utf-8") as handle:
                local = json.load(handle)["local_bounds"]
            unreal.log(f"import-cells: {name}: ground slots {slots}, x {box.min.x:.0f}..{box.max.x:.0f}, y {box.min.y:.0f}..{box.max.y:.0f} cm "
                       f"(cell x {local[0] * 100:.0f}..{local[2] * 100:.0f}, y {-local[3] * 100:.0f}..{-local[1] * 100:.0f})")
        if has_shells:
            mesh, slots = import_mesh(shells_fbx, folder, f"SM_CB_{name}", by_slot)
            wanted.add(f"SM_CB_{name}")
        # the plain materials the importer creates, and meshes of an earlier build that has none now
        if EAL.does_directory_exist(folder):
            for asset_path in EAL.list_assets(folder, recursive=True, include_folder=False):
                if asset_path.split("/")[-1].split(".")[0] not in wanted:
                    EAL.delete_asset(asset_path.split(".")[0])
        stamps[name] = stamp
        imported += 1
        with open(STAMP_FILE, "w", encoding="utf-8") as handle:
            json.dump(stamps, handle)
        if imported % 25 == 0:
            unreal.log(f"import-cells: {imported} imported, {unchanged} unchanged of {len(names)}")

    # What the game reads: every cell of the city, with its meshes where it is in /Game/City/Cells now.
    with open(os.path.join(RAW_DIR, "cells.json"), encoding="utf-8") as handle:
        document = json.load(handle)
    every, origin = document["cells"], document["grid"]["origin"]       # the origin of the game's frame (frame.py)
    data_dir = os.path.join(PROJECT_DIR, "Content", "Data")
    trees_dir = os.path.join(data_dir, "Cells")
    os.makedirs(trees_dir, exist_ok=True)
    lines, far, with_meshes, with_trees = [], [], 0, 0
    for cell in every:
        name = cell["id"]
        folder = f"{CELLS_DIR}/{name}"
        source = os.path.join(SOURCE_DIR, name)
        ground = f"{folder}/SM_GR_{name}" if name in stamps and EAL.does_asset_exist(f"{folder}/SM_GR_{name}") else ""
        shells = f"{folder}/SM_CB_{name}" if name in stamps and EAL.does_asset_exist(f"{folder}/SM_CB_{name}") else ""
        trees = []
        if name in stamps and os.path.isfile(os.path.join(source, "trees.json")):
            with open(os.path.join(source, "trees.json"), encoding="utf-8") as handle:
                trees = json.load(handle)["trees"]
        parked = []
        if name in stamps and os.path.isfile(os.path.join(source, "parked.json")):
            with open(os.path.join(source, "parked.json"), encoding="utf-8") as handle:
                parked = json.load(handle)["parked"]
        lamps = []
        if name in stamps and os.path.isfile(os.path.join(source, "lamps.json")):
            with open(os.path.join(source, "lamps.json"), encoding="utf-8") as handle:
                lamps = json.load(handle)["lamps"]
        tram = []
        if name in stamps and os.path.isfile(os.path.join(source, "tram.json")):
            with open(os.path.join(source, "tram.json"), encoding="utf-8") as handle:
                tram = json.load(handle)["tram"]
        tree_file = os.path.join(trees_dir, name + ".json")
        if trees or parked or lamps or tram:
            text = json.dumps({"cell": name, "about": "trees [x, y, z, crown, height, kind], parked cars [x, y, z, heading "
                                                       "degrees, 0 east, 90 north], street lights [x, y, z, arm heading degrees, mount, ...], tram network [kind, "
                                                       "x0, y0, z0, x1, y1, z1], local metres; Tools/import-cells.py from the cell's trees.json, "
                                                       "parked.json, lamps.json and tram.json (zurich/cell_parked.py, cell_lamps.py, cell_tram.py)",
                               "trees": trees, "parked": parked, "lamps": lamps, "tram": tram}, separators=(",", ":"))
            if not os.path.isfile(tree_file) or open(tree_file, encoding="utf-8").read() != text:
                with open(tree_file, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(text)
            with_trees += 1
        elif os.path.isfile(tree_file):
            os.remove(tree_file)
        far_index = -1
        if os.path.isfile(os.path.join(source, "far.bin")):
            with open(os.path.join(source, "far.bin"), "rb") as handle:
                piece = handle.read()
            if len(piece) == FAR_BYTES:
                far_index = len(far)
                far.append(piece)
        with_meshes += 1 if ground or shells else 0
        local = [round(cell["bounds"][0] - origin[0], 2), round(cell["bounds"][1] - origin[1], 2),
                 round(cell["bounds"][2] - origin[0], 2), round(cell["bounds"][3] - origin[1], 2)]
        lines.append(json.dumps({"id": name, "zone": cell["zone"], "bounds": local, "ground": ground, "buildings": shells,
                                 "trees": len(trees), "parked": len(parked), "lamps": len(lamps), "tram": len(tram), "far": far_index}, separators=(",", ":")))
    far_file = os.path.join(data_dir, f"Cells_{route}.far")
    with open(far_file, "wb") as handle:
        handle.write(b"".join(far))
    head = {"about": "The cells of the city-wide build (Tools/import-cells.py; level C0: terrain with the land survey's cover, "
                     "plain LoD2 shells). bounds: local metres [x0, y0, x1, y1], x east, y north. ground, buildings: the "
                     "meshes in /Game/City/Cells where the cell is imported. trees, parked: how many trees and parked cars Data/Cells/<id>.json holds. "
                     "far: the cell's place in the far ground file (far_points x far_points heights, int16 decimetres, row 0 "
                     "south, then as many x 3 bytes of cover: carriageway, pavement, green; all three water). "
                     "UTrampilotCityCells loads the cells round the camera and shows the far ground elsewhere.",
            "cell_size": 256.0, "far_file": os.path.basename(far_file), "far_points": FAR_POINTS, "far_bytes": FAR_BYTES}
    data_file = os.path.join(data_dir, f"Cells_{route}.json")
    with open(data_file, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(head, indent=1)[:-2] + ',\n "cells": [\n  ' + ",\n  ".join(lines) + "\n ]\n}\n")
    unreal.log(f"import-cells: done, {imported} imported, {unchanged} unchanged; {os.path.basename(data_file)}: {len(lines)} cells, "
               f"{with_meshes} with meshes, {with_trees} with trees, far ground of {len(far)} cells")


try:
    main()
except Exception:  # noqa: BLE001
    unreal.log_error("import-cells failed:\n" + traceback.format_exc())
    raise
