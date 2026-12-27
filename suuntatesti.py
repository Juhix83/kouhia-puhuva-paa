"""Silmänäyttöjen suuntatesti: nuoli ylös + näytön nimi (CE0/CE1), jotta ROT saadaan silmapalvelu.py:hyn.
Käyttö (silmäpalvelu pysäytettynä): python suuntatesti.py [rot0] [rot1] [sekuntia]
rot = np.rot90-kierto (0, 1, 2, 3 tai -1) kummallekin näytölle."""
import sys
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import gc9a01

rot = [int(sys.argv[1]) if len(sys.argv) > 1 else 0, int(sys.argv[2]) if len(sys.argv) > 2 else 0]
secs = float(sys.argv[3]) if len(sys.argv) > 3 else 30
font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34)


def page(label, col):
    img = Image.new("RGB", (240, 240), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.polygon([(120, 20), (60, 95), (100, 95), (100, 140), (140, 140), (140, 95), (180, 95)], fill=col)
    w = d.textlength(label, font=font)
    d.text(((240 - w) / 2, 160), label, font=font, fill=(255, 255, 255))
    return np.asarray(img)


gc9a01.reset()
disp = [gc9a01.Display(0, rot[0]), gc9a01.Display(1, rot[1])]
for d in disp:
    d.init()
disp[0].show(page("CE0", (255, 60, 40)))
disp[1].show(page("CE1", (60, 200, 255)))
print(f"näytetään {secs:.0f} s, kierrot {rot}", flush=True)
time.sleep(secs)
