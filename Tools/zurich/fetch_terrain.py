"""Downloads swisstopo's swissALTI3D terrain model (bare earth, 0.5 m grid) for the section and merges the tiles
into one height grid the city builder can use.

    python fetch_terrain.py          (Blender's bundled Python works: it has numpy and OpenImageIO)

Source: swissALTI3D, (c) swisstopo, open government data (source must be named). The tiles are found with the
STAC API of data.geo.admin.ch (collection ch.swisstopo.swissalti3d), 1 km x 1 km each, LV95 (EPSG:2056), heights
in LN02 metres. The newest release of each tile is taken.
Output: RawData/zurich/terrain/swissalti3d_<E>-<N>.tif (the tiles as downloaded) and
        RawData/zurich/terrain/dtm.npz (heights[row, col] in LN02 m, row 0 at the north edge; e0, n1 of the
        north-west corner; cell size 0.5 m).

City-wide (Docs/citywide-pipeline.md): the 1 km tiles of swissALTI3D and swissSURFACE3D raster under every cell of
RawData/zurich/cells.json (plus the 64 m a cell reads beyond its square), kept as the original GeoTIFFs in
RawData/zurich/terrain/tiles/ with tiles/index.json (file, release year, bytes, SHA-256 per tile). Any Python 3.9+.

    python fetch_terrain.py --tiles           # list, measure, download; a stopped run goes on where it was
    python fetch_terrain.py --tiles --list    # only list the tiles and their sizes
    python fetch_terrain.py --tiles --scope route --ring 1    # only under the route's fetch blocks and one ring

If both products together are larger than --max-gb (15), only the tiles of --scope route are downloaded.
"""
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sys
import time
import urllib.request

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
OUT_DIR = os.path.join(PROJECT, "RawData", "zurich", "terrain")
STAC = "https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swissalti3d/items"
# the surface model (ground, roofs and tree tops, from the same LiDAR flights): for trees the cadastre lacks
STAC_DSM = "https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swisssurface3d-raster/items"
# the route in WGS84 (Escher-Wyss-Platz to Bucheggplatz with a margin)
BBOX = (8.515, 47.372, 8.552, 47.402)
CELL = 0.5
USER_AGENT = "Trampilot-terrain/1.0"


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def newest_tiles(stac=STAC):
    """{(E km, N km): asset URL} of the newest 0.5 m GeoTIFF of every tile in the box."""
    url = f"{stac}?bbox={','.join(str(v) for v in BBOX)}&limit=100"
    tiles = {}
    while url:
        page = json.loads(get(url))
        for feature in page.get("features", []):
            match = re.match(r".*?_(\d{4})_(\d{4})-(\d{4})$", feature["id"])
            if not match:
                continue
            year, e, n = int(match.group(1)), int(match.group(2)), int(match.group(3))
            asset = next((a["href"] for k, a in feature["assets"].items() if "_0.5_" in k and k.endswith(".tif")), None)
            if asset and ((e, n) not in tiles or tiles[(e, n)][0] < year):
                tiles[(e, n)] = (year, asset)
        url = next((link["href"] for link in page.get("links", []) if link.get("rel") == "next"), None)
    return {key: value[1] for key, value in tiles.items()}


def read_tif(path):
    import OpenImageIO as oiio
    image = oiio.ImageInput.open(path)
    if image is None:
        raise RuntimeError(f"cannot read {path}: {oiio.geterror()}")
    pixels = image.read_image(format="float")
    image.close()
    return np.asarray(pixels, dtype=np.float32)[:, :, 0]


# ---- city-wide: the original 1 km tiles under every cell --------------------------------------------------------

TILES_DIR = os.path.join(OUT_DIR, "tiles")
PRODUCTS = {"swissalti3d": STAC, "swisssurface3d": STAC_DSM}     # name as in the route mode's file names
RETRIES = 5
PAUSE = 0.1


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
            print(f"fetch-terrain: {type(error).__name__}: {str(error)[:100]}; again in {wait:.0f} s", flush=True)
            time.sleep(wait)


def lv95_to_wgs84(east, north):
    """swisstopo's approximate formulas (about 1 m): enough for the box of a STAC query."""
    y, x = (east - 2600000.0) / 1e6, (north - 1200000.0) / 1e6
    lon = 2.6779094 + 4.728982 * y + 0.791484 * y * x + 0.1306 * y * x * x - 0.0436 * y ** 3
    lat = 16.9023892 + 3.238272 * x - 0.270978 * y * y - 0.002528 * x * x - 0.0447 * y * y * x - 0.0140 * x ** 3
    return lon * 100.0 / 36.0, lat * 100.0 / 36.0


