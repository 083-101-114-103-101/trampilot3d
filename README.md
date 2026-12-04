# VBZ Trampilot 3D

Prototype of a Zurich tram driver simulator (Unreal Engine 5.8, C++).
First playable target: the tram line section Escher-Wyss-Platz to Limmatplatz with a Flexity tram, in English.

## Toolchain (Windows)

| Part | Tool | Licence |
| --- | --- | --- |
| Engine | Unreal Engine 5.8 (Epic Games Launcher) | Source-available, free under USD 1M revenue |
| Compiler | MSVC from Visual Studio 2026 + Windows SDK 10.0.26100 | Free, proprietary (Unreal requires it on Windows) |
| Editor | VSCodium + clangd | Open source |
| Debugger | RAD Debugger (`raddbg`) | Open source (MIT) |
| 3D | Blender 5.3 | Open source |
| Version control | Git + Git LFS | Open source |

## Playing the prototype

Open the project and press Play (the `Limmatstrasse` level opens by default).
You start just before Escher-Wyss-Platz on tram line 17 towards Limmatplatz.

| Key | Action |
| --- | --- |
| W / S (or Up / Down) | Move the power/brake controller (it pauses at neutral) |
| X | Controller to neutral; releases the emergency brake when stopped |
| Space | Emergency brake |
| O | Open / close the doors (stop within 3 m of the white line) |
| C | Next camera: cab, behind the tram, in front of the tram |
| T | Time of day: now, midday, dusk, night |
| R | Change direction at the end of the track |

## The real Zurich

The city in the game is built from open data, almost all of it published by Stadt Zürich under CC0.
`Docs/data-sources.md` lists every source, its licence and what it is used for. In short:

| In the game | Comes from |
| --- | --- |
| Track geometry, stopping points | VBZ survey data (track axes, stop bars); OpenStreetMap only says which track line 17 uses |
| Building shapes and roofs | The city's LoD2 roof model |
| Facades: floors, window columns, colours, shop fronts | Measured on the city's photo-textured 3D mesh (2025 flight) and the building register, then rebuilt from modelled parts (see below) |
| Roof and street textures | The same 3D mesh, projected onto the clean shapes |
| Contact wire, masts, span wires, shelters | VBZ infrastructure data, with surveyed heights |
| Trees, street lights | Tree register (species, size) and street-light register |
| Parked cars, where cars drive, where people walk | The city's marked parking spaces, signed speed limits and pavement network; streets from OpenStreetMap |
| Weather | MeteoSwiss station Zürich/Fluntern and Open-Meteo, fetched live while playing |

Everything is rebuilt by one script (editor closed, about 50 minutes, about 300 MB of downloads the first time):

```powershell
.\Tools\build-real-city.ps1
```

The steps live in `Tools/zurich/` (plain Python, run with the interpreter that ships with Blender) and in
`Tools/import-city.py` / `Tools/import-facades.py` / `Tools/import-street.py` (Unreal). Results:
`Content/Data/Route_*.json`, `Street_*.json`, `Facades_*.json`, `/Game/City`, `/Game/Facade`, `/Game/Street`.
Without `/Game/City` the game falls back to a generated city; `-GeneratedCity` on the command line forces that.

### Facades

The flight photos are not shown on the walls: from the street they are smeared and carry the light of the flight
day. `Tools/zurich/build_facades.py` only measures them. Every LoD2 wall is a flat, upright image in the photo
atlases; the script reads the wall colour (after removing the flight-day light), the rows of windows, the window
columns and the share of glass, adds floors, construction year and use from the building register, and writes
`Content/Data/Facades_<section>.json`: per building its colours and material, per wall a list of rules
("this part at these columns and rows, at this size"). `ATrampilotRoute::BuildFacades` places the parts as
instances; the parts (windows, shop front, door, bands) are modelled by `Tools/build-facade-kit.py`.

