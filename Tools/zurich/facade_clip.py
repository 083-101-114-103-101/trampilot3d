"""Window rows above the top of their wall are dropped (build_facades.py runs this before it writes the facades).

A recipe's window bands (window.ribbon, fill_bands) and a building's measured rows were spread over every wall of the
building, so the low wing of the Migros tower at Limmatplatz (walls 18.6 m high) carried curtain panels up to 71.6 m:
bands floating in the air beside the tower. A row stays only where its top is under the wall's top.

Parts with no wall of the built shells (RawData/zurich/build/CB_*.fbx) within a metre are left out too.

    python facade_clip.py      clips Content/Data/Facades_<section>.json in place and prints what it dropped
"""
import glob
import json
import os
import sys

import numpy as np

TOLERANCE = 0.15   # m a part may reach over the wall's top (cornices sit on it)


def clip_rows(buildings):
    """Drop rows of windows whose top is over their facade's height; returns how many rows went."""
    dropped = 0
    for building in buildings:
        for facade in building.get("facades", []):
            top = facade.get("height")
            if not top:
                continue
            kept_rules = []
            for rule in facade.get("rules", []):
                rows, size = rule.get("rows"), rule.get("size")
                if not rows or not size or "columns" not in rule:
                    kept_rules.append(rule)
                    continue
                keep = [j for j, v in enumerate(rows) if v + size[1] <= top + TOLERANCE]
                if len(keep) == len(rows):
                    kept_rules.append(rule)
                    continue
                dropped += len(rows) - len(keep)
                if not keep:
                    continue
                index = {j: k for k, j in enumerate(keep)}
                rule = dict(rule)
                rule["rows"] = [rows[j] for j in keep]
                rule["skip"] = [[i, index[j]] for i, j in rule.get("skip", []) if j in index]
                kept_rules.append(rule)
            facade["rules"] = kept_rules
    return dropped


VOXEL = 1.0      # m, the grid the shells' walls are sampled into
SAMPLE = 0.6     # m between two samples on a wall triangle


def _keys(points):
    q = np.floor(points / VOXEL).astype(np.int64) + (1 << 20)
    return (q[:, 0] << 42) | (q[:, 1] << 21) | q[:, 2]


def shell_voxels(paths):
    """The 1 m cells the upright walls of the given shells (CB_*.fbx, build_far.read_shells) pass through."""
    import build_far
    keys = []
    rng = np.random.default_rng(1)
    for path in paths:
        try:
            corners, slots, _ = build_far.read_shells(path)
        except Exception:
            continue
        normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        size = np.linalg.norm(normal, axis=1)
        keep = (size > 1e-6) & (np.abs(normal[:, 2]) < 0.3 * np.maximum(size, 1e-9))
        corners, area = corners[keep], size[keep] / 2.0
        if not len(corners):
            continue
        # random points over each triangle, about 3 per SAMPLE x SAMPLE square, and its corners and edge middles
        count = np.ceil(area / SAMPLE ** 2 * 3.0).astype(np.int64)
        which = np.repeat(np.arange(len(corners)), count)
        u, v = rng.random(len(which)), rng.random(len(which))
        flip = u + v > 1.0
        u[flip], v[flip] = 1.0 - u[flip], 1.0 - v[flip]
        a, b, c = corners[which, 0], corners[which, 1], corners[which, 2]
        keys.append(_keys(a + (b - a) * u[:, None] + (c - a) * v[:, None]))
        keys.append(_keys(corners.reshape(-1, 3)))
        keys.append(_keys(((corners + np.roll(corners, 1, axis=1)) / 2.0).reshape(-1, 3)))
    return np.unique(np.concatenate(keys)) if keys else np.zeros(0, dtype=np.int64)


def clip_unbacked(buildings, voxels):
    """Drop the parts (window, panel, door, shop front) with no shell wall within a metre of their middle: walls the
    facade analysis knows but the built shells lack (the Migros tower's narrow side facets); returns how many."""
    if not len(voxels):
        return 0
    offsets = np.array([(dx, dy, dz) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)], dtype=np.float64) * VOXEL
    dropped = 0
    for building in buildings:
        for facade in building.get("facades", []):
            origin = np.asarray(facade["origin"], dtype=np.float64)
            along = np.array([facade["direction"][0], facade["direction"][1], 0.0])
            for rule in facade.get("rules", []):
                if "columns" not in rule or not rule.get("rows") or not rule.get("size"):
                    continue
                skip = {(int(i), int(j)) for i, j in rule.get("skip", [])}
                cells = [(i, j) for i in range(len(rule["columns"])) for j in range(len(rule["rows"])) if (i, j) not in skip]
                if not cells:
                    continue
                middles = np.array([origin + along * rule["columns"][i] + (0.0, 0.0, rule["rows"][j] + rule["size"][1] / 2)
                                    for i, j in cells])
                near = np.zeros(len(cells), dtype=bool)
                for offset in offsets:
                    k = _keys(middles + offset)
                    at = np.minimum(np.searchsorted(voxels, k), len(voxels) - 1)
                    near |= voxels[at] == k
                for (i, j), ok in zip(cells, near):
                    if not ok:
                        rule.setdefault("skip", []).append([i, j])
                        dropped += 1
    return dropped


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    for path in glob.glob(os.path.join(here, "..", "..", "Content", "Data", "Facades_*.json")):
        if path.endswith(".overrides.json"):
            continue
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
        dropped = clip_rows(document.get("buildings", []))
        shells = glob.glob(os.path.join(here, "..", "..", "RawData", "zurich", "build", "CB_*.fbx"))
        unbacked = clip_unbacked(document.get("buildings", []), shell_voxels(shells))
        print(f"facade-clip: {unbacked} parts with no shell wall behind them left out")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(document, handle, separators=(",", ":"))
        print(f"facade-clip: {os.path.basename(path)}: {dropped} rows over their wall's top dropped")


if __name__ == "__main__":
    sys.exit(main())
