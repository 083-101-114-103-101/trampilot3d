"""Downloads swisstopo's swissBUILDINGS3D 3.0 for the belt round the city (where the city's own LoD2 roof model
ends) and writes its buildings into the fetch blocks, so a cell reads them like any other layer.

    python fetch_buildings3d.py             # list, measure, download, write the block files; goes on where it stopped
    python fetch_buildings3d.py --list      # only list the tiles and their sizes
    python fetch_buildings3d.py --convert   # write the block files again from the tiles on disk

Any Python 3.9+ with numpy (Blender's bundled Python works). Only the standard library reads the data: the tiles
are taken as CityGML (zipped XML, read as a stream with xml.etree), not as file geodatabase or DWG, which would
need GDAL.

Source: swissBUILDINGS3D 3.0, (c) swisstopo, open government data (source must be named). STAC API of
data.geo.admin.ch, collection ch.swisstopo.swissbuildings3d_3_0: one item per sixteenth of a 1:25 000 map sheet
(4.375 km x 3 km, e.g. 1091-13) and release year; LV95 (EPSG:2056), heights LN02 (EPSG:5728). The newest release
of each tile that has a CityGML file is taken. Tiles: those that reach a belt cell of RawData/zurich/cells.json
or a city cell on the border.

Output:
  RawData/zurich/buildings3d/tiles/<tile>.citygml.zip   the tiles as downloaded, and index.json (file, release
                                                        year, bytes, SHA-256, buildings per tile)
  RawData/zurich/blocks/<block>/swissbuildings3d.geojson   per fetch block (cell_data.py) the buildings whose box
      touches the block, in the format of the other block files: one feature per line, its box first. Two lines
      per building, its roofs and its walls, each a MultiPolygon of triangles (the model is a triangle mesh) with
      properties gid (the building's id), type (RoofSurface, WallSurface), objektart, egid, ground (GELAENDEPUNKT)
      and cell: the one cell that owns the building (the centre of its box lies in it).
      Both lines carry the box of the whole building, so a reader gets a building whole or not at all.
      Only buildings beyond the city border are written: those whose box centre lies in a cell and outside the
      city's polygons (inside, the city's LoD2 model is used). blocks/manifest.json gets a record per block.
  RawData/zurich/buildings3d/index.json   per cell the number of these buildings whose centre lies in it and a
      digest of their ids (build_cells.py rebuilds a cell when that changes), and the totals.

If the tiles together are larger than --max-gb (6), nothing is downloaded and the size is reported.
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ElementTree
import zipfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cell_data  # noqa: E402
from lv95 import wgs84_to_lv95  # noqa: E402

OUT_DIR = os.path.join(cell_data.RAW_DIR, "buildings3d")
TILES_DIR = os.path.join(OUT_DIR, "tiles")
INDEX = os.path.join(OUT_DIR, "index.json")
BOUNDARY = os.path.join(cell_data.RAW_DIR, "boundary", "adm_stadtkreise_a.geojson")
LAYER = "swissbuildings3d"
STAC = "https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swissbuildings3d_3_0/items"
SOURCE = "swissBUILDINGS3D 3.0, Bundesamt für Landestopografie swisstopo (open government data)"
USER_AGENT = "city-buildings/1.0"
RETRIES = 5
PAUSE = 0.1
REACH = 64.0            # a tile is needed when it comes this near a cell that can hold belt buildings
FORMAT = 2              # of the block files; raised when convert() writes something else

BLDG = "{http://www.opengis.net/citygml/building/2.0}"
GML = "{http://www.opengis.net/gml}"
GEN = "{http://www.opengis.net/citygml/generics/2.0}"
KINDS = {BLDG + "RoofSurface": "RoofSurface", BLDG + "WallSurface": "WallSurface"}
NOT_SEEN = ("Unterirdisches Gebaeude", "Gebaeude unsichtbar")     # OBJEKTART of what does not stand above ground


def log(message):
    print(f"fetch-buildings3d: {message}", flush=True)


def open_url(url, method="GET"):
    """Opens a URL, trying again with a growing wait when the server or the line fails."""
    for attempt in range(RETRIES):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method=method)
            return urllib.request.urlopen(request, timeout=120)
        except Exception as error:  # noqa: BLE001
            if attempt == RETRIES - 1:
                raise
            wait = 3.0 * 2 ** attempt
            log(f"{type(error).__name__}: {str(error)[:100]}; again in {wait:.0f} s")
            time.sleep(wait)


def lv95_to_wgs84(east, north):
    """swisstopo's approximate formulas (about 1 m): enough for the box of a STAC query."""
    y, x = (east - 2600000.0) / 1e6, (north - 1200000.0) / 1e6
    lon = 2.6779094 + 4.728982 * y + 0.791484 * y * x + 0.1306 * y * x * x - 0.0436 * y ** 3
    lat = 16.9023892 + 3.238272 * x - 0.270978 * y * y - 0.002528 * x * x - 0.0447 * y * y * x - 0.0140 * x ** 3
    return lon * 100.0 / 36.0, lat * 100.0 / 36.0


