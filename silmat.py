"""Kallon silmät: piirtää kaksi 240x240 kuvaa (GC9A01-näytöt).

Tyylit: "oikea" (ihmissilmä: valkuainen, kuvioitu iiris, luomet), "robotti" (kellertävä pallo,
neliöpupilli, suorat metalliluomet) ja "hehku" (punainen hiillos).
Iiriksen värit (oikea-tyyli): ruskea, sininen, vihrea, harmaa, punainen.
Tilat: idle, liike, puhe, aurinko, lumi, sade, vitsi, yo, vika.
Eyes.update(dt) etenee ajassa, Eyes.render(i) palauttaa numpy-taulukon (240, 240, 3) uint8.
"""
import math
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

SIZE = 240
C = SIZE / 2
YY, XX = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32)

ICON_STATES = ("aurinko", "lumi", "sade")
FOLLOW_X, FOLLOW_Y = 46.0, 22.0   # liikkeen seuranta: katseen siirtymä kun liike on kuvan reunassa
GAZE_DOWN = 8.0      # katseen lepokohta hieman keskikohdan alapuolella (pään visiirissä silmät näyttivät liian ylhäällä)


def _fibers(n=1024, seed=7):
    """Iiriksen säikeet: kulman mukaan vaihteleva kohina (kaksi kerrosta), 0..1."""
    rng = np.random.default_rng(seed)
    out = []
    for smooth in (3, 9):
        x = rng.random(n)
        k = np.exp(-np.linspace(-2, 2, smooth * 2 + 1) ** 2)
        x = np.convolve(np.concatenate([x[-smooth:], x, x[:smooth]]), k / k.sum(), "valid")
        out.append(((x - x.min()) / (x.max() - x.min())).astype(np.float32))
    return out


FIB_FINE, FIB_COARSE = _fibers()


def heat_to_rgb(h):
    """Lämpö 0..1+ -> hiilloksen väri: musta, tummanpunainen, punainen, oranssi, keltavalkoinen."""
    h = np.clip(h, 0.0, 1.6)
    r = np.clip(h * 1.9, 0, 1)
    g = np.clip((h - 0.55) * 1.5, 0, 1) * 0.75
    b = np.clip((h - 1.0) * 2.0, 0, 1) * 0.5
    return (np.stack([r, g, b], -1) * 255).astype(np.uint8)


def _icon(name):
    img = Image.new("L", (SIZE, SIZE), 0)
    d = ImageDraw.Draw(img)
    w = 9
    if name == "aurinko":
        d.ellipse((C - 34, C - 34, C + 34, C + 34), outline=255, width=w)
        for k in range(8):
            a = k * math.pi / 4
            d.line((C + 50 * math.cos(a), C + 50 * math.sin(a), C + 78 * math.cos(a), C + 78 * math.sin(a)), fill=255, width=w)
    elif name == "lumi":
        for k in range(3):
            a = k * math.pi / 3 + math.pi / 2
            ca, sa = math.cos(a), math.sin(a)
            d.line((C - 80 * ca, C - 80 * sa, C + 80 * ca, C + 80 * sa), fill=255, width=w)
            for s in (-1, 1):
                for dist in (45, 70):
                    px, py = C + s * dist * ca, C + s * dist * sa
                    for b in (-1, 1):
                        ba = a + b * math.pi / 4 + (math.pi if s < 0 else 0)
                        d.line((px, py, px - 18 * math.cos(ba), py - 18 * math.sin(ba)), fill=255, width=6)
    elif name == "sade":
        for x, y in ((80, 60), (130, 45), (175, 70), (100, 120), (150, 115), (75, 170), (125, 175), (170, 160)):
            d.line((x, y, x - 10, y + 32), fill=255, width=w)
    elif name == "vika":
        d.line((C - 60, C - 60, C + 60, C + 60), fill=255, width=16)
        d.line((C - 60, C + 60, C + 60, C - 60), fill=255, width=16)
    sharp = np.asarray(img, dtype=np.float32) / 255
    glow = np.asarray(img.filter(ImageFilter.GaussianBlur(7)), dtype=np.float32) / 255
    return np.clip(sharp * 0.8 + glow * 1.2, 0, 1.4)


# ---------------------------------------------------------------- oikea silmä
IRIS_COLORS = {  # (tumma, vaalea, sisäkehä)
    "ruskea": ((0.16, 0.08, 0.03), (0.52, 0.30, 0.12), (0.62, 0.42, 0.16)),
    "sininen": ((0.08, 0.15, 0.26), (0.42, 0.60, 0.78), (0.55, 0.55, 0.40)),
    "vihrea": ((0.10, 0.16, 0.07), (0.42, 0.55, 0.28), (0.60, 0.45, 0.18)),
    "harmaa": ((0.16, 0.18, 0.20), (0.58, 0.63, 0.66), (0.50, 0.48, 0.40)),
    "punainen": ((0.22, 0.01, 0.01), (0.85, 0.16, 0.06), (1.00, 0.55, 0.10)),
    "liekki": ((0.22, 0.01, 0.01), (0.85, 0.16, 0.06), (1.00, 0.55, 0.10)),  # punainen + elävät liekit
}
SKIN = np.array((0.78, 0.58, 0.48), np.float32)
NR, NT = 80, 720