def tiles_under(boxes, margin):
    """{(E km, N km)} of the 1 km tiles the boxes [east0, north0, east1, north1] reach with the margin."""
    needed = set()
    for east0, north0, east1, north1 in boxes:
        for e in range(math.floor((east0 - margin) / 1000.0), math.floor((east1 + margin) / 1000.0) + 1):
            for n in range(math.floor((north0 - margin) / 1000.0), math.floor((north1 + margin) / 1000.0) + 1):
                needed.add((e, n))
    return needed


def stac_tiles(stac, needed):
    """{(E km, N km): {year, url, sha256}} of the newest 0.5 m GeoTIFF of every needed tile."""
    es, ns = [e for e, _ in needed], [n for _, n in needed]
    west, south = lv95_to_wgs84(min(es) * 1000.0, min(ns) * 1000.0)
    east, north = lv95_to_wgs84((max(es) + 1) * 1000.0, (max(ns) + 1) * 1000.0)
    url = f"{stac}?bbox={west - 0.005:.4f},{south - 0.005:.4f},{east + 0.005:.4f},{north + 0.005:.4f}&limit=100"
    tiles = {}
    while url:
        with open_url(url) as response:
            page = json.loads(response.read())
        for feature in page.get("features", []):
            match = re.match(r".*?_(\d{4})_(\d{4})-(\d{4})$", feature["id"])
            if not match:
                continue
            year, key = int(match.group(1)), (int(match.group(2)), int(match.group(3)))
            asset = next((a for k, a in feature["assets"].items() if "_0.5_" in k and k.endswith(".tif")), None)
            if asset and key in needed and (key not in tiles or tiles[key]["year"] < year):
                multihash = asset.get("checksum:multihash", "")
                tiles[key] = {"year": year, "url": asset["href"],
                              "sha256": multihash[4:].lower() if multihash.startswith("1220") else None}
        url = next((link["href"] for link in page.get("links", []) if link.get("rel") == "next"), None)
        time.sleep(PAUSE)
    return tiles


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_tile(tile, path, legacy):
    """Fetches one tile to `path` (through a .part file), or copies the route mode's copy when it is the same file.
    Returns "copied" or "downloaded"."""
    if (os.path.isfile(legacy) and os.path.getsize(legacy) == tile["bytes"] and tile["sha256"]
            and sha256_of(legacy) == tile["sha256"]):
        shutil.copyfile(legacy, path + ".part")
        os.replace(path + ".part", path)
        return "copied"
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
            return "downloaded"
        except Exception as error:  # noqa: BLE001
            if attempt == RETRIES - 1:
                raise
            wait = 3.0 * 2 ** attempt
            print(f"fetch-terrain: {os.path.basename(path)}: {str(error)[:100]}; again in {wait:.0f} s", flush=True)
            time.sleep(wait)


