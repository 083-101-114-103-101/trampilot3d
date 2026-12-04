"""The city's photo-textured 3D mesh, read tile by tile: numpy only (no bpy), so that any Python can use it.

"3D-Mesh 2025 Stadt Zürich" (Stadt Zürich, Geomatik + Vermessung, CC0) is one 35 GB ZIP of 3D Tiles: 13 tilesets
(`..._3DTiles_<a>-<b>/tileset.json` and nested tileset files), b3dm tiles named `<level>-<x>-<y>.b3dm` with a glTF
and one JPEG per patch. Level 14 is the finest (leaves of about 17 x 20 m, 296 000 of them), each level above has
tiles twice as wide and textures half as fine (13: 75 000 tiles, 12: 20 000).

  * read_b3dm(path or bytes) -> patches (geocentric positions, uv, triangles, JPEG bytes); to_local() -> local metres
  * decode_jpeg(bytes) -> uint8 pixels (OpenImageIO, which Blender's Python brings along)
  * MeshArchive: the ZIP on disk, read with `zipfile` without unpacking it; index(level) lists the tiles of one
    level with their box in local metres (the tiles of that level, and the leaves that end above it), cached in
    RawData/zurich/mesh_full/index_<level>.json.
"""
import json
import os
import posixpath
import re
import struct
import tempfile
import zipfile

import numpy as np

import lv95
from frame import E0, N0, Z0

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
FULL_DIR = os.path.join(PROJECT, "RawData", "zurich", "mesh_full")
ARCHIVE = os.path.join(FULL_DIR, "3D-Mesh_2025_Stadt_Zuerich_3dtiles.zip")

COMPONENT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def read_b3dm(source):
    """Patches of one tile: (geocentric positions Nx3 float64, uv Nx2, triangles Mx3, jpeg bytes).
    `source`: a path, or the bytes of the tile."""
    if isinstance(source, (bytes, bytearray, memoryview)):
        data = bytes(source)
    else:
        with open(source, "rb") as handle:
            data = handle.read()
    magic, _, _, ftj, ftb, btj, btb = struct.unpack("<4sIIIIII", data[:28])
    if magic != b"b3dm":
        raise RuntimeError(f"{source if isinstance(source, str) else 'data'} is not a b3dm tile")
    feature_table = json.loads(data[28:28 + ftj].decode("utf-8").strip() or "{}")
    rtc = np.array(feature_table.get("RTC_CENTER", [0.0, 0.0, 0.0]), dtype=np.float64)
    glb = memoryview(data)[28 + ftj + ftb + btj + btb:]
    json_length = struct.unpack("<I", glb[12:16])[0]
    gltf = json.loads(bytes(glb[20:20 + json_length]).decode("utf-8"))
    binary = glb[20 + json_length + 8:]

    def accessor(index):
        spec = gltf["accessors"][index]
        view = gltf["bufferViews"][spec["bufferView"]]
        dtype = np.dtype(COMPONENT[spec["componentType"]])
        width = WIDTH[spec["type"]]
        offset = view.get("byteOffset", 0) + spec.get("byteOffset", 0)
        stride = view.get("byteStride") or dtype.itemsize * width
        if stride == dtype.itemsize * width:
            array = np.frombuffer(binary, dtype=dtype, count=spec["count"] * width, offset=offset)
        else:
            raw = np.frombuffer(binary, dtype=np.uint8, count=stride * spec["count"], offset=offset)
            array = raw.reshape(spec["count"], stride)[:, :dtype.itemsize * width].copy().view(dtype)
        array = array.reshape(spec["count"], width)
        if spec.get("normalized") and dtype.kind == "u":
            array = array.astype(np.float32) / np.iinfo(dtype).max
        return array

    patches = []

    def visit(node_index, parent):
        node = gltf["nodes"][node_index]
        local = np.eye(4)
        if "matrix" in node:
            local = np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T
        elif "translation" in node:
            local[:3, 3] = node["translation"]
        if "rotation" in node or "scale" in node:
            raise RuntimeError("Tile nodes with rotation/scale are not supported")
        world = parent @ local
        if "mesh" in node:
            for primitive in gltf["meshes"][node["mesh"]]["primitives"]:
                if primitive.get("mode", 4) != 4:
                    continue
                positions = accessor(primitive["attributes"]["POSITION"]).astype(np.float64)
                uv = accessor(primitive["attributes"]["TEXCOORD_0"]).astype(np.float32)
                triangles = accessor(primitive["indices"]).astype(np.int64).reshape(-1, 3)
                y_up = positions @ world[:3, :3].T + world[:3, 3]
                # glTF is y-up, 3D Tiles content is z-up: (x, y, z) -> (x, -z, y)
                geocentric = np.column_stack([y_up[:, 0], -y_up[:, 2], y_up[:, 1]]) + rtc
                material = gltf["materials"][primitive["material"]]
                texture = gltf["textures"][material["pbrMetallicRoughness"]["baseColorTexture"]["index"]]
                view = gltf["bufferViews"][gltf["images"][texture["source"]]["bufferView"]]
                start = view.get("byteOffset", 0)
                patches.append((geocentric, uv, triangles, bytes(binary[start:start + view["byteLength"]])))
        for child in node.get("children", []):
            visit(child, world)

    for root in gltf["scenes"][gltf.get("scene", 0)]["nodes"]:
        visit(root, np.eye(4))
    return patches