def _smooth_noise(n, kmin, kmax, rng):
    x = np.linspace(0, 2 * np.pi, n, endpoint=False)
    out = np.zeros(n, np.float32)
    for k in range(kmin, kmax):
        out += rng.uniform(0.3, 1.0) / math.sqrt(k) * np.sin(k * x + rng.uniform(0, 2 * np.pi))
    out -= out.min()
    return out / out.max()


def _iris_texture(colors, seed=7):
    """Iiriksen kuvio napakoordinaateissa: rivit = säde (pupillista reunaan), sarakkeet = kulma."""
    rng = np.random.default_rng(seed)
    dark, light, inner = (np.array(c, np.float32) for c in colors)
    rho = (np.arange(NR, dtype=np.float32) + 0.5)[:, None] / NR
    ti = np.arange(NT)[None, :]
    wig = (6 * np.sin(rho * 9 + 1.3) + 3 * np.sin(rho * 23)).astype(int)
    f1 = _smooth_noise(NT, 40, 160, rng)[(ti + wig) % NT]          # säikeet
    f2 = _smooth_noise(NT, 120, 300, rng)[(ti - wig * 2) % NT]     # hienot säikeet
    f = np.clip((0.65 * f1 + 0.35 * f2 - 0.2) * 1.6, 0, 1) ** 1.3
    col = dark + (light - dark) * f[..., None]
    # sisäkehä (collarette) ja sen sisäpuolen värisävy
    rc = 0.36 + 0.06 * _smooth_noise(NT, 3, 14, rng)[None, :]
    inside = np.clip((rc - rho) / 0.05, 0, 1)[..., None]
    col = col * (1 - 0.55 * inside) + inner * (0.4 + 0.6 * f[..., None]) * 0.55 * inside
    col += 0.18 * np.exp(-((rho - rc) / 0.025) ** 2)[..., None] * light
    # kuopat (crypts)
    dim = np.ones((NR, NT), np.float32)
    for _ in range(34):
        r0, t0 = rng.uniform(0.3, 0.85), rng.uniform(0, NT)
        dr, dt = rng.uniform(0.03, 0.08), rng.uniform(6, 22)
        dtt = (ti - t0 + NT / 2) % NT - NT / 2
        dim -= 0.55 * np.exp(-((rho - r0) / dr) ** 2 - (dtt / dt) ** 2)
    col *= np.clip(dim, 0.25, 1)[..., None]
    # tumma reunarengas, pupillin reuna, valo/varjo
    col *= (1 - 0.8 * np.clip((rho - 0.82) / 0.18, 0, 1) ** 1.5)[..., None]
    col *= (0.55 + 0.45 * np.clip(rho / 0.07, 0, 1))[..., None]
    return np.clip(col, 0, 1).astype(np.float32)


def _veins(seed=3):
    rng = np.random.default_rng(seed)
    img = Image.new("L", (SIZE, SIZE), 0)
    d = ImageDraw.Draw(img)

    def branch(x, y, a, length, w, depth):
        for _ in range(int(length / 4)):
            a += rng.normal(0, 0.35)
            nx, ny = x + 4 * math.cos(a), y + 4 * math.sin(a)
            d.line((x, y, nx, ny), fill=int(110 + 60 * w), width=max(1, int(w)))
            x, y = nx, ny
            if depth < 3 and rng.random() < 0.08:
                branch(x, y, a + rng.choice((-1, 1)) * rng.uniform(0.4, 1.0), length * 0.5, w * 0.6, depth + 1)

    for _ in range(14):
        side = rng.choice((0.0, math.pi)) + rng.normal(0, 0.45)
        x, y = C + 118 * math.cos(side), C + 118 * math.sin(side)
        branch(x, y, side + math.pi + rng.normal(0, 0.3), rng.uniform(25, 60), rng.uniform(1.0, 2.2), 0)
    v = np.asarray(img.filter(ImageFilter.GaussianBlur(0.8)), np.float32) / 255
    rr = np.sqrt((XX - C) ** 2 + (YY - C) ** 2)
    return v * np.clip((rr - 45) / 60, 0, 1)


ICON_COLORS = {"aurinko": (1.0, 0.85, 0.35), "lumi": (0.75, 0.9, 1.0), "sade": (0.55, 0.75, 1.0),
               "vika": (1.0, 0.15, 0.1)}


def _sstep(x):
    return np.clip(x, 0, 1)


