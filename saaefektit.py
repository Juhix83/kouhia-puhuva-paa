"""Sääefektit Kouhian silmänäytöille: lumisade, vesisade ja pakkasen huurre.

Effects.set_weather(lampo, sade_mm_h, lumi_cm_h) asettaa sään (ennusteen kuluva tunti),
update(dt) liikuttaa hiutaleita/pisaroita ja apply(kuva, i) piirtää efektit silmän i kuvan päälle.
Kovempi sade = enemmän hiutaleita/pisaroita, kovempi pakkanen = paksumpi huurre reunoilta keskelle.
Testi PC:llä: python saaefektit.py  (tallentaa esimerkkikuvat)
"""
import math
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

SIZE = 240
C = SIZE / 2
YY, XX = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32)
RR = np.sqrt((XX - C) ** 2 + (YY - C) ** 2)

MAX_FLAKES = 170
MAX_DROPS = 130
FROST_FULL = -25.0          # tällä pakkasella huurre on paksuimmillaan
FROST_COLOR = np.array((215, 232, 255), np.float32)


def snow_count(cm_h):
    """Lumisateen voimakkuus (cm/h) -> hiutaleiden määrä silmää kohden."""
    if cm_h <= 0.0:
        return 0
    return int(min(MAX_FLAKES, max(14, math.sqrt(cm_h / 2.0) * MAX_FLAKES)))


def rain_count(mm_h):
    """Vesisateen voimakkuus (mm/h) -> pisaroiden määrä silmää kohden."""
    if mm_h <= 0.0:
        return 0
    return int(min(MAX_DROPS, max(12, math.sqrt(mm_h / 5.0) * MAX_DROPS)))


def _frost_texture(seed=3):
    """Huurteen kuvio: kiteiset haarat reunoilta sisään + hienoa rakeisuutta (0..1)."""
    rng = random.Random(seed)
    img = Image.new("L", (SIZE, SIZE), 0)
    d = ImageDraw.Draw(img)

    def branch(x, y, ang, length, width, depth):
        if depth == 0 or length < 3:
            return
        x2, y2 = x + math.cos(ang) * length, y + math.sin(ang) * length
        d.line((x, y, x2, y2), fill=255, width=max(1, int(width)))
        for frac in (0.35, 0.65):
            bx, by = x + (x2 - x) * frac, y + (y2 - y) * frac
            for side in (-1, 1):
                if rng.random() < 0.8:
                    branch(bx, by, ang + side * rng.uniform(0.6, 1.1), length * rng.uniform(0.3, 0.5),
                           width * 0.7, depth - 1)
        branch(x2, y2, ang + rng.uniform(-0.3, 0.3), length * 0.7, width * 0.8, depth - 1)

    for k in range(46):                               # haarat lähtevät näytön reunalta kohti keskustaa
        a = k / 46 * 2 * math.pi + rng.uniform(-0.05, 0.05)
        x, y = C + math.cos(a) * 121, C + math.sin(a) * 121
        branch(x, y, a + math.pi + rng.uniform(-0.35, 0.35), rng.uniform(25, 55), 2.2, 4)
    crystals = np.asarray(img.filter(ImageFilter.GaussianBlur(0.6)), np.float32) / 255
    grain = np.asarray(Image.effect_noise((SIZE, SIZE), 60).filter(ImageFilter.GaussianBlur(1.2)), np.float32) / 255
    soft = np.asarray(Image.effect_noise((SIZE, SIZE), 90).filter(ImageFilter.GaussianBlur(7)), np.float32) / 255
    return np.clip(0.55 * crystals + 0.35 * grain + 0.25 * soft, 0, 1), soft


