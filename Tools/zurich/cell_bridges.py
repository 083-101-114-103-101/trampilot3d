"""Bridge decks for the city cells (build_cell.py).

The cells' ground is swissALTI3D, the bare ground: under a bridge it shows the river or the road below, and the
roof model has no bridges. So the Limmat and Sihl bridges, the railway and road overpasses and the footbridges
were missing from the city: from the Münsterbrücke one stood on the water.

From the data:
  outline  the land survey's single objects (av_ei_flaechenelement_a), art "Bruecke_Passerelle": the deck seen
           from above
  height   the ground where the deck meets the land. Along the bridge's long axis, the deck runs straight from
           the ground at one end to the ground at the other (the median of the outline's first and last tenth),
           and never lower than DECK_CLEAR above the ground under it.
Each bridge comes as a pseudo-building {gid: (polygons, properties)} like the roof model's: the deck top as a
RoofSurface, its underside facing down, and the deck's edges as WallSurfaces. properties["source"] is "bridge":
build_cell.py neither pulls these walls down to the ground nor colours them like houses.
"""
import numpy as np

import cell_data
from frame import E0, N0

LAYER = "av_ei_flaechenelement_a"
KIND = "Bruecke_Passerelle"
DECK = 1.0              # m from the deck top to its underside (a slab with its edge beams)
PARAPET = 1.0           # m of parapet along the long sides, above the deck
DECK_CLEAR = 0.4        # m: the deck stands at least this far above the ground under it
STEP = 1.0              # m between the points along the outline where the ground is read
CONCRETE = (0.62, 0.61, 0.58)   # sRGB, weathered concrete and sandstone, as the route's bridges
ROAD = (0.33, 0.33, 0.34)       # sRGB, the deck's asphalt (and its underside)


def _ring(feature):
    geometry = feature["geometry"]
    polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    rings = []
    for polygon in polygons:
        ring = np.asarray(polygon[0], dtype=np.float64)[:, :2] - (E0, N0)
        if len(ring) > 1 and np.allclose(ring[0], ring[-1]):
            ring = ring[:-1]
        if len(ring) >= 3:
            rings.append(ring)
    return rings


