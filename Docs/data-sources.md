# Data sources for a real Zurich

Researched on 2026-11-29 by querying the catalogues and services directly. Everything marked
"used" is downloaded by the scripts in `Tools/zurich/`; raw downloads go to `RawData/` (not
committed), the game-ready results to `Content/`.

Coordinates: all city data is in the Swiss grid LV95 (EPSG:2056). `Tools/zurich/lv95.py`
converts WGS84 and geocentric coordinates to LV95 with the rigorous swisstopo formulas (checked
against swisstopo's REFRAME service to the millimetre), so the sources line up.

## Stadt Zürich open data (all CC0, no attribution required, credited anyway)

Catalogue: https://data.stadt-zuerich.ch, geodata as WFS at
`https://www.ogd.stadt-zuerich.ch/wfs/geoportal/<Dataset>` (GeoJSON, bounding-box queries).

| Dataset | What it gives the game | Status |
| --- | --- | --- |
| **3D-Mesh 2025 Stadt Zürich** | Photo-textured 3D mesh of the whole city from a 2025 flight (nadir + oblique images + LiDAR), about 4 cm per texel. Real building shapes **and real facade and roof photos**. 35 GB ZIP of 3D Tiles; only the ~2500 tiles along the route (about 240 MB) are fetched with HTTP range requests. Marked as a proof of concept by the city, so quality varies. | used |
| **Bauten - Dachmodell (3D)** / Kombinierte Darstellung | Clean LoD2 building model: wall, roof and ground surfaces per building with the federal building id (EGID), plus bridge pillars. The city lists "Fahrsimulatoren" as an intended use. | downloaded, used for footprints |
| **VBZ-Infrastruktur OGD** | Surveyed track axes and rails, switches, contact wire, masts with heights, wall anchors, span wires with heights, stop bars (exact stopping points), shelters, seats, ticket machines, displays, bins, poster panels. | downloaded, used for track/overhead/stops |
| **Amtliche Vermessung** | Ground cover polygons (carriageway, pavement, traffic islands, gardens, water) and single objects (walls, stairs, pillars, bridges, underpasses). | downloaded |
| **Baumkataster** | Every street and park tree: position, species, crown diameter, height class, planting year. | downloaded, used for trees |
| **Öffentliche Beleuchtung (ewz)** | Position and orientation of every street light. | downloaded, used for lamps |
| **Öffentlich zugängliche Strassenparkplätze**, layer `view_pp_ogd` | Every marked parking space as a point, with its zone (blue, white, taxi ...). | downloaded, used for parked cars |
| **Fuss- und Velowegnetz**, layer `tbl_routennetz` | The walking and cycling network as lines: pavements on both sides of a street, cycle lanes, one-way flags. | downloaded, pavements used for people |
| **Signalisierte Geschwindigkeiten**, layer `view_geoserver_tempo_ist` | Signed speed regime per street: 20, 30, 50 km/h, or closed to cars. | downloaded, used for car traffic |
| **Gebäude- und Wohnungsregister der Stadt Zürich (GWZ)**, layer `gwr_stzh_gebaeude` | Per building (EGID): number of storeys, construction year and period, category and class of use. The city's copy of the federal register, as one WFS layer. | downloaded, used for facades |
| Orthofotos, Baumhöhen (LiDAR), Lichtsignalanlagen, Parkplätze, Fuss- und Velowegnetz | Further detail for later stages. | not yet |
| Stündlich aktualisierte Meteodaten (UGZ) | Hourly measurements at Stampfenbachstrasse, Schimmelstrasse, Rosengartenstrasse. | alternative weather source |

## Federal data

| Source | What | Licence | Status |
| --- | --- | --- | --- |
| **GWR, Federal Register of Buildings** (`api3.geo.admin.ch`, layer `ch.bfs.gebaeude_wohnungs_register`) | Per EGID: number of storeys, construction year and period, category. Example: Wilhelmstrasse 4 has 7 storeys, built 1899. | open, source must be named | probed, for generated facades |
| **swisstopo** swissALTI3D (terrain), SWISSIMAGE 10 cm (orthophoto), swissBUILDINGS3D, swissSURFACE3D (LiDAR) | Fallback outside the city, terrain | open (OGD), source must be named | not needed for this section |
| **MeteoSwiss open data** (`data.geo.admin.ch/ch.meteoschweiz.ogd-smn/<station>/ogd-smn_<station>_t_now.csv`) | 10-minute measurements; station SMA = Zürich/Fluntern: temperature, rain, wind, gusts, humidity, sunshine, radiation | open since May 2025, source must be named | used for live weather |

## OpenStreetMap

ODbL, attribution "© OpenStreetMap contributors" (shown in the game). Used for what the city data
does not have: which tracks tram line 17 follows, stop names and order. Track geometry itself now
comes from the VBZ survey data.

## Weather

| Source | Role |
| --- | --- |
| **MeteoSwiss SwissMetNet, station Zürich/Fluntern** | Measured temperature, rain, wind, sunshine (ground truth). |
| **Open-Meteo** (`api.open-meteo.com`, no key) | Cloud cover, visibility and weather code from the MeteoSwiss ICON models. Free for non-commercial use; a commercial release needs their paid plan or another source. |

The game only sends the fixed coordinates of Zurich to these services, nothing about the player.

## Sources that cannot be used as data

| Source | Why |
| --- | --- |
| **Google Street View, Google Earth, Photorealistic 3D Tiles** | Google's Map Tiles API policies forbid caching, bulk download and creating content derived from Google imagery (their example: 3D or terrain models), and Street View tiles are not served to EEA projects. Fine as a visual reference for a person modelling by hand, not as textures or geometry. https://developers.google.com/maps/documentation/tile/policies |
| **Mapillary / KartaView street photos** | CC BY-SA: usable with per-photographer credit, but textures derived from them inherit share-alike, and commercial terms are unclear. Kept as an option for single hero facades. |

## Street-level photo sources besides Google (checked 2026-11-29)

None of these is wired into the pipeline yet. They matter for ground floors, shop fronts and details the flight
could not see. Whatever is used is only measured, like the flight photos, never shown as a texture.

| Source | What it is | Licence, as far as checked | Verdict |
| --- | --- | --- | --- |
| **Own phone photos** | A straight-on photo per facade from the opposite pavement | Ours | Best source; no legal question |
| **Mapillary** | Crowd-sourced street-level photos, good coverage of Zurich | Images CC BY-SA; Mapillary's own terms govern API and bulk access, commercial access is a paid plan | Usable to look up and measure single facades with credit; check the terms again before a commercial release |
| **Panoramax** | Open, federated street-level photos (started in France) | Per contributor, mostly open licences | Check coverage of Zurich; promising where it exists |
| **KartaView** | Older crowd-sourced street photos | CC BY-SA; listed as defunct in 2023 on the OSM wiki | Not relied on |
| **Baugeschichtliches Archiv Zürich** (baz.e-pics.ethz.ch) | Some 100,000+ photos of Zurich buildings, old and recent, searchable by street | "Free licence" per the city; the exact licence stands on each picture's page | Good for period buildings on Limmatstrasse; check each picture |
| **Wikimedia Commons** | Photos of streets and landmarks | Per file, mostly CC BY-SA or CC0 | Good for landmarks (Limmatplatz, Löwenbräu, Prime Tower) |
| **VideoStreetView** (videostreetview.com, GlobalVision) | A commercial Swiss street-video service | No open licence found; all rights with the company | Reference by eye only, like Google |
| **OpenStreetMap tags** | Floors and colours mappers recorded | ODbL | In use as a cross-check (see osm_buildings.py) |

Sources: https://help.mapillary.com/hc/en-us/articles/115001770409-Licenses , https://wiki.openstreetmap.org/wiki/Street-level_imagery_services ,
https://opendata.swiss/en/dataset/fotosammlung-des-baugeschichtlichen-archivs-bar , https://en.wikipedia.org/wiki/VideoStreetView

## How real facades get into the game

Showing the aerial photos on the walls was tried first and dropped: from the street they are smeared, hidden by
trees on the lower floors, and carry the light of the flight day. The photos are now only measured
(`Tools/zurich/build_facades.py`, described in the README):

1. Projected at a right angle onto the flat LoD2 walls, the photo mesh gives one rectified image per wall.
2. From it: wall colour with the flight-day light removed, rows of windows, window columns, share of glass.
3. From the city's building register (`gwr_stzh_gebaeude`, CC0): storeys, construction year, use. From the land
   survey: which walls face a street, which stand against a neighbour.
4. The result is a description of rules per wall; the game builds the facade from modelled parts.

Ways to improve single buildings later:

- Own photos: a phone photo per facade from the opposite pavement, rectified onto the LoD2 wall, can go through
  the same measurement. Sharpest and legally simplest source, and the only good one for ground floors.
- Corrections by hand in `Content/Data/Facades_<section>.overrides.json`.
- The depth of the photo mesh in front of the wall plane (balconies, bay windows) is not read yet.
