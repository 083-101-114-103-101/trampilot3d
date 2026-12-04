"""Makes the table of real wall and roof colours the city cells use, from what measure_colours.py read off the
3D mesh (RawData/zurich/colours/raw/<cell>.json), and compares it with other witnesses.

    python Tools/zurich/colour_table.py          (any Python with numpy; Blender's will do)

1. The light of the flight day, as build_facades.py takes it out of the route's walls: the photographed
   brightness of a wall by the direction it faces is ambient + sun * cos(angle to the sun) (fit_light, the same
   fit). The exposure is matched to the route build: the sunlit walls of the buildings both measured come out as
   bright as there. The roofs give the sun's height: the pitched roofs of the city by direction and pitch,
   fitted with ambient + sun * (normal . sun direction); the roofs are then divided by the light on their own
   slope, in the walls' scale.
2. One colour per building. Walls: from the walls the sun shone on wherever there are any, leaning to the
   brighter ones (cast shadow only ever darkens). The mesh's shade is 10-20 times darker than its sun and
   uneven, so a house seen in the shade only gets its colour through the typical shade (measured on the houses
   seen both ways), is kept within a plaster's brightness and counts for less; pale blue and mint there are sky
   light on a pale wall and become a warm off-white (as build_facades.py). Roofs: the directions after the
   light is taken out, again leaning to the better-lit.
3. A confidence per building and part, 0..1: how much surface was seen and how clearly one kind of surface
   stood out. build_cell.py keeps its palette where it is below MIN_CONFIDENCE.
   A roof the mesh did not show (the belt: the mesh ends at the city border) takes the orthophoto's colour,
   brought to the mesh roofs' exposure and tint, with a low confidence of its own.
4. Other witnesses: swisstopo's orthophoto over the same roofs (another flight, another camera), the colours the
   route build measured for its own buildings (build_facades.py, from baked atlases of the same mesh), and what
   mappers tagged in OpenStreetMap (building:colour, roof:colour). Strong disagreements are logged.

Output in RawData/zurich/colours/: index.json {"buildings": {id: {"wall": [r, g, b], "cw": confidence,
"roof": [r, g, b], "cr": confidence}}} (sRGB 0..1, as the cells' vertex colours), report.json (the light, the
counts, the agreement), disagree.json (the buildings where the witnesses contradict each other).
"""
import glob
import json
import math
import os
import sys
import xml.etree.ElementTree as ElementTree

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lv95  # noqa: E402
from frame import E0, N0  # noqa: E402
from osm_buildings import parse_colour  # noqa: E402

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
COLOUR_DIR = os.path.join(PROJECT, "RawData", "zurich", "colours")
RAW_DIR = os.path.join(COLOUR_DIR, "raw")
INDEX = os.path.join(COLOUR_DIR, "index.json")
OSM_FILE = os.path.join(PROJECT, "RawData", "osm", "section.osm")
FACADES = os.path.join(PROJECT, "Content", "Data", "Facades_*.json")

MIN_CONFIDENCE = 0.25
REGION = 1000.0                                   # the light is found per square of this size (m)
TYPICAL_WALL = 0.36                               # a typical painted facade reflects a good third of the light
WARM_WHITE = np.array([0.74, 0.69, 0.58])         # linear: the off-white of most plastered houses here
LIGHT_PAINTS = ((0.70, 0.67, 0.59), (0.66, 0.65, 0.61), (0.72, 0.66, 0.52), (0.64, 0.62, 0.57),
                (0.70, 0.62, 0.50), (0.62, 0.63, 0.62))
WALL_RANGE = (0.03, 0.80)
ROOF_RANGE = (0.02, 0.70)
HUE_AGREES = 0.22                                 # as build_facades.py compares a colour with a mapper's
HUE_CONTRADICTS = 0.40
BRIGHTNESS_CONTRADICTS = 4.0                      # after the exposures are matched
ORTHO_PIXELS = 80                                 # a roof the mesh did not show takes the orthophoto's colour from this many pixels (20 m2)
ORTHO_CONFIDENCE = 0.3


def log(message):
    print(f"colour-table: {message}", flush=True)


def luminance(rgb):
    return rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722


def hue_of(colour):
    """The colour at brightness 1, in display values: what "yellow" or "grey" says, without how light."""
    colour = np.asarray(colour, dtype=np.float64)
    return np.power(np.clip(colour / np.maximum(luminance(colour), 1e-3)[..., None], 0.0, 8.0), 1.0 / 2.2)


def pick_of(text, count):
    value = 2166136261
    for character in text.encode("utf-8"):
        value = ((value ^ character) * 16777619) & 0xFFFFFFFF
    return value % count


def weighted_median(values, weights):
    order = np.argsort(values)
    cumulative = np.cumsum(np.asarray(weights)[order]) / np.sum(weights)
    return float(np.asarray(values)[order][min(len(order) - 1, int(np.searchsorted(cumulative, 0.5)))])


