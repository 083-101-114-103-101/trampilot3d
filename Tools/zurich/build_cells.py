"""Driver of the city-wide build at level C0: runs build_cell.py over the cells of RawData/zurich/cells.json in
one Blender process and skips every cell whose inputs did not change.

    blender --background --factory-startup --python Tools/zurich/build_cells.py --                 # all 2293 cells
    blender --background --factory-startup --python Tools/zurich/build_cells.py -- C_1_2 C_1_1     # these
    ... -- --zone city | --near-route 600 | --limit 50 | --force | --dry-run
    ... -- --reason "belt buildings"      # only the cells that would be rebuilt for this reason
    ... -- --reason "fresh buildings"     # (the cells built are listed in cells/fresh_buildings_cells.txt)
    ... -- --reason "colours"             # (the cells built are listed in cells/colours_cells.txt)

RawData/zurich/cells/manifest.json holds per cell what the build read and what it wrote:

  * "reads": every feature read the build made (layer, box, digest of the features in that box; and the ids
    asked for, when only the rest of some long buildings was fetched from far around). The digest is over
    geometry and properties (cell_data.feature_key), not over ids or the order.
  * "tiles": the swissALTI3D tiles it opened; their SHA-256 comes from terrain/tiles/index.json.
  * "source": digest of the source text of build_cell.py and what it imports.
  * "owned", "route_buildings": the buildings whose centre lies in the cell, and those of them left to the route
    build (Content/Data/Facades_<route>.json). A cell is rebuilt when that second list would come out different.
  * "route_ground": the ground tiles of the route build over the cell (its ground and trees are left out there);
    a cell is rebuilt when they change.
  * "buildings3d": digest of the ids of the swissBUILDINGS3D buildings beyond the city border whose centre lies
    in the cell (RawData/zurich/buildings3d/index.json, fetch_buildings3d.py). A cell is rebuilt when it differs
    ("belt buildings"): that is how the belt got its buildings without building the city again.
  * "fresh": digest of what fresh_buildings.py says for the cell (RawData/zurich/fresh/index.json): the survey
    buildings the roof model lacks whose centre lies in it, which of them the route build has built, and which
    of its LoD2 buildings are demolished. A cell is rebuilt when it differs ("fresh buildings").
  * "colours": digest of the measured wall and roof colours of the buildings the cell shows ("shown"), from
    RawData/zurich/colours/index.json (colour_table.py). A cell is rebuilt when it differs ("colours"); the cells
    built for it are listed in cells/colours_cells.txt.
  * "input": one digest over the source, the cell, the digests of the block files behind the reads
    (blocks/manifest.json) and the tiles. This is the quick test: equal and the outputs on disk -> skipped
    without reading anything.

When the quick test fails only because a block was fetched again, the recorded reads are made once more and
their digests compared: a cell whose own features are the same is not rebuilt (a block is 64 cells). A changed
script rebuilds every cell.
"""
import argparse
import hashlib
import inspect
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bpy  # noqa: E402
import build_cell  # noqa: E402
import cell_lamps  # noqa: E402
import cell_tram  # noqa: E402
import cell_parked  # noqa: E402
import cell_trees  # noqa: E402
import build_street  # noqa: E402
import cell_data  # noqa: E402
import frame  # noqa: E402
import fresh_buildings  # noqa: E402
import geo_utils  # noqa: E402
import lod2  # noqa: E402

MANIFEST = os.path.join(build_cell.OUT_DIR, "manifest.json")


def log(message):
    print(f"build-cells: {message}", flush=True)


def sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:24]


def source_digest():
    """The scripts a C0 cell is made by. Of build_street.py only the three functions used, so that work on the
    route's street does not rebuild the city."""
    digest = hashlib.sha256()
    for module in (build_cell, lod2, geo_utils, frame, cell_data, fresh_buildings):
        with open(module.__file__, "rb") as handle:
            digest.update(handle.read().replace(b"\r\n", b"\n"))
    for function in (build_street.number, build_street.points_of, build_street.tree_kind):
        digest.update(inspect.getsource(function).encode("utf-8"))
    return digest.hexdigest()[:24]


