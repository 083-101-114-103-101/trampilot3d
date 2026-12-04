"""Fetch blocks and the per-cell reader of the city-wide build (Docs/citywide-pipeline.md, section 3).

The city is fetched in blocks of 8 x 8 cells (2048 m, anchored at the game's origin like the cells):
block (bx, by) holds the cells ix = 8 bx .. 8 bx + 7, iy = 8 by .. 8 by + 7; its id is B_<bx>_<by> with "m" for
minus. `fetch_city.py --blocks` writes RawData/zurich/blocks/<block>/<layer>.geojson; a cell reads the one to
four blocks its square plus margin touches:

    from cell_data import cell_features
    roofs = cell_features("C_0_0", "bauten_dachmodell_3d", margin=64.0)     # GeoJSON features, LV95, no doubles
    tiles = terrain_tiles(cell_bounds("C_0_0", 64.0), "swissalti3d")        # the 1 km GeoTIFFs under the cell

    python cell_data.py C_0_0 bauten_dachmodell_3d --margin 64    # counts what a cell would read
    python cell_data.py --stats                                   # per layer: features in the city, the belt, in all

A feature that crosses a block edge is stored in every block it touches; the reader keeps it once (same
geometry and properties). The block files are ordinary GeoJSON with one feature per line, each line starting with the
feature's box, so the reader parses only the features in reach and never holds a whole block in memory.

Standard library only (any Python 3.9+).
"""
import argparse
import hashlib
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RAW_DIR = os.path.normpath(os.path.join(HERE, "..", "..", "RawData", "zurich"))
CELLS_FILE = os.path.join(RAW_DIR, "cells.json")
BLOCKS_DIR = os.path.join(RAW_DIR, "blocks")
MANIFEST = os.path.join(BLOCKS_DIR, "manifest.json")
BLOCK_CELLS = 8          # cells per block side: 8 x 256 m = 2048 m
MARGIN = 64.0            # what a cell reads beyond its square (design, section 4)

_cells = None


def load_cells(path=CELLS_FILE):
    """The document of city_cells.py, with "by_id" added."""
    global _cells
    if _cells is None or _cells["_path"] != path:
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
        document["_path"] = path
        document["by_id"] = {cell["id"]: cell for cell in document["cells"]}
        _cells = document
    return _cells


def block_id(bx, by):
    return f"B_{bx}_{by}".replace("-", "m")


def block_bounds(bx, by, grid):
    """[east0, north0, east1, north1] in LV95."""
    size = grid["cell"] * BLOCK_CELLS
    east0, north0 = grid["origin"][0] + bx * size, grid["origin"][1] + by * size
    return [east0, north0, east0 + size, north0 + size]


def blocks(document=None):
    """{block id: {id, bx, by, bounds, cells: {city, belt}, route_dist}} of every block that holds a cell,
    nearest to today's route first."""
    document = document or load_cells()
    found = {}
    for cell in document["cells"]:
        bx, by = cell["ix"] // BLOCK_CELLS, cell["iy"] // BLOCK_CELLS
        block = found.setdefault((bx, by), {
            "id": block_id(bx, by), "bx": bx, "by": by, "bounds": block_bounds(bx, by, document["grid"]),
            "cells": {"city": 0, "belt": 0}, "route_dist": float("inf")})
        block["cells"][cell["zone"]] += 1
        if cell["route_dist"] >= 0.0:
            block["route_dist"] = min(block["route_dist"], cell["route_dist"])
    ordered = sorted(found.values(), key=lambda b: (b["route_dist"], b["by"], b["bx"]))
    for block in ordered:
        if math.isinf(block["route_dist"]):
            block["route_dist"] = -1.0
    return {block["id"]: block for block in ordered}


def route_blocks(ring=0, document=None):
    """Ids of the blocks today's route crosses, plus `ring` rings of neighbouring blocks (those that hold cells)."""
    every = blocks(document)
    under = {(b["bx"], b["by"]) for b in every.values() if b["route_dist"] == 0.0}
    return [b["id"] for b in every.values()
            if any(abs(b["bx"] - x) <= ring and abs(b["by"] - y) <= ring for x, y in under)]


def blocks_touching(bounds, document=None):
    """Ids of the blocks a box [east0, north0, east1, north1] reaches into (whether fetched or not)."""
    grid = (document or load_cells())["grid"]
    size = grid["cell"] * BLOCK_CELLS
    bx0 = math.floor((bounds[0] - grid["origin"][0]) / size)
    bx1 = math.floor((bounds[2] - grid["origin"][0]) / size)
    by0 = math.floor((bounds[1] - grid["origin"][1]) / size)
    by1 = math.floor((bounds[3] - grid["origin"][1]) / size)
    return [block_id(bx, by) for by in range(by0, by1 + 1) for bx in range(bx0, bx1 + 1)]