# ---- the light of the flight day ------------------------------------------------------------------------------

def fit_light(azimuth, colour, weight):
    """build_facades.fit_light on arrays: (sun azimuth, ambient RGB, sun RGB) or None."""
    if len(azimuth) < 60:
        return None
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


def fit_roof_light(normal, colour, weight, sun_azimuth):
    """(sun elevation, ambient / sun on a roof) from the pitched roofs: their brightness by slope and direction is
    ambient + sun * max(0, normal . sun direction). The azimuth is the walls'; None when the roofs do not tell."""
    pitched = normal[:, 2] < 0.985
    if pitched.sum() < 200:
        return None
    normal, lum, weight = normal[pitched], luminance(colour[pitched]), weight[pitched]
    direction = ((np.arctan2(normal[:, 1], normal[:, 0]) % (2 * math.pi)) / (2 * math.pi) * 12).astype(int) % 12
    key = direction + 12 * (normal[:, 2] < 0.8)
    means, medians = [], []
    for k in range(24):
        member = key == k
        if member.sum() < 8:
            continue
        mean = (normal[member] * weight[member, None]).sum(axis=0)
        means.append(mean / np.linalg.norm(mean))
        order = np.argsort(lum[member])
        medians.append(float(np.median(lum[member][order[len(order) // 2:]])))
    if len(means) < 12:
        return None
    means, medians = np.array(means), np.array(medians)
    best = None
    for elevation in range(20, 76, 1):
        e = math.radians(elevation)
        towards = np.array([math.cos(sun_azimuth) * math.cos(e), math.sin(sun_azimuth) * math.cos(e), math.sin(e)])
        design = np.column_stack([np.ones(len(means)), np.maximum(0.0, means @ towards)])
        solution, *_ = np.linalg.lstsq(design, medians, rcond=None)
        error = float(((design @ solution - medians) ** 2).sum())
        if solution[1] > 0 and solution[0] > 0 and (best is None or error < best[0]):
            best = (error, e, float(solution[0] / solution[1]))
    if best is None:
        return None
    return best[1], best[2], math.sqrt(best[0] / len(means)) / float(np.mean(medians))


# ---- one colour per building ----------------------------------------------------------------------------------

def common_colour(values, shares):
    """One colour for surfaces with the same paint: those in cast shadow come out too dark, so lean to the
    brighter ones (build_facades.py)."""
    order = np.argsort(luminance(values))
    cumulative = np.cumsum(shares[order]) / shares.sum()
    pick = order[min(len(order) - 1, int(np.searchsorted(cumulative, 0.6)))]
    close = np.abs(luminance(values) - luminance(values[pick])) < 0.2 * luminance(values[pick]) + 0.01
    return (values[close] * shares[close, None]).sum(axis=0) / shares[close].sum()


def wall_parts(rows, light):
    """A building's wall directions [[deg, r, g, b, m2, share, green, h]] sorted into those the sun shone on and
    the rest: {"lit": (colour with the sun's light taken out, m2) or None, "shade": (colour as photographed, m2)
    or None, "share": how clearly one kind of surface stood out, "m2": all that was seen}.

    The mesh's textures are hard: a wall in the shade is 10-20 times darker than the same wall in the sun, and
    how dark depends on how much sky and sunlit street it sees. So the brightness of a house is read from sunlit
    walls wherever there are any. A wall that faces the sun but lies in the shadow of the house across the street
    is as dark as the shaded sides of its own house: it counts as lit only when it is clearly brighter than those
    (or, where no shaded side was seen, when it would not be darker than slate)."""
    rows = np.array(rows, dtype=np.float64)
    azimuth, raw, area, share = np.radians(rows[:, 0]), rows[:, 1:4], rows[:, 4], rows[:, 5]
    facing = np.cos(azimuth - light[0])
    lum = luminance(raw)
    away = facing < 0.0
    towards = facing > 0.15
    irradiance = light[1][None] + light[2][None] * np.maximum(0.0, facing)[:, None]
    if away.any():
        lit = towards & (lum > max(0.06, 2.5 * weighted_median(lum[away], area[away])))
    else:
        lit = towards & (lum / luminance(irradiance) > 0.15)
    parts = {"lit": None, "shade": None, "m2": float(area.sum()), "share": float(np.average(share, weights=area))}
    if area[lit].sum() >= 6.0:
        parts["lit"] = (common_colour(raw[lit] / irradiance[lit], area[lit]), float(area[lit].sum()))
    if area[~lit].sum() >= 6.0:
        parts["shade"] = (common_colour(raw[~lit], area[~lit]), float(area[~lit].sum()))
    return parts


def wall_colour(gid, parts, typical_tint, shade_light):
    """(linear albedo, confidence, notes) of a building from wall_parts. `typical_tint`: the tint of the typical
    wall (brightness 1); `shade_light`: RGB, what a wall in the shade shows of its colour (measured on the houses
    seen both ways)."""
    notes = []
    if parts["lit"] is not None:
        albedo = parts["lit"][0]
        confidence = min(1.0, parts["lit"][1] / 40.0)
    elif parts["shade"] is not None:
        # Seen in the shade only: the colour through the typical shade, kept within what plaster does, because
        # the shade of one street is two or three times that of another, and bluer or redder (sky, a sunlit
        # house across the street): the tint counts half, the typical wall's the other half.
        albedo = parts["shade"][0] / shade_light
        lum = float(luminance(albedo))
        albedo = 0.5 * albedo + 0.5 * typical_tint * lum
        albedo = albedo * (min(max(lum, 0.22), 0.66) / max(lum, 1e-3))
        notes.append("shade")
        confidence = 0.6 * min(1.0, parts["shade"][1] / 60.0)
    else:
        return None, 0.0, notes
    # Blue, cyan and mint in the measurement are sky light on a pale wall, not paint (build_facades.py: every one
    # compared with photos was cream or off-white). A light one becomes a warm off-white of its brightness; a
    # dark one (glass, dark cladding) keeps half of its tint.
    if albedo[2] > albedo[0] * 1.02 or albedo[1] > albedo[0] * 1.06:
        lum = float(luminance(albedo))
        warm = WARM_WHITE / float(luminance(WARM_WHITE)) * lum
        albedo = warm if lum >= 0.25 else 0.5 * albedo + 0.5 * np.full(3, lum)
        notes.append("warmed")
    albedo = np.clip(albedo, *WALL_RANGE)
    if float(albedo.min()) > 0.70:
        # burnt out to white in the photos: no plastered house here is paper white (build_facades.py)
        albedo = np.array(LIGHT_PAINTS[pick_of(gid + "white", len(LIGHT_PAINTS))])
        notes.append("white")
    return albedo, confidence * min(1.0, parts["share"] / 0.5), notes


def roof_colour(rows, roof_m2, model):
    """(linear albedo, confidence, share of pitched roof) from a building's roof directions
    [[nx, ny, nz, r, g, b, m2, share, green]] and the light on roofs there (roof_model)."""
    rows = np.array(rows, dtype=np.float64)
    # The plain median of a slope's samples, not the largest of three kinds as on walls: a roof has no windows
    # taking a third of it, and against the orthophoto the median is the steadier of the two.
    normal, raw, area, share = rows[:, 0:3], rows[:, 9:12], rows[:, 6], rows[:, 7]
    albedo = np.clip(common_colour(raw / roof_irradiance(normal, model), area), *ROOF_RANGE)
    seen = float(area.sum())
    confidence = (min(1.0, seen / max(10.0, 0.6 * roof_m2)) * min(1.0, seen / 20.0)
                  * min(1.0, float(np.average(share, weights=area)) / 0.5))
    return albedo, confidence, float(area[normal[:, 2] < 0.95].sum() / seen)


def roof_model(light, elevation, ratio, exposure=1.0):
    """The light on roofs: the sun's direction (the walls' azimuth, the roofs' elevation), sky light over
    sunlight on a roof, the tints of shade and sun as the walls show them, and the exposure."""
    azimuth, ambient, sun = light
    towards = np.array([math.cos(azimuth) * math.cos(elevation), math.sin(azimuth) * math.cos(elevation), math.sin(elevation)])
    return {"towards": towards, "sky": ambient / luminance(ambient) * ratio * exposure, "sun": sun / luminance(sun) * exposure}


def roof_irradiance(normal, model):
    """The light on roof slopes (n, 3), RGB."""
    return model["sky"][None] + model["sun"][None] * np.maximum(0.0, normal @ model["towards"])[:, None]


# ---- other witnesses ------------------------------------------------------------------------------------------

def osm_colours():
    """[(outline (n, 2) local, wall colour or None, roof colour or None, text)] of the mapped buildings with a colour."""
    if not os.path.isfile(OSM_FILE):
        return []
    nodes, ways = {}, []
    for _, element in ElementTree.iterparse(OSM_FILE, events=("end",)):
        if element.tag == "node":
            nodes[element.get("id")] = (float(element.get("lon")), float(element.get("lat")))
            element.clear()
        elif element.tag == "way":
            tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
            if "building" in tags and ("building:colour" in tags or "roof:colour" in tags):
                ways.append(([n.get("ref") for n in element.findall("nd")], tags))
            element.clear()
    found = []
    for refs, tags in ways:
        points = [nodes[r] for r in refs if r in nodes]
        if len(points) < 4:
            continue
        lon, lat = np.array(points).T
        east, north, _ = lv95.wgs84_to_lv95(lon, lat)
        wall, roof = parse_colour(tags.get("building:colour")), parse_colour(tags.get("roof:colour"))
        if wall is not None or roof is not None:
            found.append((np.column_stack([east - E0, north - N0]), wall, roof,
                          f"{tags.get('building:colour', '-')} / {tags.get('roof:colour', '-')}"))
    return found


def inside(outline, point):
    x, y = outline[:, 0], outline[:, 1]
    xn, yn = np.roll(x, -1), np.roll(y, -1)
    crossing = ((y <= point[1]) & (yn > point[1])) | ((yn <= point[1]) & (y > point[1]))
    if not crossing.any():
        return False
    at = x[crossing] + (point[1] - y[crossing]) * (xn[crossing] - x[crossing]) / (yn[crossing] - y[crossing])
    return int((at > point[0]).sum()) % 2 == 1


def agreement(pairs, groups=None):
    """Pairs [(ours, theirs)] of linear colours: hue distances, and brightness after the two are brought to the
    same exposure (their median ratio; per group where `groups` names one for each pair)."""
    ours, theirs = np.array([p[0] for p in pairs]), np.array([p[1] for p in pairs])
    distance = np.linalg.norm(hue_of(ours) - hue_of(theirs), axis=1)
    a, b = np.log(np.maximum(luminance(ours), 1e-3)), np.log(np.maximum(luminance(theirs), 1e-3))
    offset = float(np.median(b - a))
    if groups is not None:
        names = np.array([str(g) for g in groups])
        for name in np.unique(names):
            member = names == name
            if member.sum() >= 8:
                b[member] -= np.median(b[member] - a[member]) - offset
    ratio = np.exp(np.abs(b - a - offset))
    return distance, ratio, float(np.corrcoef(a, b)[0, 1]) if len(pairs) > 2 else float("nan"), math.exp(offset)


# ---- main -----------------------------------------------------------------------------------------------------

def load_raw():
    """({id: record} of the cells, {id: record} of the route build's buildings)."""
    cells, route = {}, {}
    for path in sorted(glob.glob(os.path.join(RAW_DIR, "*.json"))):
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
        if os.path.basename(path) == "_route.json":
            route = document["buildings"]
        else:
            for gid, record in document["buildings"].items():
                record["cell"] = document["cell"]
                cells[gid] = record
    return cells, route


def main():
    cells, route = load_raw()
    everything = dict(route)
    everything.update(cells)
    log(f"{len(cells)} buildings of the cells, {len(route)} of the route build")

    # 1. the light, per km square: the mesh was flown on several days and at several hours (the sun stands
    # anywhere from south-east to west in it, and a sunlit wall is between 0.35 and 0.95 bright)
    report = {"buildings": len(cells), "route_buildings": len(route)}
    route_build = {}       # what the route build measured for its buildings (linear)
    for path in glob.glob(FACADES):
        with open(path, encoding="utf-8-sig") as handle:
            for building in json.load(handle).get("buildings", []):
                wall = building.get("wall") or {}
                if wall.get("source") == "measured" and wall.get("colour"):
                    route_build[str(building.get("id"))] = np.array(wall["colour"], dtype=np.float64)

    squares = {}
    for gid, record in everything.items():
        squares.setdefault((int(record["c"][0] // REGION), int(record["c"][1] // REGION)), []).append(gid)

    def around(square, reach):
        return [gid for dx in range(-reach, reach + 1) for dy in range(-reach, reach + 1)
                for gid in squares.get((square[0] + dx, square[1] + dy), ())]

    def wall_rows(gids):
        return np.array([row[:5] for gid in gids for row in everything[gid]["w"]], dtype=np.float64).reshape(-1, 5)

    def roof_rows(gids):
        return np.array([row[:3] + row[9:12] + row[6:7] for gid in gids for row in everything[gid]["r"]],
                        dtype=np.float64).reshape(-1, 7)

    everyone = list(everything)
    rows = wall_rows(everyone)
    city_light = fit_light(np.radians(rows[:, 0]), rows[:, 1:4], rows[:, 4]) if len(rows) else None
    if city_light is None:
        raise SystemExit("colour-table: too few walls to find the light of the flight day")
    lights, parts, region_of = {}, {}, {}
    for square in sorted(squares):
        light, reach = None, 0
        for reach in (0, 1, 2):
            rows = wall_rows(around(square, reach))
            if len(rows) >= 600:
                light = fit_light(np.radians(rows[:, 0]), rows[:, 1:4], rows[:, 4])
                if light is not None:
                    break
        if light is None:
            light, reach = city_light, 99
        members = around(square, min(reach, 2))
        found = {gid: wall_parts(everything[gid]["w"], light) for gid in members if everything[gid]["w"]}
        lit = np.array([[luminance(p["lit"][0]), p["lit"][1]] for p in found.values() if p["lit"] is not None]).reshape(-1, 2)
        tints = np.array([p["lit"][0] / luminance(p["lit"][0]) for p in found.values() if p["lit"] is not None]).reshape(-1, 3)
        lights[square] = {"light": light, "reach": reach, "lit": weighted_median(lit[:, 0], lit[:, 1]) if len(lit) >= 40 else None,
                          "tint": np.median(tints, axis=0) if len(tints) >= 40 else None,
                          "members": members}
    # The exposure. A typical sunlit wall is as bright in every square; how bright, the route build says: the
    # sunlit walls of the buildings both builds measured come out as bright as there (they stand side by side).
    both = [gid for gid in route if gid in route_build and everything[gid]["w"]]
    typical = float(np.median([luminance(route_build[gid]) for gid in both])) if len(both) >= 50 else 0.55
    city_lit = [v["lit"] for v in lights.values() if v["lit"] is not None]
    # The white balance, the same way: the typical sunlit wall has the same tint in every square, the one the
    # route build gives its walls. Left as photographed, 45 % of the city's sunlit walls came out bluish: the
    # flights differ in colour as they do in brightness (and the route build turns every bluish wall warm).
    typical_tint = (np.median([route_build[gid] / luminance(route_build[gid]) for gid in both], axis=0)
                    if len(both) >= 50 else WARM_WHITE / luminance(WARM_WHITE))
    city_tint = np.median([v["tint"] for v in lights.values() if v["tint"] is not None], axis=0)
    for square, region in lights.items():
        azimuth, ambient, sun = region["light"]
        scale = typical / (region["lit"] if region["lit"] is not None else float(np.median(city_lit)))
        tint = region["tint"] if region["tint"] is not None else city_tint
        balance = typical_tint / tint
        balance = balance / luminance(balance * tint)
        region["balance"] = balance
        # (the roofs keep the photographed tint: balanced like the walls they agree less with the orthophoto,
        # 77 % against 86 % in hue; the walls' blue is sky light on upright faces, not the camera's)
        region["roof_light"] = (azimuth, ambient / scale, sun / scale)
        scale = scale * balance
        region["light"] = light = (azimuth, ambient / scale, sun / scale)
        found = {gid: wall_parts(everything[gid]["w"], light) for gid in region["members"] if everything[gid]["w"]}
        # the shade: what the shaded walls of a house show of the colour its sunlit walls have, per channel
        seen_both = np.array([p["shade"][0] / np.maximum(p["lit"][0], 1e-3) for p in found.values()
                              if p["lit"] is not None and p["shade"] is not None and p["lit"][1] >= 20.0 and p["shade"][1] >= 20.0]).reshape(-1, 3)
        region["shade"] = np.median(seen_both, axis=0) if len(seen_both) >= 30 else None
        region["shade_spread"] = np.percentile(luminance(seen_both), [10, 90]) if len(seen_both) >= 30 else None
        # the roofs: the sun's height from the pitched roofs round here (never from one square alone: too few)
        wide = around(square, max(1, min(reach, 2)))
        roofs = roof_rows(wide)
        fitted = fit_roof_light(roofs[:, 0:3], roofs[:, 3:6], roofs[:, 6], azimuth) if len(roofs) else None
        region["roof_fit"] = ((min(max(fitted[0], math.radians(30.0)), math.radians(66.0)), min(max(fitted[1], 0.12), 0.60))
                              if fitted else None)
        region["wide"] = wide
        for gid in squares[square]:
            region_of[gid] = square
            if gid in found:
                parts[gid] = found[gid]
    shades = np.array([v["shade"] for v in lights.values() if v["shade"] is not None]).reshape(-1, 3)
    city_shade = np.median(shades, axis=0) if len(shades) else np.array([0.10, 0.14, 0.15])
    roof_fits = np.array([v["roof_fit"] for v in lights.values() if v["roof_fit"] is not None]).reshape(-1, 2)
    city_roof = tuple(np.median(roof_fits, axis=0)) if len(roof_fits) else (math.radians(50.0), 0.25)
    # The roofs' exposure. As with the walls: a typical pitched roof (tiles, mostly) is as bright in every square.
    # How bright: as the walls' exposure makes it in the squares of the route (sun on a roof = the walls' sun,
    # which is its horizontal part, over the cosine of its height).
    route_squares = {(int(route[gid]["c"][0] // REGION), int(route[gid]["c"][1] // REGION)) for gid in route}
    physical = []
    for square, region in lights.items():
        if region["shade"] is None:
            region["shade"] = city_shade
        elevation, ratio = region["roof_fit"] or city_roof
        unit = roof_model(region["roof_light"], elevation, ratio)
        pitched = []
        for gid in region["wide"]:
            record = everything[gid]
            if record["r"] and sum(row[6] for row in record["r"]) >= 30.0:
                albedo, _, steep = roof_colour(record["r"], record.get("roof_m2", 0.0), unit)
                if steep >= 0.6:
                    pitched.append(float(luminance(albedo)))
        region["pitched"] = float(np.median(pitched)) if len(pitched) >= 40 else None
        region["elevation"], region["ratio"] = elevation, ratio
        if square in route_squares and region["pitched"] is not None:
            physical.append(region["pitched"] * math.cos(elevation) / float(luminance(region["roof_light"][2])))
    typical_roof = float(np.median(physical)) if physical else 0.12
    city_pitched = float(np.median([v["pitched"] for v in lights.values() if v["pitched"] is not None] or [typical_roof]))
    for region in lights.values():
        region["roof"] = roof_model(region["roof_light"], region["elevation"], region["ratio"],
                                    (region["pitched"] or city_pitched) / typical_roof)
    azimuths = np.array([math.degrees(v["light"][0]) % 360 for v in lights.values() if v["reach"] < 99])
    contrast = np.array([float(luminance(v["light"][1] + v["light"][2]) / luminance(v["light"][1])) for v in lights.values() if v["reach"] < 99])
    elevations = np.degrees(roof_fits[:, 0]) if len(roof_fits) else np.zeros(1)
    report["light"] = {
        "squares": len(lights), "square_m": REGION,
        "fitted_alone": sum(1 for v in lights.values() if v["reach"] == 0),
        "fitted_with_neighbours": sum(1 for v in lights.values() if v["reach"] in (1, 2)),
        "city_fit": sum(1 for v in lights.values() if v["reach"] == 99),
        "sun_from_deg_east_is_0_p5_p50_p95": np.round(np.percentile(azimuths, [5, 50, 95]), 0).tolist(),
        "sunlit_over_shaded_wall_p5_p50_p95": np.round(np.percentile(contrast, [5, 50, 95]), 1).tolist(),
        "sun_elevation_deg_p5_p50_p95": np.round(np.percentile(elevations, [5, 50, 95]), 0).tolist(),
        "typical_sunlit_wall": round(typical, 3), "typical_wall_tint": np.round(typical_tint, 3).tolist(),
        "white_balance_p5_p95": [np.round(np.percentile([v["balance"] for v in lights.values()], q, axis=0), 2).tolist() for q in (5, 95)], "typical_pitched_roof": round(typical_roof, 3), "exposure_from": f"the route build's colours of {len(both)} buildings",
        "shade_over_albedo_city": np.round(city_shade, 4).tolist(),
        "by_square": {f"{k[0]}_{k[1]}": {"sun_from": round(math.degrees(v["light"][0]) % 360), "reach": v["reach"],
                                         "ambient": np.round(v["light"][1], 3).tolist(), "sun": np.round(v["light"][2], 3).tolist(),
                                         "sun_elevation": round(math.degrees(v["elevation"])), "roof_ambient_over_sun": round(v["ratio"], 2),
                                         "roof_exposure": round(float(luminance(v["roof"]["sun"])), 3),
                                         "shade": np.round(v["shade"], 3).tolist(), "buildings": len(squares[k])}
                      for k, v in sorted(lights.items())}}
    log(f"flight-day light: { {k: v for k, v in report['light'].items() if k != 'by_square'} }")

    # 2. and 3. colours and confidence
    table, linear = {}, {}
    notes_count = {"sunlit": 0}
    for gid, record in everything.items():
        entry, mine = {}, {}
        region = lights[region_of[gid]]
        if gid in parts:
            albedo, confidence, notes = wall_colour(gid, parts[gid], typical_tint, region["shade"])
            if albedo is not None:
                entry["wall"], entry["cw"] = np.round(np.power(albedo, 1.0 / 2.2), 3).tolist(), round(confidence, 2)
                mine["wall"], mine["notes"] = albedo, notes
                if gid in cells and confidence >= MIN_CONFIDENCE:
                    notes_count["sunlit"] += "shade" not in notes
                    for note in notes:
                        notes_count[note] = notes_count.get(note, 0) + 1
        if record["r"]:
            albedo, confidence, _ = roof_colour(record["r"], record.get("roof_m2", 0.0), region["roof"])
            entry["roof"], entry["cr"] = np.round(np.power(albedo, 1.0 / 2.2), 3).tolist(), round(confidence, 2)
            mine["roof"] = albedo
        if entry:
            table[gid], linear[gid] = entry, mine

    # Roofs the mesh did not show (the belt beyond the city border above all: the mesh ends there): the colour
    # of the orthophoto over the roof, brought to our exposure and tint by the roofs both show. A photographed
    # colour, with the light of that flight in it, so it counts for little: just enough to replace the palette.
    shown = [(linear[gid]["roof"], np.array(record["o"][5:8])) for gid, record in cells.items()
             if len(record.get("o", ())) >= 8 and record["o"][3] >= 120 and gid in table and table[gid].get("cr", 0) >= 0.75]
    from_ortho = 0
    if len(shown) >= 200:
        ours, theirs = np.array([p[0] for p in shown]), np.array([p[1] for p in shown])
        ortho_to_ours = np.median(ours / np.maximum(theirs, 1e-3), axis=0)
        for gid, record in everything.items():
            if (len(record.get("o", ())) >= 8 and record["o"][3] >= ORTHO_PIXELS
                    and table.get(gid, {}).get("cr", 0.0) < MIN_CONFIDENCE):
                albedo = np.clip(np.array(record["o"][5:8]) * ortho_to_ours, *ROOF_RANGE)
                table.setdefault(gid, {}).update({"roof": np.round(np.power(albedo, 1.0 / 2.2), 3).tolist(),
                                                  "cr": ORTHO_CONFIDENCE, "roof_from": "orthophoto"})
                linear.setdefault(gid, {})["roof"] = albedo
                from_ortho += gid in cells
        report["roofs_from_orthophoto"] = {"buildings": from_ortho, "confidence": ORTHO_CONFIDENCE,
                                           "orthophoto_to_ours": np.round(ortho_to_ours, 3).tolist(), "fitted_on": len(shown)}
        log(f"roofs from the orthophoto: {report['roofs_from_orthophoto']}")

    def histogram(key):
        values = np.array([table[gid].get(key, -1.0) if gid in table else -1.0 for gid in cells])
        edges = [0.0, MIN_CONFIDENCE, 0.5, 0.75, 1.0001]
        counts = {"none": int((values < 0).sum())}
        for a, b in zip(edges[:-1], edges[1:]):
            counts[f"{a:.2f}-{min(b, 1.0):.2f}"] = int(((values >= a) & (values < b)).sum())
        return counts, int((values >= MIN_CONFIDENCE).sum())

    report["wall_confidence"], report["walls_measured"] = histogram("cw")
    report["roof_confidence"], report["roofs_measured"] = histogram("cr")
    report["roofs_measured_on_the_mesh"] = report["roofs_measured"] - from_ortho
    report["either_measured"] = sum(1 for gid in cells if gid in table and (table[gid].get("cw", 0) >= MIN_CONFIDENCE
                                                                          or table[gid].get("cr", 0) >= MIN_CONFIDENCE))
    report["wall_notes"] = notes_count
    report["min_confidence"] = MIN_CONFIDENCE
    sure_walls = np.array([linear[gid]["wall"] for gid in cells if gid in table and table[gid].get("cw", 0) >= MIN_CONFIDENCE]).reshape(-1, 3)
    sure_roofs = np.array([linear[gid]["roof"] for gid in cells if gid in table and table[gid].get("cr", 0) >= MIN_CONFIDENCE]).reshape(-1, 3)
    for name, values in (("wall_albedo", sure_walls), ("roof_albedo", sure_roofs)):
        if len(values):
            report[name] = {"luminance_percentiles_5_25_50_75_95": np.round(np.percentile(luminance(values), [5, 25, 50, 75, 95]), 3).tolist(),
                            "median_rgb": np.round(np.median(values, axis=0), 3).tolist()}
    log(f"walls: {report['walls_measured']} of {len(cells)} measured ({report['wall_confidence']}), notes {notes_count}")
    log(f"roofs: {report['roofs_measured']} of {len(cells)} measured ({report['roof_confidence']})")

    # 4. other witnesses
    disagree = []
    checks = {}

    def compare(name, part, pairs, ids, exposure_matters, groups=None, record=True):
        if len(pairs) < 3:
            checks[name] = {"compared": len(pairs)}
            return
        distance, ratio, correlation, exposure = agreement(pairs, groups)
        contradicts = (distance > HUE_CONTRADICTS) | ((ratio > BRIGHTNESS_CONTRADICTS) if exposure_matters else False)
        checks[name] = {"compared": len(pairs), "hue_agrees": int((distance < HUE_AGREES).sum()),
                        "hue_agrees_share": round(float((distance < HUE_AGREES).mean()), 3),
                        "hue_distance_median": round(float(np.median(distance)), 3),
                        "brightness_correlation": round(correlation, 3),
                        "brightness_within_1.5x": round(float((ratio < 1.5).mean()), 3),
                        "their_exposure_over_ours": round(exposure, 2), "contradict": int(contradicts.sum())}
        for gid, (ours, theirs), d, r, bad in zip(ids, pairs, distance, ratio, contradicts):
            if bad and record:
                disagree.append({"id": gid, "part": part, "witness": name, "cell": everything[gid].get("cell", "route"),
                                 "at": everything[gid].get("c"), "ours": np.round(np.power(ours, 1 / 2.2), 3).tolist(),
                                 "theirs": np.round(np.power(np.clip(theirs / (exposure if exposure_matters else 1.0), 0, 1), 1 / 2.2), 3).tolist(),
                                 "hue_distance": round(float(d), 2), "brightness_ratio": round(float(r), 2)})
        log(f"{name}: {checks[name]}")

    # the orthophoto over the roofs (photographed colours on their side: only the exposure is matched)
    for name, wanted in (("orthophoto_roofs", None), ("orthophoto_flat_roofs", True), ("orthophoto_pitched_roofs", False)):
        pairs, ids = [], []
        for gid, record in cells.items():
            if ("o" in record and gid in table and table[gid].get("cr", 0) >= MIN_CONFIDENCE and record["o"][3] >= 120
                    and "roof_from" not in table[gid]):
                rows = np.array(record["r"])
                flat = rows[rows[:, 2] > 0.985][:, 6].sum() > 0.7 * rows[:, 6].sum()
                if wanted is None or wanted == flat:
                    pairs.append((linear[gid]["roof"], np.array(record["o"][5:8])))
                    ids.append(gid)
        compare(name, "roof", pairs, ids, True)
        if wanted is None:
            logged = len(disagree)
        else:
            del disagree[logged:]                     # each roof is logged once, from the comparison of all

    # the same roofs as both photographs show them, nothing taken out: the plain median of all samples of a flat
    # roof against the plain median of the orthophoto's pixels, the exposure matched per km square (the mesh's
    # flights differ). This tests the measuring itself: the right texture under the right roof.
    pairs, ids, groups = [], [], []
    for gid, record in cells.items():
        if "o" in record and len(record["o"]) >= 8 and record["o"][3] >= 120 and record["r"] and len(record["r"][0]) >= 12:
            rows = np.array(record["r"])
            if rows[rows[:, 2] > 0.985][:, 6].sum() > 0.7 * rows[:, 6].sum() and rows[:, 6].sum() >= 40.0:
                pairs.append((np.average(rows[:, 9:12], axis=0, weights=rows[:, 6]), np.array(record["o"][5:8])))
                ids.append(gid)
                groups.append(region_of[gid])
    compare("orthophoto_flat_roofs_as_photographed", "roof", pairs, ids, True, groups, record=False)

    # the route build's own measurement of its buildings (the exposure was matched to it above; the hue was not)
    pairs = [(linear[gid]["wall"], route_build[gid]) for gid in route
             if gid in route_build and gid in table and table[gid].get("cw", 0) >= MIN_CONFIDENCE]
    ids = [gid for gid in route if gid in route_build and gid in table and table[gid].get("cw", 0) >= MIN_CONFIDENCE]
    compare("route_build_walls", "wall", pairs, ids, True)

    # OpenStreetMap
    mapped = osm_colours()
    wall_pairs, wall_ids, roof_pairs, roof_ids = [], [], [], []
    if mapped:
        lows = np.array([m[0].min(axis=0) for m in mapped])
        highs = np.array([m[0].max(axis=0) for m in mapped])
        for gid, record in everything.items():
            centre = record.get("c")
            if centre is None or gid not in table:
                continue
            for number in np.nonzero((lows[:, 0] <= centre[0]) & (highs[:, 0] >= centre[0])
                                     & (lows[:, 1] <= centre[1]) & (highs[:, 1] >= centre[1]))[0]:
                outline, wall, roof, _ = mapped[number]
                if not inside(outline, centre):
                    continue
                if wall is not None and table[gid].get("cw", 0) >= MIN_CONFIDENCE:
                    wall_pairs.append((linear[gid]["wall"], wall))
                    wall_ids.append(gid)
                if roof is not None and table[gid].get("cr", 0) >= MIN_CONFIDENCE and "roof_from" not in table[gid]:
                    roof_pairs.append((linear[gid]["roof"], roof))
                    roof_ids.append(gid)
                break
    compare("openstreetmap_walls", "wall", wall_pairs, wall_ids, False)
    compare("openstreetmap_roofs", "roof", roof_pairs, roof_ids, False)
    report["checks"] = checks
    report["disagreements"] = len(disagree)

    os.makedirs(COLOUR_DIR, exist_ok=True)
    with open(INDEX, "w", encoding="utf-8") as handle:
        json.dump({"version": 1, "about": "wall and roof colour per building, sRGB 0..1 (the cells' vertex colours), measured "
                   "on the 3D-Mesh 2025 Stadt Zürich (CC0) by measure_colours.py and colour_table.py; cw, cr: confidence",
                   "min_confidence": MIN_CONFIDENCE,
                   "buildings": {gid: table[gid] for gid in sorted(table) if gid in cells}}, handle, separators=(",", ":"))
    with open(os.path.join(COLOUR_DIR, "route.json"), "w", encoding="utf-8") as handle:
        json.dump({"about": "the same measurement for the buildings the route build shows (not used by the cells; "
                   "for the comparison with build_facades.py)", "buildings": {gid: table[gid] for gid in sorted(table) if gid in route}},
                  handle, separators=(",", ":"))
    with open(os.path.join(COLOUR_DIR, "report.json"), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1)
    with open(os.path.join(COLOUR_DIR, "disagree.json"), "w", encoding="utf-8") as handle:
        json.dump({"about": "buildings where another witness contradicts the measured colour (hue distance above "
                   f"{HUE_CONTRADICTS}, or brightness off by more than {BRIGHTNESS_CONTRADICTS:.0f} x after matching the exposure)",
                   "buildings": disagree}, handle, indent=0)
    log(f"{len(table)} buildings -> {INDEX}; {len(disagree)} disagreements -> disagree.json")


if __name__ == "__main__":
    main()
