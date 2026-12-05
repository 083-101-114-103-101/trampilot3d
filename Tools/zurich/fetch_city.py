"""Downloads the open city data around the tram route from Stadt Zürich's geoportal (WFS, CC0).

    python fetch_city.py            # everything, cached in RawData/zurich/city/<layer>.geojson
    python fetch_city.py --refresh  # download again

City-wide (Docs/citywide-pipeline.md): the same layers for every 2048 m fetch block of RawData/zurich/cells.json,
in RawData/zurich/blocks/<block>/<layer>.geojson, with the state in RawData/zurich/blocks/manifest.json. A run
that was stopped goes on where it was; read the result per cell with cell_data.py.

    python fetch_city.py --blocks                    # every block, nearest to the route first; skips what is done
    python fetch_city.py --blocks --ring 1           # only the blocks under the route and one ring round them
    python fetch_city.py --blocks --only B_0_0,B_1_0 --layers bauten_dachmodell_3d
    python fetch_city.py --blocks --refresh          # download again

Coordinates are LV95 (EPSG:2056). Run with any Python 3.9+ that has numpy (Blender's works).
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lv95  # noqa: E402
from fetch_mesh import RAW_DIR, load_route_wgs84  # noqa: E402

OUT_DIR = os.path.join(RAW_DIR, "city")
WFS = "https://www.ogd.stadt-zuerich.ch/wfs/geoportal/{dataset}"
MARGIN = 300.0   # metres around the track
PAGE = 5000
USER_AGENT = "trampilot-data-pipeline/0.1"
BLOCKS_DIR = os.path.join(RAW_DIR, "blocks")
RETRIES = 5      # per request, waiting 3, 6, 12, 24 s in between
PAUSE = 0.15     # seconds between two requests: one request at a time, and not as fast as possible

# dataset -> layers
LAYERS = {
    "VBZ_Infrastruktur_OGD": [
        "strecke_gleisachse", "strecke_schienen", "strecke_tr_weiche",
        "fahrleitungen_fahrdraht", "fahrleitungen_mast", "fahrleitungen_mauerbolzen",
        "fahrleitungen_tragwerk_linie", "fahrleitungen_ausleger",
        "haltestellen_haltebalken", "haltestellen_wartehalle", "haltestellen_sitzgelegenheit",
        "haltestellen_ticketautomat", "haltestellen_dfi_anzeiger", "haltestellen_papierkorb",
        "haltestellen_plakatstelle", "haltestellen_elektroschrank", "haltestellen_blindenrillenplat",
        "strecke_steuerungskabine", "strecke_weichenantriebskasten",
        "haltestellen_sipf", "haltestellen_infosystem",
    ],
    "Baumkataster": ["baumkataster_baumstandorte"],
    "Oeffentliche_Beleuchtung_der_Stadt_Zuerich": ["ewz_brennstelle_p"],
    "Amtliche_Vermessung_Stadt_Zuerich": ["av_bo_boflaeche_a", "av_ei_flaechenelement_a"],
    "Bauten___Dachmodell": ["bauten_dachmodell_3d"],
    # building register: number of floors, construction year and use of every building (for the facades)
    "Gebaeude__und_Wohnungsregister_der_Stadt_Zuerich__GWZ__gemaess_GWR_Datenmodell": ["gwr_stzh_gebaeude"],
    # life on the street: every marked parking space, the walking and cycling network, signed speed limits
    "Oeffentlich_zugaengliche_Strassenparkplaetze_OGD": ["view_pp_ogd"],
    "Fuss__und_Velowegnetz": ["tbl_routennetz"],
    "Signalisierte_Geschwindigkeiten": ["view_geoserver_tempo_ist"],
    # the public fountains of the water supply: position, year, trough material (granite, shell limestone, concrete...)
    "Brunnen": ["wvz_brunnen"],
    # the street furniture of the whole city: litter bins, the bench register, fire hydrants
    "Abfallgefaesse": ["abfallgefaess_p"],
    "Sitzbankkataster_OGD": ["bankstandorte_ogd"],
    "Hydranten": ["wvz_hydranten"],
    "Zweiradparkierung": ["zweiradabstellplaetze_p"],
    "Sammelstelle": ["poi_sammelstelle_view"],
    "Verkehrsknoten_mit_Lichtsignalanlage": ["tbl_knoten_p"],
}


def route_bbox():
    lon, lat = zip(*load_route_wgs84())
    east, north, _ = lv95.wgs84_to_lv95(lon, lat)
    return (east.min() - MARGIN, north.min() - MARGIN, east.max() + MARGIN, north.max() + MARGIN)


def fetch_layer(dataset, layer, bbox):
    features = []
    start = 0
    while True:
        query = urllib.parse.urlencode({
            "SERVICE": "WFS", "VERSION": "1.1.0", "REQUEST": "GetFeature", "TYPENAME": layer,
            "OUTPUTFORMAT": "application/vnd.geo+json", "SRSNAME": "EPSG:2056",
            "BBOX": ",".join(f"{v:.1f}" for v in bbox), "MAXFEATURES": PAGE, "STARTINDEX": start,
        })
        request = urllib.request.Request(WFS.format(dataset=dataset) + "?" + query,
                                         headers={"User-Agent": "trampilot-data-pipeline/0.1"})
        with urllib.request.urlopen(request, timeout=300) as response:
            page = json.loads(response.read().decode("utf-8"))
        batch = page.get("features", [])
        features.extend(batch)
        if len(batch) < PAGE:
            break
        start += PAGE
    return {"type": "FeatureCollection", "name": layer, "source": f"Stadt Zürich, {dataset} (CC0)", "features": features}


# ---- city-wide: the same layers per 2048 m fetch block ------------------------------------------------------------

def request_wfs(dataset, query, parse):
    """One WFS request with retries (the server answers an overload with an error or an XML report)."""
    url = WFS.format(dataset=dataset) + "?" + urllib.parse.urlencode(query)
    for attempt in range(RETRIES):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=300) as response:
                result = parse(response.read().decode("utf-8"))
            time.sleep(PAUSE)
            return result
        except Exception as error:  # noqa: BLE001
            if attempt == RETRIES - 1:
                raise
            wait = 3.0 * 2 ** attempt
            print(f"fetch-city:   {query['TYPENAME']}: {type(error).__name__}: {str(error)[:120]}; again in {wait:.0f} s",
                  flush=True)
            time.sleep(wait)


def count_hits(dataset, layer, bbox):
    """How many features the server has in the box (resultType=hits); None if it does not say."""
    def parse(text):
        match = re.search(r'numberOfFeatures="(\d+)"', text)
        if match is None and "Exception" in text:
            raise RuntimeError(text[:200])
        return int(match.group(1)) if match else None
    return request_wfs(dataset, {
        "SERVICE": "WFS", "VERSION": "1.1.0", "REQUEST": "GetFeature", "TYPENAME": layer, "SRSNAME": "EPSG:2056",
        "BBOX": ",".join(f"{v:.1f}" for v in bbox), "RESULTTYPE": "hits"}, parse)


def fetch_block_layer(dataset, layer, block, target):
    """Writes one layer of one block page by page (never the whole layer in memory); returns its manifest record."""
    from cell_data import feature_line
    bbox = block["bounds"]
    hits = count_hits(dataset, layer, bbox)
    digest = bytearray(32)          # XOR of the features' SHA-256: does not depend on the order the server sends
    seen = set()
    doubles = 0
    part = target + ".part"
    with open(part, "w", encoding="utf-8", newline="\n") as handle:
        head = {"type": "FeatureCollection", "name": layer, "source": f"Stadt Zürich, {dataset} (CC0)",
                "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::2056"}},
                "block": block["id"], "bbox": bbox, "fetched": datetime.datetime.now().isoformat(timespec="seconds")}
        handle.write(json.dumps(head, ensure_ascii=False)[:-1] + ', "features": [\n')
        start = 0
        while hits != 0:
            batch = request_wfs(dataset, {
                "SERVICE": "WFS", "VERSION": "1.1.0", "REQUEST": "GetFeature", "TYPENAME": layer,
                "OUTPUTFORMAT": "application/vnd.geo+json", "SRSNAME": "EPSG:2056",
                "BBOX": ",".join(f"{v:.1f}" for v in bbox), "MAXFEATURES": PAGE, "STARTINDEX": start,
            }, lambda text: json.loads(text).get("features", []))
            for feature in batch:
                line = feature_line(feature)
                key = feature.get("id") or line      # the row id: the same on every page of one series
                if key in seen:
                    doubles += 1
                    continue
                handle.write((",\n" if seen else "") + line)
                seen.add(key)
                for i, byte in enumerate(hashlib.sha256(line.encode("utf-8")).digest()):
                    digest[i] ^= byte
            start += len(batch)
            # the last page: an empty one, or everything the server counted is here, or (no count) a short page
            if not batch or (hits is not None and start >= hits) or (hits is None and len(batch) < PAGE):
                break
        handle.write(f'\n], "count": {len(seen)}, "digest": "{digest.hex()[:32]}"}}\n')
    os.replace(part, target)
    record = {"status": "ok", "count": len(seen), "hits": hits, "bytes": os.path.getsize(target),
              "digest": digest.hex()[:32], "fetched": head["fetched"]}
    if doubles or (hits is not None and len(seen) != hits):
        record["status"] = "incomplete"       # the pages did not add up to the server's count: fetched again next run
        record["doubles"] = doubles
    return record


def write_json(path, document):
    with open(path + ".part", "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=1)
    os.replace(path + ".part", path)


def fetch_blocks(args):
    from cell_data import blocks, load_cells, route_blocks
    document = load_cells()
    every = blocks(document)
    wanted = list(every)
    if args.ring is not None:
        wanted = route_blocks(args.ring, document)
    if args.only:
        wanted = [b for b in args.only.split(",") if b in every]
    layer_dataset = {layer: dataset for dataset, layers in LAYERS.items() for layer in layers}
    layers = args.layers.split(",") if args.layers else list(layer_dataset)
    unknown = [layer for layer in layers if layer not in layer_dataset]
    if unknown:
        sys.exit(f"fetch-city: unknown layers {unknown}")

    os.makedirs(BLOCKS_DIR, exist_ok=True)
    manifest_file = os.path.join(BLOCKS_DIR, "manifest.json")
    manifest = {"version": 1, "blocks": {}}
    if os.path.isfile(manifest_file):
        with open(manifest_file, encoding="utf-8") as handle:
            manifest = json.load(handle)
    manifest.update({
        "about": "fetch_city.py --blocks: Stadt Zürich WFS layers (CC0) per fetch block; count = features whose box "
                 "touches the block (a feature on a block edge is in both blocks; totals below count it once per block)",
        "grid": {"crs": "EPSG:2056", "block": document["grid"]["cell"] * 8, "cells_per_side": 8,
                 "origin": document["grid"]["origin"], "id": "B_<bx>_<by>, minus written as m"},
        "cells": {"file": "cells.json", "made": document.get("made"), "count": len(document["cells"])},
        "layers": layer_dataset,
    })
    print(f"fetch-city: {len(wanted)} of {len(every)} blocks, {len(layers)} layers -> {BLOCKS_DIR}", flush=True)
    failed = []
    for number, name in enumerate(wanted, 1):
        block = every[name]
        entry = manifest["blocks"].setdefault(name, {})
        entry.update({"bx": block["bx"], "by": block["by"], "bounds": block["bounds"], "cells": block["cells"],
                      "route_dist": block["route_dist"]})
        entry.setdefault("layers", {})
        os.makedirs(os.path.join(BLOCKS_DIR, name), exist_ok=True)
        started, fetched, total = time.time(), 0, 0
        for layer in layers:
            target = os.path.join(BLOCKS_DIR, name, layer + ".geojson")
            record = entry["layers"].get(layer)
            if (record and record.get("status") == "ok" and not args.refresh and os.path.isfile(target)
                    and os.path.getsize(target) == record.get("bytes")):
                total += record["count"]
                continue
            try:
                record = fetch_block_layer(layer_dataset[layer], layer, block, target)
            except Exception as error:  # noqa: BLE001
                record = {"status": "failed", "error": f"{type(error).__name__}: {str(error)[:200]}",
                          "fetched": datetime.datetime.now().isoformat(timespec="seconds")}
                print(f"fetch-city: {name} {layer}: FAILED {record['error']}", flush=True)
            if record["status"] != "ok":
                failed.append((name, layer, record["status"]))
                if record["status"] == "incomplete":
                    print(f"fetch-city: {name} {layer}: INCOMPLETE {record['count']} of {record['hits']} "
                          f"({record.get('doubles', 0)} doubles)", flush=True)
            entry["layers"][layer] = record
            fetched += 1
            total += record.get("count", 0)
            totals = {}
            for other in manifest["blocks"].values():
                for key, value in other.get("layers", {}).items():
                    totals[key] = totals.get(key, 0) + value.get("count", 0)
            manifest["totals"] = totals
            write_json(manifest_file, manifest)
        size = sum(r.get("bytes", 0) for r in entry["layers"].values())
        print(f"fetch-city: [{number}/{len(wanted)}] {name} ({block['cells']['city']} city, {block['cells']['belt']} belt cells): "
              f"{total} features, {size / 1e6:.1f} MB"
              + (f", {fetched} layers fetched in {time.time() - started:.0f} s" if fetched else " (cached)"), flush=True)
    done = [b for b in manifest["blocks"].values()
            if all(b.get("layers", {}).get(layer, {}).get("status") == "ok" for layer in layer_dataset)]
    size = sum(r.get("bytes", 0) for b in manifest["blocks"].values() for r in b.get("layers", {}).values())
    print(f"fetch-city: {len(done)} of {len(every)} blocks complete, {size / 1e6:.0f} MB in {BLOCKS_DIR}")
    for layer in layer_dataset:
        print(f"fetch-city:   {layer}: {manifest.get('totals', {}).get(layer, 0)}")
    if failed:
        print(f"fetch-city: NOT complete: {failed}")
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--blocks", action="store_true", help="city-wide: fetch per 2048 m block of cells.json")
    parser.add_argument("--ring", type=int, help="with --blocks: only the route's blocks and this many rings round them")
    parser.add_argument("--only", help="with --blocks: comma-separated block ids")
    parser.add_argument("--layers", help="with --blocks: comma-separated layer names (default: all)")
    args = parser.parse_args()
    if args.blocks:
        fetch_blocks(args)
        return
    os.makedirs(OUT_DIR, exist_ok=True)
    bbox = route_bbox()
    print("fetch-city: bbox LV95", [round(v) for v in bbox])
    # the cached layers are reused only while they cover the route: when the route grows (a new street section),
    # everything is fetched again for the larger box
    box_file = os.path.join(OUT_DIR, "_bbox.json")
    cached_box = None
    if os.path.isfile(box_file):
        with open(box_file, encoding="utf-8") as handle:
            cached_box = json.load(handle)
    tol = 0.5      # the box is stored rounded to 0.1 m
    if cached_box is None or not (cached_box[0] <= bbox[0] + tol and cached_box[1] <= bbox[1] + tol
                                  and cached_box[2] >= bbox[2] - tol and cached_box[3] >= bbox[3] - tol):
        if cached_box is not None or any(name.endswith(".geojson") for name in os.listdir(OUT_DIR)):
            print("fetch-city: the route reaches beyond the cached layers: fetching them again")
            args.refresh = True
    for dataset, layers in LAYERS.items():
        for layer in layers:
            target = os.path.join(OUT_DIR, layer + ".geojson")
            if os.path.isfile(target) and not args.refresh:
                with open(target, encoding="utf-8") as handle:
                    count = len(json.load(handle)["features"])
                print(f"fetch-city: {layer}: {count} features (cached)")
                continue
            try:
                collection = fetch_layer(dataset, layer, bbox)
            except Exception as error:  # noqa: BLE001
                print(f"fetch-city: {layer}: FAILED {error}")
                continue
            with open(target, "w", encoding="utf-8") as handle:
                json.dump(collection, handle)
            print(f"fetch-city: {layer}: {len(collection['features'])} features, "
                  f"{os.path.getsize(target) / 1e6:.1f} MB", flush=True)
    with open(box_file, "w", encoding="utf-8") as handle:
        json.dump([round(v, 1) for v in bbox], handle)


if __name__ == "__main__":
    main()
