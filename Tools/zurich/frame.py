"""The game's local coordinate frame.

Local metres: x = east, y = north, z = up, measured from a fixed point in the Swiss grid LV95.
Unreal uses centimetres with X = east, Y = south, Z = up, so (x, y, z) -> (100 x, -100 y, 100 z).
Heights are ellipsoidal heights on CH1903+ (what `lv95.py` returns) minus Z0; heights from the
city's survey data (LN02, "metres above sea level") are converted with LN02_TO_LOCAL, which
`build_route.py` measures by comparing both in the route area.
"""
E0 = 2682250.0   # LV95 east of the local origin (middle of the Limmatstrasse section)
N0 = 1249050.0   # LV95 north
Z0 = 400.0       # ellipsoidal height of local z = 0
LN02_TO_LOCAL = 0.26   # local z = LN02 height - Z0 + this (fixed for the cell builds; the route build measures 0.25)