class Effects:
    def __init__(self):
        self.temp = None
        self.rain = 0.0
        self.snow = 0.0
        self.flakes = [[], []]   # silmäkohtaiset: [x, y, nopeus, säde, vaihe]
        self.drops = [[], []]    # [x, y, nopeus, pituus]
        self.t = 0.0
        self._frost_tex, self._frost_soft = _frost_texture()
        self._frost_alpha = None
        self._frost_temp = None

    # ---------------------------------------------------------------- sää
    def set_weather(self, temp, rain_mm_h, snow_cm_h):
        self.temp = temp
        self.rain = max(0.0, rain_mm_h or 0.0)
        self.snow = max(0.0, snow_cm_h or 0.0)

    def active(self):
        return bool(self.rain > 0 or self.snow > 0 or (self.temp is not None and self.temp < 0))

    # ---------------------------------------------------------------- liike
    def update(self, dt):
        self.t += dt
        ns, nr = snow_count(self.snow), rain_count(self.rain)
        for i in (0, 1):
            fl, dr = self.flakes[i], self.drops[i]
            while len(fl) < ns:
                fl.append([random.uniform(0, SIZE), random.uniform(-SIZE, 0) if fl else random.uniform(0, SIZE),
                           random.uniform(22, 55), random.uniform(1.2, 3.0), random.uniform(0, 6.3)])
            del fl[ns:]
            while len(dr) < nr:
                dr.append([random.uniform(-20, SIZE), random.uniform(-SIZE, SIZE),
                           random.uniform(330, 470), random.uniform(9, 18)])
            del dr[nr:]
            for f in fl:
                f[1] += f[2] * dt
                f[0] += math.sin(self.t * 1.3 + f[4]) * 12 * dt          # hiutale leijailee sivuttain
                if f[1] > SIZE + 4:
                    f[0], f[1] = random.uniform(0, SIZE), random.uniform(-20, -4)
            for p in dr:
                p[1] += p[2] * dt
                p[0] += p[2] * 0.12 * dt                                  # pieni vino tuuli
                if p[1] > SIZE + 20:
                    p[0], p[1] = random.uniform(-30, SIZE), random.uniform(-40, -10)

    # ---------------------------------------------------------------- huurre
    def _frost(self):
        """Huurteen peittävyys (0..1) pikseleittäin; lasketaan uudelleen vain kun pakkanen muuttuu."""
        if self.temp is None or self.temp >= 0:
            return None
        t = round(self.temp)
        if t != self._frost_temp:
            self._frost_temp = t
            k = min(1.0, -t / -FROST_FULL)                   # 0 = nollan tuntumassa, 1 = kova pakkanen
            edge = 121 - (6 + 82 * k ** 1.15)                # huurteen sisäreuna: -1 °C ohut, -25 °C syvällä
            depth = (RR - edge + (self._frost_soft - 0.5) * 30 + self._frost_tex * 14) / (10 + 22 * k)
            a = np.clip(depth, 0, 1) ** 0.8
            a = a * (0.45 + 0.55 * self._frost_tex) * (0.55 + 0.4 * k)
            self._frost_alpha = np.clip(a, 0, 0.92)[..., None].astype(np.float32)
        return self._frost_alpha

    # ---------------------------------------------------------------- piirto
    def apply(self, frame, i):
        if not self.active():
            return frame
        out = frame
        fl, dr = self.flakes[i], self.drops[i]
        if fl or dr:
            layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
            d = ImageDraw.Draw(layer)
            for x, y, sp, ln in dr:
                d.line((x, y, x - ln * 0.12, y - ln), fill=(185, 215, 255, 215), width=2 if ln > 14 else 1)
            for x, y, sp, r, ph in fl:
                d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, 225))
            base = Image.fromarray(out).convert("RGBA")
            base.alpha_composite(layer)
            out = np.asarray(base.convert("RGB"))
        a = self._frost()
        if a is not None:
            out = (out.astype(np.float32) * (1 - a) + FROST_COLOR * a).astype(np.uint8)
        return out


if __name__ == "__main__":
    import silmat
    e = silmat.Eyes()
    for _ in range(40):
        e.update(0.05)
    fx = Effects()
    rows = []
    for name, (temp, rain, snow) in (("pieni pakkanen + heikko lumi", (-3, 0, 0.2)),
                                     ("kova pakkanen + kova lumi", (-22, 0, 2.5)),
                                     ("vesisade", (6, 3.0, 0)), ("-12, ei sadetta", (-12, 0, 0))):
        fx.set_weather(temp, rain, snow)
        for _ in range(60):
            fx.update(0.05)
        img = fx.apply(np.asarray(e.render(0)), 0)
        rows.append(img)
        print(name, "hiutaleita", snow_count(snow), "pisaroita", rain_count(rain))
    Image.fromarray(np.concatenate(rows, 1)).save("saaefektit_esimerkki.png")