class Inputs:
    """Stands between build_cell.py and cell_data.py and notes what a cell reads."""

    def __init__(self):
        self.reads, self.tiles = [], set()
        with open(os.path.join(cell_data.TILES_DIR, "index.json"), encoding="utf-8") as handle:
            self.tile_index = json.load(handle)["products"]["swissalti3d"]["tiles"]
        with open(cell_data.MANIFEST, encoding="utf-8") as handle:
            self.blocks = json.load(handle)["blocks"]
        self._terrain_tiles = cell_data.terrain_tiles
        self.buildings3d = {}
        index = os.path.join(cell_data.RAW_DIR, "buildings3d", "index.json")
        if os.path.isfile(index):
            with open(index, encoding="utf-8") as handle:
                self.buildings3d = json.load(handle).get("cells") or {}
        cell_data.features_in = self.features_in
        cell_data.terrain_tiles = self.terrain_tiles

    def start(self):
        self.reads, self.tiles = [], set()

    def features_in(self, bounds, layer, blocks_dir=cell_data.BLOCKS_DIR, document=None, containing=None):
        """As cell_data.features_in, and the digest of what was returned."""
        seen, features = set(), []
        for block in cell_data.blocks_touching(bounds, document):
            for feature in cell_data.read_block(block, layer, bounds, blocks_dir, containing):
                key = cell_data.feature_key(feature)
                if key not in seen:
                    seen.add(key)
                    features.append(feature)
        digest = hashlib.sha1(b"".join(sorted(seen))).hexdigest()[:20]
        self.reads.append([layer, [round(v, 2) for v in bounds], digest] + ([list(containing)] if containing is not None else []))
        return features

    def terrain_tiles(self, bounds, product="swissalti3d", tiles_dir=cell_data.TILES_DIR):
        found = self._terrain_tiles(bounds, product, tiles_dir)
        self.tiles.update(f"{e}-{n}" for (e, n), _ in found)
        return found

    def tile_digests(self, tiles):
        return [[tile, (self.tile_index.get(tile) or {}).get("sha256", "")[:16]] for tile in sorted(tiles)]

    def block_digests(self, reads):
        """[layer, block, digest of that block file] behind the reads, each once."""
        found = set()
        for layer, bounds, *_ in reads:
            for block in cell_data.blocks_touching(bounds):
                entry = ((self.blocks.get(block) or {}).get("layers") or {}).get(layer) or {}
                found.add((layer, block, entry.get("digest", "")))
        return sorted(found)

    def belt_buildings(self, cell_id):
        """Digest of the swissBUILDINGS3D buildings the cell owns; "" when it owns none."""
        return (self.buildings3d.get(cell_id) or [0, ""])[1]

    def quick(self, source, cell, reads, tiles):
        return sha([source, build_cell.LEVEL, cell["id"], cell["bounds"], self.block_digests(reads), self.tile_digests(tiles)])

    def replay(self, reads):
        """True when the recorded reads give the same features today."""
        for layer, bounds, digest, *containing in reads:
            self.features_in(bounds, layer, containing=containing[0] if containing else None)
            if self.reads[-1][2] != digest:
                return False
        return True


def outputs_there(cell_id, entry):
    folder = os.path.join(build_cell.OUT_DIR, cell_id)
    return all(os.path.isfile(os.path.join(folder, name)) and os.path.getsize(os.path.join(folder, name)) == o["bytes"]
               for name, o in (entry.get("outputs") or {"-": {"bytes": -1}}).items())


def save(manifest):
    temporary = MANIFEST + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, separators=(",", ":"))
    os.replace(temporary, MANIFEST)