Every value says where it comes from (`measured`, or `rule` when the photo shows nothing readable and the
building's period decides). Check sheets, the rectified wall with the found grid drawn on it, are written to
`RawData/zurich/build/_facades`. To correct a building by hand, put its id into
`Content/Data/Facades_<section>.overrides.json`; whatever stands there wins and survives the next run:

```json
{"buildings": {"z45b11add00003cab": {"wall": {"colour": [0.5, 0.2, 0.1]}, "facades": {"0": {"rules": []}}}}}
```

After tuning the script or editing the overrides, only the facades need rebuilding (about 6 minutes):

```powershell
.\Tools\build-real-city.ps1 -Facades
```

`-PhotoWalls` on the command line shows the flight photos on the walls again, to compare.

Weather switches: `-Weather=live` (default), `clear`, `cloudy`, `overcast`, `rain`, `storm`, `fog`.

Time of day and season are real by default: the sun stands where it is in Zurich right now, and the date sets
how high it climbs and whether the trees are green, yellow or bare. `-Time=21:30` shows that local time instead,
`-Season=spring|summer|autumn|winter` another time of year, `-FixedSun` the level's fixed afternoon sun. The T key
steps through now, midday, dusk and night while playing. Around sunset the street lamps, lit windows and the
tram's headlights come on; at night a faint moon light keeps the sky dark blue.

### Life on the street

`Tools/zurich/build_traffic.py` writes `Content/Data/Traffic_<section>.json` from city data: a parked car for
most of the marked parking spaces, the streets open to cars with their speed limits (streets closed to cars and
the tram's own lane are left out), the pavements as a network, and people waiting at the stop shelters.
`ATrampilotTraffic` places the parked cars, moves the cars and the people and runs a tram on the other track.
Cars and people stop for a tram that comes towards them. The car models are built by
`Tools/build-street-life.py` and imported by `Tools/import-street.py`.

**People** are MakeHuman characters (`Tools/build-people.py`, with the Blender add-on
[MPFB](https://static.makehumancommunity.org/mpfb.html) and the CC0 asset pack
[makehuman_system_assets](https://static.makehumancommunity.org/assets/assetpacks/makehuman_system_assets.html),
267 MB, unpacked to `RawData/downloads/makehuman_system_assets/pack`). The script makes a cast of twelve men and
women with skin, clothes, hair and shoes, lets each stand with the arms at the sides using its skeleton, and then
cuts it where the skeleton bends: trunk, hips, head, and upper arm, forearm, thigh and shin on either side.
Faces near a joint go to both neighbours and the cuts are capped, so a bent knee shows cloth and not a hole.
`Tools/import-people.py` imports the parts and one textured material per surface into `/Game/People`;
`Content/Data/People.json` holds every body's joint measures. The game poses the parts as instances
(`ATrampilotTraffic::PoseFigure`), so a few hundred people walk without skeletal animation.

`Tools/zurich/build_sumo.py` (run after `build_traffic.py`; needs the open-source traffic simulator
[SUMO](https://eclipse.dev/sumo)) builds a lane network from OpenStreetMap, simulates twenty minutes of car
traffic and adds every car's path to the traffic file as `recorded`. The game replays these drives in a loop,
so cars keep their lanes, queue and give way as in the simulation; a car is held back while the player's tram
is in its way. Without a recording the cars wander over the street network.

Switches: `-NoTraffic`, `-Cars=40`, `-People=120`.

### Street surface, markings and sound

- `Tools/zurich/build_pavement.py` turns the pavements, traffic islands and footpaths of the land survey into
  slabs 12 cm above the ground, with a granite kerb stone wherever a slab borders a carriageway
  (`Content/Data/Pavement_<section>.json`). Run it before `build_street.py` and `build_traffic.py`: they put
  lamps, shelters and people on top of the step.
- `build_sumo.py` also writes `Content/Data/Markings_<section>.json`: broken lines between lanes and between the
  two directions, and stop lines in front of traffic lights, taken from the lanes of the SUMO network and painted
  only where the survey has a carriageway and not between the tram's rails.
- `Tools/build-sounds.py` synthesises every sound (motor, rolling noise, bell, brakes, door chime, door, city hum)
  as WAV files; `Tools/import-sounds.py` imports them into `/Game/Sound`. Nothing is recorded, so there are no
  licences to clear. `ATramPawn` plays them: motor pitch and rolling noise follow the speed, **B** rings the bell.
  `-NoSound` switches sound off.
- Traffic lights come from the same SUMO network (`signals` in the traffic file): a post with three lamps at
  every approach, switched by the programme the simulated cars obeyed, so cars queue at a light that shows red.
- Passengers: people waiting at a stop walk to the nearest door and board when the tram opens its doors there,
  and a few passengers get off and walk away along the pavement. The stop fills up again after the tram has
  left. `-OpenDoors` starts with the doors open, for checking this without the keyboard.
- Facade details the flight photos cannot show are placed by rule on the measured window grid: louvred shutters
  on about half of the older houses, balconies on some, canvas blinds over some shop windows
  (`COMPONENTS` in `Tools/zurich/build_facades.py`, parts in `Tools/build-facade-kit.py`).
- Objects of the city model that span the tram track (the railway viaducts) get painted steel girders on stone
  masonry instead of bare concrete (`BRIDGES` in `build_facades.py`).
- `-ViewCam=x,y,z,pitch,yaw` puts the camera anywhere relative to the tram (centimetres and degrees), for
  check pictures of the tram from outside.

The level itself was created with `Tools/create-level.py` (see the comment at the top of that file).

## Graphics

The city is generated at load time by `ATrampilotRoute` from the route data: roads with kerbs, grooved rails,
overhead line, stop platforms with shelters, and buildings with a window grid drawn by the `M_Facade` material.
Materials, textures and the level lighting are created by a script, so they can be rebuilt at any time
(editor closed):

```powershell
.\Tools\fetch-textures.ps1
```

```powershell
& 'C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe' "$PWD\Trampilot.uproject" -run=pythonscript -script="$PWD\Tools\setup-graphics.py"
```

Textures are CC0 sets from [ambientCG](https://ambientcg.com): Asphalt031, PavingStones128, PaintedPlaster017,
Concrete034, Gravel041.

To check the look without opening the editor, `Tools\capture-game.ps1` starts the game in a window and saves a
picture to `Saved\Screenshots\Checks`. Useful switches for the game: `-TramStart=<metres>`, `-TramTrack=1`,
`-ChaseCam`, `-FrontCam`, `-StreetCam=<degrees>` (stands on the pavement and looks that many degrees to the side),
`-NoHUD`.

### Tram model

The tram (a Flexity-style low-floor tram in VBZ colours: cab, three middle modules, tail) is modelled by a
Blender script, so its shape can be changed in code and rebuilt:

```powershell
& 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe' --background --factory-startup --python Tools\build-tram.py
```

```powershell
& 'C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe' "$PWD\Trampilot.uproject" -run=pythonscript -script="$PWD\Tools\import-tram.py"
```

The first command writes FBX files, preview renders and `tram.blend` to `RawData\tram`; the second imports the
modules into `/Game/Tram`. Without the imported meshes the game falls back to placeholder boxes.

### Passenger room, seats and doors

`Tools/build-tram.py` also builds what is seen through the windows: lining, floor, seats (two and one across
the aisle), yellow handrails and strips of light. `Tools/import-tram.py` gives the windows a tinted glass one can
look through (`M_TramGlass`; the modules are therefore not Nanite meshes). The door openings are left open in the
body: every door is closed by two leaves (`SM_Tram_Door`, the second mirrored) that the game hangs on the modules
and slides aside when the doors open (`ATramPawn::MakeDoorLeaves`, `SetDoorLeaves`). `Content/Data/Tram.json`
lists the seats and doors of every kind of module. Passengers who board take the free seat nearest to their door
and sit there (`ATrampilotTraffic::PoseFigure` with a seat) until they get off at a later stop.

## Everyday commands

Build the editor module:

```powershell
.\Tools\build-editor.ps1
```

Regenerate the VSCodium workspace and `compile_commands.json` for clangd (after adding or removing C++ files):

```powershell
.\Tools\refresh-ide.ps1
```

Open the code: open `Trampilot.code-workspace` in VSCodium.
Open the editor: double-click `Trampilot.uproject`.
