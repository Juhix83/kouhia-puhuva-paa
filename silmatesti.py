"""Silmänäyttöjen testi: värit punainen/vihreä/sininen, sitten Kouhian silmät 30 s.
Käyttö: python silmatesti.py [0|1|molemmat]   (0 = vasen CE0, 1 = oikea CE1)"""
import sys
import time

import numpy as np

import gc9a01
from silmat import Eyes

arg = sys.argv[1] if len(sys.argv) > 1 else "0"
which = [0, 1] if arg == "molemmat" else [int(arg)]
gc9a01.reset()
disp = {i: gc9a01.Display(i) for i in which}
for d in disp.values():
    d.init()
for name, col in (("punainen", (255, 0, 0)), ("vihreä", (0, 255, 0)), ("sininen", (0, 0, 255))):
    print(name, flush=True)
    img = np.zeros((240, 240, 3), np.uint8); img[:] = col
    for d in disp.values():
        d.show(img)
    time.sleep(1.2)
eyes = Eyes()
t0 = last = time.time(); n = 0
while time.time() - t0 < 30:
    now = time.time(); eyes.update(now - last); last = now
    for i, d in disp.items():
        d.show(eyes.render(i))
    n += 1
print(f"{n / 30:.1f} kuvaa/s", flush=True)