def to_local(geocentric):
    east, north, height = lv95.ecef_to_lv95(geocentric[:, 0], geocentric[:, 1], geocentric[:, 2])
    return np.column_stack([east - E0, north - N0, height - Z0])


_scratch = None


def decode_jpeg(jpeg):
    """uint8 pixels (h, w, 3), top row first. OpenImageIO reads files, so the bytes pass through a scratch file."""
    global _scratch
    import OpenImageIO as oiio
    if _scratch is None:
        _scratch = os.path.join(tempfile.gettempdir(), f"trampilot_mesh_{os.getpid()}.jpg")
    with open(_scratch, "wb") as handle:
        handle.write(jpeg)
    image = oiio.ImageInput.open(_scratch)
    if image is None:
        raise RuntimeError(f"cannot decode a tile texture: {oiio.geterror()}")
    try:
        pixels = np.asarray(image.read_image(format="uint8"))
    finally:
        image.close()
    return pixels.reshape(pixels.shape[0], pixels.shape[1], -1)[:, :, :3]


def region_box(region):
    """A tile's region (west, south, east, north in radians on WGS84, heights) as a box in local metres:
    [x0, y0, x1, y1], around all four corners."""
    west, south, east, north = (np.degrees(v) for v in region[:4])
    height = (region[4] + region[5]) / 2.0
    lon = np.array([west, east, west, east])
    lat = np.array([south, south, north, north])
    x, y, z = lv95.geodetic_to_ecef(lon, lat, np.full(4, height))
    e, n, _ = lv95.ecef_to_lv95(x, y, z)
    return [float(e.min() - E0), float(n.min() - N0), float(e.max() - E0), float(n.max() - N0)]


class MeshArchive:
    """The mesh ZIP on disk. Entries are read one by one; nothing is unpacked."""

    def __init__(self, path=ARCHIVE):
        self.path = path
        self.zip = zipfile.ZipFile(path)

    def read(self, name):
        return self.zip.read(name)

    def index(self, level=14, cache=True):
        """[{"path", "box": [x0, y0, x1, y1] local metres, "z": [low, high] ellipsoidal, "level"}] of the tiles to
        read for this level: every tile of the level, and the leaves that end at a coarser one."""
        cached = os.path.join(os.path.dirname(self.path), f"index_{level}.json")
        if cache and os.path.isfile(cached) and os.path.getmtime(cached) >= os.path.getmtime(self.path):
            with open(cached, encoding="utf-8") as handle:
                return json.load(handle)["tiles"]
        names = set(self.zip.namelist())
        tiles = []

        def level_of(uri):
            match = re.search(r"(\d+)-\d+-\d+\.b3dm$", uri)
            return int(match.group(1)) if match else -1

        def visit(tile, base):
            content = tile.get("content")
            uri = content.get("uri", content.get("url")) if content else None
            if uri and uri.lower().endswith(".json"):
                path = posixpath.normpath(posixpath.join(base, uri))
                visit(json.loads(self.zip.read(path).decode("utf-8"))["root"], posixpath.dirname(path))
                return
            children = tile.get("children", [])
            if uri:
                depth = level_of(uri)
                if depth == level or (not children and depth < level):
                    path = posixpath.normpath(posixpath.join(base, uri))
                    if path in names:
                        region = tile["boundingVolume"]["region"]
                        tiles.append({"path": path, "box": [round(v, 2) for v in region_box(region)],
                                      "z": [round(region[4], 1), round(region[5], 1)], "level": depth})
                    return
                if depth > level:
                    return
            for child in children:
                visit(child, base)

        for root in sorted(name for name in names if name.endswith("/tileset.json")):
            visit(json.loads(self.zip.read(root).decode("utf-8"))["root"], posixpath.dirname(root))
        if cache:
            with open(cached, "w", encoding="utf-8") as handle:
                json.dump({"level": level, "tiles": tiles}, handle, separators=(",", ":"))
        return tiles


class TileGrid:
    """Tiles by place: which of them touch a box."""

    def __init__(self, tiles, size=128.0):
        self.tiles, self.size, self.bins = tiles, size, {}
        for number, tile in enumerate(tiles):
            x0, y0, x1, y1 = tile["box"]
            for ix in range(int(x0 // size), int(x1 // size) + 1):
                for iy in range(int(y0 // size), int(y1 // size) + 1):
                    self.bins.setdefault((ix, iy), []).append(number)

    def touching(self, x0, y0, x1, y1):
        found = set()
        for ix in range(int(x0 // self.size), int(x1 // self.size) + 1):
            for iy in range(int(y0 // self.size), int(y1 // self.size) + 1):
                found.update(self.bins.get((ix, iy), ()))
        return [self.tiles[n] for n in sorted(found)
                if self.tiles[n]["box"][0] < x1 and self.tiles[n]["box"][2] > x0
                and self.tiles[n]["box"][1] < y1 and self.tiles[n]["box"][3] > y0]
