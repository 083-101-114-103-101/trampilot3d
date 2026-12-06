"""The streets' names for the blue name plates on the corner houses: every name of the city's route network
(tbl_routennetz, CC0) that is a street's, square's or lane's name (not a crossing, a station's stairs, a park or a
tunnel). Writes RawData/zurich/street_names.json: [[index, name], ...], index 1.. (0 = blank), the cells of the atlas
T_Kit_StreetNames (Tools/build-stop-names.py --streets). cell_tram.py places the plates (kind 30).

    python street_names.py
"""
import glob
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.normpath(os.path.join(HERE, "..", "..", "RawData", "zurich"))
OUT = os.path.join(RAW, "street_names.json")
SUFFIX = re.compile(r"(strasse|gasse|weg|platz|quai|steig|stieg|rain|halde|gässli|allee|brücke|graben|ring|steg|treppe|"
                    r"promenade|hof|matt|acker|wiese)$", re.IGNORECASE)
PREFIX = re.compile(r"^(Am|An der|Auf der|Auf dem|Im|In der|In den|Zur|Zum|Unter[e]?|Ober[e]?|Hinter[e]?|Vordere|"
                    r"Alte|Neue|Obere|Untere|St\.) ")
NOT_A_STREET = re.compile(r"berquerung|Fussweg$|^Veloweg$|tunnel|Tunnel|Perron|Treppe zwischen|Unterführung|viadukt|"
                          r"^Bahnhof |^Tram|^Friedhof|^Verbindung|^Zufahrt|^Einfahrt|^Ausfahrt|^Seilbahn|park$|Park$|"
                          r"^Park |Passerelle|,|\d|^(Feldweg|Radweg|Waldweg|Rundweg|Wanderweg|Bahnhof)$")
MAX_NAMES = 32 * 128 - 1


def is_street(name):
    name = name.strip()
    if not name or NOT_A_STREET.search(name) or len(name) > 34:
        return False
    if SUFFIX.fullmatch(name) or " " not in name and len(name) < 6:
        return False                    # a bare "Platz" or "Weg": a piece of the network with no street's name
    return bool(SUFFIX.search(name)) or bool(PREFIX.match(name))


_index = None


ADDRESSES = os.path.join(RAW, "addresses", "adressen.geojson")
OSM_STREETS = os.path.join(RAW, "..", "osm", "streets", "streets.json")


def confirmed_names():
    """The names a second source knows: a street name of the city's addresses (lokalisationsname) or a named
    OpenStreetMap street. The route network also names pieces "Parkplatz", "Innenhof" or "Quartierstrasse", which
    are kinds of way, not names (qc_street_plates.py found 81 such plates); None when neither source is there."""
    names = set()
    if os.path.isfile(ADDRESSES):
        with open(ADDRESSES, encoding="utf-8") as handle:
            names |= {str((f.get("properties") or {}).get("lokalisationsname") or "").strip()
                      for f in json.load(handle).get("features", [])}
    if os.path.isfile(OSM_STREETS):
        with open(OSM_STREETS, encoding="utf-8") as handle:
            names |= {str((w.get("tags") or {}).get("name") or "").strip() for w in json.load(handle).get("elements", [])}
    names = {_key(n) for n in names if n.strip()}
    return names or None


# kinds of way the route network writes where a name would be; never on a plate
GENERIC = {"Parkplatz", "Spielplatz", "Sportplatz", "Schulhausplatz", "Schulhof", "Innenhof", "Quartierstrasse",
           "Unbenannte Strasse", "Vorfahrtsstrasse", "Durchgangsweg", "Fahrradweg", "Rangierweg", "Altstadtgasse",
           "Bootssteg", "Strasse/Parkplatz", "Fussweg/Platz", "Schulhaus-/Sportplatz", "Durchquerung Hof",
           "Fuss- und Veloweg", "Zweierplatz", "Kohlenplatzweg", "Spinnereizplatz", "Brupacherplatz"}


def _named(name):
    """A square or a way named after a person that no second source lists (squares are areas in OSM, not streets,
    and have no addresses): Turbinenplatz, Rosa-Bloch-Weg."""
    return name not in GENERIC and not name.startswith(("Bus", "Strasse ", "Schule ", "Siedlung ")) and (
        name.endswith("platz") or "-" in name)


def _key(name):
    """Case-blind, "str." spelled out, hyphens, spaces and dots ignored ("Albin Zollinger-Platz" = "Albin-Zollinger-Platz")."""
    return re.sub(r"[\s\-.']", "", str(name).casefold().replace("str.", "strasse"))


def index_of(name):
    """The atlas cell of a street's name, 0 when it has none or no second source confirms it."""
    global _index
    if _index is None:
        _index = {}
        if os.path.isfile(OUT):
            with open(OUT, encoding="utf-8") as handle:
                _index = {name: index for index, name in json.load(handle)}
            confirmed = confirmed_names()
            if confirmed is not None:
                _index = {name: index for name, index in _index.items() if _key(name) in confirmed or _named(name)}
    return _index.get(str(name or "").strip(), 0)


def main():
    names = set()
    for path in glob.glob(os.path.join(RAW, "blocks", "*", "tbl_routennetz.geojson")):
        with open(path, encoding="utf-8") as handle:
            for feature in json.load(handle)["features"]:
                name = str((feature.get("properties") or {}).get("name") or "").strip()
                if is_street(name):
                    names.add(name)
    names = sorted(names)
    if len(names) > MAX_NAMES:
        raise RuntimeError(f"{len(names)} names do not fit the atlas")
    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump([[i + 1, n] for i, n in enumerate(names)], handle, ensure_ascii=False)
    print(f"street-names: {len(names)} names -> {OUT}")


if __name__ == "__main__":
    main()