def fetch_tiles(args):
    from cell_data import MARGIN, blocks, load_cells, route_blocks
    document = load_cells()
    every = blocks(document)
    needed_all = tiles_under([cell["bounds"] for cell in document["cells"]], MARGIN)
    ring = route_blocks(args.ring, document)
    needed_route = tiles_under([every[name]["bounds"] for name in ring], 0.0) & needed_all
    os.makedirs(TILES_DIR, exist_ok=True)
    index_file = os.path.join(TILES_DIR, "index.json")
    index = {"products": {}}
    if os.path.isfile(index_file) and not args.refresh:
        with open(index_file, encoding="utf-8") as handle:
            index = json.load(handle)
    index.update({
        "about": "fetch_terrain.py --tiles: swisstopo 1 km GeoTIFFs, 0.5 m, LV95 / LN02, newest release of each tile. "
                 "Source: Bundesamt für Landestopografie swisstopo (open government data, source must be named). "
                 "Tile key = <E km>-<N km> of the south-west corner.",
        "needed": {"all": len(needed_all), "route_ring": len(needed_route), "ring": args.ring, "margin": MARGIN},
    })

    def save():
        with open(index_file + ".part", "w", encoding="utf-8") as handle:
            json.dump(index, handle, indent=1)
        os.replace(index_file + ".part", index_file)

    # 1. what there is, and how large (the STAC items carry no size: one HEAD request per tile, remembered)
    total = {}
    for product, stac in PRODUCTS.items():
        known = index["products"].setdefault(product, {"collection": stac.split("/")[-2], "tiles": {}})["tiles"]
        found = stac_tiles(stac, needed_all)
        for key in sorted(found):
            name = f"{key[0]}-{key[1]}"
            tile = found[key]
            previous = known.get(name, {})
            if previous.get("url") == tile["url"] and previous.get("bytes"):
                tile["bytes"] = previous["bytes"]
            else:
                with open_url(tile["url"], "HEAD") as response:
                    tile["bytes"] = int(response.headers.get("Content-Length") or 0)
                time.sleep(PAUSE)
            tile["file"] = os.path.basename(tile["url"])
            known[name] = tile
        for name in [name for name in known if tuple(int(v) for v in name.split("-")) not in found]:
            del known[name]
        save()
        total[product] = sum(tile["bytes"] for tile in known.values())
        route_bytes = sum(known[f"{e}-{n}"]["bytes"] for e, n in needed_route if f"{e}-{n}" in known)
        years = {}
        for tile in known.values():
            years[tile["year"]] = years.get(tile["year"], 0) + 1
        missing = sorted(f"{e}-{n}" for e, n in needed_all if (e, n) not in found)
        print(f"fetch-terrain: {product}: {len(known)} of {len(needed_all)} tiles, {total[product] / 1e9:.2f} GB "
              f"(releases {dict(sorted(years.items()))}); route blocks + {args.ring} ring: "
              f"{sum(1 for e, n in needed_route if (e, n) in found)} tiles, {route_bytes / 1e9:.2f} GB"
              + (f"; not published: {missing}" if missing else ""), flush=True)
    full = sum(total.values())
    scope = args.scope
    if scope == "auto":
        scope = "all" if full <= args.max_gb * 1e9 else "route"
    index["estimate_bytes"] = {**total, "both": full}
    index["scope"] = scope
    save()
    print(f"fetch-terrain: both products for the city and the belt: {full / 1e9:.2f} GB "
          f"({'within' if full <= args.max_gb * 1e9 else 'over'} the limit of {args.max_gb:.0f} GB) -> scope '{scope}'",
          flush=True)
    if args.list:
        return

    # 2. download, nearest to the route first
    wanted = needed_all if scope == "all" else needed_route
    middle = [sum(v) / len(needed_route) for v in zip(*needed_route)] if needed_route else [0.0, 0.0]
    order = sorted(wanted, key=lambda key: (max(abs(key[0] - middle[0]), abs(key[1] - middle[1])), key))
    counts = {"have": 0, "copied": 0, "downloaded": 0, "failed": 0}
    volume = 0
    for product in PRODUCTS:
        known = index["products"][product]["tiles"]
        for e, n in order:
            tile = known.get(f"{e}-{n}")
            if tile is None:
                continue
            path = os.path.join(TILES_DIR, tile["file"])
            if os.path.isfile(path) and os.path.getsize(path) == tile["bytes"]:
                counts["have"] += 1
                continue
            try:
                how = download_tile(tile, path, os.path.join(OUT_DIR, f"{product}_{e}-{n}.tif"))
            except Exception as error:  # noqa: BLE001
                counts["failed"] += 1
                print(f"fetch-terrain: {tile['file']}: FAILED {error}", flush=True)
                continue
            counts[how] += 1
            volume += tile["bytes"]
            if (counts["copied"] + counts["downloaded"]) % 20 == 0:
                print(f"fetch-terrain: {counts['copied'] + counts['downloaded']} tiles, {volume / 1e9:.2f} GB ...", flush=True)
    on_disk = [os.path.getsize(os.path.join(TILES_DIR, name)) for name in os.listdir(TILES_DIR) if name.endswith(".tif")]
    print(f"fetch-terrain: {counts['downloaded']} downloaded, {counts['copied']} copied from the route's tiles, "
          f"{counts['have']} already there, {counts['failed']} failed; {len(on_disk)} tiles, "
          f"{sum(on_disk) / 1e9:.2f} GB in {TILES_DIR}")
    if counts["failed"]:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tiles", action="store_true", help="city-wide: keep the 1 km GeoTIFFs under cells.json")
    parser.add_argument("--list", action="store_true", help="with --tiles: list and measure only")
    parser.add_argument("--scope", choices=["auto", "all", "route"], default="auto",
                        help="with --tiles: auto = all if it fits --max-gb, else the route's blocks")
    parser.add_argument("--ring", type=int, default=1, help="rings of fetch blocks round the route's blocks")
    parser.add_argument("--max-gb", type=float, default=15.0)
    parser.add_argument("--refresh", action="store_true", help="with --tiles: ask for every size again")
    args = parser.parse_args()
    if args.tiles:
        fetch_tiles(args)
        return
    os.makedirs(OUT_DIR, exist_ok=True)
    tiles = newest_tiles()
    if not tiles:
        raise SystemExit("fetch-terrain: no swissALTI3D tiles found for the box")
    for (e, n), url in sorted(tiles.items()):
        path = os.path.join(OUT_DIR, f"swissalti3d_{e}-{n}.tif")
        if not os.path.isfile(path):
            data = get(url)
            with open(path, "wb") as handle:
                handle.write(data)
            print(f"fetch-terrain: {os.path.basename(path)} ({len(data) / 1e6:.1f} MB)")
    es = sorted({e for e, _ in tiles})
    ns = sorted({n for _, n in tiles})
    size = int(1000 / CELL)
    grid = np.full((len(ns) * size, len(es) * size), np.nan, dtype=np.float32)
    for (e, n), _ in tiles.items():
        heights = read_tif(os.path.join(OUT_DIR, f"swissalti3d_{e}-{n}.tif"))
        row = (ns[-1] - n) * size             # north at the top
        col = (e - es[0]) * size
        grid[row:row + heights.shape[0], col:col + heights.shape[1]] = heights[:size, :size]
    e0, n1 = es[0] * 1000.0, (ns[-1] + 1) * 1000.0
    np.savez_compressed(os.path.join(OUT_DIR, "dtm.npz"), heights=grid, e0=e0, n1=n1, cell=CELL)
    # the surface model on the same grid
    surface = np.full_like(grid, np.nan)
    for (e, n), url in sorted(newest_tiles(STAC_DSM).items()):
        if (e, n) not in tiles:
            continue
        path = os.path.join(OUT_DIR, f"swisssurface3d_{e}-{n}.tif")
        if not os.path.isfile(path):
            data = get(url)
            with open(path, "wb") as handle:
                handle.write(data)
            print(f"fetch-terrain: {os.path.basename(path)} ({len(data) / 1e6:.1f} MB)")
        heights = read_tif(path)
        row, col = (ns[-1] - n) * size, (e - es[0]) * size
        surface[row:row + heights.shape[0], col:col + heights.shape[1]] = heights[:size, :size]
    np.savez_compressed(os.path.join(OUT_DIR, "dsm.npz"), heights=surface, e0=e0, n1=n1, cell=CELL)
    # For the game's landscape round the modelled streets: the same terrain on a 5 m grid in local metres
    # (ATrampilotRoute::BuildHinterland reads it; beyond it the hills are approximated).
    from frame import E0, N0, Z0
    step = int(5.0 / CELL)
    coarse = grid[:grid.shape[0] // step * step, :grid.shape[1] // step * step]
    coarse = np.nanmean(coarse.reshape(coarse.shape[0] // step, step, coarse.shape[1] // step, step), axis=(1, 3))
    hinterland = {"about": "swissALTI3D (c) swisstopo, open government data. heights[row][col] in decimetres of local z "
                           "(LN02 - Z0 + 0.26 m), row 0 north; x0, y1 = local metres of the north-west corner; cell in metres.",
                  "x0": e0 - E0, "y1": n1 - N0, "cell": 5.0, "rows": int(coarse.shape[0]), "cols": int(coarse.shape[1]),
                  "heights": [[int(round((v - Z0 + 0.26) * 10.0)) for v in row] for row in coarse]}
    content = os.path.join(PROJECT, "Content", "Data", "Hinterland_EscherWyss_Limmatplatz.json")
    if os.path.isfile(content):
        with open(content, encoding="utf-8") as handle:
            previous = json.load(handle)
        if "ortho" in previous:
            hinterland["ortho"] = previous["ortho"]      # written by fetch_ortho.py; keep it
    with open(content, "w", encoding="utf-8") as handle:
        json.dump(hinterland, handle, separators=(",", ":"))
    print(f"fetch-terrain: 5 m grid {coarse.shape[1]} x {coarse.shape[0]} -> {content}")
    print(f"fetch-terrain: {len(tiles)} tiles, grid {grid.shape[1]} x {grid.shape[0]} at {CELL} m, "
          f"heights {np.nanmin(grid):.1f}..{np.nanmax(grid):.1f} m LN02 -> {os.path.join(OUT_DIR, 'dtm.npz')}")


if __name__ == "__main__":
    main()
