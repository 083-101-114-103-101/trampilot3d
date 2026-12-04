"""What OpenStreetMap mappers recorded about the buildings: number of floors, colour, roof shape.

A further witness for the facades next to the flight photos and the building register (build_facades.py). The
tags were entered by people who stood in front of the house, but only for some of the buildings: in the section
Escher-Wyss-Platz - Limmatplatz about four in ten have a floor count and one in fifty a colour.
(c) OpenStreetMap contributors, ODbL. numpy only.
"""
import os
import re
import xml.etree.ElementTree as ElementTree

import numpy as np

import lv95
from frame import E0, N0

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
OSM_FILE = os.path.join(PROJECT, "RawData", "osm", "section.osm")

# colour names mappers use, as sRGB; walls are never as pure as the name
NAMED = {
    "white": (238, 236, 230), "grey": (150, 150, 148), "gray": (150, 150, 148), "lightgrey": (198, 198, 195),
    "lightgray": (198, 198, 195), "darkgrey": (95, 95, 95), "darkgray": (95, 95, 95), "silver": (190, 190, 190),
    "black": (40, 40, 40), "beige": (222, 207, 175), "cream": (236, 225, 195), "ivory": (238, 232, 210),
    "yellow": (232, 205, 120), "orange": (224, 150, 80), "red": (170, 70, 55), "maroon": (120, 50, 45),
    "pink": (226, 180, 175), "brown": (130, 95, 70), "tan": (200, 170, 130), "green": (120, 150, 110),
    "blue": (120, 150, 185), "lightblue": (170, 200, 220), "purple": (140, 110, 150),
}


def parse_colour(text):
    """A mapper's colour (name or #rrggbb) as linear RGB, or None."""
    text = (text or "").strip().lower().replace(" ", "").replace("_", "")
    match = re.fullmatch(r"#([0-9a-f]{6})", text)
    if match:
        srgb = [int(match.group(1)[i:i + 2], 16) for i in (0, 2, 4)]
    elif re.fullmatch(r"#([0-9a-f]{3})", text):
        srgb = [int(c * 2, 16) for c in text[1:]]
    elif text in NAMED:
        srgb = NAMED[text]
    else:
        return None
    return np.power(np.array(srgb, dtype=np.float64) / 255.0, 2.2)


def number(text):
    try:
        return float(str(text).replace(",", ".").split(";")[0])
    except (TypeError, ValueError):
        return None


class OsmBuildings:
    """Outlines of the mapped buildings in the local frame, with what is tagged on them."""

    def __init__(self, path=OSM_FILE):
        self.items = []
        if not os.path.isfile(path):
            return
        nodes, ways = {}, []
        for _, element in ElementTree.iterparse(path, events=("end",)):
            if element.tag == "node":
                nodes[element.get("id")] = (float(element.get("lon")), float(element.get("lat")))
                element.clear()
            elif element.tag == "way":
                tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
                # whole buildings only: parts (a low wing, a podium) carry their own, smaller floor counts
                if "building" in tags:
                    ways.append(([n.get("ref") for n in element.findall("nd")], tags))
                element.clear()
        for refs, tags in ways:
            points = [nodes[r] for r in refs if r in nodes]
            if len(points) < 4:
                continue
            lon, lat = np.array(points).T
            east, north, _ = lv95.wgs84_to_lv95(lon, lat)
            outline = np.column_stack([east - E0, north - N0])
            levels = number(tags.get("building:levels"))
            colour = parse_colour(tags.get("building:colour") or tags.get("building:facade:colour"))
            if levels is None and colour is None:
                continue
            x, y = outline[:, 0], outline[:, 1]
            area = 0.5 * abs(float(np.dot(x[:-1], y[1:]) - np.dot(x[1:], y[:-1])))
            self.items.append({"outline": outline, "low": outline.min(axis=0), "high": outline.max(axis=0), "area": area,
                               "levels": int(round(levels)) if levels and 0 < levels < 60 else None,
                               "roof_levels": int(round(number(tags.get("roof:levels")) or 0)),
                               "colour": colour, "colour_text": tags.get("building:colour")})

    def near(self, low, high):
        """The tagged outlines that reach into a rectangle (to narrow down before many `at` calls)."""
        return [item for item in self.items
                if item["low"][0] <= high[0] and item["high"][0] >= low[0] and item["low"][1] <= high[1] and item["high"][1] >= low[1]]

    def at(self, point, items=None):
        """The smallest tagged outline that contains the point, or None."""
        best = None
        px, py = float(point[0]), float(point[1])
        for item in self.items if items is None else items:
            if not (item["low"][0] <= px <= item["high"][0] and item["low"][1] <= py <= item["high"][1]):
                continue
            x, y = item["outline"][:, 0], item["outline"][:, 1]
            crossing = ((y[:-1] <= py) & (y[1:] > py)) | ((y[1:] <= py) & (y[:-1] > py))
            if not crossing.any():
                continue
            at_x = x[:-1][crossing] + (py - y[:-1][crossing]) * (x[1:][crossing] - x[:-1][crossing]) / (y[1:][crossing] - y[:-1][crossing])
            if int((at_x > px).sum()) % 2 == 1 and (best is None or item["area"] < best["area"]):
                best = item
        return best
