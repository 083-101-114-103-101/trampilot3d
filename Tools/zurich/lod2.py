"""The city's LoD2 building model (Bauten - Dachmodell) and how its faces are laid out in the photo atlases.

Shared by build_city.py, which bakes the flight photos onto the faces, and build_facades.py, which reads the
baked walls back as rectified facade images. Both must see the same faces at the same atlas positions, so
the grouping and packing live here. numpy only.
"""
import math

import numpy as np

from frame import E0, N0, Z0
from geo_utils import load_features, polygons_of

GROUP = 80.0            # buildings are grouped in squares of this size (one mesh and one texture each)
ATLAS = 4096
DENSITY = 26.0          # texture pixels per metre at most (the source has about 25)


def newell_normal(ring):
    ring = np.asarray(ring, dtype=np.float64)
    following = np.roll(ring, -1, axis=0)
    normal = np.array([
        ((ring[:, 1] - following[:, 1]) * (ring[:, 2] + following[:, 2])).sum(),
        ((ring[:, 2] - following[:, 2]) * (ring[:, 0] + following[:, 0])).sum(),
        ((ring[:, 0] - following[:, 0]) * (ring[:, 1] + following[:, 1])).sum()])
    length = np.linalg.norm(normal)
    return normal / length if length > 1e-9 else None, length / 2.0


def dense_track(track):
    """Track points at most 5 m apart, so that distance tests work with sparse source points."""
    track = np.asarray(track, dtype=np.float64)
    dense = [track[0]]
    for a, b in zip(track[:-1], track[1:]):
        steps = max(1, int(np.linalg.norm(b - a) / 5.0))
        if np.linalg.norm(b - a) < 200.0:   # not across the jump between the two directions
            dense.extend(a + (b - a) * (i + 1) / steps for i in range(steps))
        else:
            dense.append(b)
    return np.array(dense)


def buildings_from_features(features, ln02_to_local):
    """LoD2 roof and wall polygons per building in local metres: ({gid: [(kind, rings_local)]}, {gid: properties}).
    `features` are those of the layer bauten_dachmodell_3d (LV95, LN02), from wherever they were read."""
    buildings, properties_of = {}, {}
    origin = np.array([E0, N0, Z0])
    for feature in features:
        properties = feature["properties"]
        kind = properties.get("type")
        if kind not in ("RoofSurface", "WallSurface"):
            continue
        gid = properties.get("gid") or properties.get("objectid")
        for rings in polygons_of(feature):
            local = []
            for ring in rings:
                ring = np.asarray(ring, dtype=np.float64)
                if len(ring) > 1 and np.allclose(ring[0], ring[-1]):
                    ring = ring[:-1]
                if len(ring) < 3:
                    local = []
                    break
                ring = ring - origin
                ring[:, 2] += ln02_to_local
                local.append(ring)
            if local:
                buildings.setdefault(gid, []).append((kind, local))
                properties_of[gid] = properties
    return buildings, properties_of


def load_buildings(city_dir, track, ln02_to_local, building_range):
    """LoD2 polygons per building near the track: {gid: (centre xy, [(kind, rings_local)], properties)}."""
    buildings, properties_of = buildings_from_features(load_features(city_dir, "bauten_dachmodell_3d"), ln02_to_local)
    selected = {}
    track_xy = np.asarray(track)[::3, :2]
    for gid, polygons in buildings.items():
        points = np.vstack([ring for _, rings in polygons for ring in rings])
        centre = (points[:, :2].min(axis=0) + points[:, :2].max(axis=0)) / 2
        if np.linalg.norm(track_xy - centre, axis=1).min() <= building_range:
            selected[gid] = (centre, polygons, properties_of[gid])
    return selected


def group_buildings(buildings):
    """{(gx, gy): [(gid, polygons)]} in the order the buildings were read."""
    groups = {}
    for gid, (centre, polygons, _) in buildings.items():
        groups.setdefault((int(centre[0] // GROUP), int(centre[1] // GROUP)), []).append((gid, polygons))
    return groups


def group_name(key):
    return f"CB_{key[0]}_{key[1]}".replace("-", "m")


def pack(rects, density, atlas):
    """Shelf-packs rectangles (metres) into a square atlas. Returns pixel placements (x, y, w, h) or None."""
    gap = 3
    placements = [None] * len(rects)
    x = y = gap
    row_height = 0
    for index in sorted(range(len(rects)), key=lambda i: -rects[i][1]):
        w = max(2, int(math.ceil(rects[index][0] * density)))
        h = max(2, int(math.ceil(rects[index][1] * density)))
        if w > atlas - 2 * gap:
            return None
        if x + w + gap > atlas:
            x, y, row_height = gap, y + row_height + gap, 0
        if y + h + gap > atlas:
            return None
        placements[index] = (x, y, w, h)
        x += w + gap
        row_height = max(row_height, h)
    return placements


def faces_of(members, min_area=0.05):
    """Faces of buildings [(gid, polygons)] with their plane axes: dicts of gid, kind, rings, normal, u_axis
    (horizontal, along the face), v_axis (up the face), low (smallest u, v) and size (extent in u and v, metres).
    Faces smaller than min_area (m2) are left out."""
    faces = []
    for gid, polygons in members:
        for kind, rings in polygons:
            normal, area = newell_normal(rings[0])
            if normal is None or area < min_area:
                continue
            u_axis = np.cross([0.0, 0.0, 1.0], normal)
            if np.linalg.norm(u_axis) < 1e-3:
                u_axis = np.array([1.0, 0.0, 0.0])
            u_axis /= np.linalg.norm(u_axis)
            v_axis = np.cross(normal, u_axis)
            coords = np.vstack(rings)
            uv = np.column_stack([coords @ u_axis, coords @ v_axis])
            low = uv.min(axis=0)
            faces.append({"gid": gid, "kind": kind, "rings": rings, "normal": normal, "u_axis": u_axis,
                          "v_axis": v_axis, "low": low, "size": uv.max(axis=0) - low})
    return faces


def layout_group(members):
    """Faces of a building group and their places in the group's atlas.

    Returns (faces, placements, density, atlas). A face is a dict as in faces_of. A point p of the face lies at atlas
    pixel (px + (p.u_axis - low[0]) * density, py + (p.v_axis - low[1]) * density), row 0 at the bottom.
    """
    faces = faces_of(members)
    if not faces:
        return [], [], DENSITY, ATLAS // 4

    # Smallest texture that holds everything at full detail; if even the largest is too small, less detail.
    rects = [tuple(face["size"]) for face in faces]
    density, atlas = DENSITY, ATLAS // 4
    placements = pack(rects, density, atlas)
    while placements is None and atlas < ATLAS:
        atlas *= 2
        placements = pack(rects, density, atlas)
    while placements is None:
        density *= 0.88
        placements = pack(rects, density, atlas)
    return faces, placements, density, atlas
