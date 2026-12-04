"""Downloads swisstopo's SWISSIMAGE orthophoto for the land round the section (the extent of the swissALTI3D grid
of fetch_terrain.py) at 1 m per pixel, for the game's landscape beyond the modelled streets.

    python fetch_ortho.py          (Blender's bundled Python: numpy and OpenImageIO)
    python fetch_ortho.py --city   the km squares under the cells (city and belt) at 0.5 m per pixel, one JPEG each in
                                   RawData/zurich/ortho/city/ (a second witness for the roof colours that
                                   measure_colours.py reads off the 3D mesh; not shown in the game)

Source: SWISSIMAGE, (c) swisstopo, open government data (source must be named), through the WMS of
wms.geo.admin.ch (layer ch.swisstopo.swissimage, LV95). Only the photo of the ground is used, draped over the
terrain outside the city model; the modelled streets keep their own clean materials.
Output: RawData/zurich/ortho/swissimage_1m.png and its extent in Content/Data/Hinterland_*.json ("ortho").
"""
import json
import os
import sys
import urllib.request

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
OUT_DIR = os.path.join(PROJECT, "RawData", "zurich", "ortho")
HINTERLAND = os.path.join(PROJECT, "Content", "Data", "Hinterland_EscherWyss_Limmatplatz.json")
WMS = ("https://wms.geo.admin.ch/?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS=ch.swisstopo.swissimage&STYLES="
       "&CRS=EPSG:2056&BBOX={e0},{n0},{e1},{n1}&WIDTH={w}&HEIGHT={h}&FORMAT=image/jpeg")
BLOCK = 1000          # metres per request
PIXEL = 1.0           # metres per pixel
CITY_PIXELS = 2000    # --city: pixels across a km square (0.5 m)


def fetch_city():
    """The km squares that hold a cell, 2000 x 2000 px each: city/block_<east>_<north of its top edge>.jpg."""
    out_dir = os.path.join(OUT_DIR, "city")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(PROJECT, "RawData", "zurich", "cells.json"), encoding="utf-8") as handle:
        cells = json.load(handle)["cells"]        # the belt too: its roofs have no other witness
    squares = sorted({(int(e // BLOCK), int(n // BLOCK)) for cell in cells
                      for e in (cell["bounds"][0], cell["bounds"][2] - 1.0) for n in (cell["bounds"][1], cell["bounds"][3] - 1.0)})
    fetched = 0
    for count, (ke, kn) in enumerate(squares, 1):
        e0, n0 = ke * BLOCK, kn * BLOCK
        path = os.path.join(out_dir, f"block_{e0}_{n0 + BLOCK}.jpg")
        if not os.path.isfile(path):
            url = WMS.format(e0=e0, n0=n0, e1=e0 + BLOCK, n1=n0 + BLOCK, w=CITY_PIXELS, h=CITY_PIXELS)
            request = urllib.request.Request(url, headers={"User-Agent": "ortho-fetch/1.0"})
            for attempt in range(4):
                try:
                    with urllib.request.urlopen(request, timeout=180) as response:
                        data = response.read()
                    break
                except Exception:  # noqa: BLE001
                    if attempt == 3:
                        raise
            if data[:2] != bytes([0xFF, 0xD8]):
                raise RuntimeError(f"no JPEG for {e0} {n0}: {data[:200]!r}")
            with open(path + ".part", "wb") as handle:
                handle.write(data)
            os.replace(path + ".part", path)
            fetched += 1
        if count % 16 == 0 or count == len(squares):
            print(f"fetch-ortho: {count}/{len(squares)} km squares ({fetched} fetched)", flush=True)


def main():
    if "--city" in sys.argv:
        fetch_city()
        return
    import OpenImageIO as oiio
    from frame import E0, N0
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(HINTERLAND, encoding="utf-8") as handle:
        hinterland = json.load(handle)
    e0 = round(hinterland["x0"] + E0)
    n1 = round(hinterland["y1"] + N0)
    e1 = e0 + hinterland["cols"] * hinterland["cell"]
    n0 = n1 - hinterland["rows"] * hinterland["cell"]
    size = int(BLOCK / PIXEL)
    cols, rows = int((e1 - e0) // BLOCK), int((n1 - n0) // BLOCK)
    image = np.zeros((rows * size, cols * size, 3), dtype=np.uint8)
    for row in range(rows):
        for col in range(cols):
            be0, bn1 = e0 + col * BLOCK, n1 - row * BLOCK
            path = os.path.join(OUT_DIR, f"block_{be0}_{bn1}.jpg")
            if not os.path.isfile(path):
                url = WMS.format(e0=be0, n0=bn1 - BLOCK, e1=be0 + BLOCK, n1=bn1, w=size, h=size)
                request = urllib.request.Request(url, headers={"User-Agent": "Trampilot-ortho/1.0"})
                with urllib.request.urlopen(request, timeout=120) as response, open(path, "wb") as handle:
                    handle.write(response.read())
            block = oiio.ImageBuf(path)
            pixels = np.asarray(block.get_pixels(oiio.UINT8))[:, :, :3]
            image[row * size:(row + 1) * size, col * size:(col + 1) * size] = pixels
    out = os.path.join(OUT_DIR, "swissimage_1m.png")
    spec = oiio.ImageSpec(image.shape[1], image.shape[0], 3, oiio.UINT8)
    buffer = oiio.ImageBuf(spec)
    buffer.set_pixels(oiio.ROI(0, image.shape[1], 0, image.shape[0], 0, 1, 0, 3), image)
    buffer.write(out)
    hinterland["ortho"] = {"x0": e0 - E0, "y1": n1 - N0, "width": e1 - e0, "height": n1 - n0,
                           "source": "SWISSIMAGE (c) swisstopo, WMS ch.swisstopo.swissimage, 1 m per pixel"}
    with open(HINTERLAND, "w", encoding="utf-8") as handle:
        json.dump(hinterland, handle, separators=(",", ":"))
    print(f"fetch-ortho: {cols * rows} blocks, {image.shape[1]} x {image.shape[0]} px -> {out}")


if __name__ == "__main__":
    main()
