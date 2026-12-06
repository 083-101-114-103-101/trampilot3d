"""Describes every facade of the real city for Unreal, and builds the wall-and-roof shells that carry it.

    blender --background --factory-startup --python Tools/zurich/build_facades.py

The flight photos are not shown on the walls. They are only measured:

  1. build_city.py has projected the photo mesh at a right angle onto every LoD2 wall. Each wall is therefore
     a flat, upright image without perspective (26 pixels per metre) inside the atlases RawData/zurich/build/CB_*.jpg.
  2. This script reads those images back wall by wall and extracts facts: the wall colour (after removing the
     light of the flight day), the floors (rows where the image differs from the wall colour), the window
     columns, the share of glass. The building register adds floors, construction year and use; the land
     survey says which walls face a street and which stand against a neighbour; OpenStreetMap adds the floor
     counts and colours its mappers recorded (osm_buildings.py), as a cross-check and to fill gaps.
  3. The facts become rules: "this component at these columns and rows, at this size". Every value has a
     source (measured / register / rule) and a confidence.

Output:
  Content/Data/Facades_EscherWyss_Limmatplatz.json   the structured description Unreal builds from
  RawData/zurich/build/CB_*.fbx                      building shells: roofs keep the photo, walls are clean
  RawData/zurich/build/_facades/*.png                check sheets: rectified wall with the found grid

Corrections by hand go into Content/Data/Facades_EscherWyss_Limmatplatz.overrides.json and win over the
measurement. Set TRAMPILOT_FACADES_ONLY=analysis to skip the shells (fast, for tuning).

The roof model is older than the land survey (fresh_buildings.py): a house the register calls demolished and
the survey no longer shows is left out, and a survey building the model has no roof for is added as a
flat-roofed block of the register's floors, described by the rules like a house the flight did not show.
"""
import glob
import json
import math
import os
import sys
import time

import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import tessellate_polygon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fresh_buildings  # noqa: E402
import lod2  # noqa: E402
import lv95  # noqa: E402
from fetch_mesh import load_route_wgs84  # noqa: E402
from frame import E0, N0, Z0  # noqa: E402
from geo_utils import Terrain, _window, load_features, polygons_of, rasterize_polygon  # noqa: E402
from osm_buildings import OsmBuildings  # noqa: E402

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
CITY_DIR = os.path.join(PROJECT, "RawData", "zurich", "city")
BUILD_DIR = os.path.join(PROJECT, "RawData", "zurich", "build")
SHEET_DIR = os.path.join(BUILD_DIR, "_facades")
SECTION = "EscherWyss_Limmatplatz"
OUT_FILE = os.path.join(PROJECT, "Content", "Data", f"Facades_{SECTION}.json")
OVERRIDE_FILE = os.path.join(PROJECT, "Content", "Data", f"Facades_{SECTION}.overrides.json")

ANALYSIS_ONLY = os.environ.get("TRAMPILOT_FACADES_ONLY") == "analysis"
BUILDING_RANGE = 230.0       # must match build_city.py: the atlases hold exactly these buildings
Z_STEP = 0.05                # height resolution of the floor search (m)
MIN_WALL = (2.5, 2.6)        # walls smaller than this (width, height in m) carry no windows
NARROW_WALL = 0.55           # except a facet of a stepped or curved street front at least this wide: one column
                             # (the curved fronts of the city model are facets of 0.6-0.8 m: Schaffhauserstrasse 1930)
SHEET_RANGE = 40.0           # check sheets for walls this close to the track

# What Unreal may place. Size = the size the part was modelled at (width, height in metres); the origin of
# every part is the bottom centre on the wall plane. Slots name the per-instance colours the part uses.
# Each part has up to three surfaces: "Frame" takes the primary colour of the rule that places it, "Trim" the
# secondary colour, "Glass" is glass (kind: 0 house window, 1 shop window, 2 curtain wall tinted by the
# secondary colour). The colours are names from the building's "colours".
COMPONENTS = {
    "window_classic": {"mesh": "/Game/Facade/SM_Window_Classic", "size": [1.1, 1.8], "glass": 0,
                       "primary": "frame", "secondary": "trim"},
    "window_plain": {"mesh": "/Game/Facade/SM_Window_Plain", "size": [1.4, 1.5], "glass": 0,
                     "primary": "frame", "secondary": "trim"},
    "curtain_panel": {"mesh": "/Game/Facade/SM_Curtain_Panel", "size": [1.35, 3.2], "glass": 2,
                      "primary": "frame", "secondary": "glass"},
    "shopfront": {"mesh": "/Game/Facade/SM_Shopfront", "size": [3.0, 3.0], "glass": 1,
                  "primary": "shop", "secondary": "trim"},
    "door": {"mesh": "/Game/Facade/SM_Door", "size": [1.3, 2.5], "glass": 0,
             "primary": "door", "secondary": "trim"},
    "band": {"mesh": "/Game/Facade/SM_Band", "size": [1.0, 0.3], "glass": 0, "primary": "trim", "secondary": "trim"},
    "cornice": {"mesh": "/Game/Facade/SM_Cornice", "size": [1.0, 0.45], "glass": 0, "primary": "trim", "secondary": "trim"},
    # Details the flight photos are too coarse to show. They are placed by rule (which houses of which period
    # have them), not measured, and always follow the measured window grid.
    "shutters": {"mesh": "/Game/Facade/SM_Shutters", "size": [1.1, 1.8], "glass": 0, "primary": "shutter", "secondary": "shutter"},
    "balcony": {"mesh": "/Game/Facade/SM_Balcony", "size": [1.0, 1.0], "glass": 0, "primary": "rail", "secondary": "trim"},
    "awning": {"mesh": "/Game/Facade/SM_Awning", "size": [1.0, 1.0], "glass": 0, "primary": "awning", "secondary": "shop"},
}
COMPONENTS.update({
    "window_arched": {"mesh": "/Game/Facade/SM_Window_Arched", "size": [1.2, 2.4], "glass": 0, "primary": "frame", "secondary": "trim"},
    "window_deep": {"mesh": "/Game/Facade/SM_Window_Deep", "size": [1.5, 1.5], "glass": 2, "primary": "frame", "secondary": "glass"},
    "oculus": {"mesh": "/Game/Facade/SM_Oculus", "size": [1.0, 1.28], "glass": 0, "primary": "frame", "secondary": "trim"},
    # stone or dark painted ground floor of a house studied in photos (recipe "base")
    "plinth": {"mesh": "/Game/Facade/SM_Plinth", "size": [1.0, 1.0], "glass": 0, "primary": "base", "secondary": "base_joint"},
    # a course of differently coloured brick or stone across the facade (recipe "stripes")
    "stripe": {"mesh": "/Game/Facade/SM_Band", "size": [1.0, 0.3], "glass": 0, "primary": "stripe", "secondary": "stripe"},
    # dressed stone corners standing out of rougher walls (recipe "quoins")
    "quoin": {"mesh": "/Game/Facade/SM_Band", "size": [1.0, 1.0], "glass": 0, "primary": "quoin", "secondary": "quoin"},
})
# Landmarks and other buildings studied in photos: what the measurement cannot see (Content/Data/Landmarks_*.json).
LANDMARK_FILE = os.path.join(PROJECT, "Content", "Data", f"Landmarks_{SECTION}.json")
WINDOW_PARTS = ("window_classic", "window_plain", "curtain_panel", "window_arched", "window_deep")

SHUTTER_COLOURS = [(0.035, 0.085, 0.05), (0.10, 0.06, 0.035), (0.07, 0.10, 0.13), (0.22, 0.045, 0.035), (0.30, 0.30, 0.27)]
AWNING_COLOURS = [(0.45, 0.05, 0.04), (0.05, 0.16, 0.09), (0.05, 0.08, 0.20), (0.60, 0.52, 0.36), (0.62, 0.25, 0.04), (0.50, 0.50, 0.48)]
# Painted timber and metal as found on Zurich shop fronts and house doors; one is picked per house.
SHOP_FRAMES = [(0.03, 0.032, 0.036), (0.05, 0.05, 0.05), (0.022, 0.05, 0.035), (0.10, 0.07, 0.045), (0.30, 0.30, 0.29)]
DOOR_COLOURS = [(0.11, 0.065, 0.035), (0.03, 0.07, 0.05), (0.05, 0.055, 0.06), (0.16, 0.035, 0.03), (0.035, 0.05, 0.09)]

# Wall surface classes: one shared material each, coloured per building.
MATERIALS = {
    "plaster": {"material": "/Game/Materials/M_Wall_Plaster", "roughness": 0.9},
    "brick": {"material": "/Game/Materials/M_Wall_Brick", "roughness": 0.85},
    "concrete": {"material": "/Game/Materials/M_Wall_Concrete", "roughness": 0.8},
    "panel": {"material": "/Game/Materials/M_Wall_Panel", "roughness": 0.45},
    "tile": {"material": "/Game/Materials/M_Wall_Tile", "roughness": 0.6},
    "stone": {"material": "/Game/Materials/M_Wall_Stone", "roughness": 0.85},   # rock-faced ashlar (churches, viaducts)
}

# Rules per building period, used where the photo shows nothing readable.
STYLES = {
    #            bay spacing, window (w, h), sill above floor, floor height, window part
    "period":   {"bay": 2.6, "window": (1.10, 1.85), "sill": 0.85, "floor": 3.3, "part": "window_classic"},
    "interwar": {"bay": 2.8, "window": (1.20, 1.60), "sill": 0.90, "floor": 3.0, "part": "window_classic"},
    "postwar":  {"bay": 3.0, "window": (1.50, 1.40), "sill": 0.95, "floor": 2.85, "part": "window_plain"},
    "modern":   {"bay": 3.2, "window": (1.80, 1.70), "sill": 0.70, "floor": 3.0, "part": "window_plain"},
}
PERIOD_YEAR = {8011: 1900, 8012: 1932, 8013: 1953, 8014: 1965, 8015: 1975, 8016: 1983, 8017: 1988, 8018: 1993,
               8019: 1998, 8020: 2003, 8021: 2008, 8022: 2013, 8023: 2019}


def log(message):
    print("build-facades: " + message, flush=True)


# --------------------------------------------------------------------------- small image helpers

def load_image(path):
    """(h, w, 3) float32, row 0 at the bottom, values as stored (sRGB)."""
    image = bpy.data.images.load(path, check_existing=False)
    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    bpy.data.images.remove(image)
    # half floats, RGB only: the atlases of a 4.6 km route held as float32 RGBA took ~50 GB
    return np.ascontiguousarray(pixels.reshape(height, width, 4)[:, :, :3], dtype=np.float16)


def save_image(pixels, path):
    height, width = pixels.shape[:2]
    image = bpy.data.images.new("sheet", width, height, alpha=False)
    rgba = np.ones((height, width, 4), dtype=np.float32)
    rgba[:, :, :3] = np.clip(pixels, 0.0, 1.0)
    image.pixels.foreach_set(rgba.ravel())
    image.filepath_raw = path
    image.file_format = "PNG"
    image.save()
    bpy.data.images.remove(image)


def box_mean(values, size):
    """Mean over a size x size window (edges use what is there)."""
    values = values.astype(np.float32)
    pad = size // 2
    padded = np.pad(values, pad, mode="edge")
    total = np.cumsum(np.cumsum(padded, axis=0), axis=1)
    total = np.pad(total, ((1, 0), (1, 0)))
    h, w = values.shape
    return (total[size:size + h, size:size + w] - total[:h, size:size + w]
            - total[size:size + h, :w] + total[:h, :w]) / float(size * size)


def to_linear(srgb):
    return np.power(np.clip(srgb, 0.0, 1.0), 2.2)


def to_srgb(linear):
    return np.power(np.clip(linear, 0.0, 1.0), 1.0 / 2.2)


def luminance(rgb):
    return rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722


def runs(flags):
    """[(start, end)] of consecutive True values (end exclusive)."""
    flags = np.asarray(flags, dtype=bool)
    if not flags.any():
        return []
    edges = np.flatnonzero(np.diff(np.concatenate([[False], flags, [False]]).astype(np.int8)))
    return list(zip(edges[0::2], edges[1::2]))


# --------------------------------------------------------------------------- reading one wall

