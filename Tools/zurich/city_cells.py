"""The cell grid of the city-wide build: every 256 m cell that touches Zürich or the 1 km belt round it.

    python city_cells.py                    # boundary from Stadt Zürich (WFS, cached), writes RawData/zurich/cells.json
    python city_cells.py --source swisstopo # boundary from swissBOUNDARIES3D instead
    python city_cells.py --refresh          # download the boundary again

First step of the cell-based pipeline (Docs/citywide-pipeline.md). Every later step works through this list
cell by cell, so memory stays bounded and unchanged cells are skipped.

Boundary (open data only):
  * Stadt Zürich, dataset "Stadtkreise", layer adm_stadtkreise_a (CC0): the twelve districts; their union is the city.
  * fallback: swisstopo swissBOUNDARIES3D, municipality 261 (OGD, source named), through api3.geo.admin.ch.

Grid: squares of CELL metres in LV95, anchored at the game's local origin (frame.py), so a cell is also one
World Partition cell in Unreal (25 600 cm) and holds 2 x 2 of today's 128 m ground tiles. Cell (ix, iy) covers
east E0 + ix * CELL .. + CELL, north N0 + iy * CELL .. + CELL; its id is C_<ix>_<iy> with "m" for minus.

Per cell: id, ix, iy, bounds [east0, north0, east1, north1] (LV95), zone ("city" = touches the city area,
"belt" = outside but within the buffer), city_fraction (share of the cell inside the city, sampled every 16 m),
kreis (district holding most of it, 0 = none), city_dist (m from the cell to the city, 0 for city cells),
route_dist (m from the cell to today's tram route, 0 = the track crosses it).

Run with any Python 3.9+ that has numpy (Blender's works). Downloads well under 1 MB.
"""
import argparse
import datetime
import hashlib
import json
import os
import struct
import sys
import urllib.parse
import urllib.request
import zlib

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lv95  # noqa: E402
from fetch_mesh import RAW_DIR, ROUTE_FILE, load_route_wgs84  # noqa: E402
from frame import E0, N0  # noqa: E402
from geo_utils import polygons_of, rasterize_polygon  # noqa: E402

CELL = 256.0        # metres; one World Partition cell
BUFFER = 1000.0     # the belt beyond the city border
SAMPLE = 16.0       # the cell is sampled on this raster for city_fraction (16 x 16 points per cell)
SPACING = 5.0       # boundary and route are walked in steps of this length for the distance tests
USER_AGENT = "trampilot-data-pipeline/0.1"
BOUNDARY_DIR = os.path.join(RAW_DIR, "boundary")
OUT_FILE = os.path.join(RAW_DIR, "cells.json")

SOURCES = {
    "wfs": {
        "label": "Stadt Zürich, Stadtkreise (adm_stadtkreise_a), CC0",
        "file": "adm_stadtkreise_a.geojson",
        "url": "https://www.ogd.stadt-zuerich.ch/wfs/geoportal/Stadtkreise?" + urllib.parse.urlencode({
            "SERVICE": "WFS", "VERSION": "1.1.0", "REQUEST": "GetFeature", "TYPENAME": "adm_stadtkreise_a",
            "OUTPUTFORMAT": "application/vnd.geo+json", "SRSNAME": "EPSG:2056"}),
    },
    "swisstopo": {
        "label": "swisstopo swissBOUNDARIES3D, Gemeinde 261 Zürich (OGD, source: Bundesamt für Landestopografie swisstopo)",
        "file": "swissboundaries3d_gemeinde_261.json",
        "url": "https://api3.geo.admin.ch/rest/services/api/MapServer/find?" + urllib.parse.urlencode({
            "layer": "ch.swisstopo.swissboundaries3d-gemeinde-flaeche.fill", "searchText": "261",
            "searchField": "id", "contains": "false", "returnGeometry": "true", "sr": "2056",
            "geometryFormat": "geojson"}),
    },
}


def load_boundary(source, refresh):
    """[(kreis number or 0, [rings as float arrays (n, 2)])] of the city in LV95, and the raw bytes' hash."""
    spec = SOURCES[source]
    path = os.path.join(BOUNDARY_DIR, spec["file"])
    if refresh or not os.path.isfile(path):
        os.makedirs(BOUNDARY_DIR, exist_ok=True)
        request = urllib.request.Request(spec["url"], headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=120) as response:
            data = response.read()
        with open(path + ".part", "wb") as handle:
            handle.write(data)
        os.replace(path + ".part", path)
        print(f"city-cells: boundary downloaded, {len(data) / 1e3:.0f} kB -> {path}")
    with open(path, "rb") as handle:
        data = handle.read()
    document = json.loads(data.decode("utf-8"))
    features = document.get("features") or document.get("results") or []
    polygons = []
    for feature in features:
        properties = feature.get("properties") or {}
        if source == "swisstopo" and not properties.get("is_current_jahr", True):
            continue
        try:
            kreis = int(float(properties.get("name") or 0)) if source == "wfs" else 0
        except (TypeError, ValueError):
            kreis = 0
        for rings in polygons_of(feature):
            rings = [np.asarray(ring, dtype=np.float64)[:, :2] for ring in rings if len(ring) >= 4]
            if rings:
                polygons.append((kreis, rings))
    if not polygons:
        raise RuntimeError(f"no polygons in {path}")
    east = np.concatenate([ring[:, 0] for _, rings in polygons for ring in rings])
    if east.min() < 2.4e6 or east.max() > 2.9e6:
        raise RuntimeError("the boundary is not in LV95 (EPSG:2056)")
    return polygons, hashlib.sha256(data).hexdigest()[:16]


