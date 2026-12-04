"""Like-for-like comparison: renders the game from real-world viewpoints.

    python compare_views.py                 prints one capture-game command per checkpoint
    python compare_views.py --run           runs them, pictures in Saved/Compare/<name>.png
    python compare_views.py --run --only limmatplatz_3,schaffhauserplatz

(Run with a Python that has numpy, e.g. Blender's.)

A checkpoint (Content/Data/Checkpoints_*.json) is a place a person can also look at in a street panorama:
{"name", "lat", "lon", "heading", "pitch", "fov", "note"}: WGS84 degrees, heading in compass degrees (0 = north,
90 = east) of the direction to look, pitch in degrees up from the horizon, fov = horizontal field of view in
degrees. Optional "height": eye height above the ground in metres (default 2.5, the camera of a panorama car).
The render is put next to the panorama of the same spot on screen to see what is off. The panorama is only
looked at: it is never downloaded, stored or copied into the game or the repository (blueprint, ground rules).

How the camera gets there. The game's -ViewCam=x,y,z,pitch,yaw is relative to the tram (cm; x forward from the
front of the first module on the rail, y right, z up; degrees, yaw to the right of the driving direction). So
this script
  1. converts lat/lon to local metres (lv95.py, frame.py) and takes the ground height from ground.npz,
  2. looks for a place on one of the tracks where the whole tram stands out of the picture (beside or behind the camera),
     close by and on level track, and starts the tram there (-TramTrack, -TramStart),
  3. rebuilds the tram's position and direction there the way the game does (the track spline of
     ATrampilotRoute::BuildTracks, the pose of ATramPawn::UpdateBody) and expresses the wanted camera in it.
Unreal: X = east, Y = south, Z = up, in cm; yaw 0 looks along +X (east) and grows towards +Y (south), so
world yaw = heading - 90.

-ViewCam has no roll: where the tram stands on a gradient the picture is tilted by up to that gradient
(printed as "roll"); the search prefers level track. The game camera's field of view is 90 degrees; a smaller
fov is cut out of the middle of the picture, a larger one is not possible and is rendered at 90.
"""
import argparse
import json
import math
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from frame import E0, N0  # noqa: E402
from geo_utils import Terrain  # noqa: E402
from lv95 import wgs84_to_lv95  # noqa: E402

PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
DATA = os.path.join(PROJECT, "Content", "Data")
CHECKPOINTS = os.path.join(DATA, "Checkpoints_EscherWyss_Limmatplatz.json")
ROUTE = os.path.join(DATA, "Route_EscherWyss_Limmatplatz.json")
TRAM = os.path.join(DATA, "Tram.json")
GROUND = os.path.join(PROJECT, "RawData", "zurich", "build", "ground.npz")
CAPTURE = os.path.join(PROJECT, "Tools", "capture-game.ps1")
OUT = os.path.join(PROJECT, "Saved", "Compare")

EYE_HEIGHT = 2.5          # m above the ground: the camera of a panorama car
GAME_FOV = 90.0           # horizontal field of view of the game's outside camera
MODULE_GAP = 0.35         # m between two tram modules (ATramPawn::ModuleGap)
FAR_AWAY = 300.0         # metres: a tram farther than this is taken as hidden by the city
OUTSIDE = 62.0           # degrees from the viewing direction every part of the tram stays away (the picture ends at 45)
CLEAR = 10.0             # m the tram keeps from the camera
GAME_ARGS = "-NoHUD -NoTraffic -Season=summer -Time=14 -Weather=clear"


class Track:
    """A track as the game's spline sees it: a curve through the route points with the tangent at each point
    half the vector between its neighbours (Unreal's automatic curve tangents, zero at the two ends), and
    distances measured along that curve."""

    def __init__(self, points, steps=16):
        p = np.asarray(points, dtype=np.float64)
        tangent = np.zeros_like(p)
        tangent[1:-1] = (p[2:] - p[:-2]) * 0.5
        t = (np.arange(steps) / steps)[:, None, None]
        p0, p1, m0, m1 = p[:-1], p[1:], tangent[:-1], tangent[1:]
        curve = ((2 * t ** 3 - 3 * t ** 2 + 1) * p0 + (t ** 3 - 2 * t ** 2 + t) * m0
                 + (-2 * t ** 3 + 3 * t ** 2) * p1 + (t ** 3 - t ** 2) * m1)
        self.fine = np.vstack([curve.transpose(1, 0, 2).reshape(-1, 3), p[-1:]])
        self.along = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(self.fine, axis=0), axis=1))])
        self.length = float(self.along[-1])

    def at(self, distance):
        d = np.clip(distance, 0.0, self.length)
        return np.stack([np.interp(d, self.along, self.fine[:, k]) for k in range(3)], axis=-1)