def _area(ring):
    x, y = ring[:, 0], ring[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _deck_heights(ring, ground):
    """Deck top height at each vertex of the ring: straight from end to end along the long axis."""
    centre = ring.mean(axis=0)
    _, _, axes = np.linalg.svd(ring - centre, full_matrices=False)
    axis = axes[0]
    # points round the outline, every STEP metres
    following = np.roll(ring, -1, axis=0)
    dense = []
    for a, b in zip(ring, following):
        n = max(1, int(np.ceil(np.linalg.norm(b - a) / STEP)))
        dense.append(a + (b - a) * (np.arange(n) / n)[:, None])
    dense = np.vstack(dense)
    s = (dense - centre) @ axis
    h = ground(dense[:, 0], dense[:, 1])
    length = s.max() - s.min()
    ends = length * 0.1
    low_end = h[s <= s.min() + ends]
    high_end = h[s >= s.max() - ends]
    z0, z1 = float(np.median(low_end)), float(np.median(high_end))
    sv = (ring - centre) @ axis
    t = np.clip((sv - s.min()) / max(length, 1e-6), 0.0, 1.0)
    top = z0 + (z1 - z0) * t
    # never into the ground: lift the whole deck where the ground under it stands higher
    td = np.clip((s - s.min()) / max(length, 1e-6), 0.0, 1.0)
    lift = float(np.max(h + DECK_CLEAR - (z0 + (z1 - z0) * td)))
    if lift > 0.0:
        top = top + lift
    return top, axis, centre


def bridges_of(cell, ground, skip=None):
    """({gid: (polygons, properties)}, stats) of the bridges whose outline centre lies in the cell.
    ground(x, y) -> bare ground heights (local). skip(x, y) -> True where the route build shows its own ground."""
    x0, y0, x1, y1 = (cell["bounds"][0] - E0, cell["bounds"][1] - N0, cell["bounds"][2] - E0, cell["bounds"][3] - N0)
    owned, stats = {}, {"bridges": 0, "left_to_route": 0, "area_m2": 0.0}
    for feature in cell_data.cell_features(cell, LAYER):
        properties = feature.get("properties", {})
        if properties.get("art_txt") != KIND:
            continue
        for number, ring in enumerate(_ring(feature)):
            centre = (ring.min(axis=0) + ring.max(axis=0)) / 2
            if not (x0 <= centre[0] < x1 and y0 <= centre[1] < y1):
                continue
            if skip is not None and skip(float(centre[0]), float(centre[1])):
                stats["left_to_route"] += 1
                continue
            if _area(ring) < 0:
                ring = ring[::-1]          # anticlockwise seen from above: the top faces up
            area = _area(ring)
            if area < 4.0:
                continue
            top, axis, middle = _deck_heights(ring, ground)
            under = top - DECK
            polygons = [("RoofSurface", [np.column_stack([ring, top])]),
                        ("RoofSurface", [np.column_stack([ring, under])[::-1]])]
            # the deck's edges, and a parapet along the long sides (edges running with the bridge's axis)
            for i in range(len(ring)):
                j = (i + 1) % len(ring)
                a, b = ring[i], ring[j]
                edge = b - a
                length = float(np.linalg.norm(edge))
                if length < 0.05:
                    continue
                along = abs(float(edge @ axis)) / length > 0.8
                high = PARAPET if along and length > 2.0 else 0.0
                quad = np.array([[a[0], a[1], under[i]], [b[0], b[1], under[j]],
                                 [b[0], b[1], top[j] + high], [a[0], a[1], top[i] + high]])
                polygons.append(("WallSurface", [quad]))
            gid = f"bridge_{properties.get('objectid', properties.get('gid', id(feature)))}_{number}"
            owned[gid] = (polygons, {"source": "bridge", "art_txt": KIND, "gid": gid})
            stats["bridges"] += 1
            stats["area_m2"] += round(area, 1)
    stats["area_m2"] = round(stats["area_m2"], 1)
    return owned, stats


# ---- the survey's other single objects: walls, fountains, landing stages --------------------------------------

# art -> (source tag, height above the higher ground along the outline, slab thickness or None for a solid down to
# the ground, wall sRGB, top sRGB). Walls: the survey draws garden and retaining walls alike as thin outlines with
# no height; standing 0.9 m over the higher side they read as either (a retaining wall's top as a low parapet).
OBJECTS = {
    "Mauer.Mauer": ("wall", 0.9, None, (0.66, 0.64, 0.60), (0.58, 0.57, 0.54)),
    "Brunnen": ("fountain", 0.7, None, (0.60, 0.59, 0.56), (0.30, 0.38, 0.40)),     # stone basin, water in it
    "Landungssteg": ("pier", 0.0, 0.5, (0.45, 0.40, 0.34), (0.50, 0.44, 0.36)),      # timber deck at quay level
}


def objects_of(cell, ground, skip=None):
    """({gid: (polygons, properties)}, stats) of the survey's walls, fountains and landing stages whose outline
    centre lies in the cell, as prisms: a solid from below the ground to its top, or a slab (a landing stage)."""
    x0, y0, x1, y1 = (cell["bounds"][0] - E0, cell["bounds"][1] - N0, cell["bounds"][2] - E0, cell["bounds"][3] - N0)
    owned = {}
    stats = {tag: 0 for tag, *_ in OBJECTS.values()}
    stats["left_to_route"] = 0
    for feature in cell_data.cell_features(cell, LAYER):
        properties = feature.get("properties", {})
        spec = OBJECTS.get(properties.get("art_txt"))
        if spec is None:
            continue
        tag, rise, slab, wall_colour, top_colour = spec
        for number, ring in enumerate(_ring(feature)):
            centre = (ring.min(axis=0) + ring.max(axis=0)) / 2
            if not (x0 <= centre[0] < x1 and y0 <= centre[1] < y1):
                continue
            if skip is not None and skip(float(centre[0]), float(centre[1])):
                stats["left_to_route"] += 1
                continue
            if _area(ring) < 0:
                ring = ring[::-1]
            if _area(ring) < 0.3:
                continue
            following = np.roll(ring, -1, axis=0)
            dense = []
            for a, b in zip(ring, following):
                n = max(1, int(np.ceil(np.linalg.norm(b - a) / STEP)))
                dense.append(a + (b - a) * (np.arange(n) / n)[:, None])
            dense = np.vstack(dense)
            h = ground(dense[:, 0], dense[:, 1])
            top = float(np.max(h)) + rise
            foot = top - slab if slab else float(np.min(h)) - 0.3
            if top - foot < 0.2:
                continue
            polygons = [("RoofSurface", [np.column_stack([ring, np.full(len(ring), top)])])]
            if slab:
                polygons.append(("RoofSurface", [np.column_stack([ring, np.full(len(ring), foot)])[::-1]]))
            for i in range(len(ring)):
                a, b = ring[i], ring[(i + 1) % len(ring)]
                if np.linalg.norm(b - a) < 0.02:
                    continue
                polygons.append(("WallSurface", [np.array([[a[0], a[1], foot], [b[0], b[1], foot],
                                                           [b[0], b[1], top], [a[0], a[1], top]])]))
            gid = f"{tag}_{properties.get('objectid', properties.get('gid', id(feature)))}_{number}"
            owned[gid] = (polygons, {"source": "bridge", "kind": tag, "art_txt": properties.get("art_txt"), "gid": gid,
                                     "wall": wall_colour, "top": top_colour})
            stats[tag] += 1
    return owned, stats
