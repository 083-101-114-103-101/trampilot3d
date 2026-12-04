"""Coordinate transformations between WGS84 / ECEF and the Swiss grid LV95 (EPSG:2056).

Rigorous formulas after swisstopo, "Formeln und Konstanten für die Berechnung der Schweizerischen
schiefachsigen Zylinderprojektion und der Transformation zwischen Koordinatensystemen": 3-parameter
datum shift from WGS84 to CH1903+, then the oblique Mercator projection on the Bessel ellipsoid.
Accuracy is at the centimetre level, which lets OpenStreetMap, the city's 3D mesh (ECEF) and the
city's survey data (LV95) line up.

All functions accept numpy arrays or scalars.
"""
import numpy as np

# WGS84 ellipsoid
A_WGS = 6378137.0
E2_WGS = 0.00669437999014
# Bessel 1841 ellipsoid (CH1903+)
A_BESSEL = 6377397.155
E2_BESSEL = 0.006674372230614
E_BESSEL = np.sqrt(E2_BESSEL)
# Datum shift WGS84 -> CH1903+ (metres, geocentric)
SHIFT = np.array([-674.374, -15.056, -405.346])
# Projection centre: old observatory in Bern
PHI0 = np.radians(46.0 + 57.0 / 60.0 + 8.66 / 3600.0)
LAMBDA0 = np.radians(7.0 + 26.0 / 60.0 + 22.50 / 3600.0)
R_SPHERE = A_BESSEL * np.sqrt(1.0 - E2_BESSEL) / (1.0 - E2_BESSEL * np.sin(PHI0) ** 2)
ALPHA = np.sqrt(1.0 + E2_BESSEL / (1.0 - E2_BESSEL) * np.cos(PHI0) ** 4)
B0 = np.arcsin(np.sin(PHI0) / ALPHA)
K = (np.log(np.tan(np.pi / 4.0 + B0 / 2.0)) - ALPHA * np.log(np.tan(np.pi / 4.0 + PHI0 / 2.0))
     + ALPHA * E_BESSEL / 2.0 * np.log((1.0 + E_BESSEL * np.sin(PHI0)) / (1.0 - E_BESSEL * np.sin(PHI0))))


def geodetic_to_ecef(lon_deg, lat_deg, height=0.0, a=A_WGS, e2=E2_WGS):
    lon = np.radians(np.asarray(lon_deg, dtype=np.float64))
    lat = np.radians(np.asarray(lat_deg, dtype=np.float64))
    height = np.asarray(height, dtype=np.float64)
    n = a / np.sqrt(1.0 - e2 * np.sin(lat) ** 2)
    x = (n + height) * np.cos(lat) * np.cos(lon)
    y = (n + height) * np.cos(lat) * np.sin(lon)
    z = (n * (1.0 - e2) + height) * np.sin(lat)
    return x, y, z


def ecef_to_geodetic(x, y, z, a, e2):
    """Returns longitude and latitude in radians and the ellipsoidal height."""
    x, y, z = (np.asarray(v, dtype=np.float64) for v in (x, y, z))
    lon = np.arctan2(y, x)
    p = np.hypot(x, y)
    lat = np.arctan2(z, p * (1.0 - e2))
    for _ in range(6):
        n = a / np.sqrt(1.0 - e2 * np.sin(lat) ** 2)
        height = p / np.cos(lat) - n
        lat = np.arctan2(z, p * (1.0 - e2 * n / (n + height)))
    n = a / np.sqrt(1.0 - e2 * np.sin(lat) ** 2)
    height = p / np.cos(lat) - n
    return lon, lat, height


def bessel_to_lv95(lon, lat):
    """Oblique Mercator projection; longitude and latitude on the Bessel ellipsoid in radians."""
    s = (ALPHA * np.log(np.tan(np.pi / 4.0 + lat / 2.0))
         - ALPHA * E_BESSEL / 2.0 * np.log((1.0 + E_BESSEL * np.sin(lat)) / (1.0 - E_BESSEL * np.sin(lat))) + K)
    b = 2.0 * (np.arctan(np.exp(s)) - np.pi / 4.0)
    l = ALPHA * (lon - LAMBDA0)
    l_bar = np.arctan2(np.sin(l), np.sin(B0) * np.tan(b) + np.cos(B0) * np.cos(l))
    b_bar = np.arcsin(np.cos(B0) * np.sin(b) - np.sin(B0) * np.cos(b) * np.cos(l))
    east = R_SPHERE * l_bar + 2600000.0
    north = R_SPHERE / 2.0 * np.log((1.0 + np.sin(b_bar)) / (1.0 - np.sin(b_bar))) + 1200000.0
    return east, north


def ecef_to_lv95(x, y, z):
    """WGS84 geocentric coordinates -> (east, north, ellipsoidal height on CH1903+)."""
    x, y, z = (np.asarray(v, dtype=np.float64) for v in (x, y, z))
    lon, lat, height = ecef_to_geodetic(x + SHIFT[0], y + SHIFT[1], z + SHIFT[2], A_BESSEL, E2_BESSEL)
    east, north = bessel_to_lv95(lon, lat)
    return east, north, height


def wgs84_to_lv95(lon_deg, lat_deg, height=0.0):
    """WGS84 longitude/latitude in degrees -> (east, north, ellipsoidal height on CH1903+)."""
    return ecef_to_lv95(*geodetic_to_ecef(lon_deg, lat_deg, height))
