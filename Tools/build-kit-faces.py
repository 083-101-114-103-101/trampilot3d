# Faces for the stop furniture's screens (Tools/build-street-kit.py slots DfiScreen, KioskScreen, AdFace), drawn with
# numpy and saved as PNG into RawData/street_kit; Tools/import-street-kit.py imports them as T_Kit_<slot> and the
# screens' material (M_KitScreen) shows them, glowing.
#
#   DfiScreen    the departure display: amber LED dots on black, four rows of line, destination and minutes, as
#                the VBZ displays show them (5 x 7 dot letters). Real destinations, invented times.
#   KioskScreen  the ticket machine's touch screen: blue title bar, white field with a grid of light tiles.
#   AdFace       the poster case: a neutral public-information poster (lake, hills, blocks of text, no brand, no ad).
#
#   blender -b --python Tools/build-kit-faces.py
# Each face's texture coordinates run 0..1 left to right and bottom to top as seen from in front (build-street-kit.py).
import os

import bpy
import numpy as np

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "RawData", "street_kit")

GLYPHS = {
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "B": ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
    "C": ["01110", "10001", "10000", "10000", "10000", "10001", "01110"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "G": ["01110", "10001", "10000", "10111", "10001", "10001", "01111"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["01110", "00100", "00100", "00100", "00100", "00100", "01110"],
    "K": ["10001", "10010", "10100", "11000", "10100", "10010", "10001"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "W": ["10001", "10001", "10001", "10101", "10101", "10101", "01010"],
    "Z": ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    "'": ["00100", "00100", "01000", "00000", "00000", "00000", "00000"],
    " ": ["00000"] * 7,
}


def dots(text):
    """The dot grid of a line of text: 7 rows, 6 columns a letter (one blank between)."""
    columns = []
    for char in text:
        glyph = GLYPHS.get(char, GLYPHS[" "])
        for c in range(5):
            columns.append([glyph[r][c] == "1" for r in range(7)])
        columns.append([False] * 7)
    return np.array(columns, dtype=bool).T if columns else np.zeros((7, 0), dtype=bool)


def save(name, rgb):
    """rgb: rows top to bottom, floats 0..1, sRGB."""
    h, w = rgb.shape[:2]
    image = bpy.data.images.new(name, w, h, alpha=False)
    pixels = np.ones((h, w, 4), dtype=np.float32)
    pixels[:, :, :3] = np.clip(rgb[::-1], 0.0, 1.0)      # Blender stores the bottom row first
    image.pixels.foreach_set(pixels.ravel())
    image.filepath_raw = os.path.join(OUT, f"{name}.png")
    image.file_format = "PNG"
    image.save()
    print(f"build-kit-faces: {image.filepath_raw} {w}x{h}")


def dfi():
    # the panel is 1.05 x 0.36 m: a matrix of 168 x 56 LED dots (6.25 mm), each drawn 6 px wide on a 1008 x 336 canvas,
    # then stretched to 1024 x 512 (the face's 0..1 coordinates take care of the proportions)
    cols, rows = 168, 56
    lit = np.zeros((rows, cols), dtype=bool)
    lines = [("4", "TIEFENBRUNNEN", "2'"), ("15", "BUCHEGGPLATZ", "5'"), ("11", "AUZELG", "7'"), ("2", "FARBHOF", "12'")]
    for index, (line, destination, minutes) in enumerate(lines):
        top = 3 + index * 13
        for text, x, right in ((line, 3, False), (destination, 24, False), (minutes, cols - 3, True)):
            grid = dots(text)[:, :-1]
            x0 = x - grid.shape[1] if right else x
            lit[top:top + 7, x0:x0 + grid.shape[1]] |= grid
    canvas = np.zeros((rows * 6, cols * 6, 3), dtype=np.float32)
    canvas[:] = (0.012, 0.010, 0.008)
    yy, xx = np.mgrid[0:6, 0:6]
    disc = ((yy - 2.5) ** 2 + (xx - 2.5) ** 2) <= 5.5
    off = np.where(disc[:, :, None], np.array([0.05, 0.035, 0.02]), np.array([0.012, 0.010, 0.008]))
    on = np.where(disc[:, :, None], np.array([1.0, 0.62, 0.08]), np.array([0.05, 0.03, 0.005]))
    for r in range(rows):
        for c in range(cols):
            canvas[r * 6:(r + 1) * 6, c * 6:(c + 1) * 6] = on if lit[r, c] else off
    ys = (np.arange(512) * canvas.shape[0] / 512).astype(int)
    xs = (np.arange(1024) * canvas.shape[1] / 1024).astype(int)
    save("T_Kit_DfiScreen", canvas[ys][:, xs])


def kiosk():
    # 0.41 x 0.27 m: 512 x 512 stretched; drawn on 512 x 337
    h, w = 337, 512
    img = np.ones((h, w, 3), dtype=np.float32) * 0.93
    img[:46] = (0.05, 0.22, 0.55)                       # title bar
    img[14:32, 18:200] = (0.85, 0.90, 0.97)            # its text, as a bar
    for r in range(2):
        for c in range(3):
            y0, x0 = 66 + r * 112, 18 + c * 164
            img[y0:y0 + 96, x0:x0 + 148] = (0.80, 0.84, 0.90)
            img[y0 + 60:y0 + 72, x0 + 14:x0 + 120] = (0.25, 0.30, 0.40)
            img[y0 + 16:y0 + 50, x0 + 14:x0 + 48] = (0.05, 0.22, 0.55) if (r + c) % 2 == 0 else (0.85, 0.15, 0.20)
    img[300:326, 300:494] = (0.10, 0.55, 0.25)          # the go-on button
    ys = (np.arange(512) * h / 512).astype(int)
    save("T_Kit_KioskScreen", img[ys])


def poster():
    # 1.20 x 1.785 m: drawn 512 x 762, stretched to 512 x 1024; a lake with hills and the sky, a title block and text
    h, w = 762, 512
    y = np.linspace(0.0, 1.0, h)[:, None, None]
    img = np.ones((h, w, 3), dtype=np.float32)
    sky = (0.55, 0.72, 0.88) + (np.array([0.88, 0.92, 0.95]) - (0.55, 0.72, 0.88)) * (y / 0.55)
    img[:] = sky
    x = np.linspace(0.0, 1.0, w)[None, :]
    hills = 0.42 + 0.05 * np.sin(x * 7.0) + 0.03 * np.sin(x * 17.0 + 1.0)
    rows = np.linspace(0.0, 1.0, h)[:, None]
    img[(rows > hills) & (rows <= 0.56)] = (0.30, 0.45, 0.36)
    lake = rows > 0.56
    img[np.broadcast_to(lake, (h, w))] = (0.16, 0.36, 0.52)
    img[int(h * 0.62):, :] = (0.96, 0.95, 0.92)        # the text field
    img[int(h * 0.66):int(h * 0.66) + 40, 40:420] = (0.10, 0.12, 0.16)      # title
    for k in range(5):
        y0 = int(h * 0.76) + k * 26
        img[y0:y0 + 10, 40:40 + (420 if k % 3 != 2 else 260)] = (0.35, 0.37, 0.40)
    img[h - 60:h - 30, 40:150] = (0.02, 0.36, 0.62)    # a blue block, no logo
    ys = (np.arange(1024) * h / 1024).astype(int)
    save("T_Kit_AdFace", img[ys])


os.makedirs(OUT, exist_ok=True)
dfi()
kiosk()
poster()