class Wall:
    """One LoD2 wall polygon with its rectified image and what was measured on it."""

    def __init__(self, face, place, density, atlas_pixels):
        self.face = face
        self.density = density
        px, py, w, h = place
        self.width, self.height = float(face["size"][0]), float(face["size"][1])
        self.normal = face["normal"]
        self.u_axis, self.v_axis, self.low = face["u_axis"], face["v_axis"], face["low"]
        coords = np.vstack(face["rings"])
        self.z_low, self.z_high = float(coords[:, 2].min()), float(coords[:, 2].max())
        p0 = coords[0]
        self.origin = p0 + self.u_axis * (self.low[0] - p0 @ self.u_axis) + self.v_axis * (self.low[1] - p0 @ self.v_axis)
        self.centre = self.origin + self.u_axis * self.width / 2 + self.v_axis * self.height / 2
        self.vertical = abs(self.normal[2]) < 0.05
        # its own copy, so that the atlas (roofs and all) can be freed once its walls are read
        self.image = atlas_pixels[py:py + h, px:px + w].copy() if atlas_pixels is not None else None
        self.inside = np.zeros((h, w), dtype=bool)
        rings = [np.column_stack([ring @ self.u_axis - self.low[0], ring @ self.v_axis - self.low[1]]) for ring in face["rings"]]
        rasterize_polygon(self.inside, rings, 0.0, 0.0, 1.0 / density)
        self.valid = None          # pixels that show the wall itself
        self.seen = 0.0            # share of the wall that the flight saw
        self.raw_colour = None     # dominant colour as photographed (linear RGB)
        self.signal = None         # per pixel: how much it differs from the wall colour (0..1)
        self.columns = []          # [(centre u, width)] of window columns, metres
        self.column_source = "none"
        self.column_confidence = 0.0
        self.blank = False
        self.ground = 0.0          # street level at the wall (local z)
        self.street = False        # faces a street or pavement
        self.track_distance = 1e9
        self.faces_track = False
        self.blocked = None        # per column of the image: a neighbour stands in front up to this height
        self.ribbon = False        # bands of windows from end to end
        self.mean_signal = 0.0
        self.contrast = 0.0
        self.window_share = 0.0
        self.seen_columns = 0.0

    def measure(self, ground=None):
        """Masks and wall colour. Returns False if there is too little to see. ground: street level at the wall."""
        image = self.image
        h, w = image.shape[:2]
        if h < 8 or w < 8 or not self.inside.any():
            return False
        linear = to_linear(image)
        lum = luminance(linear)
        tone = np.power(lum, 1.0 / 2.2)

        # Where the projection found nothing, build_city.py filled in one flat colour: find it.
        # The fill is exactly one colour; a smooth wall in the shade is nearly flat too, but never exactly.
        low = _window(tone, 5, np.inf, np.minimum)
        high = _window(tone, 5, -np.inf, np.maximum)
        flat = (high - low) < 0.0045
        unseen = np.zeros((h, w), dtype=bool)
        if flat[self.inside].mean() > 0.01:
            codes = (np.round(image[flat & self.inside] * 255.0).astype(np.int64) * np.array([65536, 256, 1])).sum(axis=1)
            values, counts = np.unique(codes, return_counts=True)
            if len(values) and counts.max() > 0.015 * self.inside.sum():
                code = int(values[counts.argmax()])
                fill = np.array([code >> 16, (code >> 8) & 255, code & 255]) / 255.0
                unseen = flat & (np.abs(image - fill).max(axis=2) < 0.0045)
                unseen = box_mean(unseen, 7) > 0.3
        # Trees in front of the wall: large patches of green.
        r, g, b = linear[..., 0], linear[..., 1], linear[..., 2]
        # (a dark wall in the shade often has a green cast too, but it is neither bright nor strongly coloured)
        green = ((g > r * 1.08) & (g > b * 1.12) & (lum > 0.03)
                 & ((linear.max(axis=2) - linear.min(axis=2)) > 0.24 * linear.max(axis=2) + 0.01))
        trees = green & (box_mean(green, max(9, int(2.4 * self.density) | 1)) > 0.42)
        self.unseen, self.trees = unseen, trees
        self.valid = self.inside & ~unseen & ~trees
        self.seen = float(self.valid.sum()) / max(1, int(self.inside.sum()))
        if self.valid.sum() < 150:
            return False

        # Wall colour: sort what was seen into three kinds of surface by colour (wall, glass, trim or shadow);
        # the largest is the wall. The ground floor is often painted or clad differently, so on a tall wall
        # only the floors above it count.
        rows = self.z_of_row(np.arange(h))
        upper = self.valid & (rows >= ground + 4.2)[:, None] if ground is not None and self.z_high - ground > 8.5 else self.valid
        if upper.sum() < 150:
            upper = self.valid
        sample = np.power(linear[upper], 1.0 / 2.2)
        if len(sample) > 20000:
            sample = sample[:: len(sample) // 20000 + 1]
        sample_tone = luminance(sample)
        centres = np.array([np.median(sample[np.abs(sample_tone - q) <= np.abs(sample_tone - q).min() + 0.02], axis=0)
                            for q in np.percentile(sample_tone, [15, 50, 85])])
        for _ in range(8):
            kind = np.linalg.norm(sample[:, None, :] - centres[None], axis=2).argmin(axis=1)
            for k in range(3):
                if (kind == k).any():
                    centres[k] = sample[kind == k].mean(axis=0)
        members = kind == int(np.bincount(kind, minlength=3).argmax())
        self.raw_colour = np.power(np.median(sample[members], axis=0), 2.2)
        peak = float(np.power(luminance(self.raw_colour), 1.0 / 2.2))
        self.wall_tone = peak
        # Windows, doors, balconies: everything that is clearly not wall-coloured. Mostly darker.
        # On dark walls it is the light frames, curtains and reflections that stand out.
        darker = np.clip((peak - tone - 0.05) / max(0.10, 0.35 * peak), 0.0, 1.0)
        brighter = np.clip((tone - peak - 0.08) / 0.25, 0.0, 1.0) * (1.0 if peak < 0.45 else 0.6)
        # A window is also busier than plaster: frames, bars, curtains. Compare each pixel with its surroundings.
        around = box_mean(tone, max(9, int(1.4 * self.density) | 1))
        busy = np.clip((box_mean(np.abs(tone - around), 5) - 0.02) / 0.07, 0.0, 1.0) * 0.8
        self.signal = np.maximum(np.maximum(darker, brighter), busy).astype(np.float32)
        self.linear = linear
        return True

    def z_of_row(self, rows):
        return self.low[1] + (np.asarray(rows) + 0.5) / self.density   # walls are vertical: v is the height

    def row_of_z(self, z):
        return (np.asarray(z) - self.low[1]) * self.density - 0.5

    def row_profile(self):
        """(z of each image row, mean signal, seen width in metres) for the floor search."""
        count = self.valid.sum(axis=1)
        total = (self.signal * self.valid).sum(axis=1)
        z = self.z_of_row(np.arange(self.valid.shape[0]))
        return z, np.where(count > 0, total / np.maximum(count, 1), 0.0), count / self.density

    def span_at(self, v):
        """Extent of the wall polygon along u at height v above the wall's origin (metres), or None."""
        row = int(np.clip(v * self.density, 0, self.inside.shape[0] - 1))
        columns = np.flatnonzero(self.inside[row])
        if len(columns) < 4:
            return None
        return columns[0] / self.density, (columns[-1] + 1) / self.density

    def holds(self, u0, v0, u1, v1):
        """True if the rectangle (metres from the wall's origin) lies inside the wall polygon."""
        h, w = self.inside.shape
        for u in (u0 + 0.05, (u0 + u1) / 2, u1 - 0.05):
            for v in (v0 + 0.05, (v0 + v1) / 2, v1 - 0.05):
                column, row = int(u * self.density), int(v * self.density)
                if not (0 <= column < w and 0 <= row < h and self.inside[row, column]):
                    return False
        return True


# --------------------------------------------------------------------------- floors of a building

def find_floors(walls, ground, eave, floors_hint):
    """Rows of windows from the photo: the height profile of all walls, folded at every plausible floor height.

    Returns (floor height, window height, bottom of the lowest row above the ground, score) or None.
    """
    z_low, z_high = ground + 2.4, eave - 0.15
    count = int((eave - ground) / Z_STEP) + 2
    if z_high - z_low < 5.0:
        return None
    total, weight = np.zeros(count), np.zeros(count)
    for wall in walls:
        z, profile, seen_width = wall.row_profile()
        index = ((z - ground) / Z_STEP).astype(np.int64)
        ok = (index >= 0) & (index < count) & (seen_width > 0.5)
        np.add.at(total, index[ok], profile[ok] * seen_width[ok])
        np.add.at(weight, index[ok], seen_width[ok])
    z = ground + (np.arange(count) + 0.5) * Z_STEP
    use = (z >= z_low) & (z <= z_high) & (weight > 2.0)
    if use.sum() * Z_STEP < 4.5:
        return None
    profile = np.where(weight > 0, total / np.maximum(weight, 1e-6), 0.0)
    best = None
    for bins in range(int(2.5 / Z_STEP), int(4.3 / Z_STEP) + 1):
        floor_height = bins * Z_STEP
        if (z_high - z_low) < 1.7 * floor_height:
            continue
        phase = (np.arange(count)[use]) % bins
        numerator = np.bincount(phase, weights=profile[use] * weight[use], minlength=bins)
        denominator = np.bincount(phase, weights=weight[use], minlength=bins)
        if (denominator <= 0).any():
            continue
        folded = numerator / denominator
        cumulative = np.concatenate([[0.0], np.cumsum(np.concatenate([folded, folded]))])
        for cells in range(int(0.9 / Z_STEP), int(2.5 / Z_STEP) + 1):
            if cells > bins - int(0.55 / Z_STEP):
                break
            inside = (cumulative[cells:cells + bins] - cumulative[:bins]) / cells
            outside = (folded.sum() - inside * cells) / (bins - cells)
            share = cells / bins
            score = (inside - outside) * 2.0 * math.sqrt(share * (1.0 - share))
            start = int(score.argmax())
            value = float(score[start])
            # rows this candidate puts on the wall
            first = ground + (start + 0.5) * Z_STEP
            first += math.ceil((ground + 2.3 - first) / floor_height) * floor_height
            rows = int((eave - 0.1 - cells * Z_STEP - first) // floor_height) + 1
            if rows < 1:
                continue
            if floors_hint:
                value *= 0.55 + 0.45 * math.exp(-0.5 * ((rows + 1 - floors_hint) / 1.2) ** 2)
            if best is None or value > best[3]:
                best = (floor_height, cells * Z_STEP, first, value)
    return best


def rule_floors(ground, eave, floors_hint, style, shop):
    """Floors from the register and typical heights, when the photo shows no rows."""
    rule = STYLES[style]
    height = eave - ground
    ground_floor = min(3.9 if shop else rule["floor"], max(2.6, height - 0.4))
    upper = height - ground_floor - 0.3
    floors = floors_hint - 1 if floors_hint and 2.5 <= upper / max(1, floors_hint - 1) <= 4.3 else round(upper / rule["floor"])
    floors = max(0, int(floors))
    if floors == 0:
        return rule["floor"], rule["window"][1], ground + 99.0
    floor_height = float(np.clip(upper / floors, 2.5, 4.4))
    return floor_height, min(rule["window"][1], floor_height - 1.0), ground + ground_floor + rule["sill"]


# --------------------------------------------------------------------------- window columns of a wall

def find_columns(wall, row_bands, style):
    """Window columns from the photo: where the rows of windows differ from the wall colour, along the wall."""
    rule = STYLES[style]
    h, w = wall.valid.shape
    band = np.zeros(h, dtype=bool)
    for z0, z1 in row_bands:
        r0, r1 = (int(round(float(v))) for v in wall.row_of_z([z0, z1]))
        band[max(0, r0):min(h, r1 + 1)] = True
    if band.sum() < 6:
        return
    valid = wall.valid[band]
    seen = valid.sum(axis=0) / max(1, band.sum())
    profile = (wall.signal[band] * valid).sum(axis=0) / np.maximum(valid.sum(axis=0), 1)
    profile = np.convolve(profile, np.ones(3) / 3.0, mode="same")
    ok = seen > 0.45
    wall.seen_columns = float(ok.mean())
    if ok.sum() < 1.5 * wall.density:
        return
    low, high = np.percentile(profile[ok], [15, 90])
    wall.contrast = float(high - low)
    wall.mean_signal = float(profile[ok].mean())
    if high - low < 0.13:
        # well seen and nothing on it: a blank wall (never towards a street, where a dark wall in the shade
        # can look just as empty)
        wall.blank = wall.seen_columns > 0.7 and wall.mean_signal < 0.10 and not wall.street and not wall.faces_track
        return
    threshold = low + 0.45 * (high - low)
    above = (profile > threshold) & ok
    wall.window_share = float(above.sum()) / max(1, int(ok.sum()))
    if wall.window_share > 0.62 and wall.width >= 6.0:
        # more window than wall along the rows: bands of windows from end to end
        span = wall.span_at(min(wall.height * 0.5, wall.height - 0.3)) or (0.0, wall.width)
        panes = max(2, int(round((span[1] - span[0] - 0.6) / 1.4)))
        pitch = (span[1] - span[0] - 0.6) / panes
        wall.columns = [(span[0] + 0.3 + (index + 0.5) * pitch, pitch - 0.05) for index in range(panes)]
        wall.column_source = "measured"
        wall.ribbon = True
        wall.column_confidence = float(np.clip((high - low) * 1.6, 0.0, 1.0) * min(1.0, wall.seen_columns + 0.2))
        return
    found = [[a / wall.density, b / wall.density, bool(ok[max(0, a - 2):b + 2].all())] for a, b in runs(above)]
    # glazing bars split a window in the profile: join pieces that are closer than a mullion
    merged = []
    for item in found:
        if merged and item[0] - merged[-1][1] < 0.28:
            merged[-1][1] = item[1]
            merged[-1][2] = merged[-1][2] and item[2]
        else:
            merged.append(item)
    columns = []
    for a, b, _ in merged:
        width = b - a
        if width < 0.5:
            continue
        if width > 3.3:
            # a ribbon of windows: panes side by side
            panes = max(2, int(round(width / 1.35)))
            for index in range(panes):
                columns.append(((a + (index + 0.5) * width / panes), width / panes - 0.04))
        else:
            columns.append(((a + b) / 2, width))
    if not columns:
        return
    # Windows that touch each other along most of the wall are bands of windows: run them from end to end.
    if len(columns) >= 4 and wall.width >= 8.0:
        touching = sum(1 for (u0, w0), (u1, w1) in zip(columns[:-1], columns[1:]) if (u1 - w1 / 2) - (u0 + w0 / 2) < 0.4)
        covered = sum(w for _, w in columns) / wall.width
        if touching >= 0.6 * (len(columns) - 1) and covered > 0.3:
            span = wall.span_at(min(wall.height * 0.5, wall.height - 0.3)) or (0.0, wall.width)
            panes = max(2, int(round((span[1] - span[0] - 0.6) / float(np.median([w for _, w in columns]) + 0.05))))
            pitch = (span[1] - span[0] - 0.6) / panes
            wall.columns = [(span[0] + 0.3 + (index + 0.5) * pitch, pitch - 0.05) for index in range(panes)]
            wall.column_source = "measured"
            wall.ribbon = True
            wall.column_confidence = float(np.clip((high - low) * 1.6, 0.0, 1.0) * min(1.0, wall.seen_columns + 0.2))
            return
    # windows of one wall mostly share one width: pull similar ones to their common size
    widths = np.array([c[1] for c in columns])
    typical = float(np.median(widths))
    columns = [(u, typical if abs(width - typical) < 0.22 * typical else width) for u, width in columns]
    # continue a regular rhythm through the parts a tree or a gap in the photo hides
    centres = np.array([c[0] for c in columns])
    if len(centres) >= 3:
        gaps = np.diff(centres)
        spacing = float(np.median(gaps))
        if spacing > 1.2 and np.abs(gaps - spacing).mean() < 0.18 * spacing:
            hidden = ~ok
            extra = []
            for direction in (-1, 1):
                u = (centres[0] if direction < 0 else centres[-1]) + direction * spacing
                while 0.6 < u < wall.width - 0.6:
                    column = int(u * wall.density)
                    if hidden[max(0, column - 3):column + 4].mean() > 0.5:
                        extra.append((u, typical))
                    u += direction * spacing
            for a, b in zip(centres[:-1], centres[1:]):
                missing = int(round((b - a) / spacing)) - 1
                for index in range(missing):
                    u = a + (index + 1) * (b - a) / (missing + 1)
                    if hidden[max(0, int(u * wall.density) - 3):int(u * wall.density) + 4].mean() > 0.5:
                        extra.append((u, typical))
            columns = sorted(columns + extra)
    wall.columns = [(u, width) for u, width in columns if u - width / 2 > 0.25 and u + width / 2 < wall.width - 0.25]
    wall.column_source = "measured"
    wall.column_confidence = float(np.clip((high - low) * 1.6, 0.0, 1.0) * min(1.0, wall.seen_columns + 0.2))
    del rule


def rule_columns(wall, style, spacing=None, width=None):
    """Evenly spaced columns for a wall the photo does not show."""
    rule = STYLES[style]
    spacing = spacing or rule["bay"]
    width = min(width or rule["window"][0], spacing - 0.5)
    span = wall.span_at(min(wall.height * 0.5, wall.height - 0.3)) or (0.0, wall.width)
    length = span[1] - span[0]
    count = int((length - 0.9) // spacing) + 1 if length >= width + 1.1 else 0
    if count < 1:
        return []
    start = span[0] + (length - (count - 1) * spacing) / 2
    return [(start + index * spacing, width) for index in range(count)]


# --------------------------------------------------------------------------- the light of the flight day

def fit_light(samples):
    """Brightness of the photographed walls by the direction they face: ambient + sun * cos(angle to the sun).

    samples: [(azimuth of the wall normal in radians, linear RGB, weight)]. Returns (sun azimuth, ambient RGB,
    sun RGB) or None. Dividing a photographed colour by ambient + sun * cos gives the colour of the surface.
    """
    if len(samples) < 60:
        return None
    azimuth = np.array([s[0] for s in samples])
    colour = np.array([s[1] for s in samples])
    weight = np.array([s[2] for s in samples])
    bins = 24
    index = ((azimuth % (2 * math.pi)) / (2 * math.pi) * bins).astype(int) % bins
    centres = (np.arange(bins) + 0.5) * 2 * math.pi / bins
    medians = np.full((bins, 3), np.nan)
    for b in range(bins):
        member = index == b
        if weight[member].sum() > 0 and member.sum() >= 4:
            # the brighter half: walls in cast shadow do not tell what the sun does on this direction
            order = np.argsort(luminance(colour[member]))
            medians[b] = np.median(colour[member][order[len(order) // 2:]], axis=0)
    have = ~np.isnan(medians[:, 0])
    if have.sum() < 12:
        return None
    lum = luminance(medians[have])
    best = None
    for degrees in range(0, 360, 5):
        factor = np.maximum(0.0, np.cos(centres[have] - math.radians(degrees)))
        design = np.column_stack([np.ones(have.sum()), factor])
        solution, *_ = np.linalg.lstsq(design, lum, rcond=None)
        error = float(((design @ solution - lum) ** 2).sum())
        if solution[1] > 0 and solution[0] > 0 and (best is None or error < best[0]):
            best = (error, math.radians(degrees))
    if best is None:
        return None
    factor = np.maximum(0.0, np.cos(centres[have] - best[1]))
    design = np.column_stack([np.ones(have.sum()), factor])
    solution, *_ = np.linalg.lstsq(design, medians[have], rcond=None)
    ambient, sun = np.maximum(solution[0], 1e-3), np.maximum(solution[1], 0.0)
    # Both fits carry the average colour of the city's walls. Take it out again, so that dividing by the
    # light only removes the difference between shade (bluer) and sun (warmer), not the colour of the walls.
    typical = ambient + 0.5 * sun
    balance = typical / luminance(typical)
    return best[1], ambient / balance, sun / balance


# --------------------------------------------------------------------------- land survey: streets and neighbours

class Surroundings:
    """Rasters of the land survey around the buildings: what is street, and how high roofs stand."""

    CELL = 0.5

    def __init__(self, buildings):
        points = np.vstack([np.vstack([ring for _, rings in polygons for ring in rings])[:, :2]
                            for _, polygons, _ in buildings.values()])
        self.x0, self.y0 = np.floor(points.min(axis=0)) - 20.0
        size = np.ceil((points.max(axis=0) - (self.x0, self.y0) + 20.0) / self.CELL).astype(int)
        shape = (int(size[1]), int(size[0]))
        self.street = np.zeros(shape, dtype=bool)
        origin = np.array([E0, N0])
        street_kinds = ("befestigt.Strasse_Weg", "befestigt.Trottoir", "befestigt.Verkehrsinsel", "befestigt.Bahn",
                        "humusiert.uebrige_humusierte.Verkehrsteilerflaeche")
        for feature in load_features(CITY_DIR, "av_bo_boflaeche_a"):
            if str(feature["properties"].get("art_txt", "")).startswith(street_kinds):
                for rings in polygons_of(feature):
                    rasterize_polygon(self.street, [np.asarray(r)[:, :2] - origin for r in rings], self.x0, self.y0, self.CELL)
        # highest roof point over every cell, from the same model the walls come from
        self.roof = np.full(shape, -1e9, dtype=np.float32)
        patch = np.zeros(shape, dtype=bool)
        for _, polygons, _ in buildings.values():
            for kind, rings in polygons:
                if kind != "RoofSurface":
                    continue
                ring = rings[0]
                r0 = max(0, int((ring[:, 1].min() - self.y0) / self.CELL) - 1)
                r1 = min(shape[0], int((ring[:, 1].max() - self.y0) / self.CELL) + 2)
                c0 = max(0, int((ring[:, 0].min() - self.x0) / self.CELL) - 1)
                c1 = min(shape[1], int((ring[:, 0].max() - self.x0) / self.CELL) + 2)
                if r1 <= r0 or c1 <= c0:
                    continue
                view = patch[r0:r1, c0:c1]
                view[:] = False
                rasterize_polygon(view, [r[:, :2] for r in rings], self.x0 + c0 * self.CELL, self.y0 + r0 * self.CELL, self.CELL)
                self.roof[r0:r1, c0:c1][view] = np.maximum(self.roof[r0:r1, c0:c1][view], float(ring[:, 2].max()))

    def _cell(self, x, y):
        column = np.clip(((np.asarray(x) - self.x0) / self.CELL).astype(int), 0, self.street.shape[1] - 1)
        row = np.clip(((np.asarray(y) - self.y0) / self.CELL).astype(int), 0, self.street.shape[0] - 1)
        return row, column

    def is_street(self, x, y):
        return self.street[self._cell(x, y)]

    def roof_height(self, x, y):
        return self.roof[self._cell(x, y)]


# --------------------------------------------------------------------------- buildings

def pick_of(text, count):
    """A stable choice per building (the same on every run, unlike Python's hash)."""
    value = 2166136261
    for character in text.encode("utf-8"):
        value = ((value ^ character) * 16777619) & 0xFFFFFFFF
    return value % count


def building_style(year, measured_window):
    if year:
        return "period" if year < 1919 else "interwar" if year < 1946 else "postwar" if year < 1981 else "modern"
    if measured_window and measured_window[1] / max(0.3, measured_window[0]) > 1.45:
        return "period"
    return "postwar"


def building_use(properties, register):
    kind = str(properties.get("art_txt") or "")
    category = register.get("gkat") if register else None
    cls = register.get("gklas") if register else None
    if "Nebengebaeude" in kind or kind in ("Unterstand", "Pfeiler", "Bruecke_Passerelle", "uebriger_Gebaeudeteil",
                                           "Massiver_Sockel", "Silo_Turm_Gasometer", "Hochkamin", "Landungssteg", "Uferverbauung"):
        return "structure"
    if cls and 1250 <= cls < 1260 or "Industrie" in kind:
        return "industrial"
    if category == 1040 or category == 1030:
        return "mixed"
    if category == 1020 or "Wohngebaeude" in kind and category is None:
        return "residential"
    if category in (1060, 1080) or "Verwaltung" in kind or "Handel" in kind or "Gastgewerbe" in kind or "Verkehr" in kind:
        return "commercial"
    return "residential"


def fill_blank_fronts(description):
    """A street front the measurement found without windows (or with only a few), on a house that has them elsewhere, was hidden in the
    flight photos (a street tree in front, deep shadow): Stampfenbachstrasse 1912 stood as a blank salmon wall. It
    takes the window rows, size and spacing of the house's best measured wall. Industrial halls stay as measured.
    Returns the number of fronts filled."""
    if description.get("use") == "industrial":
        return 0
    facades = description.get("facades", description.get("_facades", []))
    best, best_facade = None, None
    for facade in facades:
        for rule in facade["rules"]:
            if rule["component"] in WINDOW_PARTS and len(rule.get("columns", [])) >= 2 and rule.get("rows"):
                if best is None or len(rule["rows"]) * len(rule["columns"]) > len(best["rows"]) * len(best["columns"]):
                    best, best_facade = rule, facade
    if best is None:
        return 0
    columns = sorted(best["columns"])
    pitch = float(np.clip(np.median(np.diff(columns)), 1.6, 4.5))
    rows_abs = [best_facade["origin"][2] + r for r in best["rows"]]
    ground = description.get("ground", best_facade["origin"][2])
    filled = 0
    for facade in facades:
        if not facade.get("street") or facade["length"] < 6.0 or facade["height"] < 9.0:
            continue
        if facade["origin"][2] > ground + 3.0:            # upper pieces of the model overlap other walls
            continue
        windows = [r for r in facade["rules"] if r["component"] in WINDOW_PARTS]
        # A front with a few columns only, far fewer than the house's best wall has for its length, was half hidden
        # too (Limmatplatz 3: one column of a ribbon-windowed 23 m front). It is refilled the same way.
        columns = max((len(r.get("columns", [])) for r in windows), default=0)
        if windows and (facade["length"] < 8.0 or columns * pitch >= 0.4 * facade["length"]):
            continue
        facade["rules"] = [r for r in facade["rules"] if r not in windows]
        rows = [round(z - facade["origin"][2], 3) for z in rows_abs if 2.0 < z - facade["origin"][2] < facade["height"] - 1.5]
        if not rows:
            continue
        count = max(1, int((facade["length"] - 1.0) / pitch))
        left = (facade["length"] - (count - 1) * pitch) / 2
        facade["rules"].append({"component": best["component"], "columns": [round(left + k * pitch, 3) for k in range(count)],
                                "rows": rows, "size": list(best.get("size", [1.2, 1.5])), "skip": []})
        filled += 1
    return filled


def describe_building(gid, walls, properties, register, osm, terrain, surroundings, track, light, sheets):
    """Everything Unreal needs to know about one building. Returns (description, statistics).

    register: the building's entry in the city's building register. osm: the OpenStreetMap buildings (or None).
    """
    main = [w for w in walls if w.vertical and w.width >= MIN_WALL[0] and w.height >= MIN_WALL[1] and w.raw_colour is not None]
    usable = [w for w in walls if w.vertical and w.width >= MIN_WALL[0] and w.height >= MIN_WALL[1]]
    # The facets of a stepped street front (bay windows, oriels: the city model draws them as short walls from the
    # ground to the eave). Each gets one column of windows, else the whole front stays blank (Limmatstrasse 259).
    narrow = [w for w in walls if w.vertical and NARROW_WALL <= w.width < MIN_WALL[0] and w.height >= MIN_WALL[1]]
    year =(register or {}).get("gbauj") or PERIOD_YEAR.get((register or {}).get("gbaup"))
    # Floors on record. The register counts every storey, an attic flat included; mappers count the floors of the
    # wall, which is what the rows of windows show. Where both exist and differ by at most the attic, take the
    # mappers' number; where they contradict each other, the register wins and the building is flagged.
    register_floors = (register or {}).get("gastw")
    # One building here can lie under several mapped outlines (and its middle in a courtyard), so ask just inside
    # each larger wall and take what most of the wall length says.
    votes, colour_votes = {}, {}
    if osm is not None and usable:
        corners = np.array([w.origin[:2] for w in usable] + [w.origin[:2] + w.u_axis[:2] * w.width for w in usable])
        candidates = osm.near(corners.min(axis=0) - 5.0, corners.max(axis=0) + 5.0)
        for wall in usable:
            if wall.width < 4.0 or not candidates:
                continue
            item = osm.at(wall.origin[:2] + wall.u_axis[:2] * wall.width / 2 - wall.normal[:2] * 2.5, candidates)
            if item is None:
                continue
            if item["levels"]:
                votes[item["levels"]] = votes.get(item["levels"], 0.0) + wall.width
            if item["colour"] is not None:
                key = item["colour_text"]
                colour_votes[key] = (colour_votes.get(key, (0.0, None))[0] + wall.width, item["colour"])
    mapped_floors = max(votes, key=votes.get) if votes else None
    mapped = {"colour": None, "colour_text": None}
    if colour_votes:
        text = max(colour_votes, key=lambda k: colour_votes[k][0])
        mapped = {"colour": colour_votes[text][1], "colour_text": text}
    found_on_map = bool(votes or colour_votes)
    floors_hint = register_floors
    floors_record = "register" if register_floors else None
    if mapped_floors and (not register_floors or 0 <= register_floors - mapped_floors <= 1):
        floors_hint, floors_record = mapped_floors, "openstreetmap"
    use = building_use(properties, register)
    description = {"id": gid, "egid": properties.get("egid") or None, "year": year, "use": use,
                   **({"model": "survey block"} if properties.get("source") == "survey" else {}),
                   "kind": properties.get("art_txt"), "register_floors": register_floors, "mapped_floors": mapped_floors,
                   "floors_on_record": floors_record,
                   "records_disagree": bool(register_floors and mapped_floors and abs(register_floors - mapped_floors) >= 2)}
    statistics = {"walls": len(usable), "measured_floors": 0, "measured_walls": 0, "windows": 0,
                  "mapped": 1 if found_on_map else 0, "mapped_floors_used": 1 if floors_record == "openstreetmap" else 0,
                  "mapped_colour_used": 0, "colour_checked": 0, "colour_agrees": 0}

    # ---- which walls face a street, the tram, a neighbour
    for wall in usable + narrow:
        front = wall.origin + wall.u_axis * wall.width / 2 + wall.normal * 3.0
        wall.street = bool(surroundings.is_street(front[0], front[1]))
        middle = wall.origin[:2] + wall.u_axis[:2] * wall.width / 2
        distance = np.linalg.norm(track - middle, axis=1)
        nearest = int(distance.argmin())
        wall.track_distance = float(distance[nearest])
        wall.faces_track = bool((track[nearest] - middle) @ wall.normal[:2] > 0.35 * wall.track_distance)
        along = (np.arange(wall.inside.shape[1]) + 0.5) / wall.density
        points = wall.origin[None, :2] + wall.u_axis[None, :2] * along[:, None] + wall.normal[None, :2] * 0.9
        wall.blocked = surroundings.roof_height(points[:, 0], points[:, 1])

    # ---- colour: remove the light of the flight day, then one colour for the house
    colours, weights = [], []
    for wall in main:
        colour = wall.raw_colour
        if light:
            azimuth = math.atan2(wall.normal[1], wall.normal[0])
            colour = colour / (light[1] + light[2] * max(0.0, math.cos(azimuth - light[0])))
        colours.append(colour)
        # the street side is what the game shows most, so it counts three times
        weights.append(wall.valid.sum() * (3.0 if wall.street else 1.0))
    def common_colour(values, shares):
        """One colour for walls with the same paint: walls in cast shadow come out too dark, so lean to the brighter ones."""
        order = np.argsort(luminance(values))
        cumulative = np.cumsum(shares[order]) / shares.sum()
        pick = order[min(len(order) - 1, int(np.searchsorted(cumulative, 0.6)))]
        close = np.abs(luminance(values) - luminance(values[pick])) < 0.2 * luminance(values[pick]) + 0.01
        return (values[close] * shares[close, None]).sum(axis=0) / shares[close].sum()

    for wall in walls:
        wall.colour = None
    if colours:
        colours, weights = np.array(colours), np.array(weights, dtype=np.float64)
        colour_source = "measured"
        # Brightness and colour are read from different walls. Brightness: the better-lit walls, because cast
        # shadow makes the others too dark. Colour: walls in middle tones. In deep shade a wall takes the colour
        # of the sky and the trees, and in full sun a strong colour burns out towards yellow and white. A warm
        # colour in the shade is trusted all the same: sky and trees only ever add blue and green.
        raw = np.array([w.raw_colour for w in main])
        tone = np.array([w.wall_tone for w in main])
        peak = np.power(raw.max(axis=1), 1.0 / 2.2)
        warm = (raw[:, 0] > raw[:, 1] * 1.12) & (raw[:, 1] > raw[:, 2] * 1.05) & (tone >= 0.15)
        middle = (tone >= 0.33) & (tone <= 0.80) & (peak < 0.90)
        trusted = middle | (warm & (tone <= 0.80))
        if not trusted.any():
            trusted = np.ones(len(main), dtype=bool)
        level = float(luminance(common_colour(colours, weights)))
        hue = colours / np.maximum(luminance(colours), 1e-3)[:, None]     # the colour at brightness 1

        def paint(members, brightness=level):
            mixed = np.average(hue[members], axis=0, weights=weights[members])
            return mixed / max(float(luminance(mixed)), 1e-3) * brightness

        albedo = paint(trusted)
        # A house can have two paints (street front and yard, an added wing). Both are kept when walls in
        # middle tones clearly differ in colour, not just in brightness, which is mostly light.
        tint = np.power(hue, 1.0 / 2.2)
        if middle.sum() >= 2:
            centre = np.average(tint[middle], axis=0, weights=weights[middle])
            distance = np.where(middle, np.linalg.norm(tint - centre, axis=1), 0.0)
            centres = np.array([centre, tint[int(distance.argmax())]])
            for _ in range(6):
                group = np.linalg.norm(tint[:, None, :] - centres[None], axis=2).argmin(axis=1)
                for k in (0, 1):
                    if (middle & (group == k)).any():
                        centres[k] = np.average(tint[middle & (group == k)], axis=0, weights=weights[middle & (group == k)])
            share = weights[middle & (group == 1)].sum() / weights[middle].sum()
            if 0.12 < share < 0.88 and np.linalg.norm(centres[0] - centres[1]) > 0.16:
                paints = [paint(trusted & (group == k),
                                float(luminance(common_colour(colours[middle & (group == k)], weights[middle & (group == k)]))))
                          for k in (0, 1)]
                share = weights[trusted & (group == 1)].sum() / weights[trusted].sum()
                albedo = paints[1] if share > 0.5 else paints[0]
                for wall, k, sure in zip(main, group, trusted):
                    wall.colour = paints[k] if sure else None
                known = [w for w in main if w.colour is not None]
                for wall in walls:      # dark, small and unseen walls: the paint of the nearest wall that was measured
                    if wall.colour is None:
                        wall.colour = min(known, key=lambda other: float(np.linalg.norm(other.centre - wall.centre))).colour
    else:
        albedo, colour_source = None, "rule"
        if properties.get("plaster") is not None:      # a building the roof model lacks: the plaster of its time
            albedo = np.array(properties["plaster"], dtype=np.float64)
    if albedo is not None and colour_source == "measured":
        # Blue, cyan and mint walls in the measurement are sky light on a pale wall, not paint: every one compared
        # with photos so far (Ausstellungsstrasse 114, Langstrasse 241, Limmatplatz 9) was cream or off-white.
        # Such a colour keeps its brightness and becomes a warm off-white.
        def warm_up(colour):
            if colour is None or not (colour[2] > colour[0] * 1.02 or colour[1] > colour[0] * 1.06):
                return colour
            return WARM_WHITE / float(luminance(WARM_WHITE)) * float(luminance(colour))
        albedo = warm_up(albedo)
        for wall in walls:
            wall.colour = warm_up(getattr(wall, "colour", None))
        # A plastered house measured darker than about a third grey was seen in shadow: the north-east fronts of
        # Limmatstrasse read 0.2 and are white or cream in Street View (Limmatstrasse 215, 2024). Keep the hue,
        # lift the brightness to a plaster's (truly dark houses get a recipe).
        lum = float(luminance(albedo))
        brickish = albedo[0] > albedo[1] * 1.22 and (albedo.max() - albedo.min()) / max(albedo.max(), 1e-3) > 0.28
        if lum < 0.30 and colour_source == "measured" and not brickish:      # red brick is dark by nature
            target = 0.46 + 0.12 * pick_of(gid + "lift", 100) / 100.0
            hue = np.clip(albedo / max(lum, 1e-3), 0.6, 1.5)
            lifted = hue * target
            for wall in walls:
                if getattr(wall, "colour", None) is not None:
                    wall.colour = np.clip(wall.colour * (target / max(lum, 1e-3)), 0.0, 0.85)
            albedo = lifted
            statistics["shadow_lifted"] = statistics.get("shadow_lifted", 0) + 1
    # A colour a mapper recorded: used where the flight saw nothing, and otherwise compared with the measurement
    # (hue only, since "yellow" says nothing about how light the wall is).
    mapped_colour = (mapped or {}).get("colour")
    if mapped_colour is not None:
        description["mapped_colour"] = mapped["colour_text"]
        if albedo is None:
            albedo, colour_source = mapped_colour * 0.8, "openstreetmap"
            statistics["mapped_colour_used"] = 1
        else:
            def hue_of(colour):
                return np.power(colour / max(float(luminance(colour)), 1e-3), 1.0 / 2.2)
            agrees = float(np.linalg.norm(hue_of(albedo) - hue_of(mapped_colour))) < 0.22
            description["colour_agrees_with_map"] = agrees
            statistics["colour_checked"] = 1
            statistics["colour_agrees"] = 1 if agrees else 0
    description["_albedo"] = albedo
    description["_colour_source"] = colour_source

    if not usable or use == "structure":
        # bridge piers, canopies, sheds: bare concrete in the brightness the flight saw
        description["floors"] = 0
        description["style"] = "none"
        description["ground"] = None
        description["wall"] = {"material": "concrete", "colour": albedo, "source": colour_source}
        description["_facades"] = []
        return description, statistics

    # ---- heights
    widths = np.array([w.width for w in usable])
    order = np.argsort([w.ground for w in usable])
    ground = float(usable[order[min(len(order) - 1, int(np.searchsorted(np.cumsum(widths[order]) / widths.sum(), 0.5)))]].ground)
    tops = np.array([w.z_high for w in usable])
    order = np.argsort(tops)
    eave = float(tops[order[min(len(order) - 1, int(np.searchsorted(np.cumsum(widths[order]) / widths.sum(), 0.75)))]])
    height = eave - ground
    if floors_hint and not (2.2 <= height / floors_hint <= 5.5):
        floors_hint = None   # register and model disagree (a hall, a tower, a shed): trust the model

    shop_building = use in ("mixed", "commercial")
    tram_street = any(w.street and w.faces_track and w.track_distance < 32.0 for w in usable)

    # ---- floors
    found = find_floors(main, ground, eave, floors_hint) if main else None
    measured_window = None
    floor_source, floor_score = "rule", 0.0
    if found and found[3] >= 0.085:
        floor_height, window_height, first_row, floor_score = found
        floor_source = "measured"
        statistics["measured_floors"] = 1
    provisional = building_style(year, None)
    if floor_source == "rule":
        floor_height, window_height, first_row = rule_floors(ground, eave, floors_hint, provisional,
                                                            shop_building or tram_street)
    rows = []
    z = first_row
    while z + window_height <= eave - 0.1:
        rows.append(z)
        z += floor_height
    # Ground floor: on a shopping street it is a shop up to the first row of windows.
    shop = (shop_building or (tram_street and use != "industrial")) and height > 5.0
    shop_top = None
    if shop:
        upper = [z for z in rows if z - ground >= 3.0]
        shop_top = float(np.clip((upper[0] - 0.75) if upper else ground + 3.3, ground + 2.5, ground + 4.4))

    # ---- columns
    bands = [(z, z + window_height) for z in rows if z - ground >= (2.6 if shop else 1.0)] or [(ground + 3.0, eave - 0.5)]
    for wall in usable:
        if wall.raw_colour is not None:
            find_columns(wall, bands, provisional)
    measured = [w for w in usable if w.column_source == "measured" and len(w.columns) >= 2]
    if measured:
        widths_found = np.concatenate([[c[1] for c in w.columns] for w in measured])
        measured_window = (float(np.median(widths_found)), window_height)
    style = building_style(year, measured_window if floor_source == "measured" else None)
    rule = STYLES[style]
    typical_spacing = None
    if measured:
        gaps = np.concatenate([np.diff([c[0] for c in w.columns]) for w in measured])
        gaps = gaps[(gaps > 1.2) & (gaps < 7.0)]
        typical_spacing = float(np.median(gaps)) if len(gaps) >= 2 else None
    glass_share = float(np.average([w.mean_signal for w in measured], weights=[w.width for w in measured])) if measured else 0.0

    # ---- material and colours
    if albedo is None:
        albedo = np.array([0.42, 0.40, 0.36])
    lum = float(luminance(albedo))
    saturation = float((albedo.max() - albedo.min()) / max(albedo.max(), 1e-3))
    material = "plaster"
    if albedo[0] > albedo[1] * 1.22 and albedo[1] >= albedo[2] * 0.95 and saturation > 0.28 and lum < 0.30 and (not year or year < 1960):
        material = "brick"
    elif saturation < 0.10 and 0.10 < lum < 0.42 and (use == "industrial" or (year and 1955 <= year <= 1990)):
        material = "concrete"
    curtain = (floor_source == "measured" and glass_share > 0.5 and use in ("commercial", "industrial", "mixed")
               and (not year or year >= 1960) and height > 9.0)
    if curtain:
        material = "panel"
    stone = np.array([0.42, 0.40, 0.36])
    if style in ("period", "interwar"):
        frame, trim = np.array([0.66, 0.64, 0.60]), albedo * 0.35 + stone * 0.65
    elif use in ("commercial", "industrial") or (year and year > 1995):
        frame, trim = np.array([0.03, 0.032, 0.036]), albedo * 0.7
    else:
        frame, trim = np.array([0.60, 0.60, 0.59]), albedo * 0.8 + stone * 0.2
    window_part = "curtain_panel" if curtain else rule["part"]
    window_width = measured_window[0] if measured_window else rule["window"][0]

    description.update({
        "floors": len([z for z in rows if z - ground >= 2.3]) + 1, "style": style,
        "floor_height": round(floor_height, 2), "floor_source": floor_source, "floor_confidence": round(float(floor_score), 2),
        "ground": round(ground, 2), "eave": round(eave, 2),
        "wall": {"material": material, "colour": albedo, "source": colour_source},
        "colours": {"frame": frame, "trim": trim, "shop": np.array(SHOP_FRAMES[pick_of(gid, len(SHOP_FRAMES))]),
                    "door": np.array(DOOR_COLOURS[pick_of(gid + "d", len(DOOR_COLOURS))]),
                    "glass": np.clip(albedo * 0.5, 0.01, 0.2),
                    "shutter": np.array(SHUTTER_COLOURS[pick_of(gid + "s", len(SHUTTER_COLOURS))]),
                    "awning": np.array(AWNING_COLOURS[pick_of(gid + "a", len(AWNING_COLOURS))]),
                    "rail": np.array([0.035, 0.036, 0.04]),
                    "base": trim * 0.92, "base_joint": trim * 0.62},
        "glass_share": round(glass_share, 2),
    })

    # ---- rules per wall
    facades = []
    for wall in usable + [w for w in narrow if w.street]:
        columns, source, confidence = wall.columns, wall.column_source, wall.column_confidence
        slim = wall.width < MIN_WALL[0]
        if slim:
            # a facet of a curve carries a window almost its own width, so the facets of a curved front add up to a
            # band of windows; broader facets of a stepped front keep a margin on both sides
            fit = min(window_width, wall.width - 0.35) if wall.width >= 0.9 else wall.width - 0.12
            columns, source, confidence = ([(wall.width / 2, fit)] if fit >= 0.42 else []), "rule", 0.0
        elif wall.blank:
            columns, source = [], "measured"
        elif source != "measured" or len(columns) < 1:
            columns = rule_columns(wall, style, typical_spacing, window_width)
            source, confidence = "rule", 0.0
        elif curtain:
            columns = rule_columns(wall, style, 1.35, 1.35)
        else:
            statistics["measured_walls"] += 1
        base = wall.origin[2]

        def clear(u, z_bottom):
            """No neighbour stands in front of this place."""
            column = int(np.clip(u * wall.density, 0, len(wall.blocked) - 1))
            return wall.blocked[column] < z_bottom + 0.4

        rules = []
        wall_rows = rows
        if curtain:
            # glass from the first floor to the eave: panels edge to edge
            start = shop_top if shop_top else ground + 0.3
            count = max(1, int(round((eave - 0.2 - start) / floor_height)))
            panel = (eave - 0.2 - start) / count
            cells_v = [start - base + index * panel for index in range(count)]
            span = wall.span_at(min(wall.height * 0.5, wall.height - 0.3)) or (0.0, wall.width)
            count_u = max(1, int(round((span[1] - span[0] - 0.2) / 1.35)))
            pitch = (span[1] - span[0] - 0.2) / count_u
            us = [span[0] + 0.1 + (index + 0.5) * pitch for index in range(count_u)]
            skip = [[i, j] for i, u in enumerate(us) for j, v in enumerate(cells_v)
                    if not (wall.holds(u - pitch / 2, v, u + pitch / 2, v + panel) and clear(u, base + v))]
            if len(skip) < len(us) * len(cells_v):
                rules.append({"component": "curtain_panel", "columns": us, "rows": cells_v, "size": [pitch, panel], "skip": skip})
        elif columns:
            upper = [z for z in wall_rows if (z >= shop_top + 0.5 if (shop and wall.street) else z - wall.ground >= 0.9)]
            us = [c[0] for c in columns]
            width = float(np.median([c[1] for c in columns]))
            if upper:
                vs = [z - base for z in upper]
                skip = []
                margin = 0.02 if slim and wall.width < 0.9 else 0.15     # a curve's facet: its window fills it
                for i, (u, w) in enumerate(columns):
                    for j, v in enumerate(vs):
                        if not (wall.holds(u - width / 2 - margin, v - 0.15, u + width / 2 + margin, v + window_height + 0.15)
                                and clear(u, base + v)):
                            skip.append([i, j])
                if len(skip) < len(us) * len(vs):
                    rules.append({"component": window_part, "columns": us, "rows": vs,
                                  "size": [width, window_height], "skip": skip})
                    homely = use in ("residential", "mixed") and wall.street and not slim
                    spacing = float(np.median(np.diff(us))) if len(us) > 1 else 9.0
                    # louvred shutters on about half of the older houses, where the windows leave room for them
                    if homely and style in ("period", "interwar") and spacing - width >= 1.25 and pick_of(gid + "sh", 100) < 55:
                        rules.append({"component": "shutters", "columns": us, "rows": vs,
                                      "size": [width, window_height], "skip": skip})
                    # balconies on some houses: one or two axes, from the second floor up
                    elif homely and len(us) >= 3 and len(vs) >= 2 and pick_of(gid + "ba", 100) < 45:
                        axes = [len(us) // 2] if len(us) < 6 else [len(us) // 3, len(us) - 1 - len(us) // 3]
                        blocked = {(i, j) for i, j in skip}
                        places = [(i, j) for i in axes for j in range(1 if shop else 0, len(vs)) if (i, j) not in blocked
                                  and vs[j] + base - wall.ground > 3.0]
                        reach = min(width + 1.3, spacing * 0.95)
                        if places:
                            rules.append({"component": "balcony", "columns": [us[i] for i in axes], "rows": [v - rule["sill"] - 0.05 for v in vs],
                                          "size": [reach, 1.05],
                                          "skip": [[a, j] for a, i in enumerate(axes) for j in range(len(vs)) if (i, j) not in places]})
        # ground floor on the street side
        if wall.street and wall.width >= (2.6 if shop else 4.0) and height > 5.0:
            span = wall.span_at(1.5 + max(0.0, wall.ground - base)) or (0.0, wall.width)
            v0 = wall.ground - base
            if shop and shop_top:
                bay = typical_spacing or rule["bay"]
                bay *= max(1, round(3.6 / bay))      # a shop window spans one to three window axes
                count = max(1, int(round((span[1] - span[0] - 0.4) / bay)))
                pitch = (span[1] - span[0] - 0.4) / count
                us = [span[0] + 0.2 + (index + 0.5) * pitch for index in range(count)]
                opening = [pitch - 0.45, shop_top - wall.ground - 0.55]
                door_at = count // 2 if count >= 3 and wall.width >= 9.0 else -1
                shops = [u for index, u in enumerate(us) if index != door_at and clear(u, wall.ground)
                         and wall.holds(u - opening[0] / 2, v0 + 0.1, u + opening[0] / 2, v0 + opening[1])]
                if shops:
                    rules.append({"component": "shopfront", "columns": shops, "rows": [v0 + 0.02], "size": opening, "skip": []})
                    # a canvas blind over the shop windows of some houses
                    if opening[1] >= 2.6 and pick_of(gid + "aw", 100) < 40:
                        rules.append({"component": "awning", "columns": shops, "rows": [v0 + opening[1] - 0.75],
                                      "size": [opening[0] + 0.1, 0.9], "skip": []})
                if door_at >= 0 and clear(us[door_at], wall.ground):
                    rules.append({"component": "door", "columns": [us[door_at]], "rows": [v0 + 0.02],
                                  "size": [1.3, min(2.7, opening[1])], "skip": []})
                rules.append({"component": "band", "span": [span[0], span[1]], "rows": [shop_top - base - 0.5], "size": [1.0, 0.42]})
                if style == "period":
                    # the houses of 1870-1914 stand on a rusticated ground floor: banded render or sandstone in
                    # courses, a shade darker than the wall, between and around the shop windows
                    rules.insert(0, {"component": "plinth", "span": [span[0], span[1]], "rows": [v0 - 0.3],
                                     "size": [1.0, shop_top - wall.ground - 0.5 + 0.3]})
            elif columns and use in ("residential", "mixed") and wall.width >= 7.0 and wall.faces_track or (
                    columns and wall.width >= 9.0 and use == "residential"):
                # a house entrance below the column nearest the middle
                u = min((c[0] for c in columns), key=lambda value: abs(value - (span[0] + span[1]) / 2))
                if clear(u, wall.ground) and wall.holds(u - 0.7, v0 + 0.1, u + 0.7, v0 + 2.3):
                    lowest = [r for r in rules if r["component"] == window_part]
                    if lowest and lowest[0]["rows"] and lowest[0]["rows"][0] < v0 + 2.6:
                        index = min(range(len(columns)), key=lambda i: abs(columns[i][0] - u))
                        lowest[0]["skip"].append([index, 0])
                    rules.append({"component": "door", "columns": [u], "rows": [v0 + 0.02], "size": [1.3, 2.4], "skip": []})
            if style in ("period", "interwar") and not shop:
                rules.append({"component": "band", "span": [span[0], span[1]], "rows": [v0 - 0.3], "size": [1.0, 0.9]})
        # eaves cornice of older houses
        if style in ("period", "interwar") and wall.width >= 4.0 and wall.z_high >= eave - 0.6:
            span = wall.span_at(wall.height - 0.5)
            if span and span[1] - span[0] > 3.0:
                rules.append({"component": "cornice", "span": [span[0], span[1]], "rows": [wall.height - 0.42], "size": [1.0, 0.45]})
        for item in rules:
            if "columns" in item:
                statistics["windows"] += len(item["columns"]) * len(item["rows"]) - len(item.get("skip", []))
        facade = {"origin": wall.origin, "direction": wall.u_axis[:2], "normal": wall.normal[:2],
                  "length": wall.width, "height": wall.height, "street": wall.street,
                  **({"colour": np.clip(wall.colour, 0.03, 0.80)} if wall.colour is not None else {}),
                  "seen": round(wall.seen, 2), "source": source, "confidence": round(confidence, 2), "rules": rules}
        facades.append(facade)
        wall.facade = facade
        if sheets is not None and wall.image is not None and wall.track_distance < SHEET_RANGE and wall.faces_track and wall.width >= 6.0:
            sheets.append((gid, wall, facade, description))
    # Dormers: the city model draws them as little boxes on the roof, their fronts short walls above the eave.
    # Each gets a window as tall as it allows (in the photos every dormer is glazed).
    if style in ("period", "interwar", "postwar"):
        fronts = [w.normal[:2] for w in usable]
        for wall in walls:
            if not (wall.vertical and 0.8 <= wall.width < 3.2 and 0.9 <= wall.height < 2.8 and wall.z_low >= eave - 0.6):
                continue
            # the front of a dormer faces the same way as a main wall; its cheeks (triangles) face sideways
            if getattr(wall, "facade", None) is not None or not any(float(np.dot(wall.normal[:2], f)) > 0.9 for f in fronts):
                continue
            tall = min(1.35, wall.height - 0.45)
            wide = min(0.95, wall.width - 0.35)
            if tall < 0.6 or wide < 0.5:
                continue
            facades.append({"origin": wall.origin, "direction": wall.u_axis[:2], "normal": wall.normal[:2],
                            "length": wall.width, "height": wall.height, "street": wall.street,
                            "seen": round(wall.seen, 2), "source": "rule", "confidence": 0.0,
                            "rules": [{"component": "window_classic", "columns": [round(wall.width / 2, 3)],
                                       "rows": [round(max(0.15, (wall.height - tall) * 0.45), 3)], "size": [round(wide, 3), round(tall, 3)], "skip": []}]})
            wall.facade = facades[-1]          # so that cut_openings opens the dormer front for its window
            statistics["windows"] += 1
    description["_facades"] = facades
    return description, statistics


# --------------------------------------------------------------------------- check sheets

def draw_sheet(wall, facade, path):
    """The rectified wall with what was found on it: red = windows, yellow = ground floor, blue = not seen."""
    image = np.array(wall.image, dtype=np.float32)
    hidden = wall.inside & ~wall.valid
    image[hidden] = image[hidden] * 0.45 + np.array([0.1, 0.2, 0.7]) * 0.55
    image[~wall.inside] *= 0.35
    h, w = image.shape[:2]
    colours = {"window_classic": (1.0, 0.1, 0.1), "window_plain": (1.0, 0.1, 0.1), "curtain_panel": (1.0, 0.4, 0.0),
               "shopfront": (1.0, 0.9, 0.0), "door": (0.0, 1.0, 0.2), "band": (0.9, 0.0, 0.9), "cornice": (0.9, 0.0, 0.9)}

    def box(u0, v0, u1, v1, colour):
        c0, c1 = int(np.clip(u0 * wall.density, 0, w - 1)), int(np.clip(u1 * wall.density, 0, w - 1))
        r0, r1 = int(np.clip(v0 * wall.density, 0, h - 1)), int(np.clip(v1 * wall.density, 0, h - 1))
        for t in range(2):
            image[min(h - 1, r0 + t), c0:c1 + 1] = colour
            image[max(0, r1 - t), c0:c1 + 1] = colour
            image[r0:r1 + 1, min(w - 1, c0 + t)] = colour
            image[r0:r1 + 1, max(0, c1 - t)] = colour

    for rule in facade["rules"]:
        colour = colours.get(rule["component"], (1, 1, 1))
        if "span" in rule:
            for v in rule["rows"]:
                box(rule["span"][0], v, rule["span"][1], v + rule["size"][1], colour)
            continue
        skip = {tuple(s) for s in rule.get("skip", [])}
        for i, u in enumerate(rule["columns"]):
            for j, v in enumerate(rule["rows"]):
                if (i, j) not in skip:
                    box(u - rule["size"][0] / 2, v, u + rule["size"][0] / 2, v + rule["size"][1], colour)
    save_image(image, path)


# --------------------------------------------------------------------------- shells

LEFT_OUT = set()     # buildings of the city model the game draws itself (stop shelters)
BRIDGES = {}         # objects that span the tram track (the railway viaducts): gid -> height of the street below
BRIDGE_STEEL = (0.62, 0.63, 0.62)      # sRGB: light grey paint (the footbridge over Limmatstrasse, Street View 2024)
BRIDGE_STONE = (0.44, 0.42, 0.39)      # sRGB: the abutments' and piers' masonry, dark grey-brown rubble (Commons photo 2014)
# Free-standing canopies of the city model (the Limmatplatz pavilions): gid -> height of their underside. The model
# has their top and edge only, so from the street they looked like a floating ribbon; they get a soffit.
CANOPIES = {}
FRESH = {}           # buildings the roof model lacks (fresh_buildings.py): gid -> colour of their flat roof (sRGB)
WARM_WHITE = np.array([0.74, 0.69, 0.58])   # linear: the off-white of most plastered houses here
CANOPY_CONCRETE = (0.74, 0.73, 0.70)   # sRGB: fair-faced concrete, painted light grey


def linear_colour(material_name, material_cache):
    if material_name not in material_cache:
        material_cache[material_name] = bpy.data.materials.new(material_name)
    return material_cache[material_name]


def export_shell(name, faces, placements, density, atlas, colour_of, material_of, ground_of, material_cache, extra=None):
    """One mesh per building group: roofs in the slot 'Photo' with their place in the photo atlas, walls in a
    slot per wall material. Vertex colour of a wall: the building's colour, and in alpha the height above the
    street (1 = 25.5 m), which the wall materials use for the dirt near the pavement.
    extra: (faces, placements, density, atlas) of the buildings the roof model lacks (FRESH). They have no photo:
    their roofs go into the slot 'Roof' with a roof colour in the vertex colour (the material of the city cells)."""
    positions, uvs, triangles, slots, colours, offset = [], [], [], [], [], 0
    slot_names = ["Photo"]
    parts = [(face, place, density, atlas) for face, place in zip(faces, placements)]
    if extra:
        parts += [(face, place, extra[2], extra[3]) for face, place in zip(extra[0], extra[1])]
    for face, (px, py, _, _), density, atlas in parts:
        if face["gid"] in LEFT_OUT:
            continue
        rings = face["rings"]
        coords = np.vstack(rings)
        wall = face["kind"] == "WallSurface"
        slot_name = "Wall_" + material_of.get(face["gid"], "plaster").capitalize() if wall else "Photo"
        colour = (face.get("colour") or colour_of.get(face["gid"], (0.6, 0.6, 0.6))) if wall else (1.0, 1.0, 1.0)
        if not wall and face["gid"] in FRESH:
            slot_name, colour = "Roof", FRESH[face["gid"]]
        ground = ground_of.get(face["gid"])
        if wall and face["gid"] in BRIDGES:
            # a railway viaduct: painted steel girders over the street, stone masonry below
            ground = BRIDGES[face["gid"]]
            girder = coords[:, 2].min() > ground + 3.5
            slot_name, colour = ("Wall_Panel", BRIDGE_STEEL) if girder else ("Wall_Stone", BRIDGE_STONE)
        canopy = face["gid"] in CANOPIES
        if canopy and wall:
            slot_name, colour = "Wall_Concrete", CANOPY_CONCRETE
        if slot_name not in slot_names:
            slot_names.append(slot_name)
        if canopy and not wall:
            # the soffit: the roof outline again at the underside, facing down
            soffit = [np.column_stack([ring[:, :2], np.full(len(ring), CANOPIES[face["gid"]])]) for ring in rings]
            under = np.vstack(soffit)
            if "Wall_Concrete" not in slot_names:
                slot_names.append("Wall_Concrete")
            for a, b, c in tessellate_polygon([[Vector(p) for p in ring] for ring in soffit]):
                normal_z = np.cross(under[b] - under[a], under[c] - under[a])[2]
                corners = (a, b, c) if normal_z <= 0.0 else (a, c, b)
                triangles.append(tuple(index + offset for index in corners))
                slots.append(slot_names.index("Wall_Concrete"))
                colours.extend([(*CANOPY_CONCRETE, 0.2)] * 3)
            positions.append(under)
            uvs.append(under[:, :2] / 3.0)
            offset += len(under)
        holes = face.get("holes", []) if wall else []
        if holes:
            rings = list(rings) + holes
            coords = np.vstack(rings)
        for a, b, c in tessellate_polygon([[Vector(p) for p in ring] for ring in rings]):
            face_normal = np.cross(coords[b] - coords[a], coords[c] - coords[a])
            corners = (a, b, c) if face_normal @ face["normal"] >= 0.0 else (a, c, b)
            triangles.append(tuple(index + offset for index in corners))
            slots.append(slot_names.index(slot_name))
            for index in corners:
                height = 1.0 if ground is None or not wall else float(np.clip((coords[index][2] - ground) / 25.5, 0.0, 1.0))
                colours.append((*colour, height))
        u = (px + (coords @ face["u_axis"] - face["low"][0]) * density) / atlas
        v = (py + (coords @ face["v_axis"] - face["low"][1]) * density) / atlas
        positions.append(coords)
        uvs.append(np.column_stack([u, v]))
        offset += len(coords)
        for quad in (face.get("reveals", []) if wall else []):
            # the inner faces of an opening, facing into it
            triangles.append((offset, offset + 1, offset + 2))
            triangles.append((offset, offset + 2, offset + 3))
            slots.extend([slot_names.index(slot_name)] * 2)
            for k in (0, 1, 2, 0, 2, 3):
                height = 1.0 if ground is None else float(np.clip((quad[k][2] - ground) / 25.5, 0.0, 1.0))
                colours.append((*colour, height))
            positions.append(quad)
            uvs.append(np.column_stack([(px + (quad @ face["u_axis"] - face["low"][0]) * density) / atlas,
                                        (py + (quad @ face["v_axis"] - face["low"][1]) * density) / atlas]))
            offset += 4

    if not positions:
        positions, uvs, triangles = [np.zeros((3, 3))], [np.zeros((3, 2))], []
    positions, uvs, triangles = np.vstack(positions), np.vstack(uvs), np.asarray(triangles, dtype=np.int32).reshape(-1, 3)

    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(positions))
    mesh.vertices.foreach_set("co", positions.astype(np.float32).ravel())
    mesh.loops.add(triangles.size)
    mesh.loops.foreach_set("vertex_index", triangles.ravel())
    mesh.polygons.add(len(triangles))
    mesh.polygons.foreach_set("loop_start", np.arange(0, triangles.size, 3, dtype=np.int32))
    mesh.polygons.foreach_set("loop_total", np.full(len(triangles), 3, dtype=np.int32))
    layer = mesh.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv", uvs.astype(np.float32)[triangles.ravel()].ravel())
    for slot_name in slot_names:
        mesh.materials.append(linear_colour(slot_name, material_cache))
    mesh.update()
    mesh.polygons.foreach_set("material_index", np.asarray(slots, dtype=np.int32))
    # sRGB values in the file; the wall materials turn them back into linear colour
    attribute = mesh.color_attributes.new(name="Col", type="BYTE_COLOR", domain="CORNER")
    attribute.data.foreach_set("color_srgb", np.asarray(colours, dtype=np.float32).ravel())
    mesh.color_attributes.render_color_index = 0
    mesh.color_attributes.active_color_index = 0
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.fbx(
        filepath=os.path.join(BUILD_DIR, name + ".fbx"), use_selection=True, object_types={"MESH"},
        mesh_smooth_type="FACE", apply_unit_scale=True, apply_scale_options="FBX_SCALE_NONE",
        axis_forward="-Z", axis_up="Y", bake_space_transform=False, path_mode="STRIP", colors_type="SRGB")
    bpy.data.objects.remove(obj)
    bpy.data.meshes.remove(mesh)
    return slot_names


# --------------------------------------------------------------------------- main

def clean(value):
    """numpy -> plain JSON with sensible rounding."""
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items() if not key.startswith("_")}
    if isinstance(value, (list, tuple)):
        return [clean(item) for item in value]
    if isinstance(value, np.ndarray):
        return [clean(item) for item in value.tolist()]
    if isinstance(value, (float, np.floating)):
        return round(float(value), 3)
    if isinstance(value, (np.integer,)):
        return int(value)
    return value


def apply_landmarks(buildings):
    """Recipes for buildings studied in reference photos: their material and colours, the kind of window, which
    details they do not have. Every recipe names its sources. Returns how many buildings were changed."""
    if not os.path.isfile(LANDMARK_FILE):
        return 0
    with open(LANDMARK_FILE, encoding="utf-8") as handle:
        recipes = json.load(handle).get("buildings", {})
    count = 0
    for building in buildings:
        recipe = recipes.get(building["id"])
        if not recipe:
            continue
        count += 1
        if "wall" in recipe:
            building["wall"].update(recipe["wall"])
            building["_albedo"] = np.array(building["wall"]["colour"])
            building["_colour_source"] = "reference photos"
        for name, colour in recipe.get("colours", {}).items():
            building.setdefault("colours", {})[name] = np.array(colour)
        if "base" not in recipe:
            # the rusticated ground floor follows the stone colour of the recipe, or else its wall
            stone = np.array(recipe.get("colours", {}).get("trim", recipe.get("wall", {}).get("colour", building["colours"].get("trim", [0.5, 0.5, 0.5]))))
            building["colours"]["base"] = stone * 0.92
            building["colours"]["base_joint"] = stone * 0.62
        remove = set(recipe.get("remove", []))
        window = recipe.get("window")
        # the heights of the window rows on the best measured wall, for walls the measurement left blank
        band_rows = []
        if recipe.get("fill_bands"):
            for facade in building.get("facades", building.get("_facades", [])):
                for rule in facade["rules"]:
                    if rule["component"] in WINDOW_PARTS and len(rule.get("rows", [])) > len(band_rows):
                        band_rows = [facade["origin"][2] + r for r in rule["rows"]]
        # "street_columns": the window columns of the main street front as fractions of its length (measured on the
        # flight-photo review sheets or street imagery), where the rules space them evenly but the house groups them;
        # "street_window": their size [w, h]
        street_columns = recipe.get("street_columns")
        all_facades = building.get("facades", building.get("_facades", []))
        street_fronts = [f for f in all_facades if f.get("street")]
        main_front = max(street_fronts, key=lambda f: f.get("length", 0.0)) if street_fronts else None
        for facade in all_facades:
            facade.pop("colour", None)            # one colour for the whole house, as in the photos
            rules = []
            for rule in facade["rules"]:
                if rule["component"] in remove:
                    continue
                if street_columns and facade is main_front and rule["component"] in WINDOW_PARTS and "columns" in rule:
                    rule = dict(rule)
                    rule["columns"] = [round(float(c) * facade["length"], 3) for c in street_columns]
                    rule["skip"] = []
                    if recipe.get("street_window"):
                        rule["size"] = list(recipe["street_window"])
                if window and rule["component"] in WINDOW_PARTS:
                    rule = dict(rule)
                    rule["component"] = window["component"]
                    if "size" in window:
                        # never wider than the facet (the 0.78 m facets of a curved front)
                        rule["size"] = [min(window["size"][0], max(0.4, facade.get("length", 9.0) - 0.12)), window["size"][1]]
                    every = window.get("every", 1)
                    if every > 1 and "columns" in rule:
                        keep = list(range(0, len(rule["columns"]), every))
                        rule["skip"] = [[keep.index(i), j] for i, j in rule.get("skip", []) if i in keep]
                        rule["columns"] = [rule["columns"][i] for i in keep]
                    if window.get("ribbon") and len(rule.get("columns", [])) >= 2:
                        # continuous window bands from the first column to the last, panes edge to edge
                        half = rule["size"][0] / 2
                        left, right = min(rule["columns"]) - half, max(rule["columns"]) + half
                        panes = max(2, int(round((right - left) / window.get("pane", 1.5))))
                        pitch = (right - left) / panes
                        rule["columns"] = [round(left + pitch * (k + 0.5), 3) for k in range(panes)]
                        rule["size"] = [round(pitch, 3), rule["size"][1]]
                        rule["skip"] = []
                    if window.get("rows") == "single" and rule.get("rows"):
                        # one tall row, its sill at the given height above the wall's foot
                        # (the walls of the city model reach below the street, so measured from the street)
                        foot = max(0.0, building.get("ground", facade["origin"][2]) - facade["origin"][2])
                        rule["rows"] = [round(foot + window.get("sill", 2.5), 3)]
                        rule["skip"] = [[i, 0] for i, j in rule.get("skip", []) if j == 0]
                if rule.get("rows"):
                    rules.append(rule)
            if band_rows and window and facade.get("length", 0.0) >= 3.0 and facade.get("height", 0.0) >= 15.0                     and facade["origin"][2] < building.get("ground", facade["origin"][2]) + 3.0                     and not any(r["component"] in WINDOW_PARTS for r in rules):
                # (only walls that stand on the ground: the upper pieces of the city model overlap each other)
                # a wall of the tower the measurement found blank: the same window bands as on the others
                rows = [round(z - facade["origin"][2], 3) for z in band_rows if 1.0 < z - facade["origin"][2] < facade["height"] - 2.0]
                if rows:
                    left, right = 0.3, facade["length"] - 0.3
                    panes = max(2, int(round((right - left) / window.get("pane", 1.5))))
                    pitch = (right - left) / panes
                    rules.append({"component": window["component"], "columns": [round(left + pitch * (k + 0.5), 3) for k in range(panes)],
                                  "rows": rows, "size": [round(pitch, 3), window.get("size", [1.5, 1.45])[1]], "skip": []})
            if window and window.get("rows") == "single":
                # the rows were merged: keep one rule per kind
                seen, merged = set(), []
                for rule in rules:
                    key = (rule["component"], tuple(rule.get("columns", [])), tuple(rule["rows"]))
                    if key not in seen:
                        seen.add(key)
                        merged.append(rule)
                rules = merged
            if recipe.get("shutters") and facade.get("length", 0.0) >= MIN_WALL[0] and not any(r["component"] == "shutters" for r in rules):
                # folding shutters beside every window above the shops, as seen in the photos
                for grid in [r for r in rules if r["component"] in ("window_classic", "window_plain") and r.get("columns")]:
                    street = building.get("ground", facade["origin"][2]) - facade["origin"][2]
                    keep = [j for j, v in enumerate(grid["rows"]) if v - street > 3.0]
                    if keep:
                        rules.append({"component": "shutters", "columns": list(grid["columns"]),
                                      "rows": [grid["rows"][j] for j in keep], "size": list(grid["size"]),
                                      "skip": [[i, keep.index(j)] for i, j in grid.get("skip", []) if j in keep]})
            tower = recipe.get("tower")
            if tower and facade.get("height", 0.0) >= tower.get("min_height", 25.0) and facade.get("length", 0.0) >= 2.5:
                # a church tower: the belfry openings near the top, a clock face above them
                width, tall = tower.get("size", [1.2, 2.8])
                openings = 2 if facade["length"] >= tower.get("pair_from", 5.5) else 1
                pitch = facade["length"] / openings
                columns = [round(pitch * (k + 0.5), 3) for k in range(openings)]
                row = facade["height"] - tower.get("below_top", 7.0)
                if "sill" in tower:
                    # the same height on every face of the tower, measured from the street
                    row = max(0.0, building.get("ground", facade["origin"][2]) - facade["origin"][2]) + tower["sill"]
                rules.append({"component": "window_arched", "columns": columns, "rows": [round(row, 3)],
                              "size": [width, tall], "skip": []})
                if tower.get("clock") and row + tall + 0.7 + 1.9 <= facade["height"]:
                    rules.append({"component": "oculus", "columns": [round(facade["length"] / 2, 3)],
                                  "rows": [round(row + tall + 0.7, 3)], "size": [1.7, 1.7], "skip": []})
            stripes = recipe.get("stripes")
            if stripes and facade.get("length", 0.0) >= MIN_WALL[0]:
                # bands of a second brick colour over each row of windows (the red courses in yellow brick)
                heads = sorted({round(min(rr + r["size"][1] + 0.08, facade["height"] - 0.5), 3)
                                for r in rules if r["component"] in WINDOW_PARTS for rr in r.get("rows", [])})
                if heads:
                    rules.append({"component": "stripe", "span": [0.0, round(facade["length"], 3)], "rows": heads,
                                  "size": [1.0, stripes.get("height", 0.32)]})
            ground = recipe.get("ground")
            if ground and facade.get("length", 0.0) >= 3.0:
                # tall ground-floor windows on the axes of the windows above (shop and gallery windows of a
                # converted factory, as in the photos), where the measurement found the ground floor blank
                foot = max(0.0, building.get("ground", facade["origin"][2]) - facade["origin"][2])
                grid = next((r for r in rules if r["component"] in WINDOW_PARTS and r.get("columns")), None)
                if grid and min(grid["rows"]) - foot > ground.get("sill", 0.9) + ground["size"][1] + 0.3:
                    rules.append({"component": ground.get("component", "window_arched"), "columns": list(grid["columns"]),
                                  "rows": [round(foot + ground.get("sill", 0.9), 3)], "size": list(ground["size"]), "skip": []})
            quoins = recipe.get("quoins")
            if quoins and facade.get("length", 0.0) >= 2.0 and facade.get("height", 0.0) >= quoins.get("min_height", 0.0):
                # smooth light sandstone at both corners of every wall, from the street to the eaves
                foot = max(0.0, building.get("ground", facade["origin"][2]) - facade["origin"][2])
                w = min(quoins.get("width", 0.7), facade["length"] / 4)
                up = round(facade["height"] - foot - 0.05, 3)
                if up > 1.0:
                    strips = [(0.0, w), (facade["length"] - w, facade["length"])]
                    every = quoins.get("between", 0)
                    grid = next((r for r in rules if r["component"] in WINDOW_PARTS and len(r.get("columns", [])) >= 2), None)
                    if every and grid:
                        # pilasters between the bays as well, after every few windows
                        cols = sorted(grid["columns"])
                        for k in range(every - 1, len(cols) - 1, every):
                            mid = (cols[k] + cols[k + 1]) / 2
                            strips.append((mid - w * 0.4, mid + w * 0.4))
                    for a, b in strips:
                        rules.append({"component": "quoin", "span": [round(a, 3), round(b, 3)], "rows": [round(foot, 3)],
                                      "size": [1.0, up]})
            if recipe.get("balconies") == "middle" and facade.get("street"):
                # one stack of balconies on the middle axis, from the first floor up (as seen in the photos)
                rules = [r for r in rules if r["component"] != "balcony"]
                grid = next((r for r in rules if r["component"] in WINDOW_PARTS and len(r.get("columns", [])) >= 3), None)
                if grid:
                    middle = grid["columns"][len(grid["columns"]) // 2]
                    floors = sorted(grid["rows"])[1:]
                    spacing = float(np.median(np.diff(grid["columns"])))
                    if floors:
                        rules.append({"component": "balcony", "columns": [middle], "rows": [v - 0.95 for v in floors],
                                      "size": [min(grid["size"][0] + 1.0, spacing * 0.95), 1.05], "skip": []})
            base = recipe.get("base")
            if base and facade.get("street") and facade.get("length", 0.0) >= 2.0:
                # the ground floor clad up to the given height above the street: the street level is where the
                # measured shop fronts and doors stand, else the building's ground
                feet = [min(r["rows"]) - 0.02 for r in rules if r["component"] in ("shopfront", "door") and r.get("rows")]
                street = min(feet) if feet else max(0.0, building.get("ground", facade["origin"][2]) - facade["origin"][2])
                rules.insert(0, {"component": "plinth", "span": [0.0, round(facade["length"], 3)],
                                 "rows": [round(street - 0.3, 3)], "size": [1.0, base["height"] + 0.3]})
            facade["rules"] = rules
        if recipe.get("stripes"):
            building.setdefault("colours", {})["stripe"] = np.array(recipe["stripes"]["colour"])
        if recipe.get("quoins"):
            building.setdefault("colours", {})["quoin"] = np.array(recipe["quoins"]["colour"])
        if recipe.get("base"):
            colour = np.array(recipe["base"]["colour"])
            building.setdefault("colours", {})["base"] = colour
            building["colours"]["base_joint"] = colour * 0.6
        for key in ("style", "use"):
            if key in recipe:
                building[key] = recipe[key]
        building["reference"] = recipe.get("sources", [])
    return count


# Windows, doors and shop fronts sit in openings cut through the shell, with reveals this deep; the parts' frames
# and glass sit behind the face of the wall (Tools/build-facade-kit.py, REVEAL). Arched windows, round windows
# and curtain walls stay on the face.
OPENING_PARTS = ("window_classic", "window_plain", "window_deep", "shopfront", "door")
OPENING_DEPTH = 0.18


def cut_openings(walls_of):
    """Holes in the wall faces for every placed window, door and shop front, and the four reveal faces of each.
    A placement that cannot get its hole (outside the polygon, overlapping another) is skipped instead, since its
    glass would sit hidden inside the wall. Returns (openings, skipped)."""
    made = skipped = 0
    for walls in walls_of.values():
        for wall in walls:
            facade = getattr(wall, "facade", None)
            if facade is None:
                continue
            rects = []
            for rule in facade["rules"]:
                if rule["component"] not in OPENING_PARTS or "columns" not in rule:
                    continue
                width, height = rule["size"]
                skip = {(int(i), int(j)) for i, j in rule.get("skip", [])}
                for i, u in enumerate(rule["columns"]):
                    for j, v in enumerate(rule["rows"]):
                        if (i, j) in skip:
                            continue
                        r = (u - width / 2 + 0.01, v, u + width / 2 - 0.01, v + height)
                        # the panes of a window band stand 2 cm apart (each is 1 cm narrower on both sides); a wider
                        # margin dropped every other pane, and the band showed as single windows (Limmatplatz 3)
                        clash = any(r[0] < q[2] + 0.015 and q[0] < r[2] + 0.015 and r[1] < q[3] + 0.015 and q[1] < r[3] + 0.015
                                    for q in rects)
                        if clash or not wall.holds(*r):
                            rule.setdefault("skip", []).append([i, j])
                            skipped += 1
                            continue
                        rects.append(r)
            if not rects:
                continue
            # a stone or rendered ground floor (plinth) must not cover the openings: it is split around them
            split = []
            for rule in facade["rules"]:
                if rule["component"] != "plinth":
                    split.append(rule)
                    continue
                low, high = rule["rows"][0], rule["rows"][0] + rule["size"][1]
                cuts = sorted((r[0], r[2], r[3]) for r in rects if r[1] < high and r[3] > low)
                u = rule["span"][0]
                for u0, u1, top in cuts + [(rule["span"][1], rule["span"][1], high)]:
                    if u0 - u > 0.02:
                        split.append({"component": "plinth", "span": [round(u, 3), round(u0, 3)], "rows": [low],
                                      "size": [1.0, rule["size"][1]]})
                    if u1 > u0 and high - top > 0.08:
                        split.append({"component": "plinth", "span": [round(u0, 3), round(u1, 3)], "rows": [round(top, 3)],
                                      "size": [1.0, round(high - top, 3)]})
                    u = max(u, u1)
            facade["rules"] = split
            u_axis, v_axis = np.asarray(wall.u_axis, dtype=float), np.asarray(wall.v_axis, dtype=float)
            inward = -np.asarray(wall.normal, dtype=float) * OPENING_DEPTH
            holes, reveals = [], []
            for u0, v0, u1, v1 in rects:
                corners = [wall.origin + u_axis * u + v_axis * v for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))]
                holes.append(np.array(corners))
                middle = np.mean(corners, axis=0)
                for a, b in zip(corners, corners[1:] + corners[:1]):
                    quad = np.array([a, b, b + inward, a + inward])
                    # wind it so that it faces into the opening
                    if np.cross(quad[1] - quad[0], quad[2] - quad[0]) @ (middle - (a + b) / 2) < 0:
                        quad = quad[[0, 3, 2, 1]]
                    reveals.append(quad)
            wall.face["holes"] = holes
            wall.face["reveals"] = reveals
            made += len(rects)
    return made, skipped


def merge_overrides(buildings):
    """Corrections by hand: {"buildings": {"<id>": {... any building field ..., "facades": {"<index>": {...}}}}}."""
    if not os.path.isfile(OVERRIDE_FILE):
        return 0
    with open(OVERRIDE_FILE, encoding="utf-8") as handle:
        overrides = json.load(handle).get("buildings", {})
    count = 0
    for building in buildings:
        change = overrides.get(building["id"]) or overrides.get(str(building.get("egid")))
        if not change:
            continue
        count += 1
        for key, value in change.items():
            if key == "facades":
                for index, facade_change in value.items():
                    if int(index) < len(building["facades"]):
                        building["facades"][int(index)].update(facade_change)
            elif isinstance(value, dict) and isinstance(building.get(key), dict):
                building[key].update(value)
            else:
                building[key] = value
    return count


def main():
    started = time.time()
    with open(os.path.join(BUILD_DIR, "city.json"), encoding="utf-8") as handle:
        city = json.load(handle)
    ln02_to_local = city["frame"]["ln02_to_local"]
    # The atlas layout is only reproducible bit for bit with the heights the bake used, so the buildings are
    # loaded with that offset and moved to the measured one afterwards.
    baked_datum = city["frame"].get("building_datum", ln02_to_local)
    lift = ln02_to_local - baked_datum
    baked = {m["name"]: m for m in city["meshes"] if m["kind"] == "buildings"}
    terrain = Terrain.load(os.path.join(BUILD_DIR, "ground.npz"))
    lon, lat = zip(*load_route_wgs84())
    east, north, _ = lv95.wgs84_to_lv95(np.array(lon), np.array(lat))
    track = lod2.dense_track(np.column_stack([east - E0, north - N0]))
    buildings = lod2.load_buildings(CITY_DIR, np.column_stack([track, np.zeros(len(track))]), baked_datum, BUILDING_RANGE)
    groups = lod2.group_buildings(buildings)
    layouts = {}
    for key, members in sorted(groups.items()):
        faces, placements, density, atlas = lod2.layout_group(members)
        if faces:
            layouts[lod2.group_name(key)] = (faces, placements, density, atlas)
    for _, polygons, _ in buildings.values():      # the faces share these arrays
        for _, rings in polygons:
            for ring in rings:
                ring[:, 2] += lift
    for faces, _, _, _ in layouts.values():
        for face in faces:
            face["low"] = face["low"] + np.array([0.0, lift * face["v_axis"][2]])
    register_features = load_features(CITY_DIR, "gwr_stzh_gebaeude")
    register = {f["properties"]["egid"]: f["properties"] for f in register_features}

    # The roof model is older than the survey (fresh_buildings.py). The photo atlases were baked with the model's
    # buildings, so the layouts above stay as they are: a demolished house only loses its walls, its description
    # and its place in the shell; a building the model lacks is laid out apart and joins the shell of its group.
    found, gone, _ = fresh_buildings.find(load_features(CITY_DIR, fresh_buildings.ROOFS),
                                          load_features(CITY_DIR, fresh_buildings.SURVEY), register_features)
    gone = sorted(gid for gid in gone if gid in buildings)
    for gid in gone:
        del buildings[gid]
        LEFT_OUT.add(gid)
    from build_cell import PLASTER, PLASTER_UNKNOWN, ROOF_FLAT, pick       # the colours the city cells give such blocks
    squares = {name: (np.array(key) + 0.5) * lod2.GROUP for key in groups for name in [lod2.group_name(key)] if name in layouts}
    fresh_members, added = {}, []
    for item in found:
        local = fresh_buildings.local_polygons(item)
        points = np.vstack([ring for rings in local for ring in rings])
        centre = (points.min(axis=0) + points.max(axis=0)) / 2
        if np.linalg.norm(track[::3] - centre, axis=1).min() > BUILDING_RANGE or not squares:
            continue
        polygons, base = fresh_buildings.block_polygons(local, terrain.sample, item["height"])
        if not polygons:
            continue
        gid = item["id"]
        properties = fresh_buildings.properties_of(item)
        palette = next((colours for before, colours in PLASTER if item["year"] and item["year"] < before), PLASTER_UNKNOWN)
        plaster = to_linear(pick(palette, gid))
        properties["plaster"] = plaster * min(1.0, 0.66 / float(luminance(plaster)))     # no brighter than the lightest measured houses
        FRESH[gid] = tuple(float(v) for v in pick(ROOF_FLAT, gid, "roof"))
        buildings[gid] = (centre, polygons, properties)
        name = lod2.group_name((int(centre[0] // lod2.GROUP), int(centre[1] // lod2.GROUP)))
        if name not in squares:            # no baked group there: the nearest one takes it (a shell needs its roof photo)
            name = min(squares, key=lambda other: float(np.linalg.norm(squares[other] - centre)))
        fresh_members.setdefault(name, []).append((gid, polygons))
        added.append(gid)
        log(f"fresh {gid} ({item['kind']}, {item['area']:.0f} m2, built {item['year']}): {item['height']:.1f} m from "
            f"{item['height_from']}, ground {base['low']:.1f}..{base['ground']:.1f}, roof at {base['top']:.1f}, in {name}")
    fresh_layouts = {name: lod2.layout_group(members) for name, members in fresh_members.items()}
    log(f"roof model against the survey: {len(gone)} demolished buildings left out, {len(added)} survey buildings "
        f"without a roof in the model added as blocks")

    surroundings = Surroundings(buildings)
    log(f"{len(buildings)} buildings in {len(groups)} groups, {len(register)} register entries, {time.time() - started:.0f} s")
    if os.path.isdir(SHEET_DIR):
        for name in os.listdir(SHEET_DIR):
            os.remove(os.path.join(SHEET_DIR, name))
    os.makedirs(SHEET_DIR, exist_ok=True)

    # 1. read every wall
    walls_of = {}
    samples = []
    for count, (name, (faces, placements, density, atlas)) in enumerate(sorted(layouts.items()), 1):
        path = os.path.join(BUILD_DIR, name + ".jpg")
        stats = baked.get(name)
        pixels = None
        if os.path.isfile(path) and stats and stats["faces"] == len(faces) and abs(stats["pixels_per_metre"] - round(density, 1)) < 0.06:
            pixels = load_image(path)
            if pixels.shape[0] != atlas:
                pixels = None
        if pixels is None:
            log(f"{name}: no matching photo atlas, its walls follow the rules")
        extra = fresh_layouts.get(name, ([], [], density, atlas))
        for face, place, wall_density, wall_pixels in (
                [(face, place, density, pixels) for face, place in zip(faces, placements)]
                + [(face, place, extra[2], None) for face, place in zip(extra[0], extra[1])]):
            if face["kind"] != "WallSurface" or face["gid"] not in buildings:      # not the demolished ones
                continue
            wall = Wall(face, place, wall_density, wall_pixels)
            foot = wall.origin + wall.u_axis * wall.width / 2 + wall.normal * 0.5
            wall.ground = float(terrain.sample(foot[0], foot[1]))
            if (wall_pixels is not None and wall.vertical and wall.width >= MIN_WALL[0] and wall.height >= MIN_WALL[1]
                    and wall.measure(wall.ground)):
                samples.append((math.atan2(wall.normal[1], wall.normal[0]), wall.raw_colour, float(wall.valid.sum())))
            else:
                # kept for the check sheets only where the wall can carry windows
                wall.image = wall.image if wall_pixels is not None and wall.vertical and wall.width >= NARROW_WALL else None
            walls_of.setdefault(face["gid"], []).append(wall)
        if count % 20 == 0 or count == len(layouts):
            log(f"walls read: {count}/{len(layouts)} groups, {time.time() - started:.0f} s")

    # 2. the light of the flight day
    light = fit_light(samples)
    if light:
        scale = 1.0
        lums = np.array([luminance(s[1] / (light[1] + light[2] * max(0.0, math.cos(s[0] - light[0])))) for s in samples])
        weights = np.array([s[2] for s in samples])
        order = np.argsort(lums)
        median = lums[order[int(np.searchsorted(np.cumsum(weights[order]) / weights.sum(), 0.5))]]
        scale = 0.36 / median      # a typical painted facade reflects a good third of the light
        light = (light[0], light[1] / scale, light[2] / scale)
        log(f"flight-day light: sun from {math.degrees(light[0]) % 360:.0f} deg (maths angle, east = 0), "
            f"sunlit walls {float(luminance(light[1] + light[2]) / luminance(light[1])):.1f} x brighter than shaded ones, "
            f"shade tint {np.round(light[1] / luminance(light[1]), 2).tolist()}")
    else:
        log("flight-day light: no fit, colours are used as photographed")

    # 3. describe
    described, sheets = [], []
    totals = {"walls": 0, "measured_floors": 0, "measured_walls": 0, "windows": 0, "mapped": 0, "mapped_floors_used": 0,
              "mapped_colour_used": 0, "colour_checked": 0, "colour_agrees": 0, "shadow_lifted": 0}
    mapped = OsmBuildings()
    disagree = 0
    filled_fronts = 0
    for gid, (centre, polygons, properties) in buildings.items():
        description, statistics = describe_building(
            gid, walls_of.get(gid, []), properties, register.get(properties.get("egid")), mapped, terrain,
            surroundings, track, light, sheets)
        filled_fronts += fill_blank_fronts(description)
        described.append(description)
        disagree += 1 if description.get("records_disagree") else 0
        for key in totals:
            totals[key] += statistics.get(key, 0)
    log(f"blank street fronts given the windows of the house's best measured wall: {filled_fronts}")
    log(f"shadowed plaster lifted to a plaster's brightness on {totals['shadow_lifted']} buildings")
    log(f"OpenStreetMap: {len(mapped.items)} tagged outlines, {totals['mapped']} of our buildings found in them; floor count "
        f"taken from the map for {totals['mapped_floors_used']}, register and map contradict each other on {disagree}; "
        f"colour taken from the map for {totals['mapped_colour_used']}, compared with the measurement for "
        f"{totals['colour_checked']} ({totals['colour_agrees']} agree)")

    # houses the flight did not show take the colour of the nearest house that it did
    known = [(buildings[d["id"]][0], d["_albedo"]) for d in described if d["_albedo"] is not None and "model" not in d]
    for description in described:
        albedo = description["_albedo"]
        if albedo is None and known:
            centre = buildings[description["id"]][0]
            albedo = min(known, key=lambda item: float(np.linalg.norm(item[0] - centre)))[1]
        albedo = np.clip(albedo if albedo is not None else np.array([0.36, 0.34, 0.31]), 0.03, 0.80)
        if float(albedo.min()) > 0.70:
            # burnt out to white in the flight photos (all channels at the top): no plastered house here is paper
            # white. It takes one of the light paints of the quarter, chosen per house, on every wall.
            paints = [np.array(c) for c in ((0.70, 0.67, 0.59), (0.66, 0.65, 0.61), (0.72, 0.66, 0.52), (0.64, 0.62, 0.57),
                                            (0.70, 0.62, 0.50), (0.62, 0.63, 0.62))]
            albedo = paints[pick_of(description["id"] + "white", len(paints))]
            for facade in description.get("_facades", []):
                facade.pop("colour", None)
            for wall in walls_of.get(description["id"], []):
                wall.colour = None
        if description.get("style") == "none":
            albedo = albedo * 0.25 + float(luminance(albedo)) * 0.75     # bare concrete has next to no colour
        description["_albedo"] = albedo
        if "wall" in description:
            description["wall"]["colour"] = albedo
        else:
            description["wall"] = {"material": "plaster", "colour": albedo, "source": description["_colour_source"]}
        description["facades"] = description.pop("_facades")

    studied = apply_landmarks(described)
    log(f"{studied} buildings follow a recipe from reference photos ({os.path.basename(LANDMARK_FILE)})")
    openings, dropped = cut_openings(walls_of)
    log(f"{openings} openings cut into the shells for windows, doors and shop fronts ({dropped} places without room left out)")
    out_buildings = [clean(d) for d in described]
    for source, target in zip(described, out_buildings):
        target["wall"]["colour"] = [round(float(v), 3) for v in source["_albedo"]]
    overridden = merge_overrides(out_buildings)
    with_facades = [b for b in out_buildings if b["facades"]]
    document = {
        "version": 1,
        "about": "Facades as rules for Unreal, extracted by Tools/zurich/build_facades.py. Lengths in metres. "
                 "A facade has an origin (east, north, height in the route's local frame), a direction along the "
                 "wall and an outward normal. A rule places its component at every column (distance of the centre "
                 "along the wall) and row (height of the bottom edge above the origin) at the given size, except "
                 "the skipped [column, row] cells; a rule with a span runs from span[0] to span[1] instead. "
                 "Colours are linear surface colours.",
        "sources": "Stadt Zuerich (CC0): 3D-Mesh 2025, Bauten - Dachmodell (LoD2), Gebaeude- und Wohnungsregister, Amtliche Vermessung",
        "frame": {"e0": E0, "n0": N0, "z0": Z0},
        "components": COMPONENTS,
        "materials": MATERIALS,
        # fresh_buildings.py: survey buildings the roof model lacks, built here as blocks ("added", whether they
        # carry facades or not), and buildings of the model left out as demolished. The city cells leave both alone.
        "fresh": {"added": sorted(added), "dropped": gone},
        "buildings": with_facades,
    }
    import facade_clip
    log(f"{facade_clip.clip_rows(with_facades)} window rows over their wall's top dropped (facade_clip.py)")
    shells = glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "RawData", "zurich", "build", "CB_*.fbx"))
    log(f"{facade_clip.clip_unbacked(with_facades, facade_clip.shell_voxels(shells))} parts with no shell wall behind them left out")
    with open(OUT_FILE, "w", encoding="utf-8") as handle:
        json.dump(document, handle, separators=(",", ":"))
    styles = {}
    for building in with_facades:
        styles[building["style"]] = styles.get(building["style"], 0) + 1
    materials = {}
    for building in out_buildings:
        materials[building["wall"]["material"]] = materials.get(building["wall"]["material"], 0) + 1
    log(f"described {len(with_facades)} buildings with {totals['walls']} walls: floors measured on "
        f"{totals['measured_floors']}, columns measured on {totals['measured_walls']} walls, "
        f"{totals['windows']} window and door places, {overridden} overrides")
    log(f"styles {styles}, wall materials {materials}, file {os.path.getsize(OUT_FILE) / 1e6:.1f} MB")

    # 4. check sheets for the walls along the track
    sheets.sort(key=lambda item: item[1].track_distance)
    for index, (gid, wall, facade, description) in enumerate(sheets[:160]):
        draw_sheet(wall, facade, os.path.join(
            SHEET_DIR, f"{index:03d}_{description['style']}_{description.get('floor_source', 'x')}_{facade['source']}_{gid[-6:]}.png"))
    log(f"{min(len(sheets), 160)} check sheets in {SHEET_DIR}")
    # review sheets for chosen buildings (TRAMPILOT_REVIEW = a file with one gid per line, e.g. from qc_fronts.py):
    # the clean flight-photo wall on the left, the same with what the game builds on it on the right, enlarged
    review_list = os.environ.get("TRAMPILOT_REVIEW")
    if review_list and os.path.isfile(review_list):
        wanted = {line.strip() for line in open(review_list, encoding="utf-8") if line.strip()}
        review_dir = os.path.join(BUILD_DIR, "_review")
        os.makedirs(review_dir, exist_ok=True)
        best = {}
        for gid, wall, facade, description in sheets:
            if gid in wanted and (gid not in best or wall.width > best[gid][1].width):
                best[gid] = (gid, wall, facade, description)
        for gid, wall, facade, description in best.values():
            photo = np.array(wall.image, dtype=np.float32)
            photo[~wall.inside] *= 0.35
            overlay_path = os.path.join(review_dir, f"_{gid}.png")
            draw_sheet(wall, facade, overlay_path)
            overlay = load_image(overlay_path).astype(np.float32)
            os.remove(overlay_path)
            gap = np.ones((photo.shape[0], 6, 3), dtype=np.float32)
            pair = np.concatenate([photo, gap, overlay[:photo.shape[0], :photo.shape[1]]], axis=1)
            pair = np.repeat(np.repeat(pair, 3, axis=0), 3, axis=1)
            save_image(pair, os.path.join(review_dir, f"{gid}_{description.get('year')}_{facade['source']}.png"))
        log(f"{len(best)} of {len(wanted)} review sheets in {review_dir}")

    # 5. shells
    if not ANALYSIS_ONLY:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        colour_of = {d["id"]: tuple(float(v) for v in to_srgb(d["_albedo"])) for d in described}
        material_of = {b["id"]: b["wall"]["material"] for b in out_buildings}
        measured_colour = {d["id"]: [round(float(v), 3) for v in d["_albedo"]] for d in described}
        for building in out_buildings:
            gid = building["id"]
            colour_of[gid] = tuple(float(v) for v in to_srgb(np.array(building["wall"]["colour"])))
            if building["wall"]["colour"] != measured_colour[gid] or building.get("reference") is not None:
                continue    # a colour set by hand (overrides, reference photos) goes on every wall of the house
            for wall in walls_of.get(gid, []):
                if getattr(wall, "colour", None) is not None:
                    wall.face["colour"] = tuple(float(v) for v in to_srgb(np.clip(wall.colour, 0.03, 0.80)))
        ground_of = {b["id"]: b.get("ground") for b in out_buildings}
        shelters = []
        street_file = OUT_FILE.replace("Facades_", "Street_")
        if os.path.isfile(street_file):
            with open(street_file, encoding="utf-8-sig") as handle:
                shelters = [np.array(s[:2]) for s in json.load(handle).get("shelters", [])]
        for gid, (centre, _, properties) in buildings.items():
            if properties.get("art_txt") == "Unterstand" and any(np.linalg.norm(centre - s) < 14.0 for s in shelters):
                LEFT_OUT.add(gid)
            elif properties.get("art_txt") == "Unterstand":
                CANOPIES[gid] = min(float(np.min(rings[0][:, 2])) for _, rings in buildings[gid][1])
        log(f"{len(CANOPIES)} free-standing canopies get a soffit")
        log(f"{len(LEFT_OUT)} shelter blocks of the city model left out (the game draws the stop shelters)")
        # the viaduct is rebuilt by build_viaduct.py: the city model's own blocks along it go
        viaduct_file = os.path.join(BUILD_DIR, "viaduct.json")
        if os.path.isfile(viaduct_file):
            with open(viaduct_file, encoding="utf-8") as handle:
                viaduct = json.load(handle)
            line, reach = np.array(viaduct["line"]), viaduct["half_width"] + 1.2
            before = len(LEFT_OUT)
            for gid, (centre, _, _) in buildings.items():
                if np.hypot(line[:, 0] - centre[0], line[:, 1] - centre[1]).min() < reach:
                    LEFT_OUT.add(gid)
            log(f"{len(LEFT_OUT) - before} blocks of the city model along the viaduct left out (rebuilt by build_viaduct.py)")
        def inside(ring, x, y):
            """Even-odd test: is the point within the ring seen from above?"""
            x0, y0 = ring[:, 0], ring[:, 1]
            x1, y1 = np.roll(x0, -1), np.roll(y0, -1)
            crossing = ((y0 <= y) != (y1 <= y)) & (x < x0 + (y - y0) * (x1 - x0) / np.where(y1 == y0, 1e-9, y1 - y0))
            return bool(crossing.sum() % 2)

        decks = []
        for gid, (_, polygons, _) in buildings.items():
            # a roof surface that hangs over the track, well above the street: no house does that
            for kind, rings in polygons:
                ring = rings[0]
                if kind != "RoofSurface":
                    continue
                low, high = ring[:, :2].min(axis=0), ring[:, :2].max(axis=0)
                near = track[(track[:, 0] >= low[0]) & (track[:, 0] <= high[0]) & (track[:, 1] >= low[1]) & (track[:, 1] <= high[1])]
                over = [p for p in near if inside(ring, p[0], p[1])]
                street = float(terrain.sample(over[0][0], over[0][1])) if over else 0.0
                # the railway viaducts cross 5 to 9 m up; the concrete road bridge far higher stays as it is
                if over and 4.0 < ring[:, 2].min() - street < 10.0:
                    BRIDGES[gid] = street
                    decks.append(ring[:, :2])
                    break
        for gid, (centre, _, properties) in buildings.items():
            # their piers and abutments: stone
            if properties.get("art_txt") == "Pfeiler" and any(np.hypot(*(deck - centre).T).min() < 12.0 for deck in decks):
                BRIDGES[gid] = float(terrain.sample(centre[0], centre[1]))
        log(f"{len(BRIDGES)} objects span the track: steel girders on stone")
        material_cache = {}
        slots = {}
        for name, (faces, placements, density, atlas) in sorted(layouts.items()):
            slots[name] = export_shell(name, faces, placements, density, atlas, colour_of, material_of, ground_of,
                                       material_cache, fresh_layouts.get(name))
            if name in baked:
                baked[name]["slots"] = slots[name]
        with open(os.path.join(BUILD_DIR, "city.json"), "w", encoding="utf-8") as handle:
            json.dump(city, handle, indent=1)
        log(f"{len(slots)} building shells exported")
    log(f"done, {time.time() - started:.0f} s")


main()