def walk(line, spacing, max_gap=None):
    """Points along a polyline at most `spacing` apart (segments longer than max_gap are not walked)."""
    line = np.asarray(line, dtype=np.float64)
    points = [line[:1]]
    for a, b in zip(line[:-1], line[1:]):
        length = float(np.hypot(*(b - a)))
        if max_gap is not None and length > max_gap:
            points.append(b[None])
            continue
        steps = max(1, int(np.ceil(length / spacing)))
        points.append(a + (b - a) * (np.arange(1, steps + 1) / steps)[:, None])
    return np.vstack(points)


def distance_to_points(east0, north0, size, points):
    """Distance from each square (lower-left corners east0, north0) to the nearest of the points; 0 if one is inside."""
    best = np.empty(len(east0))
    px, py = points[:, 0], points[:, 1]
    for start in range(0, len(east0), 128):
        e = east0[start:start + 128, None]
        n = north0[start:start + 128, None]
        dx = np.maximum(np.maximum(e - px, px - (e + size)), 0.0)
        dy = np.maximum(np.maximum(n - py, py - (n + size)), 0.0)
        best[start:start + 128] = np.sqrt((dx * dx + dy * dy).min(axis=1))
    return best


def route_points():
    """Today's tram route in LV95, walked every SPACING metres; None when there is no route file."""
    if not os.path.isfile(ROUTE_FILE):
        return None
    lon, lat = zip(*load_route_wgs84())
    east, north, _ = lv95.wgs84_to_lv95(lon, lat)
    return walk(np.column_stack([east, north]), SPACING, max_gap=200.0)   # not across the jump between directions


def cell_id(ix, iy):
    return f"C_{ix}_{iy}".replace("-", "m")