def main():
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(prog="build_cells.py", description="Level C0 over the cells of the city, incremental.")
    parser.add_argument("cells", nargs="*", help="cell ids; none = all cells")
    parser.add_argument("--zone", choices=("city", "belt"))
    parser.add_argument("--near-route", type=float, metavar="M", help="only cells within M metres of the route")
    parser.add_argument("--limit", type=int, default=0, help="stop after building this many cells")
    parser.add_argument("--force", action="store_true", help="rebuild even when nothing changed")
    parser.add_argument("--dry-run", action="store_true", help="say what would be rebuilt and why")
    parser.add_argument("--reason", help='only cells that would be rebuilt for this reason, e.g. "belt buildings"')
    args = parser.parse_args(arguments)

    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    document = cell_data.load_cells()
    cells = [document["by_id"][name] for name in args.cells] or list(document["cells"])
    if args.zone:
        cells = [c for c in cells if c["zone"] == args.zone]
    if args.near_route is not None:
        cells = [c for c in cells if 0.0 <= c["route_dist"] <= args.near_route]

    os.makedirs(build_cell.OUT_DIR, exist_ok=True)
    manifest = {"version": 1, "level": build_cell.LEVEL, "cells": {}}
    if os.path.isfile(MANIFEST):
        with open(MANIFEST, encoding="utf-8") as handle:
            manifest = json.load(handle)
    source = source_digest()
    inputs = Inputs()
    terrain = build_cell.CityTerrain()
    route = build_cell.route_building_ids()
    log(f"level {build_cell.LEVEL}, {len(cells)} cells, source {source}, {len(manifest['cells'])} cells in the manifest")

    started = saved = time.perf_counter()
    built, skipped, other, same_features, reasons, failed, built_ids = 0, 0, 0, 0, {}, [], []
    buildings = trees = written = 0
    for index, cell in enumerate(cells):
        entry = manifest["cells"].get(cell["id"])
        reason = None
        if args.force:
            reason = "forced"
        elif entry is None:
            reason = "new"
        elif inputs.belt_buildings(cell["id"]) != entry.get("buildings3d", ""):
            reason = "belt buildings"
        elif fresh_buildings.cell_state(cell["id"], entry.get("owned", []), route) != entry.get("fresh", ""):
            reason = "fresh buildings"
        elif build_cell.colour_state(entry.get("shown", entry.get("owned", []))) != entry.get("colours", ""):
            reason = "colours"
        elif not outputs_there(cell["id"], entry):
            reason = "outputs missing"
        elif sorted(set(entry.get("owned", [])) & route) != entry.get("route_buildings", []):
            reason = "route buildings changed"
        elif build_cell.route_ground_in(cell) != entry.get("route_ground", []):
            reason = "route ground changed"
        elif entry.get("input") != inputs.quick(source, cell, entry["reads"], entry["tiles"]):
            if entry.get("source") != source:
                reason = "scripts changed"
            elif entry.get("tile_digests") != inputs.tile_digests(entry["tiles"]):
                reason = "terrain changed"
            elif not inputs.replay(entry["reads"]):
                reason = "features changed"
            else:                                   # a block was fetched again, this cell's features are the same
                same_features += 1
                if not args.dry_run:
                    entry["input"] = inputs.quick(source, cell, entry["reads"], entry["tiles"])
        if reason is None:
            skipped += 1
            continue
        if args.reason and reason != args.reason:
            other += 1
            continue
        reasons[reason] = reasons.get(reason, 0) + 1
        if args.dry_run:
            log(f"{cell['id']}: would build ({reason})")
            continue
        inputs.start()
        try:
            record, _, _ = build_cell.build_cell(cell, terrain)
        except Exception as error:  # noqa: BLE001
            failed.append(cell["id"])
            log(f"ERROR {cell['id']}: {type(error).__name__}: {error}")
            continue
        # the laser trees (cell_trees.py) go back into the new trees.json at once, so a rebuild no longer drops them;
        # the manifest then holds the size with them, and the cell is not taken for damaged next time
        try:
            planted = cell_trees.add_to_cell(cell)
            trees_out = record["outputs"].get("trees.json")
            path = os.path.join(build_cell.OUT_DIR, cell["id"], "trees.json")
            if trees_out is not None and os.path.isfile(path):
                trees_out["bytes"] = os.path.getsize(path)
            record["stats"]["trees"] += int(planted.get("added", 0) or 0)
        except Exception as error:  # noqa: BLE001
            log(f"WARNING {cell['id']}: laser trees not added: {type(error).__name__}: {error}")
        # the parked cars (cell_parked.py) after the trees: a space under a tree stays empty
        try:
            cell_parked.write_cell(cell, record["outputs"])
        except Exception as error:  # noqa: BLE001
            log(f"WARNING {cell['id']}: parked cars not placed: {type(error).__name__}: {error}")
        try:
            cell_lamps.write_cell(cell, record["outputs"])
        except Exception as error:  # noqa: BLE001
            log(f"WARNING {cell['id']}: street lights not placed: {type(error).__name__}: {error}")
        try:
            cell_tram.write_cell(cell, record["outputs"])
        except Exception as error:  # noqa: BLE001
            log(f"WARNING {cell['id']}: tram network not placed: {type(error).__name__}: {error}")
        reads, tiles = list(inputs.reads), sorted(inputs.tiles)
        manifest["cells"][cell["id"]] = {
            "level": build_cell.LEVEL, "zone": cell["zone"], "source": source,
            "input": inputs.quick(source, cell, reads, tiles), "features": sha(sorted(reads)),
            "reads": reads, "tiles": tiles, "tile_digests": inputs.tile_digests(tiles),
            "owned": record["stages"]["shells"].get("ids", []),
            "route_buildings": record["stages"]["shells"].get("left_to_route", []),
            "route_ground": record["stages"]["ground"]["route_ground"],
            "buildings3d": inputs.belt_buildings(cell["id"]),
            "fresh": fresh_buildings.cell_state(cell["id"], record["stages"]["shells"].get("ids", []), route),
            "shown": record["stages"]["shells"].get("shown", []), "colours": record["stages"]["shells"].get("colours", ""),
            "done": record["done"], "seconds": record["seconds"], "peak_mb": record["peak_mb"],
            "stats": record["stats"], "outputs": record["outputs"]}
        built += 1
        built_ids.append(cell["id"])
        buildings += record["stats"]["buildings"]
        trees += record["stats"]["trees"]
        written += sum(o["bytes"] for o in record["outputs"].values())
        now = time.perf_counter()
        if built % 100 == 0:
            log(f"--- {index + 1} of {len(cells)} cells seen, {built} built, {skipped} unchanged, "
                f"{now - started:.0f} s, peak {build_cell.memory_mb()[1]:.0f} MB")
        if now - saved > 60.0:
            save(manifest)
            saved = now
        if args.limit and built >= args.limit:
            break

    seconds = time.perf_counter() - started
    _, peak = build_cell.memory_mb()
    summary = {"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "cells": len(cells), "built": built, "unchanged": skipped,
               "unchanged_after_reading": same_features, "reasons": reasons, "failed": failed,
               "seconds": round(seconds, 1), "peak_mb": round(peak), "buildings": buildings, "trees": trees,
               "bytes": written, "source": source}
    if args.reason:
        summary.update({"only_reason": args.reason, "left_for_other_reasons": other, "built_cells": built_ids})
    if not args.dry_run and reasons.get("fresh buildings"):
        # every cell fresh_buildings.py has something for (a building added, a demolished one gone, one left to the
        # route build), whenever it was built: their shells are to be imported again
        changed_ids = [cell["id"] for cell in document["cells"] if (manifest["cells"].get(cell["id"]) or {}).get("fresh")]
        with open(os.path.join(build_cell.OUT_DIR, "fresh_buildings_cells.txt"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(changed_ids) + "\n")
        log(f"{len(changed_ids)} cells with fresh or demolished buildings -> cells/fresh_buildings_cells.txt")
    if not args.dry_run and reasons.get("colours"):
        # every cell with a measured colour, whenever it was built: their shells are to be imported again
        changed_ids = [cell["id"] for cell in document["cells"] if (manifest["cells"].get(cell["id"]) or {}).get("colours")]
        with open(os.path.join(build_cell.OUT_DIR, "colours_cells.txt"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(changed_ids) + "\n")
        log(f"{len(changed_ids)} cells with measured colours -> cells/colours_cells.txt")
    if not args.dry_run:
        manifest["level"], manifest["source"] = build_cell.LEVEL, source
        manifest.setdefault("runs", []).append(summary)
        manifest["runs"] = manifest["runs"][-20:]
        save(manifest)
    if terrain.missing:
        log(f"WARNING: no swissALTI3D tile for {sorted(terrain.missing)}")
    if other:
        log(f"{other} cells that need building for another reason than '{args.reason}' were left as they are")
    log(f"done: {built} built ({reasons}), {skipped} unchanged ({same_features} of them after reading their features), "
        f"{len(failed)} failed, {seconds:.0f} s, peak memory {peak:.0f} MB, {buildings} buildings, {trees} trees, "
        f"{written / 1e6:.0f} MB written")
    if failed:
        log(f"failed: {' '.join(failed)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