def load_tram():
    with open(TRAM, encoding="utf-8-sig") as handle:
        train = json.load(handle)["train"]
    lengths = [row[1] / 100.0 for row in train]
    return lengths[0], sum(lengths) + MODULE_GAP * len(lengths)


def find_tram_place(tracks, eye, forward, first_module, tram_length):
    """Where to park the tram: (cost, track index, distance along the track in m)."""
    best = None
    flat = np.array([forward[0], forward[1], 0.0])
    flat /= np.linalg.norm(flat)
    body = np.arange(0.0, tram_length + 1.0, 2.0)
    for index, track in enumerate(tracks):
        distances = np.arange(math.ceil(tram_length) + 1.0, track.length - 2.0, 1.0)
        front = track.at(distances)
        # every part of the tram out of the picture: well outside the 90-degree view and not close by
        parts = track.at(distances[:, None] - body[None, :]) - eye
        ahead = parts @ flat
        across = np.abs(parts @ np.array([flat[1], -flat[0], 0.0]))
        # (beyond FAR_AWAY the tram is a speck behind the houses: a view across the city may have it ahead)
        near = np.hypot(ahead, across) < FAR_AWAY
        seen = (((np.degrees(np.arctan2(across, ahead)) < OUTSIDE) & near) | (np.hypot(ahead, across) < CLEAR)).any(axis=1)
        back = track.at(distances - first_module)
        along = front - back
        tilt = np.degrees(np.arctan2(along[:, 2], np.linalg.norm(along[:, :2], axis=1)))
        cost = np.linalg.norm(front - eye, axis=1) + 40.0 * np.abs(tilt)
        cost[seen] = np.inf
        k = int(np.argmin(cost))
        if np.isfinite(cost[k]) and (best is None or cost[k] < best[0]):
            best = (float(cost[k]), index, float(distances[k]))
    if best is None:
        raise RuntimeError("no place on the tracks where the tram is out of the picture")
    return best


def ground_at(terrain, x, y):
    """Ground height: the route build's terrain, or off its area the far ground of the city cell there
    (RawData/zurich/cells/<id>/far.bin: 17 x 17 heights at 16 m, int16 decimetres, row 0 south)."""
    inside = (terrain.x0 <= x < terrain.x0 + terrain.grid.shape[1] * terrain.cell
              and terrain.y0 <= y < terrain.y0 + terrain.grid.shape[0] * terrain.cell)
    if inside and np.isfinite(terrain.sample(x, y)):
        return float(terrain.sample(x, y))
    with open(os.path.join(PROJECT, "RawData", "zurich", "cells.json"), encoding="utf-8") as handle:
        cells = json.load(handle)["cells"]
    for cell in cells:
        x0, y0, x1, y1 = (cell["bounds"][0] - E0, cell["bounds"][1] - N0, cell["bounds"][2] - E0, cell["bounds"][3] - N0)
        if x0 <= x < x1 and y0 <= y < y1:
            with open(os.path.join(PROJECT, "RawData", "zurich", "cells", cell["id"], "far.bin"), "rb") as handle:
                heights = np.frombuffer(handle.read(17 * 17 * 2), dtype=np.int16).reshape(17, 17) / 10.0
            fx, fy = min((x - x0) / 16.0, 15.999), min((y - y0) / 16.0, 15.999)
            c, r = int(fx), int(fy)
            tx, ty = fx - c, fy - r
            return float(heights[r, c] * (1 - tx) * (1 - ty) + heights[r, c + 1] * tx * (1 - ty)
                         + heights[r + 1, c] * (1 - tx) * ty + heights[r + 1, c + 1] * tx * ty)
    return float(terrain.sample(x, y))