def write_json(path, document):
    with open(path + ".part", "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=1)
    os.replace(path + ".part", path)


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---- which cells, which tiles -----------------------------------------------------------------------------------

def border_cells(document):
    """Cells that can hold a building beyond the city border: the belt, and the city cells on the border."""
    return [cell for cell in document["cells"] if cell["zone"] == "belt" or cell["city_fraction"] < 0.999]


def stac_tiles(cells):
    """{tile: {year, url, sha256, box}} of the newest CityGML release of every tile that reaches one of the cells.
    box = [east0, north0, east1, north1] of the tile in LV95."""
    bounds = np.array([cell["bounds"] for cell in cells])
    west, south = lv95_to_wgs84(bounds[:, 0].min() - REACH, bounds[:, 1].min() - REACH)
    east, north = lv95_to_wgs84(bounds[:, 2].max() + REACH, bounds[:, 3].max() + REACH)
    url = f"{STAC}?bbox={west - 0.002:.4f},{south - 0.002:.4f},{east + 0.002:.4f},{north + 0.002:.4f}&limit=100"
    tiles, without = {}, set()
    while url:
        with open_url(url) as response:
            page = json.loads(response.read())
        for feature in page.get("features", []):
            match = re.match(r".*?_(\d{4})_(\d{4}-\d{2})$", feature["id"])      # not the country-wide items
            if not match or (feature.get("geometry") or {}).get("type") != "Polygon":
                continue
            year, name = int(match.group(1)), match.group(2)
            ring = np.array(feature["geometry"]["coordinates"][0], dtype=np.float64)
            e, n, _ = wgs84_to_lv95(ring[:, 0], ring[:, 1])
            box = [float(e.min()), float(n.min()), float(e.max()), float(n.max())]
            if not ((bounds[:, 0] < box[2] + REACH) & (bounds[:, 2] > box[0] - REACH)
                    & (bounds[:, 1] < box[3] + REACH) & (bounds[:, 3] > box[1] - REACH)).any():
                continue
            asset = next((a for k, a in feature["assets"].items() if k.endswith(".citygml.zip")), None)
            if asset is None:
                without.add(name)
                continue
            if name not in tiles or tiles[name]["year"] < year:
                multihash = asset.get("checksum:multihash", "")
                tiles[name] = {"year": year, "url": asset["href"], "box": [round(v, 1) for v in box],
                               "sha256": multihash[4:].lower() if multihash.startswith("1220") else None}
        url = next((link["href"] for link in page.get("links", []) if link.get("rel") == "next"), None)
        time.sleep(PAUSE)
    missing = sorted(without - set(tiles))
    if missing:
        log(f"WARNING: no CityGML release of {missing}")
    return tiles


def download(tile, path):
    for attempt in range(RETRIES):
        digest = hashlib.sha256()
        try:
            with open_url(tile["url"]) as response, open(path + ".part", "wb") as handle:
                for chunk in iter(lambda: response.read(1 << 20), b""):
                    handle.write(chunk)
                    digest.update(chunk)
            if tile["sha256"] and digest.hexdigest() != tile["sha256"]:
                raise RuntimeError("checksum does not match")
            if tile["bytes"] and os.path.getsize(path + ".part") != tile["bytes"]:
                raise RuntimeError("size does not match")
            os.replace(path + ".part", path)
            time.sleep(PAUSE)
            return
        except Exception as error:  # noqa: BLE001
            if attempt == RETRIES - 1:
                raise
            wait = 3.0 * 2 ** attempt
            log(f"{os.path.basename(path)}: {str(error)[:100]}; again in {wait:.0f} s")
            time.sleep(wait)


# ---- reading a tile ---------------------------------------------------------------------------------------------

def buildings_of(path):
    """Yields (gid, attributes, {"RoofSurface": triangles, "WallSurface": triangles}) for every building of a
    zipped CityGML tile; triangles are float arrays (n, 3, 3) in LV95 / LN02. Ground surfaces are left out.
    The file is read as a stream: memory stays at one building."""
    with zipfile.ZipFile(path) as archive:
        name = next(n for n in archive.namelist() if n.lower().endswith((".gml", ".xml")))
        with archive.open(name) as handle:
            for _, element in ElementTree.iterparse(handle, events=("end",)):
                if element.tag == BLDG + "Building":
                    attributes = {}
                    for child in element:
                        if child.tag.startswith(GEN) and child.get("name"):
                            attributes[child.get("name")] = child.findtext(GEN + "value")
                    surfaces = {"RoofSurface": [], "WallSurface": []}
                    for bounded in element.iter(BLDG + "boundedBy"):
                        for surface in bounded:
                            kind = KINDS.get(surface.tag)
                            if kind is None:
                                continue
                            if "OBJEKTART" not in attributes:      # roofs without walls carry it on the roof
                                for child in surface:
                                    if child.get("name") == "OBJEKTART":
                                        attributes["OBJEKTART"] = child.findtext(GEN + "value")
                            for ring in surface.iter(GML + "posList"):
                                values = np.array(ring.text.split(), dtype=np.float64).reshape(-1, 3)
                                if len(values) > 1 and np.allclose(values[0], values[-1]):
                                    values = values[:-1]
                                # the model is a triangle mesh; a larger ring would be fanned (none seen)
                                for i in range(1, len(values) - 1):
                                    surfaces[kind].append((values[0], values[i], values[i + 1]))
                    yield (element.get(GML + "id"), attributes,
                           {kind: np.array(triangles).reshape(-1, 3, 3) for kind, triangles in surfaces.items()})
                    element.clear()
                elif element.tag.endswith("cityObjectMember"):
                    element.clear()


class City:
    """The city's polygons (Stadtkreise, LV95): is a point inside the city?"""

    def __init__(self):
        with open(BOUNDARY, encoding="utf-8") as handle:
            features = json.load(handle)["features"]
        self.polygons = []
        for feature in features:
            geometry = feature["geometry"]
            for rings in ([geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]):
                rings = [np.asarray(ring, dtype=np.float64)[:, :2] for ring in rings if len(ring) >= 4]
                edges = np.vstack([np.hstack([ring, np.roll(ring, -1, axis=0)]) for ring in rings])
                self.polygons.append((edges, [edges[:, 0].min(), edges[:, 1].min(), edges[:, 0].max(), edges[:, 1].max()]))

    def holds(self, east, north):
        for edges, box in self.polygons:
            if not (box[0] <= east <= box[2] and box[1] <= north <= box[3]):
                continue
            x0, y0, x1, y1 = edges.T
            crossing = ((y0 <= north) & (y1 > north)) | ((y1 <= north) & (y0 > north))
            if not crossing.any():
                continue
            at = x0[crossing] + (north - y0[crossing]) * (x1[crossing] - x0[crossing]) / (y1[crossing] - y0[crossing])
            if int((at > east).sum()) % 2 == 1:
                return True
        return False


def multipolygon(triangles):
    """GeoJSON MultiPolygon of triangles, centimetres."""
    closed = np.concatenate([triangles, triangles[:, :1]], axis=1).round(2)
    return {"type": "MultiPolygon", "coordinates": [[ring] for ring in closed.tolist()]}


# ---- the block files --------------------------------------------------------------------------------------------

def convert(index, document):
    """Writes blocks/<block>/swissbuildings3d.geojson from the tiles on disk, and the per-cell list."""
    grid = document["grid"]
    size = grid["cell"]
    cells = {(cell["ix"], cell["iy"]): cell for cell in document["cells"]}
    every = cell_data.blocks(document)
    city = City()
    started = time.time()
    fetched = datetime.datetime.now().isoformat(timespec="seconds")
    handles, digests, counts = {}, {}, {}
    seen, per_cell, kinds = set(), {}, {}
    totals = {"read": 0, "doubles": 0, "no_cell": 0, "city": 0, "not_seen": 0, "empty": 0, "written": 0, "triangles": 0}

    def block_file(block):
        if block not in handles:
            os.makedirs(os.path.join(cell_data.BLOCKS_DIR, block), exist_ok=True)
            handle = open(os.path.join(cell_data.BLOCKS_DIR, block, LAYER + ".geojson.part"), "w", encoding="utf-8",
                          newline="\n")
            head = {"type": "FeatureCollection", "name": LAYER, "source": SOURCE,
                    "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::2056"}},
                    "heights": "LN02 (EPSG:5728)", "block": block, "bbox": every[block]["bounds"], "fetched": fetched}
            handle.write(json.dumps(head, ensure_ascii=False)[:-1] + ', "features": [\n')
            handles[block], digests[block], counts[block] = handle, bytearray(32), 0
        return handles[block]

    for name in sorted(index["tiles"]):
        tile = index["tiles"][name]
        path = os.path.join(TILES_DIR, tile["file"])
        tile_started, tile_read, tile_written = time.time(), 0, 0
        for gid, attributes, surfaces in buildings_of(path):
            tile_read += 1
            totals["read"] += 1
            if gid in seen:                       # a building on a tile edge is in both tiles
                totals["doubles"] += 1
                continue
            seen.add(gid)
            points = np.vstack([surfaces["RoofSurface"].reshape(-1, 3), surfaces["WallSurface"].reshape(-1, 3)])
            if not len(points):
                totals["empty"] += 1
                continue
            low, high = points[:, :2].min(axis=0), points[:, :2].max(axis=0)
            centre = (low + high) / 2
            key = (math.floor((centre[0] - grid["origin"][0]) / size), math.floor((centre[1] - grid["origin"][1]) / size))
            cell = cells.get(key)
            if cell is None:
                totals["no_cell"] += 1
                continue
            if attributes.get("OBJEKTART") in NOT_SEEN:
                totals["not_seen"] += 1
                continue
            if cell["zone"] != "belt" and (cell["city_fraction"] >= 0.999 or city.holds(centre[0], centre[1])):
                totals["city"] += 1
                continue
            box = [round(float(low[0]), 2), round(float(low[1]), 2), round(float(high[0]), 2), round(float(high[1]), 2)]
            properties = {"gid": gid, "objektart": attributes.get("OBJEKTART"),
                          "egid": int(attributes["EGID"]) if attributes.get("EGID") else None,
                          "ground": round(float(attributes["GELAENDEPUNKT"]), 2) if attributes.get("GELAENDEPUNKT") else None,
                          "cell": cell["id"], "tile": name, "release": tile["year"]}
            lines = []
            for kind, triangles in surfaces.items():
                if len(triangles):
                    record = {"bbox": box, "type": "Feature", "properties": dict(properties, type=kind),
                              "geometry": multipolygon(triangles)}
                    lines.append(json.dumps(record, separators=(",", ":"), ensure_ascii=False))
                    totals["triangles"] += len(triangles)
            for block in cell_data.blocks_touching(box, document):
                if block not in every:
                    continue
                handle = block_file(block)
                for line in lines:
                    handle.write((",\n" if counts[block] else "") + line)
                    counts[block] += 1
                    for i, byte in enumerate(hashlib.sha256(line.encode("utf-8")).digest()):
                        digests[block][i] ^= byte
            per_cell.setdefault(cell["id"], []).append(gid)
            kinds[properties["objektart"]] = kinds.get(properties["objektart"], 0) + 1
            totals["written"] += 1
            tile_written += 1
        tile.update({"buildings": tile_read, "beyond_border": tile_written})
        log(f"{name}: {tile_read} buildings, {tile_written} beyond the city border in a cell, "
            f"{time.time() - tile_started:.0f} s")

    # close the files, replace the old ones, and note them in the blocks' manifest
    with open(cell_data.MANIFEST, encoding="utf-8") as handle:
        manifest = json.load(handle)
    written = 0
    for block in every:
        target = os.path.join(cell_data.BLOCKS_DIR, block, LAYER + ".geojson")
        entry = manifest["blocks"].setdefault(block, {}).setdefault("layers", {})
        if block in handles:
            handles[block].write(f'\n], "count": {counts[block]}, "digest": "{digests[block].hex()[:32]}"}}\n')
            handles[block].close()
            os.replace(target + ".part", target)
            entry[LAYER] = {"status": "ok", "count": counts[block], "bytes": os.path.getsize(target),
                            "digest": digests[block].hex()[:32], "fetched": fetched}
            written += entry[LAYER]["bytes"]
        else:
            if os.path.isfile(target):
                os.remove(target)
            entry.pop(LAYER, None)
    write_json(cell_data.MANIFEST, manifest)

    index["cells"] = {name: [len(ids), hashlib.sha1(",".join(sorted(ids)).encode("utf-8")).hexdigest()[:16]]
                      for name, ids in sorted(per_cell.items())}
    zones = {"belt": 0, "city": 0}
    for name, ids in per_cell.items():
        zones[document["by_id"][name]["zone"]] += len(ids)
    index["converted"] = {"when": fetched, "format": FORMAT, "tiles": tiles_digest(index), "seconds": round(time.time() - started),
                          "blocks": len(handles), "bytes": written, "cells_with_buildings": len(per_cell),
                          "in_belt_cells": zones["belt"], "in_city_cells_beyond_border": zones["city"],
                          "kinds": dict(sorted(kinds.items(), key=lambda item: -item[1])), **totals}
    write_json(INDEX, index)
    log(f"{totals['read']} buildings read ({totals['doubles']} twice, on tile edges), {totals['city']} inside the city, "
        f"{totals['no_cell']} beyond the belt, {totals['not_seen']} underground; {totals['written']} written ({zones['belt']} in belt cells, {zones['city']} "
        f"in city cells beyond the border; {totals['triangles']} triangles) to {len(handles)} blocks, "
        f"{written / 1e6:.0f} MB, {time.time() - started:.0f} s")
    log(f"kinds: {index['converted']['kinds']}")


