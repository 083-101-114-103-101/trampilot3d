"""Merges OpenStreetMap extracts (API /map downloads) into one file, so the route can grow section by section.

    python merge_osm.py out.osm a.osm b.osm ...

Elements with the same type and id are kept once (the higher version wins); the output lists nodes, then ways,
then relations, as the OSM tools expect, and its bounds cover all inputs. Relations are merged member list and
all: an extract holds every relation that touches it with its full member list, so they agree.
"""
import sys
from xml.etree import ElementTree


def main(out_path, paths):
    kept = {"node": {}, "way": {}, "relation": {}}
    bounds = None
    for path in paths:
        for _, element in ElementTree.iterparse(path, events=("end",)):
            if element.tag == "bounds":
                box = [float(element.get(k)) for k in ("minlat", "minlon", "maxlat", "maxlon")]
                bounds = box if bounds is None else [min(bounds[0], box[0]), min(bounds[1], box[1]),
                                                     max(bounds[2], box[2]), max(bounds[3], box[3])]
            elif element.tag in kept:
                known = kept[element.tag].get(element.get("id"))
                if known is None or int(element.get("version", 0)) > int(known.get("version", 0)):
                    kept[element.tag][element.get("id")] = element
                # not cleared: the element is kept whole
    root = ElementTree.Element("osm", {"version": "0.6", "generator": "Trampilot merge_osm.py",
                                       "copyright": "OpenStreetMap and contributors",
                                       "license": "http://opendatacommons.org/licenses/odbl/1-0/"})
    if bounds:
        ElementTree.SubElement(root, "bounds", {k: f"{v:.7f}" for k, v in zip(("minlat", "minlon", "maxlat", "maxlon"), bounds)})
    for kind in ("node", "way", "relation"):
        for _, element in sorted(kept[kind].items(), key=lambda item: int(item[0])):
            root.append(element)
    ElementTree.ElementTree(root).write(out_path, encoding="UTF-8", xml_declaration=True)
    print(f"merge-osm: {len(kept['node'])} nodes, {len(kept['way'])} ways, {len(kept['relation'])} relations "
          f"from {len(paths)} extracts -> {out_path}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