def view_cam(checkpoint, tracks, terrain, first_module, tram_length):
    """The game arguments for one checkpoint, and what was worked out on the way."""
    east, north, _ = wgs84_to_lv95(checkpoint["lon"], checkpoint["lat"])
    x, y = float(east) - E0, float(north) - N0
    ground = ground_at(terrain, x, y)
    eye = np.array([x, y, ground + float(checkpoint.get("height", EYE_HEIGHT))])
    heading, pitch = math.radians(checkpoint["heading"]), math.radians(checkpoint.get("pitch", 0.0))
    # local metres (east, north, up)
    forward = np.array([math.sin(heading) * math.cos(pitch), math.cos(heading) * math.cos(pitch), math.sin(pitch)])

    _, index, distance = find_tram_place(tracks, eye, forward, first_module, tram_length)
    track = tracks[index]
    front, back = track.at(distance), track.at(distance - first_module)

    def unreal(v):
        return np.array([v[0], -v[1], v[2]]) * 100.0

    # The tram's axes in Unreal (ATramPawn::UpdateBody: looks from the back of the first module to its front, no roll)
    f = unreal(front - back)
    f /= np.linalg.norm(f)
    r = np.array([-f[1], f[0], 0.0])
    r /= np.linalg.norm(r)
    u = np.cross(f, r)
    offset = unreal(eye - front)
    look = unreal(forward) / 100.0
    rel = np.array([offset @ f, offset @ r, offset @ u])
    rel_look = np.array([look @ f, look @ r, look @ u])
    rel_pitch = math.degrees(math.asin(max(-1.0, min(1.0, rel_look[2]))))
    rel_yaw = math.degrees(math.atan2(rel_look[1], rel_look[0]))
    # the camera's "up" leans with the tram: the tilt of the horizon that -ViewCam cannot take out
    side = np.cross(np.array([0.0, 0.0, 1.0]), look)
    side /= np.linalg.norm(side)
    roll = math.degrees(math.asin(max(-1.0, min(1.0, float(u @ side)))))
    args = "-TramTrack=%d -TramStart=%.2f -ViewCam=%.1f,%.1f,%.1f,%.3f,%.3f" % (
        index, distance, rel[0], rel[1], rel[2], rel_pitch, rel_yaw)
    info = {
        "local": (x, y, ground), "eye": eye, "track": index, "start": distance,
        "tram_away": float(np.linalg.norm(front - eye)), "roll": roll,
        "world": (eye[0] * 100.0, -eye[1] * 100.0, eye[2] * 100.0, checkpoint.get("pitch", 0.0),
                  (checkpoint["heading"] - 90.0 + 180.0) % 360.0 - 180.0),
    }
    return args, info


def crop_to_fov(path, fov):
    """Cuts the middle out of a 90-degree picture so that it shows fov degrees across, at the same size."""
    import OpenImageIO as oiio
    image = oiio.ImageBuf(path)
    spec = image.spec()
    scale = math.tan(math.radians(fov) / 2.0) / math.tan(math.radians(GAME_FOV) / 2.0)
    w, h = int(round(spec.width * scale)), int(round(spec.height * scale))
    x0, y0 = (spec.width - w) // 2, (spec.height - h) // 2
    cut = oiio.ImageBufAlgo.cut(image, oiio.ROI(x0, x0 + w, y0, y0 + h))
    out = oiio.ImageBufAlgo.resize(cut, roi=oiio.ROI(0, spec.width, 0, spec.height))
    out.write(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--checkpoints", default=CHECKPOINTS)
    parser.add_argument("--run", action="store_true", help="start the game for every checkpoint and save the pictures")
    parser.add_argument("--only", default="", help="comma-separated checkpoint names")
    parser.add_argument("--args", default=GAME_ARGS, help="game arguments for the look (default: %(default)s)")
    parser.add_argument("--out", default=OUT)
    options = parser.parse_args()

    with open(options.checkpoints, encoding="utf-8-sig") as handle:
        checkpoints = json.load(handle)
    only = {name for name in options.only.split(",") if name}
    with open(ROUTE, encoding="utf-8-sig") as handle:
        tracks = [Track(track["points"]) for track in json.load(handle)["tracks"]]
    terrain = Terrain.load(GROUND)
    first_module, tram_length = load_tram()

    failed = []
    for checkpoint in checkpoints:
        name = checkpoint["name"]
        if only and name not in only:
            continue
        args, info = view_cam(checkpoint, tracks, terrain, first_module, tram_length)
        fov = float(checkpoint.get("fov", GAME_FOV))
        print("# %s (%s): local %.1f E %.1f N, ground %.2f m; Unreal camera %.0f,%.0f,%.0f pitch %.1f yaw %.1f; "
              "tram on track %d at %.0f m, %.0f m away; roll %.2f deg%s" % (
                  name, checkpoint.get("note", ""), *info["local"], *info["world"], info["track"], info["start"],
                  info["tram_away"], info["roll"],
                  "" if abs(fov - GAME_FOV) < 0.01 else
                  ("; cut to fov %g" % fov if fov < GAME_FOV else "; fov %g not possible, rendered at 90" % fov)))
        command = ("& '%s' -Name '%s' -OutDir '%s' -ExtraArgs '%s %s'" % (CAPTURE, name, options.out, options.args, args))
        print("powershell -NoProfile -ExecutionPolicy Bypass -Command \"%s\"" % command)
        if not options.run:
            continue
        sys.stdout.flush()
        result = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command])
        picture = os.path.join(options.out, name + ".png")
        if result.returncode != 0 or not os.path.isfile(picture):
            failed.append(name)
            print("  FAILED: " + name)
            continue
        if fov < GAME_FOV - 0.01:
            crop_to_fov(picture, fov)
        print("  " + picture)
        sys.stdout.flush()
    if failed:
        sys.exit("No picture for: " + ", ".join(failed))


if __name__ == "__main__":
    main()