# ---- features -------------------------------------------------------------------------------------------------

def feature_box(feature):
    """[east0, north0, east1, north1] of a feature's geometry, None without one."""
    box = [math.inf, math.inf, -math.inf, -math.inf]

    def visit(node):
        if node and isinstance(node[0], (int, float)):
            box[0], box[1] = min(box[0], node[0]), min(box[1], node[1])
            box[2], box[3] = max(box[2], node[0]), max(box[3], node[1])
        else:
            for child in node or []:
                visit(child)

    geometry = feature.get("geometry") or {}
    for part in geometry.get("geometries") or [geometry]:
        visit(part.get("coordinates"))
    return None if math.isinf(box[0]) else box


def feature_key(feature):
    """What makes a feature the same feature in two blocks: its geometry and its properties. Not the WFS id:
    that is the row number (objectid), and the city renumbers the rows when it reloads a dataset (seen on the
    Amtliche Vermessung between two days), so two blocks fetched on different days would not agree."""
    properties = {key: value for key, value in (feature.get("properties") or {}).items() if key != "objectid"}
    text = json.dumps([feature.get("geometry"), properties], sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(text.encode("utf-8")).digest()


def feature_line(feature):
    """The feature as one line of a block file: its box first, so a reader can skip it without parsing it."""
    record = {"bbox": feature_box(feature)}
    record.update((key, value) for key, value in feature.items() if key != "bbox")
    return json.dumps(record, separators=(",", ":"), ensure_ascii=False)


def _line_box(line):
    """The box at the start of a feature line; None when the line has none (then the feature is always read)."""
    if not line.startswith('{"bbox":['):
        return None
    end = line.find("]", 9)
    try:
        return [float(v) for v in line[9:end].split(",")]
    except ValueError:
        return None


def read_block(block, layer, bounds=None, blocks_dir=BLOCKS_DIR, containing=None):
    """Yields the features of one block file, only those whose box touches `bounds` when given.
    `containing`: pieces of text, e.g. ['"gid":"z45b11bb3000054f0"']; then only the lines that hold one of them
    are parsed (to fetch the rest of a few known buildings from far around without reading everything there).
    A block or layer that was not fetched yields nothing."""
    path = os.path.join(blocks_dir, block, layer + ".geojson")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if not line.startswith('{"bbox":'):
                continue                      # the head and the tail of the collection
            if bounds is not None:
                box = _line_box(line)
                if box is not None and (box[2] < bounds[0] or box[0] > bounds[2]
                                        or box[3] < bounds[1] or box[1] > bounds[3]):
                    continue
            if containing is not None and not any(piece in line for piece in containing):
                continue
            yield json.loads(line.rstrip().rstrip(","))


def features_in(bounds, layer, blocks_dir=BLOCKS_DIR, document=None, containing=None):
    """Features of a layer whose box touches [east0, north0, east1, north1], each once; with `containing` only
    those whose line holds one of these pieces of text (see read_block)."""
    seen, features = set(), []
    for block in blocks_touching(bounds, document):
        for feature in read_block(block, layer, bounds, blocks_dir, containing):
            key = feature_key(feature)
            if key not in seen:
                seen.add(key)
                features.append(feature)
    return features


def cell_bounds(cell, margin=0.0, document=None):
    """Box of a cell (id or record) grown by `margin` metres."""
    if isinstance(cell, str):
        cell = (document or load_cells())["by_id"][cell]
    east0, north0, east1, north1 = cell["bounds"]
    return [east0 - margin, north0 - margin, east1 + margin, north1 + margin]


def cell_features(cell, layer, margin=MARGIN, blocks_dir=BLOCKS_DIR):
    """Features of a layer in reach of a cell (id or record): its square plus `margin`, each feature once."""
    return features_in(cell_bounds(cell, margin), layer, blocks_dir)


def missing_blocks(cell, layer, margin=MARGIN, blocks_dir=BLOCKS_DIR):
    """Blocks in reach of the cell that hold cells but whose layer file is not there (not fetched yet)."""
    every = blocks()
    return [block for block in blocks_touching(cell_bounds(cell, margin))
            if block in every and not os.path.isfile(os.path.join(blocks_dir, block, layer + ".geojson"))]


# ---- raster tiles ---------------------------------------------------------------------------------------------

TILES_DIR = os.path.join(RAW_DIR, "terrain", "tiles")


def terrain_tiles(bounds, product="swissalti3d", tiles_dir=TILES_DIR):
    """[((E km, N km), path or None)] of the 1 km GeoTIFFs of fetch_terrain.py --tiles under a box, None where
    the tile is not on disk. product: "swissalti3d" (ground) or "swisssurface3d" (ground, roofs, tree tops).
    A tile covers east E km .. + 1000 m, north N km .. + 1000 m, 2000 x 2000 values, row 0 at the north edge."""
    with open(os.path.join(tiles_dir, "index.json"), encoding="utf-8") as handle:
        known = json.load(handle)["products"][product]["tiles"]
    found = []
    for n in range(math.floor(bounds[1] / 1000.0), math.floor(bounds[3] / 1000.0) + 1):
        for e in range(math.floor(bounds[0] / 1000.0), math.floor(bounds[2] / 1000.0) + 1):
            tile = known.get(f"{e}-{n}")
            path = os.path.join(tiles_dir, tile["file"]) if tile else None
            found.append(((e, n), path if path and os.path.isfile(path) else None))
    return found


# ---- statistics -----------------------------------------------------------------------------------------------

def layer_stats(layer, document=None, blocks_dir=BLOCKS_DIR):
    """Unique features of a layer over all blocks, split by the zone of the cell that holds the middle of the
    feature's box ("city", "belt", "outside" = in a fetched block but in no cell), "belt_blocks" = in a block
    without any city cell, and for the belt the largest distance of such a cell from the city."""
    document = document or load_cells()
    grid = document["grid"]
    zone_of = {(cell["ix"], cell["iy"]): cell for cell in document["cells"]}
    seen = set()
    stats = {"all": 0, "city": 0, "belt": 0, "outside": 0, "belt_blocks": 0, "belt_reach": 0.0, "belt_by_dist": {}}
    every = blocks(document)
    belt_only = {(b["bx"], b["by"]) for b in every.values() if b["cells"]["city"] == 0}
    for block in every.values():
        for feature in read_block(block["id"], layer, None, blocks_dir):
            key = feature_key(feature)
            if key in seen:
                continue
            seen.add(key)
            stats["all"] += 1
            box = feature.get("bbox")
            if not box:
                stats["outside"] += 1
                continue
            ix = math.floor(((box[0] + box[2]) / 2.0 - grid["origin"][0]) / grid["cell"])
            iy = math.floor(((box[1] + box[3]) / 2.0 - grid["origin"][1]) / grid["cell"])
            stats["belt_blocks"] += (ix // BLOCK_CELLS, iy // BLOCK_CELLS) in belt_only
            cell = zone_of.get((ix, iy))
            if cell is None:
                stats["outside"] += 1
                continue
            stats[cell["zone"]] += 1
            if cell["zone"] == "belt":
                stats["belt_reach"] = max(stats["belt_reach"], cell["city_dist"])
                band = f"{int(cell['city_dist'] // 250) * 250}-{int(cell['city_dist'] // 250) * 250 + 250} m"
                stats["belt_by_dist"][band] = stats["belt_by_dist"].get(band, 0) + 1
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("cell", nargs="?", help="cell id, e.g. C_0_0")
    parser.add_argument("layer", nargs="?", help="layer name, e.g. bauten_dachmodell_3d")
    parser.add_argument("--margin", type=float, default=MARGIN)
    parser.add_argument("--stats", action="store_true", help="count every fetched layer by zone")
    args = parser.parse_args()
    if args.stats:
        with open(MANIFEST, encoding="utf-8") as handle:
            layers = list(json.load(handle)["layers"])
        if args.layer or args.cell:
            layers = [args.layer or args.cell]
        print(f"{'layer':34s} {'unique':>9s} {'city':>9s} {'belt':>8s} {'outside':>8s} {'belt reach':>10s}")
        for layer in layers:
            s = layer_stats(layer)
            print(f"{layer:34s} {s['all']:9d} {s['city']:9d} {s['belt']:8d} {s['outside']:8d} {s['belt_reach']:8.0f} m"
                  f"  belt-only blocks: {s['belt_blocks']}  {json.dumps(s['belt_by_dist'], sort_keys=True)}", flush=True)
        return
    if not args.cell or not args.layer:
        parser.error("give a cell id and a layer, or --stats")
    features = cell_features(args.cell, args.layer, args.margin)
    bounds = cell_bounds(args.cell, args.margin)
    print(f"cell-data: {args.cell} + {args.margin:.0f} m = {[round(v) for v in bounds]}, blocks "
          f"{blocks_touching(bounds)}: {len(features)} features of {args.layer}")
    missing = missing_blocks(args.cell, args.layer, args.margin)
    if missing:
        print(f"cell-data: not fetched yet: {missing}")
        sys.exit(2)


if __name__ == "__main__":
    main()
