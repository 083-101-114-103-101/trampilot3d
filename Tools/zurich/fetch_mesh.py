"""Downloads the tiles of the city's photo-textured 3D mesh that cover the tram route.

Source: "3D-Mesh 2025 Stadt Zürich" (Stadt Zürich, Geomatik + Vermessung, CC0), published as one
35 GB ZIP of 3D Tiles. Only the tiles near the route are fetched, using HTTP range requests
(about 240 MB for the Escher-Wyss-Platz - Limmatplatz section).

    python fetch_mesh.py            # statistics only
    python fetch_mesh.py --download # writes RawData/zurich/mesh/<tile>.b3dm and tiles.json

Run with any Python 3.9+ (Blender's bundled interpreter works).
"""
import argparse
import concurrent.futures
import json
import math
import os
import posixpath
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from remote_zip import RemoteZipIndex  # noqa: E402

URL = "https://www.ogd.stadt-zuerich.ch/geoportal_data_static/3D-Mesh_2025_Stadt_Zuerich_3dtiles.zip"
PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
ROUTE_FILE = os.path.join(PROJECT, "Content", "Data", "Route_EscherWyss_Limmatplatz.json")
RAW_DIR = os.path.join(PROJECT, "RawData", "zurich")
OUT_DIR = os.path.join(RAW_DIR, "mesh")

EARTH_RADIUS = 6378137.0


def load_route_wgs84():
    """Track points of the route as (lon, lat) in degrees."""
    with open(ROUTE_FILE, encoding="utf-8-sig") as handle:
        route = json.load(handle)
    if "tracks_wgs84" in route:
        return [tuple(p) for track in route["tracks_wgs84"] for p in track]
    lat0, lon0 = route["origin"]["lat"], route["origin"]["lon"]
    kx = 111320.0 * math.cos(math.radians(lat0))
    ky = 110574.0
    return [(lon0 + east / kx, lat0 + north / ky) for track in route["tracks"] for east, north in track["points"]]


def region_distance_m(region, route, lat_ref):
    """Smallest horizontal distance in metres between a tile region (radians) and the route points."""
    west, south, east, north = (math.degrees(v) for v in region[:4])
    kx = math.radians(1.0) * EARTH_RADIUS * math.cos(math.radians(lat_ref))
    ky = math.radians(1.0) * EARTH_RADIUS
    best = float("inf")
    for lon, lat in route:
        dx = max(west - lon, 0.0, lon - east) * kx
        dy = max(south - lat, 0.0, lat - north) * ky
        best = min(best, math.hypot(dx, dy))
    return best


def collect(index, route, far_m):
    """Walks all tilesets and returns the finest tiles within far_m of the route."""
    lat_ref = sum(lat for _, lat in route) / len(route)
    selected = []

    def visit(tile, base, transforms):
        region = tile["boundingVolume"].get("region")
        if region is None:
            raise RuntimeError("Tile without region bounding volume: " + json.dumps(tile["boundingVolume"])[:200])
        distance = region_distance_m(region, route, lat_ref)
        if distance > far_m:
            return
        if "transform" in tile:
            transforms = transforms + [tile["transform"]]
        children = tile.get("children", [])
        content = tile.get("content")
        uri = content.get("uri", content.get("url")) if content else None
        if uri and uri.lower().endswith(".json"):
            path = posixpath.normpath(posixpath.join(base, uri))
            sub = json.loads(index.read(path).decode("utf-8"))
            visit(sub["root"], posixpath.dirname(path), transforms)
            return
        if not children:
            if uri:
                path = posixpath.normpath(posixpath.join(base, uri))
                selected.append({
                    "path": path,
                    "file": path.split("/", 1)[0][-7:] + "_" + posixpath.basename(path),
                    "size": index.size(path),
                    "region": region,
                    "distance": round(distance, 1),
                    "transforms": transforms,
                })
            return
        for child in children:
            visit(child, base, transforms)

    for root_path in sorted(n for n in index.entries if n.endswith("/tileset.json")):
        tileset = json.loads(index.read(root_path).decode("utf-8"))
        visit(tileset["root"], posixpath.dirname(root_path), [])
    return selected


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--far", type=float, default=260.0, help="fetch tiles within this distance of the track (m)")
    parser.add_argument("--limit", type=int, default=0, help="only the N tiles closest to the track (for a quick test)")
    args = parser.parse_args()

    route = load_route_wgs84()
    index = RemoteZipIndex(URL, os.path.join(RAW_DIR, "mesh_zip_index.pkl"))
    tiles = sorted(collect(index, route, args.far), key=lambda t: (t["distance"], t["path"]))
    if args.limit:
        tiles = tiles[:args.limit]
    print(f"fetch-mesh: {len(tiles)} tiles, {sum(t['size'] for t in tiles) / 1e6:.0f} MB, "
          f"from {sorted({t['path'].split('/')[0] for t in tiles})}")
    if not args.download:
        return

    os.makedirs(OUT_DIR, exist_ok=True)

    def fetch(tile):
        target = os.path.join(OUT_DIR, tile["file"])
        if not (os.path.isfile(target) and os.path.getsize(target) == tile["size"]):
            data = index.read(tile["path"])
            with open(target + ".part", "wb") as handle:
                handle.write(data)
            os.replace(target + ".part", target)
        return tile["size"]

    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for count, size in enumerate(pool.map(fetch, tiles), 1):
            done += size
            if count % 250 == 0 or count == len(tiles):
                print(f"fetch-mesh: {count}/{len(tiles)} tiles, {done / 1e6:.0f} MB", flush=True)
    with open(os.path.join(OUT_DIR, "tiles.json"), "w", encoding="utf-8") as handle:
        json.dump({"source": URL, "license": "CC0, Stadt Zürich", "tiles": tiles}, handle, indent=1)
    print("fetch-mesh: done ->", OUT_DIR)


if __name__ == "__main__":
    main()