def write_png(path, rgb):
    """Minimal PNG writer (rgb: uint8 array rows x columns x 3, row 0 at the top)."""
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))
    rows, columns, _ = rgb.shape
    raw = np.hstack([np.zeros((rows, 1), np.uint8), rgb.reshape(rows, columns * 3)]).tobytes()
    with open(path, "wb") as handle:
        handle.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", columns, rows, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=["auto", "wfs", "swisstopo"], default="auto",
                        help="auto = Stadt Zürich WFS, swisstopo if that fails")
    parser.add_argument("--cell", type=float, default=CELL)
    parser.add_argument("--buffer", type=float, default=BUFFER)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--out", default=OUT_FILE)
    args = parser.parse_args()
    cell = args.cell
    per_side = int(round(cell / SAMPLE))
    if abs(per_side * SAMPLE - cell) > 1e-6:
        parser.error(f"--cell must be a multiple of {SAMPLE:.0f} m")

    polygons = None
    for source in (["wfs", "swisstopo"] if args.source == "auto" else [args.source]):
        try:
            polygons, boundary_hash = load_boundary(source, args.refresh)
            break
        except Exception as error:  # noqa: BLE001
            print(f"city-cells: boundary from {source} FAILED: {error}")
    if polygons is None:
        sys.exit(1)
    print(f"city-cells: boundary: {SOURCES[source]['label']}, {len(polygons)} polygons")

    # candidate cells: the boundary's box plus the buffer, snapped outwards to the grid
    vertices = np.vstack([ring for _, rings in polygons for ring in rings])
    ix0 = int(np.floor((vertices[:, 0].min() - args.buffer - E0) / cell))
    ix1 = int(np.floor((vertices[:, 0].max() + args.buffer - E0) / cell))
    iy0 = int(np.floor((vertices[:, 1].min() - args.buffer - N0) / cell))
    iy1 = int(np.floor((vertices[:, 1].max() + args.buffer - N0) / cell))
    columns, rows = ix1 - ix0 + 1, iy1 - iy0 + 1
    west, south = E0 + ix0 * cell, N0 + iy0 * cell

    # the city on a 16 m raster (cell centres of the raster inside a district); districts do not overlap
    kreis_raster = np.zeros((rows * per_side, columns * per_side), dtype=np.int16)
    for kreis, rings in polygons:
        mask = np.zeros(kreis_raster.shape, dtype=bool)
        rasterize_polygon(mask, rings, west, south, SAMPLE)
        kreis_raster[mask] = kreis if kreis else -1
    inside = kreis_raster != 0
    city_area = inside.sum() * SAMPLE * SAMPLE / 1e6
    blocks = inside.reshape(rows, per_side, columns, per_side)
    fraction = blocks.mean(axis=(1, 3))

    gx, gy = np.meshgrid(np.arange(columns), np.arange(rows))
    east0 = (west + gx * cell).ravel()
    north0 = (south + gy * cell).ravel()
    boundary_points = np.vstack([walk(np.vstack([ring, ring[:1]]), SPACING) for _, rings in polygons for ring in rings])
    city_dist = distance_to_points(east0, north0, cell, boundary_points).reshape(rows, columns)
    touches = (fraction > 0) | (city_dist == 0.0)      # the raster can miss a sliver; a boundary point inside cannot
    city_dist[touches] = 0.0
    keep = touches | (city_dist <= args.buffer)

    track = route_points()
    route_dist = (distance_to_points(east0, north0, cell, track).reshape(rows, columns)
                  if track is not None else np.full((rows, columns), -1.0))

    kreis_blocks = kreis_raster.reshape(rows, per_side, columns, per_side).transpose(0, 2, 1, 3).reshape(rows, columns, -1)
    cells = []
    for row in range(rows):
        for column in range(columns):
            if not keep[row, column]:
                continue
            ix, iy = ix0 + column, iy0 + row
            values = kreis_blocks[row, column]
            values = values[values > 0]
            cells.append({
                "id": cell_id(ix, iy), "ix": ix, "iy": iy,
                "bounds": [west + column * cell, south + row * cell, west + (column + 1) * cell, south + (row + 1) * cell],
                "zone": "city" if touches[row, column] else "belt",
                "city_fraction": round(float(fraction[row, column]), 3),
                "kreis": int(np.bincount(values).argmax()) if len(values) else 0,
                "city_dist": round(float(city_dist[row, column]), 1),
                "route_dist": round(float(route_dist[row, column]), 1),
            })
    # nearest to today's route first: the order in which the city grows outwards from what exists
    cells.sort(key=lambda c: (c["route_dist"], c["iy"], c["ix"]))

    city = [c for c in cells if c["zone"] == "city"]
    belt = [c for c in cells if c["zone"] == "belt"]
    full = [c for c in city if c["city_fraction"] >= 0.999]
    counts = {
        "cells": len(cells), "city": len(city), "city_entirely_inside": len(full), "city_on_border": len(city) - len(full),
        "belt": len(belt),
        "route_crosses": sum(1 for c in cells if c["route_dist"] == 0.0),
        "route_within_300m": sum(1 for c in cells if 0.0 <= c["route_dist"] <= 300.0),
    }
    document = {
        "version": 1,
        "made": datetime.date.today().isoformat(),
        "boundary": {"source": SOURCES[source]["label"], "file": os.path.relpath(
            os.path.join(BOUNDARY_DIR, SOURCES[source]["file"]), RAW_DIR).replace("\\", "/"), "sha256_16": boundary_hash},
        "grid": {"crs": "EPSG:2056", "cell": cell, "origin": [E0, N0], "buffer": args.buffer,
                 "id": "C_<ix>_<iy>, minus written as m; cell covers origin + index * cell .. + cell",
                 "ix": [ix0, ix1], "iy": [iy0, iy1]},
        "area_km2": {"city": round(float(city_area), 2), "cells": round(len(cells) * cell * cell / 1e6, 2)},
        "counts": counts,
        "cells": cells,
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(document, handle, separators=(",", ":"))

    # overview picture, 4 px per cell: city dark blue, border cells mid blue, belt light, today's route orange
    picture = np.full((rows, columns, 3), 245, dtype=np.uint8)
    picture[keep] = (196, 214, 235)
    picture[touches] = (96, 140, 200)
    picture[fraction >= 0.999] = (40, 80, 150)
    if track is not None:
        picture[(route_dist >= 0) & (route_dist <= 300.0) & keep] = (250, 190, 90)
        picture[(route_dist == 0.0) & keep] = (230, 110, 20)
    picture = np.repeat(np.repeat(picture[::-1], 4, axis=0), 4, axis=1)
    write_png(os.path.splitext(args.out)[0] + ".png", picture)

    print(f"city-cells: grid {cell:.0f} m from origin E {E0:.0f} N {N0:.0f}, ix {ix0}..{ix1}, iy {iy0}..{iy1} "
          f"({columns} x {rows} = {columns * rows} candidates)")
    print(f"city-cells: city area {city_area:.1f} km2; with the {args.buffer:.0f} m belt the cells cover "
          f"{len(cells) * cell * cell / 1e6:.1f} km2")
    print(f"city-cells: {len(cells)} cells: {len(city)} city ({len(full)} entirely inside, {len(city) - len(full)} on the border), "
          f"{len(belt)} belt")
    if track is not None:
        print(f"city-cells: today's route crosses {counts['route_crosses']} cells; {counts['route_within_300m']} lie within 300 m of it")
    print(f"city-cells: done -> {args.out} ({os.path.getsize(args.out) / 1e3:.0f} kB)")


if __name__ == "__main__":
    main()