class Eyes:
    def __init__(self, style="robotti", color="liekki"):
        self.style = style
        self.day_style = style
        self.menace = 0.0     # yötila: punainen hehku, viirupupilli, vihaiset luomet, hidas tuijotus
        self.set_color(color)
        # valkuainen verisuonineen ja pallon varjostuksineen (ei muutu, lasketaan kerran)
        rb2 = ((XX - C) ** 2 + (YY - C) ** 2) / (122 ** 2)
        shade = (1 - 0.5 * rb2 ** 1.4)[..., None]
        vein = _veins()[..., None]
        sc = np.array((0.93, 0.90, 0.86), np.float32) * shade
        self.sclera = (sc * (1 - 0.55 * vein) + np.array((0.72, 0.18, 0.15), np.float32) * 0.55 * vein * shade).astype(np.float32)
        self.t = 0.0
        self.state = "idle"
        self.state_t = 0.0
        self.gx = self.gy = self.tgx = self.tgy = 0.0
        self.gaze_speed = 4.0
        self.next_look = 0.0
        self.iris = self.tiris = 62.0
        self.pupil = self.tpupil = 17.0
        self.bright = self.tbright = 1.0
        self.lid = [1.0, 1.0]
        self.tlid = [1.0, 1.0]
        self.happy = self.thappy = 0.0
        self.icon = None
        self.icon_shown = None
        self.icon_a = 0.0
        self.blink = -1.0
        self.next_blink = 2.0
        self.amp = self.tamp = 0.0
        self.next_amp = 0.0
        self.next_peek = 3.0
        self.peek_until = 0.0
        self.peek_eye = 0
        self._icons = {}
        # lisäeloa: värinä, skannaus, siristys, pupillin hengitys
        self.jx = self.jy = 0.0
        self.next_jit = 0.0
        self.scan = []
        self.squint = self.tsquint = 0.0
        self.squint_until = 0.0
        self.sus_until = 0.0      # eläin näkyvissä: epäluuloinen siristys (myös liike-tilassa)
        self.next_squint = 8.0
        self.dilate = 0.0
        self.next_dilate = 5.0
        self.liike_dir = 1
        self.alert = 0.0      # punainen hälytysväri silmämunassa (liike)
        self.eye_off = [(0.0, 0.0), (0.0, 0.0)]   # silmäkohtainen lisäsiirtymä (miettii: hullu pyöritys)
        self.spin_a, self.spin_v, self.spin_r = 0.0, 10.0, 36.0
        self.next_spin = 0.0
        self.follow_xy = (0.0, 0.0)   # kameran näkemä liike (katseen kohde), follow() päivittää
        self.follow_until = 0.0

    def follow(self, gx, gy, hold=1.2):
        """Katso tätä kohtaa (katseen koordinaatit) seuraavat hold sekuntia: kamera näkee liikettä siellä."""
        self.follow_xy = (gx, gy)
        self.follow_until = self.t + hold

    def suspicious(self, seconds=2.5):
        """Eläin kuvassa: silmät siristyvät epäluuloisesti."""
        self.sus_until = self.t + seconds

    def set_night(self, on):
        """Pelottavat yösilmät päälle/pois."""
        self.style = "hehku" if on else self.day_style
        self.menace = 1.0 if on else 0.0

    def set_color(self, color):
        self.color = color
        self.tex = _iris_texture(IRIS_COLORS[color])
        rng = np.random.default_rng(11)
        self.flame_n = [_smooth_noise(NT, 6, 40, rng), _smooth_noise(NT, 12, 70, rng), _smooth_noise(NT, 3, 12, rng)]

    # ------------------------------------------------------------ tila
    def set_state(self, s):
        self.state, self.state_t = s, 0.0
        self.tiris, self.tpupil, self.tbright = 62.0, 17.0, 1.0
        self.tlid = [1.0, 1.0]
        self.thappy = 0.0
        self.icon = None
        self.gaze_speed = 4.0
        if s == "liike":
            # kaksoisvilkaisu: räpäys + silmät isoiksi, nykäys sivulle ja toiselle, sitten tuijotus eteen
            self.tiris, self.tpupil, self.tbright = 72.0, 9.0, 1.4
            self.tlid = [1.4, 1.4]
            self.liike_dir = random.choice((-1, 1))
            self.blink = 0.0
            self.scan = []
            self.tgx, self.tgy, self.gaze_speed = 0.0, -4.0, 30.0
        elif s in ICON_STATES:
            self.icon = s
        elif s == "vika":
            self.icon = "vika"
            self.tbright = 0.6
        elif s == "miettii":
            # hullu pyöritys: silmät auki, pikkupupillit, suunta ja vauhti vaihtelevat
            self.tlid = [1.3, 1.3]
            self.tpupil = 11.0
            self.scan = []
            self.gaze_speed = 40.0
            self.next_spin = 0.0
        elif s == "yo":
            self.tlid = [0.12, 0.12]
            self.tbright = 0.45
            self.next_peek = self.t + 3.0

    def update(self, dt):
        self.t += dt
        self.state_t += dt
        s, t = self.state, self.t

        def ease(cur, tgt, k):
            return cur + (tgt - cur) * min(1.0, k * dt)

        # ajastetut tilat palaavat lepoon
        limits = {"liike": 3.6, "vitsi": 3.8, "vika": 3.0, "aurinko": 4.0, "lumi": 4.0, "sade": 4.0}
        if s in limits and self.state_t > limits[s]:
            self.set_state("idle")
            s = "idle"

        # katse: kameran näkemä liike voittaa vapaan katselun (myös kaksoisvilkaisun jälkeen)
        following = t < self.follow_until and (s in ("idle", "yo", "puhe") or (s == "liike" and self.state_t > 1.15))
        if following:
            fx, fy = self.follow_xy
            self.scan = []
            self.tgx, self.tgy = fx, fy + GAZE_DOWN
            self.gaze_speed = 3.0 if self.menace else 9.0     # yöllä hidas, karmiva seuranta
            self.next_look = t + random.uniform(0.6, 1.5)
        elif s in ("idle", "yo", "puhe") and t > self.next_look:
            if self.scan:  # skannaus käynnissä: seuraava piste
                self.tgx, self.tgy, self.gaze_speed = self.scan.pop(0)
                self.next_look = t + random.uniform(0.3, 0.5)
            elif s == "idle" and random.random() < 0.25:  # vilkaisu sivulle ja toiselle ja takaisin
                d = random.choice((-1, 1))
                self.scan = [(-40 * d, random.uniform(-6, 6) + GAZE_DOWN, 22.0), (0.0, GAZE_DOWN, 10.0)]
                self.tgx, self.tgy, self.gaze_speed = 40 * d, random.uniform(-6, 6) + GAZE_DOWN, 22.0
                self.next_look = t + random.uniform(0.35, 0.6)
            elif self.menace and s == "idle":   # yöllä: hidas tuijotus, välillä äkillinen nykäys
                ang, rad = random.uniform(0, 2 * math.pi), random.uniform(0, 30)
                self.tgx, self.tgy = rad * math.cos(ang), rad * math.sin(ang) * 0.6
                self.gaze_speed = random.choice((1.2, 1.2, 2.0, 28.0))
                self.next_look = t + random.uniform(2.5, 7.0)
            else:
                reach = 24 if s == "puhe" else 50
                ang, rad = random.uniform(0, 2 * math.pi), random.uniform(reach * 0.3, reach)
                if random.random() < 0.2:
                    rad = random.uniform(0, 8)  # välillä suoraan eteen
                dy = rad * math.sin(ang) * 0.75
                dy = dy * 0.45 if dy < 0 else dy           # ylös vähemmän kuin alas (silmät olivat liikaa yläreunassa)
                self.tgx, self.tgy = rad * math.cos(ang), dy + GAZE_DOWN
                self.gaze_speed = random.choice((4.0, 16.0, 26.0, 26.0))  # enimmäkseen nopea nykäys
                self.next_look = t + random.uniform(0.3, 1.4)
        # pieni värinä: silmä ei ole koskaan täysin paikallaan
        if t > self.next_jit:
            self.jx, self.jy = random.uniform(-1.2, 1.2), random.uniform(-1.0, 1.0)
            self.next_jit = t + random.uniform(0.12, 0.35)
        if s == "liike":
            st, d = self.state_t, self.liike_dir
            if st < 0.2:
                self.tgx, self.tgy = 0.0, -4.0
            elif st < 0.65:
                self.tgx, self.tgy, self.gaze_speed = 40.0 * d, -6.0, 30.0
            elif st < 1.15:
                self.tgx, self.tgy, self.gaze_speed = -40.0 * d, -6.0, 30.0
            else:
                if not following:
                    self.tgx, self.tgy, self.gaze_speed = 0.0, 3.0, 20.0
                self.tpupil = 9.0 + 2.5 * math.sin(self.state_t * 9)   # tarkentava pupilli
        if s == "vitsi":
            if self.state_t < 1.2:  # silmien pyöräytys
                a = self.state_t / 1.2 * 2 * math.pi
                self.tgx, self.tgy, self.gaze_speed = 34 * math.sin(a), -34 * math.cos(a), 20.0
            else:
                self.tgx = self.tgy = 0.0
                self.thappy = 1.0
        if s == "miettii":
            if t > self.next_spin:   # vaihda vauhtia ja välillä suuntaa
                self.spin_v = random.choice((-1, 1)) * random.uniform(9.0, 18.0) if random.random() < 0.4 else \
                    math.copysign(random.uniform(9.0, 18.0), self.spin_v)
                self.spin_r = random.uniform(30.0, 44.0)
                self.next_spin = t + random.uniform(0.5, 1.4)
            self.spin_a += self.spin_v * dt
            a, r = self.spin_a, self.spin_r
            self.tgx, self.tgy = r * math.cos(a), r * math.sin(a) * 0.8 + GAZE_DOWN
            # toinen silmä pyörii vastakkaiseen suuntaan -> hullu ilme
            ox, oy = r * math.cos(-a) - r * math.cos(a), (r * math.sin(-a) - r * math.sin(a)) * 0.8
            self.eye_off = [(0.0, 0.0), (ox, oy)]
        else:
            self.eye_off = [(ox * 0.85, oy * 0.85) for ox, oy in self.eye_off]
        self.gx = ease(self.gx, self.tgx, self.gaze_speed)
        self.gy = ease(self.gy, self.tgy, self.gaze_speed)

        # puheen tahti (oikeassa kallossa tähän tulee äänen voimakkuus)
        if s == "puhe":
            if t > self.next_amp:
                self.tamp = random.random() ** 0.6 if random.random() > 0.2 else 0.0
                self.next_amp = t + random.uniform(0.06, 0.18)
        else:
            self.tamp = 0.0
        self.amp = ease(self.amp, self.tamp, 18.0)

        # räpäytys
        if s not in ("yo", "vika") and self.blink < 0 and t > self.next_blink:
            self.blink = 0.0
            self.next_blink = t + (0.35 if random.random() < 0.2 else random.uniform(2.0, 5.5))  # välillä tuplaräpäys
            if self.menace:
                self.next_blink += random.uniform(4.0, 9.0)   # yöllä harvoin räpäyttää
        if self.blink >= 0:
            self.blink += dt
            if self.blink > 0.18:
                self.blink = -1.0

        # yöllä toinen silmä raottuu välillä
        if s == "yo":
            if t > self.next_peek:
                self.peek_until = t + 1.3
                self.peek_eye = random.randint(0, 1)
                self.next_peek = t + random.uniform(5.0, 9.0)
            self.tlid = [0.12, 0.12]
            if t < self.peek_until:
                self.tlid[self.peek_eye] = 0.55

        # epäluuloinen siristys silloin tällöin
        if s == "idle" and t > self.next_squint:
            if random.random() < 0.45:
                self.squint_until = t + random.uniform(1.2, 2.8)
            self.next_squint = t + random.uniform(7.0, 16.0)
        self.tsquint = 1.0 if ((s == "idle" and t < self.squint_until)
                               or (t < self.sus_until and s in ("idle", "liike", "puhe"))) else 0.0
        self.squint = ease(self.squint, self.tsquint, 5.0)
        # pupilli hengittää ja välillä laajenee
        if t > self.next_dilate:
            self.dilate = random.choice((-3.0, 0.0, 4.0))
            self.next_dilate = t + random.uniform(3.0, 8.0)
        breathe = (1.5 * math.sin(t * 0.8) + self.dilate) if s in ("idle", "puhe") else 0.0

        self.alert = ease(self.alert, 1.0 if (s == "liike" and self.state_t < 2.8) else 0.0, 10.0 if s == "liike" else 2.5)
        self.iris = ease(self.iris, self.tiris, 8.0)
        self.pupil = ease(self.pupil, self.tpupil + breathe, 3.0)
        self.bright = ease(self.bright, self.tbright, 5.0)
        self.happy = ease(self.happy, self.thappy, 10.0)
        if self.menace and s == "idle":
            self.tlid = [0.62, 0.62]
        self.lid = [ease(self.lid[i], self.tlid[i], 6.0) for i in range(2)]
        if self.icon:
            self.icon_shown = self.icon
        self.icon_a = ease(self.icon_a, 1.0 if self.icon else 0.0, 6.0)

    # ------------------------------------------------------------ piirto
    def _icon(self, name):
        if name not in self._icons:
            self._icons[name] = _icon(name)
        return self._icons[name]

    def render(self, i):
        if self.menace:
            return self.render_night(i)
        if self.style == "oikea":
            return self.render_real(i)
        if self.style == "robotti":
            return self.render_robot(i)
        return self.render_glow(i)

    def render_real(self, i):
        t = self.t
        gx, gy = self.gx * 1.15, self.gy * 1.15
        cx, cy = C + gx, C + gy
        dx, dy = XX - cx, YY - cy
        # pallon kaarevuus: sivulle katsottaessa iiris litistyy soikeaksi
        m = math.hypot(gx, gy)
        if m > 0.5:
            ux, uy = gx / m, gy / m
            along = dx * ux + dy * uy
            extra = along * (1 / math.sqrt(max(0.3, 1 - (m / 115) ** 2)) - 1)
            dx, dy = dx + ux * extra, dy + uy * extra
        r = np.sqrt(dx * dx + dy * dy) + 1e-3
        th = np.arctan2(dy, -dx if i else dx)

        Ri = 60.0 + 0.12 * (self.iris - 62)
        P = self.pupil * 1.2 * (1 + 0.06 * self.amp) * (1 + 0.6 * (1 - min(1.0, self.bright)))
        P = min(P, Ri - 10)

        out = self.sclera.copy()
        if self.color == "liekki":  # punainen hehku valkuaiseen
            fl = 0.9 + 0.1 * math.sin(t * 11 + i) * math.sin(t * 6.7)
            g = (0.55 * np.exp(-np.clip(r - Ri, 0, None) / 16) * (r > Ri - 2) * fl * self.bright)[..., None]
            out = out * (1 - 0.5 * g) + np.array((1.0, 0.18, 0.04), np.float32) * g
        else:
            out *= (1 - 0.22 * np.exp(-((r - Ri) / 8) ** 2) * (r > Ri))[..., None]  # varjo iiriksen ympärillä

        # iiris kuviosta
        rho = np.clip((r - P) / (Ri - P), 0, 0.999)
        ri = (rho * NR).astype(np.int32)
        ti = ((th + np.pi) / (2 * np.pi) * NT).astype(np.int32) % NT
        iris = self.tex[ri, ti]
        if self.color == "liekki":
            iris = self._flames(iris, rho, ti, t, i)
        light = 0.85 + 0.3 * np.clip(-(dx + dy) * (1 / (Ri * 1.4)), -1, 1)  # valo ylävasemmalta
        iris = iris * light[..., None]
        pupil_col = np.array((0.015, 0.015, 0.02), np.float32)
        a_p = _sstep((r - P) / 1.4 + 0.5)[..., None]
        iris = pupil_col + (iris - pupil_col) * a_p
        a_i = _sstep((Ri - r) / 2.2 + 0.5)[..., None]
        out = out + (iris - out) * a_i

        # sarveiskalvon heijastukset (pysyvät suunnilleen paikallaan)
        hx, hy = C - 22 + gx * 0.75, C - 24 + gy * 0.75
        hl = np.exp(-((XX - hx) ** 2 + (YY - hy) ** 2) / (2 * 5.5 ** 2))
        hl += 0.35 * np.exp(-((XX - hx - 30) ** 2 + (YY - hy - 34) ** 2) / (2 * 1.8 ** 2))
        hl += 0.08 * np.exp(-((XX - hx) ** 2 + (YY - hy) ** 2) / (2 * 22 ** 2))
        out = out + (1 - out) * np.clip(hl * 1.6, 0, 1)[..., None]

        # säätilan kuva / vika: heijastuu silmän päälle
        if self.icon_a > 0.01 and self.icon_shown:
            ic = np.clip(self._icon(self.icon_shown), 0, 1)[..., None] * self.icon_a
            col = np.array(ICON_COLORS.get(self.icon_shown, (1, 1, 1)), np.float32)
            out = out * (1 - 0.35 * self.icon_a) * (1 - 0.6 * ic) + col * ic

        # luomet
        blink_f = 1.0 - math.sin(math.pi * self.blink / 0.18) if self.blink >= 0 else 1.0
        ou = self.lid[i] * blink_f * (1 - 0.3 * self.happy)
        ol = 1 - 0.55 * self.happy
        if self.state == "liike":
            ou = min(1.15, ou * 1.12)
        k = np.clip(1 - ((XX - C) / 140) ** 2, 0, 1)
        base = C + 16 + gy * 0.3
        yl = base + ol * 80 * k
        yu = yl - ou * 208 * k - 1.5
        # yläluomen varjo silmämunalla
        below = YY - yu
        out *= (1 - 0.45 * np.exp(-np.clip(below, 0, None) / 10))[..., None]
        above = YY - yl
        out *= (1 - 0.2 * np.exp(-np.clip(-above, 0, None) / 6))[..., None]

        skin_up = SKIN * (0.62 + 0.38 * _sstep((yu - YY) / 30))[..., None]
        crease = np.exp(-((YY - (yu - 26 - 6 * ou)) / 5) ** 2) * min(1.0, ou * 1.3)
        skin_up *= (1 - 0.3 * crease)[..., None]
        lash = np.exp(-((YY - yu + 1.5) / 2.6) ** 2)
        skin_up = skin_up * (1 - 0.92 * lash[..., None]) + 0.02 * lash[..., None]
        skin_lo = SKIN * (0.8 + 0.2 * _sstep((YY - yl) / 20))[..., None]
        rim = np.exp(-((YY - yl - 2) / 2.2) ** 2)
        skin_lo = skin_lo * (1 - 0.5 * rim[..., None]) + np.array((0.75, 0.42, 0.40), np.float32) * 0.5 * rim[..., None]

        a_up = _sstep((yu - YY) + 0.5)[..., None]
        a_lo = _sstep((YY - yl) + 0.5)[..., None]
        out = out * (1 - a_up) + skin_up * a_up
        out = out * (1 - a_lo) + skin_lo * a_lo
        out *= min(1.0, 0.35 + 0.65 * self.bright)
        return (np.clip(out, 0, 1) * 255).astype(np.uint8)

    def render_robot(self, i):
        t = self.t
        # kellertävä pallo, valo ylhäältä
        rb2 = ((XX - C) ** 2 + (YY - C + 25) ** 2) / (150 ** 2)
        shade = (1.05 - 0.55 * rb2 ** 1.2)[..., None]
        ball = np.array((0.96, 0.94, 0.78), np.float32) * (1 - self.alert) + np.array((1.0, 0.12, 0.08), np.float32) * self.alert
        out = ball * shade

        # neliöpupilli (pyöristetyt kulmat), liikkuu katseen mukana
        gx, gy = (self.gx + self.jx + self.eye_off[i][0]) * 1.6, (self.gy + self.jy + self.eye_off[i][1]) * 1.6
        half = self.pupil * 1.1 * (1 + 0.08 * self.amp)
        px, py = np.abs(XX - C - gx) - half, np.abs(YY - C - gy) - half
        rr = 4.0
        dist = np.sqrt(np.maximum(px + rr, 0) ** 2 + np.maximum(py + rr, 0) ** 2) - rr
        dist = dist + np.minimum(np.maximum(px, py) + rr, 0)
        a_p = _sstep(0.5 - dist)[..., None]
        out = out * (1 - a_p) + np.array((0.03, 0.03, 0.03), np.float32) * a_p
        out *= (1 - 0.12 * np.exp(-np.clip(dist, 0, None) / 3))[..., None]  # pieni varjo pupillin ympärillä

        # kiiltoheijastus
        hl = np.exp(-(((XX - C + 45) / 22) ** 2 + ((YY - C + 55) / 12) ** 2))
        out = out + (1 - out) * (0.6 * hl)[..., None]

        if self.icon_a > 0.01 and self.icon_shown:
            ic = np.clip(self._icon(self.icon_shown), 0, 1)[..., None] * self.icon_a
            col = np.array(ICON_COLORS.get(self.icon_shown, (1, 1, 1)), np.float32) * 0.8
            out = out * (1 - 0.85 * ic) + col * ic

        # suorat metalliluomet ylhäältä ja alhaalta
        blink_f = 1.0 - math.sin(math.pi * self.blink / 0.18) if self.blink >= 0 else 1.0
        ou = self.lid[i] * blink_f * (1 - 0.25 * self.happy) * (1 - 0.45 * self.squint)
        ol = (1 - 0.6 * self.happy) * (1 - 0.35 * self.squint) * (0.15 + 0.85 * blink_f)  # räpäytys sulkee kokonaan
        meet = C + 10
        yu = meet - ou * 135 + max(0.0, self.gy) * 1.4 + min(0.0, self.gy) * 0.4  # luomi seuraa katsetta
        yl = meet + ol * 125 * min(1.0, self.lid[i] * 1.2) + self.gy * 0.6 + max(0.0, self.lid[i] - 1.0) * 45
        if self.happy > 0.01:  # iloinen: alaluomi kaareutuu ylös
            yl = yl + self.happy * 0.004 * (XX - C) ** 2
        metal = np.array((0.55, 0.57, 0.60), np.float32)

        def lid(a, edge_d):
            sh = (0.75 + 0.35 * np.exp(-edge_d / 6) + 0.08 * np.sin(YY * 0.15))[..., None]
            return a, metal * sh

        a_up = _sstep((yu - YY) + 0.5)[..., None]
        a_lo = _sstep((YY - yl) + 0.5)[..., None]
        out *= (1 - 0.4 * np.exp(-np.clip(YY - yu, 0, None) / 8))[..., None]  # luomen varjo
        _, mu = lid(a_up, np.clip(yu - YY, 0, None))
        _, ml = lid(a_lo, np.clip(YY - yl, 0, None))
        edge_u = np.exp(-((YY - yu + 1) / 1.5) ** 2)[..., None]
        edge_l = np.exp(-((YY - yl - 1) / 1.5) ** 2)[..., None]
        mu = mu * (1 - 0.6 * edge_u)
        ml = ml * (1 - 0.6 * edge_l)
        out = out * (1 - a_up) + mu * a_up
        out = out * (1 - a_lo) + ml * a_lo
        out *= min(1.0, 0.35 + 0.65 * self.bright)
        return (np.clip(out, 0, 1) * 255).astype(np.uint8)

    def _flames(self, iris, rho, ti, t, i):
        """Liekit nousevat pupillin reunalta iiriksen reunaa kohti ja lepattavat."""
        n1, n2, n3 = self.flame_n
        wob = (14 * np.sin(rho * 7 - t * 4.5 + i)).astype(np.int32)
        a = n1[(ti + wob + int(t * 9)) % NT]
        b = n2[(ti - wob - int(t * 14)) % NT]
        c = n3[(ti + int(t * 5)) % NT]
        height = 0.2 + 0.95 * np.clip((0.55 * a + 0.3 * b + 0.15 * c - 0.2) * 1.4, 0, 1) ** 1.6 + 0.1 * math.sin(t * 7) * (b - 0.5)
        height = height * (0.9 + 0.35 * self.amp)
        heat = np.clip((height - rho) / 0.3, 0, 1) ** 1.1 * (0.75 + 0.25 * b)
        heat = np.maximum(heat, np.clip((0.3 + 0.08 * c - rho) / 0.25, 0, 1) * 0.85)
        heat = heat * self.bright
        r = np.clip(heat * 2.2, 0, 1)
        g = np.clip((heat - 0.35) * 1.6, 0, 1) * 0.85
        bl = np.clip((heat - 0.8) * 3, 0, 1) * 0.5
        fire = np.stack([r, g, bl], -1)
        k = np.clip(heat * 1.4, 0, 1)[..., None]
        return iris * (1 - 0.8 * k) + fire * k + iris * 0.25 * k

    def render_night(self, i):
        """Pelottavat yösilmät (malli: mallikuvat/yosilmat_malli.jpg): tumma punainen säikeinen iiris,
        joka häipyy pehmeästi mustaan, iso musta mantelinmuotoinen kissan pupilli, vihaiset luomet,
        pieni valkoinen valopiste ulkoyläkulmassa. Ei valkuaista: muuten täysin musta."""
        t = self.t
        nose = 1.0 if i == 0 else -1.0          # vasen silmä (i=0): nenä oikealla
        cx, cy = C + self.gx * 0.8, C + self.gy * 0.8
        dx, dy = XX - cx, YY - cy
        r = np.sqrt(dx * dx + dy * dy) + 1e-3
        th = np.arctan2(dy, dx)
        R = 92.0 + 5 * self.amp

        # säikeet: hieno + karkea kerros, karkea kiertyy hitaasti
        n = len(FIB_FINE)
        a = ((th / (2 * np.pi) + 0.5) * n).astype(np.int32) % n
        a2 = ((th / (2 * np.pi) + 0.5 + 0.004 * np.sin(t * 0.3) + r * 0.0007) * n).astype(np.int32) % n
        fib = 0.62 + 0.25 * FIB_FINE[a] + 0.18 * FIB_COARSE[a2]
        rr = r / R
        # kirkkaus: keskeltä tasainen, reunalla pehmeä häivytys mustaan + heikko hehku ympärille
        body = np.clip((1.12 - rr) / 0.42, 0, 1) ** 1.6
        glow = 0.10 * np.exp(-((rr - 1.0) / 0.35) ** 2)
        v = body * fib * (0.92 + 0.08 * np.cos(rr * 7)) + glow
        # sävy: syvä punainen, keskiosassa hieman lämpimämpi
        warm = np.clip(1 - rr, 0, 1)
        col = np.stack([0.78 + 0.12 * warm, 0.10 + 0.07 * warm, 0.06 + 0.02 * warm], -1)
        rgb = col * v[..., None]

        # pupilli: pystysuora manteli, terävät päät; leveys hengittää self.pupil mukaan
        pw = R * 0.33 * (self.pupil / 17.0) * (1 + 0.15 * self.amp)
        ph = R * 0.80
        yy = np.clip(dy / ph, -1, 1)
        half = pw * (1 - yy ** 2) ** 0.9
        inside = np.clip((half - np.abs(dx)) / 2.5, 0, 1) * (np.abs(dy) < ph)
        pupil_col = np.array((0.06, 0.025, 0.02), np.float32)
        # pupillissa heikko kiilto, ettei ole tasainen reikä
        sheen = 0.05 * np.clip(1 - np.abs(dx + pw * 0.3) / (pw * 0.5), 0, 1) * np.clip(-dy / ph + 0.2, 0, 1)
        rgb = rgb * (1 - inside[..., None]) + (pupil_col + sheen[..., None] * 0.6) * inside[..., None]

        # valopisteet: ulkoyläkulmassa pieni valkoinen ja sen vieressä himmeämpi
        for (ox, oy, rad, k) in ((-0.50, -0.42, 4.0, 1.0), (-0.66, -0.58, 3.0, 0.45)):
            px, py = cx - nose * abs(ox) * R, cy + oy * R     # ulkoreunan puolella
            d2 = (XX - px) ** 2 + (YY - py) ** 2
            spot = np.exp(-d2 / (rad * rad)) * k
            rgb = rgb + spot[..., None] * np.array((1.0, 0.92, 0.9), np.float32)

        flick = 0.95 + 0.05 * math.sin(t * 5.3 + i) * math.sin(t * 2.1)
        rgb *= (self.bright + 0.35 * self.amp + 0.6 * self.alert) * flick

        # luomet: avautuminen/räpäytys + vihainen vino yläluomi (sisänurkka alempana)
        blink_f = 1.0 - math.sin(math.pi * self.blink / 0.18) if self.blink >= 0 else 1.0
        o = self.lid[i] * blink_f
        mask = np.ones_like(r)
        if o < 0.999:
            ell = ((YY - C) / (o * 125 + 0.5)) ** 2 + ((XX - C) / 150) ** 2
            mask *= np.clip((1 - ell) * 6, 0, 1)
        y_cut = C - 42 + 0.45 * nose * (XX - C)
        mask *= np.clip((YY - y_cut) / 6, 0, 1)
        rgb *= mask[..., None]
        return (np.clip(rgb, 0, 1) * 255).astype(np.uint8)

    def render_glow(self, i):
        t = self.t
        cx, cy = C + self.gx, C + self.gy
        dx, dy = XX - cx, YY - cy
        r = np.sqrt(dx * dx + dy * dy) + 1e-3
        th = np.arctan2(dy, dx)
        R = self.iris + 7 * self.amp

        streak = 0.72 + 0.28 * np.sin(9 * th + 2.5 * t + i + 2.0 * np.sin(r * 0.12 - 5 * t))
        iris = np.clip(1 - (r / R) ** 4, 0, 1)
        h = iris * (0.55 + 0.6 * (r / R)) * streak
        if self.menace:  # pystysuora viirupupilli
            rp = np.sqrt((dx * 2.8) ** 2 + (dy * 0.75) ** 2) + 1e-3
            h *= 1 - 0.95 * np.exp(-((rp / self.pupil) ** 6))
        else:
            h *= 1 - 0.93 * np.exp(-((r / self.pupil) ** 6))  # tumma pupilli
        h += 0.5 * np.exp(-(((r - self.pupil * 1.3) / 5) ** 2)) * iris  # kuuma reuna pupillin ympärillä
        if self.happy > 0.01:  # iloinen kaari ^ ^: vain iiriksestä leikataan
            d = np.sqrt((XX - cx) ** 2 + (YY - (cy + R * 0.5)) ** 2)
            h *= np.clip((d - R * 0.95 * self.happy) / 4, 0, 1)
        h += 0.28 * (1 - 0.7 * self.happy) * np.exp(-((r / (R * 1.7)) ** 2))  # hehku silmän ympärillä

        flick = 0.93 + 0.07 * math.sin(t * 13 + i) * math.sin(t * 7.3)
        h *= (self.bright + 0.45 * self.amp) * flick

        if self.icon_a > 0.01 and self.icon_shown:
            h = h * (1 - 0.85 * self.icon_a) + self._icon(self.icon_shown) * 1.05 * self.icon_a * flick

        blink_f = 1.0 - math.sin(math.pi * self.blink / 0.18) if self.blink >= 0 else 1.0
        o = self.lid[i] * blink_f
        if o < 0.999:
            ell = ((YY - C) / (o * 125 + 0.5)) ** 2 + ((XX - C) / 150) ** 2
            h *= np.clip((1 - ell) * 6, 0, 1)

        if self.menace:  # vihaiset luomet: sisänurkka alempana (vasen silmä i=0: nenä oikealla)
            nose = 1.0 if i == 0 else -1.0
            y_cut = C - 38 + 0.42 * nose * (XX - C)
            h *= np.clip((YY - y_cut) / 5, 0, 1) ** (self.menace)
        return heat_to_rgb(h)
