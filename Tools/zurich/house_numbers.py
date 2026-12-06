"""House numbers for the small blue enamel plates beside the entrances: the city's building addresses
(Adressen_Stadt_Zuerich, layer adrstzh_adressen_stzh_p, CC0, daily updated; RawData/zurich/addresses/adressen.geojson,
fetched with PROPERTYNAME=hausnummer,hausnummer_ori,lokalisationsname,status_txt,gwr_egid,hausnummer_koord_ost,
hausnummer_koord_nord). Only built addresses (status "real"). The survey's house-number point lies at the entrance.
Writes RawData/zurich/addresses/house_numbers.json: [[index, label], ...], index 1.. (0 = blank), the cells of the
atlas T_Kit_HouseNumbers (Tools/build-stop-names.py --numbers). cell_tram.py places the plates (kind 36).

    python house_numbers.py
"""
import json
import os

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.normpath(os.path.join(HERE, "..", "..", "RawData", "zurich", "addresses"))
SOURCE = os.path.join(DIR, "adressen.geojson")
OUT = os.path.join(DIR, "house_numbers.json")
MAX_LABELS = 64 * 64 - 1

_points = None
_index = None


def index_of(label):
    global _index
    if _index is None:
        with open(OUT, encoding="utf-8") as handle:
            _index = {label: index for index, label in json.load(handle)}
    return _index.get(label, 0)


def points():
    """(east, north, label) of every built address, as numpy arrays (LV95) and a list of labels."""
    global _points
    if _points is None:
        with open(SOURCE, encoding="utf-8") as handle:
            features = json.load(handle)["features"]
        rows = [(p["hausnummer_koord_ost"], p["hausnummer_koord_nord"], str(p["hausnummer"]).strip())
                for p in (f["properties"] for f in features)
                if p.get("status_txt") == "real" and p.get("hausnummer") and p.get("hausnummer_koord_ost")]
        _points = (np.array([[e, n] for e, n, _ in rows], dtype=np.float64).reshape(-1, 2), [label for _, _, label in rows])
        global _buildings
        _buildings = [str(p.get("gwr_egid") or "") for p in (f["properties"] for f in features)
                      if p.get("status_txt") == "real" and p.get("hausnummer") and p.get("hausnummer_koord_ost")]
    return _points


_buildings = None


def buildings():
    """The register id (egid) of each address's building, in the order of points()."""
    points()
    return _buildings


def main():
    _, labels = points()
    names = sorted(set(labels), key=lambda s: (len(s), s))
    if len(names) > MAX_LABELS:
        raise RuntimeError(f"{len(names)} labels do not fit the atlas")
    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump([[i + 1, n] for i, n in enumerate(names)], handle, ensure_ascii=False)
    print(f"house-numbers: {len(labels)} addresses, {len(names)} labels -> {OUT}")


if __name__ == "__main__":
    main()