def tiles_digest(index):
    text = json.dumps(sorted((name, tile.get("sha256") or tile["bytes"]) for name, tile in index["tiles"].items()))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


# ---- main -------------------------------------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--list", action="store_true", help="list and measure only")
    parser.add_argument("--convert", action="store_true", help="write the block files again")
    parser.add_argument("--max-gb", type=float, default=6.0)
    parser.add_argument("--refresh", action="store_true", help="ask for every size again")
    args = parser.parse_args()

    document = cell_data.load_cells()
    cells = border_cells(document)
    os.makedirs(TILES_DIR, exist_ok=True)
    index = {"tiles": {}}
    if os.path.isfile(INDEX) and not args.refresh:
        with open(INDEX, encoding="utf-8") as handle:
            index = json.load(handle)
    index["about"] = ("fetch_buildings3d.py: swissBUILDINGS3D 3.0, CityGML per sixteenth of a map sheet, LV95 / LN02, "
                      "newest release of each tile. Source: Bundesamt für Landestopografie swisstopo (open government "
                      "data, source must be named). cells: [buildings beyond the city border whose centre lies in the "
                      "cell, digest of their ids].")

    # 1. what there is, and how large (the STAC items carry no size: one HEAD request per tile, remembered)
    found = stac_tiles(cells)
    known = index["tiles"]
    for name in sorted(found):
        tile, previous = found[name], known.get(name, {})
        if previous.get("url") == tile["url"] and previous.get("bytes") and previous.get("sha256") == tile["sha256"]:
            tile["bytes"] = previous["bytes"]
        else:
            with open_url(tile["url"], "HEAD") as response:
                tile["bytes"] = int(response.headers.get("Content-Length") or 0)
            time.sleep(PAUSE)
        tile["file"] = os.path.basename(tile["url"])
        known[name] = tile
    for name in [name for name in known if name not in found]:
        del known[name]
    write_json(INDEX, index)
    total = sum(tile["bytes"] for tile in known.values())
    years = {}
    for tile in known.values():
        years[tile["year"]] = years.get(tile["year"], 0) + 1
    for name in sorted(known):
        log(f"  {name} ({known[name]['year']}): {known[name]['bytes'] / 1e6:.1f} MB")
    log(f"{len(cells)} cells on or beyond the city border -> {len(known)} tiles, {total / 1e9:.2f} GB zipped "
        f"(releases {dict(sorted(years.items()))})")
    if args.list:
        return
    if total > args.max_gb * 1e9:
        log(f"that is over the limit of {args.max_gb:.0f} GB: nothing downloaded")
        sys.exit(2)

    # 2. download
    counts = {"have": 0, "downloaded": 0, "failed": 0}
    for name in sorted(known):
        tile = known[name]
        path = os.path.join(TILES_DIR, tile["file"])
        if os.path.isfile(path) and os.path.getsize(path) == tile["bytes"]:
            counts["have"] += 1
            continue
        started = time.time()
        try:
            download(tile, path)
        except Exception as error:  # noqa: BLE001
            counts["failed"] += 1
            log(f"{tile['file']}: FAILED {error}")
            continue
        counts["downloaded"] += 1
        log(f"{tile['file']}: {tile['bytes'] / 1e6:.1f} MB in {time.time() - started:.0f} s")
    wanted = {tile["file"] for tile in known.values()}
    on_disk = [os.path.getsize(os.path.join(TILES_DIR, name)) for name in os.listdir(TILES_DIR) if name in wanted]
    other = sorted(name for name in os.listdir(TILES_DIR) if name.endswith(".zip") and name not in wanted)
    log(f"{counts['downloaded']} downloaded, {counts['have']} already there, {counts['failed']} failed; "
        f"{len(on_disk)} tiles, {sum(on_disk) / 1e9:.2f} GB in {TILES_DIR}"
        + (f"; older releases no longer used: {other}" if other else ""))
    if counts["failed"]:
        sys.exit(1)

    # 3. the block files, when the tiles or the format changed
    converted = index.get("converted") or {}
    if args.convert or converted.get("tiles") != tiles_digest(index) or converted.get("format") != FORMAT:
        convert(index, document)
    else:
        log(f"block files are up to date: {converted['written']} buildings in {converted['blocks']} blocks, "
            f"{converted['bytes'] / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
