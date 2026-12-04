"""Small raster and geometry helpers (numpy only) shared by the city build scripts."""
import json
import os

import numpy as np


def load_features(city_dir, layer):
    path = os.path.join(city_dir, layer + ".geojson")
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)["features"]


def polygons_of(feature):
    """List of polygons, each a list of rings, each ring a list of coordinates."""
    geometry = feature.get("geometry") or {}
    if geometry.get("type") == "Polygon":
        return [geometry["coordinates"]]
    if geometry.get("type") == "MultiPolygon":
        return geometry["coordinates"]
    return []


def rasterize_polygon(mask, rings, x0, y0, cell):
    """Sets mask cells whose centre lies inside the polygon (even-odd rule; rings in local metres)."""
    edges = []
    for ring in rings:
        ring = np.asarray(ring, dtype=np.float64)[:, :2]
        if len(ring) < 3:
            continue
        edges.append(np.hstack([ring, np.roll(ring, -1, axis=0)]))
    if not edges:
        return
    edges = np.vstack(edges)
    ex0, ey0, ex1, ey1 = edges.T
    rows, columns = mask.shape
    first = max(0, int(np.floor((min(ey0.min(), ey1.min()) - y0) / cell)))
    last = min(rows - 1, int(np.ceil((max(ey0.max(), ey1.max()) - y0) / cell)))
    for row in range(first, last + 1):
        y = y0 + (row + 0.5) * cell
        crossing = ((ey0 <= y) & (ey1 > y)) | ((ey1 <= y) & (ey0 > y))
        if not crossing.any():
            continue
        xs = np.sort(ex0[crossing] + (y - ey0[crossing]) * (ex1[crossing] - ex0[crossing]) / (ey1[crossing] - ey0[crossing]))
        for a, b in zip(xs[0::2], xs[1::2]):
            c0 = max(0, int(np.ceil((a - x0) / cell - 0.5)))
            c1 = min(columns - 1, int(np.floor((b - x0) / cell - 0.5)))
            if c1 >= c0:
                mask[row, c0:c1 + 1] = True


def dilate(mask, cells):
    """Grows a boolean mask by `cells` in every direction (square window)."""
    out = mask.copy()
    for shift in range(1, cells + 1):
        out[:, shift:] |= mask[:, :-shift]
        out[:, :-shift] |= mask[:, shift:]
    wide = out.copy()
    for shift in range(1, cells + 1):
        out[shift:, :] |= wide[:-shift, :]
        out[:-shift, :] |= wide[shift:, :]
    return out


def _window(grid, size, pad_value, reducer):
    pad = size // 2
    padded = np.pad(grid, ((0, 0), (pad, pad)), constant_values=pad_value)
    out = padded[:, :grid.shape[1]].copy()
    for shift in range(1, size):
        reducer(out, padded[:, shift:shift + grid.shape[1]], out=out)
    padded = np.pad(out, ((pad, pad), (0, 0)), constant_values=pad_value)
    out = padded[:grid.shape[0], :].copy()
    for shift in range(1, size):
        reducer(out, padded[shift:shift + grid.shape[0], :], out=out)
    return out


def opening(grid, size):
    """Grey opening of a height raster (inf = no data): removes bumps narrower than `size` cells."""
    eroded = _window(grid, size, np.inf, np.minimum)
    eroded[~np.isfinite(eroded)] = -np.inf
    opened = _window(eroded, size, -np.inf, np.maximum)
    opened[~np.isfinite(opened)] = np.nan
    return opened


def fill_holes(grid, passes=400):
    """Fills NaN cells from their neighbours, growing inwards from the edges of each hole."""
    grid = grid.copy()
    for _ in range(passes):
        holes = np.isnan(grid)
        if not holes.any():
            break
        padded = np.pad(grid, 1, constant_values=np.nan)
        stack = np.stack([padded[1:-1, :-2], padded[1:-1, 2:], padded[:-2, 1:-1], padded[2:, 1:-1]])
        valid = ~np.isnan(stack)
        count = valid.sum(axis=0)
        total = np.where(valid, stack, 0.0).sum(axis=0)
        fill = holes & (count > 0)
        grid[fill] = total[fill] / count[fill]
    return grid


def blur(grid, passes=2):
    """Light 3x3 smoothing."""
    for _ in range(passes):
        padded = np.pad(grid, 1, mode="edge")
        grid = (padded[1:-1, 1:-1] * 4 + padded[1:-1, :-2] + padded[1:-1, 2:] + padded[:-2, 1:-1] + padded[2:, 1:-1]) / 8.0
    return grid


class Terrain:
    """Bare-ground height raster in local metres with bilinear sampling."""

    def __init__(self, grid, x0, y0, cell):
        self.grid, self.x0, self.y0, self.cell = grid, float(x0), float(y0), float(cell)

    @classmethod
    def load(cls, path):
        data = np.load(path)
        return cls(data["terrain"], data["x0"], data["y0"], data["cell"])

    def save(self, path):
        np.savez_compressed(path, terrain=self.grid.astype(np.float32), x0=self.x0, y0=self.y0, cell=self.cell)

    def sample(self, x, y):
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        fx = np.clip((x - self.x0) / self.cell - 0.5, 0.0, self.grid.shape[1] - 1.001)
        fy = np.clip((y - self.y0) / self.cell - 0.5, 0.0, self.grid.shape[0] - 1.001)
        c0 = np.floor(fx).astype(np.int64)
        r0 = np.floor(fy).astype(np.int64)
        tx, ty = fx - c0, fy - r0
        g = self.grid
        return ((g[r0, c0] * (1 - tx) + g[r0, c0 + 1] * tx) * (1 - ty)
                + (g[r0 + 1, c0] * (1 - tx) + g[r0 + 1, c0 + 1] * tx) * ty)


class Surface(Terrain):
    """The ground people stand on: the terrain, plus the step up onto the pavements where
    build_pavement.py has built them (RawData/zurich/build/pavement.npz)."""

    @classmethod
    def load(cls, path):
        surface = super().load(path)
        surface.paved = None
        pavement = os.path.join(os.path.dirname(path), "pavement.npz")
        if os.path.isfile(pavement):
            data = np.load(pavement)
            surface.paved, surface.px0, surface.py0 = data["paved"], float(data["x0"]), float(data["y0"])
            surface.pcell, surface.lift = float(data["cell"]), float(data["lift"])
        return surface

    def sample(self, x, y):
        height = super().sample(x, y)
        if self.paved is None:
            return height
        column = np.floor((np.asarray(x, dtype=np.float64) - self.px0) / self.pcell).astype(np.int64)
        row = np.floor((np.asarray(y, dtype=np.float64) - self.py0) / self.pcell).astype(np.int64)
        inside = (row >= 0) & (row < self.paved.shape[0]) & (column >= 0) & (column < self.paved.shape[1])
        on = self.paved[np.clip(row, 0, self.paved.shape[0] - 1), np.clip(column, 0, self.paved.shape[1] - 1)] & inside
        return height + on * self.lift
