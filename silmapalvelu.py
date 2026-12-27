"""Kouhian silmät taustapalveluna (systemd: kouhia-silmat).

- Piirtää silmät molemmille GC9A01-näytöille (vasen CE0, oikea CE1).
- Lukee Kouhian tilan /tmp/kouhia_tila.json:sta: kuulee -> valpas, miettii -> silmät pyörivät hulluna,
  puhuu -> puhe, virhe -> X X.
- Hiljaisina hetkinä näyttää välillä tietoruudun: sää (tänään | huomenna), kello | päivämäärä,
  auto (akku | lataus). Klo 0-6 pelottavat punaiset hehkusilmät, ei tietoruutuja.
"""
import datetime as dt
import json
import math
import os
import random
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import asetukset
import gc9a01
import saaefektit
from silmat import Eyes, _icon, SIZE, FOLLOW_X, FOLLOW_Y

HERE = Path(__file__).parent
TILA_FILE = Path(tempfile.gettempdir()) / "kouhia_tila.json"
PUHE_FILE = Path(tempfile.gettempdir()) / "kouhia_puhe.json"     # juttu.py: puheen voimakkuuskäyrä
LISTEN_COLOR = np.array((0, 60, 255), np.float32) * 0.35   # hampaat sinisenä: Kouhia odottaa kysymystä
LISTEN_S = 10.0                  # sama kuin kuuntele.FOLLOWUP_S: näin kauan "No?":n jälkeen odotetaan puhetta
ALARM_COLOR = np.array((255, 0, 0), np.float32)               # yöllä liike: hampaat vilkkuvat punaisena
ALARM_S = 3.0                    # s, kuinka kauan vilkkuu
TEETH_COLOR = np.array((255, 20, 0), np.float32)              # hampaiden hehku (punertava oranssi)
MUISTUTUS_FILE = HERE / "muistutukset.json"                     # muistutus.py: tulevat muistutukset ja herätykset
SANOO_FILE = Path(tempfile.gettempdir()) / "kouhia_muistutus.json"  # muistutus.py: juuri nyt sanottava muistutus
REMIND_SHOW = 15.0               # s, sanottava muistutus näkyy silmissä näin kauan (myös puheen aikana)
SAATESTI_FILE = Path(tempfile.gettempdir()) / "kouhia_saatesti.json"  # sääefektien testi: ohittaa ennusteen
YOTESTI_FILE = Path(tempfile.gettempdir()) / "kouhia_yotesti"  # yösilmien testi: touch -> yösilmät YOTESTI_S ajan
YOTESTI_S = 120.0
LIIKE_FILE = Path(tempfile.gettempdir()) / "kouhia_liike.json"   # PIR: viimeisin liike (kuuntele.py voi käyttää)
PAIKALLA_FILE = Path(tempfile.gettempdir()) / "kouhia_paikalla.json"  # joku on jäänyt huoneeseen (aamutervehdys)
PAIKALLA_IKKUNA = 60.0           # s: tarkasteltava aika
PAIKALLA_SEK = 12                # näin monena eri sekuntina liikettä ikkunassa ...
PAIKALLA_KESTO = 25.0            # ... ja ensimmäisestä viimeiseen vähintään näin kauan (ohikulkija ei riitä)
PIR_PIN = 17                     # HC-SR501 OUT -> nasta 11
PIR_QUIET = 10.0                 # s rauhallista ennen kuin uusi liike lasketaan "saapumiseksi" (toimii L- ja H-tilassa)
CITY = asetukset.KAUPUNKI
FPS = 15
# (CS-linja, kuvan kierto) sinusta katsoen vasemmalle ja oikealle silmälle. Tarkista omasi suuntatesti.py:llä.
# Tässä päässä: vasen = CE1, oikea = CE0, molemmat käännetty (uloke sivulle ulospäin).
KAMERA_PEILI = True              # kuvan vasen reuna = Kouhian vasen puoli = katsojan oikea -> peilataan
WAKE_EVERY = 180.0               # s: näytöt alustetaan uudelleen näin usein (pimentynyt silmä palaa itsestään)
LEFT_EYE, RIGHT_EYE = (1, -1), (0, 1)
NIGHT = (0, 6)                   # pelottavat punaiset yösilmät tällä välillä (kello; kamera ei näe pimeässä)
INFO_EVERY = (90, 150)           # s, kuinka usein tietoruutu hiljaisina hetkinä (laskettu ruudun alusta)
INFO_SHOW = 30.0                 # s, kuinka kauan ruutu näkyy
QUIET_BEFORE_INFO = 30           # s hiljaisuutta ennen ensimmäistä ruutua
AMBER = (255, 170, 60)
WHITE = (235, 230, 215)
DIM = (150, 140, 120)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_R = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
PAIVAT = ["maanantai", "tiistai", "keskiviikko", "torstai", "perjantai", "lauantai", "sunnuntai"]
PV_LYH = ["ma", "ti", "ke", "to", "pe", "la", "su"]
KUUT = ["tammikuuta", "helmikuuta", "maaliskuuta", "huhtikuuta", "toukokuuta", "kesäkuuta", "heinäkuuta",
        "elokuuta", "syyskuuta", "lokakuuta", "marraskuuta", "joulukuuta"]


def env():
    d = {}
    p = HERE / "avain.env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                d[k.strip()] = v.strip().strip('"')
    return d


def get_json(url, headers=None, timeout=10):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


# ---------------------------------------------------------------- tiedot taustalla
class Data:
    def __init__(self):
        self.weather = None   # [(pvm, koodi, max, min, sade), ...]
        self.now_weather = None  # {"lampo": °C, "sade": mm/h, "lumi": cm/h} kuluva tunti (silmien sääefektit)
        self.car = None       # dict
        e = env()
        self.ha_url = e.get("HA_URL", asetukset.HA_URL)
        self.ha_token = e.get("HA_TOKEN")
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        last_w = last_c = 0.0
        while True:
            now = time.time()
            if now - last_w > 900 or (self.weather is None and now - last_w > 120):
                last_w = now
                try:
                    self.weather = self._fetch_weather()
                except Exception as ex:
                    print("sää ei onnistunut:", ex, flush=True)
            if self.ha_token and (now - last_c > 300 or (self.car is None and now - last_c > 60)):
                last_c = now
                try:
                    self.car = self._fetch_car()
                except Exception as ex:
                    print("auton tiedot eivät onnistuneet:", ex, flush=True)
            time.sleep(20)

    def _fetch_weather(self):
        g = get_json("https://geocoding-api.open-meteo.com/v1/search?count=1&language=fi&countryCode=FI&name="
                     + urllib.parse.quote(CITY))["results"][0]
        w = get_json("https://api.open-meteo.com/v1/forecast?latitude={}&longitude={}"
                     "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum"
                     "&hourly=temperature_2m,rain,showers,snowfall"
                     "&timezone=auto&forecast_days=2".format(g["latitude"], g["longitude"]))
        # Kuluva tunti silmien sääefekteille. Tuntiarvo on edellisen tunnin summa, joten H:mm -> arvo kohdassa H+1.
        h = w["hourly"]
        key = (dt.datetime.now() + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:00")
        if key in h["time"]:
            k = h["time"].index(key)
            self.now_weather = {"lampo": h["temperature_2m"][k],
                                "sade": (h["rain"][k] or 0.0) + (h["showers"][k] or 0.0),
                                "lumi": h["snowfall"][k] or 0.0}
        d = w["daily"]
        return [(d["time"][i], d["weather_code"][i], d["temperature_2m_max"][i], d["temperature_2m_min"][i],
                 d["precipitation_sum"][i] or 0.0) for i in range(len(d["time"]))]

    def _ha(self, entity):
        return get_json(f"{self.ha_url}/api/states/{entity}",
                        {"Authorization": "Bearer " + self.ha_token})

    def _next_departure(self):
        """Seuraava päällä oleva Bluelink-lähtö (päivät 0 = su ... 6 = la). Palauttaa dict tai None."""
        now = dt.datetime.now()
        best = None
        for n, nimi in ((1, "first"), (2, "second")):
            if self._ha(f"switch.ioniq_5_ev_scheduled_departure_{n}")["state"] != "on":
                continue
            hh, mm = self._ha(f"sensor.ioniq_5_ev_{nimi}_scheduled_departure_time")["state"].split(":")[:2]
            days = {int(d) for d in self._ha(f"sensor.ioniq_5_{nimi}_departure_days")["state"].replace(" ", "").split(",") if d}
            for add in range(8):
                day = now.date() + dt.timedelta(days=add)
                when = dt.datetime.combine(day, dt.time(int(hh), int(mm)))
                if when > now and (day.weekday() + 1) % 7 in days:
                    if best is None or when < best[0]:
                        best = (when, n, nimi)
                    break
        if not best:
            return None
        when, n, nimi = best
        ilmasto = None
        try:
            if self._ha(f"switch.ioniq_5_{nimi}_departure_climate")["state"] == "on":
                ilmasto = "lämmitys " + str(round(float(self._ha(f"sensor.ioniq_5_{nimi}_departure_climate_temperature")["state"]))) + "°"
            elif self._ha(f"switch.ioniq_5_{nimi}_departure_defrost")["state"] == "on":
                ilmasto = "huurteenpoisto"
        except Exception:
            pass
        return {"aika": when.isoformat(), "ilmasto": ilmasto}

    def _fetch_car(self):
        bat = self._ha("sensor.ioniq_5_ev_battery_level")["state"]
        rng = self._ha("sensor.ioniq_5_ev_range")["state"]
        plan = self._ha("sensor.ev_smart_charging_charging")
        status = self._ha("sensor.laturi_status")["state"]
        a = plan["attributes"]
        lahto = None
        try:
            lahto = self._next_departure()
        except Exception as ex:
            print("lähtöaika ei onnistunut:", ex, flush=True)
        return {"lahto": lahto,"akku": bat, "matka": rng, "lataa": plan["state"] == "on", "kytketty": status != "available", "status": status,
                "suunniteltu": str(a.get("charging_is_planned")) == "True",
                "alku": a.get("charging_start_time"), "loppu": a.get("charging_stop_time")}


# ---------------------------------------------------------------- tietoruudut
_fonts = {}


def font(size, bold=True):
    k = (size, bold)
    if k not in _fonts:
        _fonts[k] = ImageFont.truetype(FONT if bold else FONT_R, size)
    return _fonts[k]


def canvas():
    img = Image.new("RGB", (SIZE, SIZE), (8, 6, 4))
    d = ImageDraw.Draw(img)
    d.ellipse((3, 3, SIZE - 4, SIZE - 4), outline=(70, 45, 15), width=3)   # pyöreä reunus
    return img, d


def text_c(d, y, s, f, fill):
    w = d.textlength(s, font=f)
    d.text(((SIZE - w) / 2, y), s, font=f, fill=fill)


def wmo_icon(code):
    if code in (71, 73, 75, 77, 85, 86):
        return "lumi"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99):
        return "sade"
    if code in (0, 1):
        return "aurinko"
    return "pilvi"


def cloud_icon(d, cx, cy, s, fill):
    for x, y, r in ((-0.45, 0.12, 0.32), (0.0, -0.12, 0.42), (0.45, 0.12, 0.32)):
        d.ellipse((cx + (x - r) * s, cy + (y - r) * s, cx + (x + r) * s, cy + (y + r) * s), fill=fill)
    d.rectangle((cx - 0.45 * s, cy + 0.05 * s, cx + 0.45 * s, cy + 0.44 * s), fill=fill)


ICON_COL = {"aurinko": (255, 200, 80), "lumi": (190, 225, 255), "sade": (130, 180, 255), "pilvi": (200, 200, 205)}


def weather_page(day, label):
    pvm, code, tmax, tmin, rain = day
    img, d = canvas()
    text_c(d, 26, label, font(24), AMBER)
    name = wmo_icon(code)
    if name == "pilvi":
        cloud_icon(d, SIZE / 2, 98, 80, ICON_COL[name])
    else:
        ic = np.clip(_icon(name), 0, 1)
        sm = Image.fromarray((ic * 255).astype(np.uint8)).resize((120, 120), Image.LANCZOS)
        col = Image.new("RGB", sm.size, ICON_COL[name])
        img.paste(col, (60, 40), sm)
    text_c(d, 142, f"{tmax:+.0f}° / {tmin:+.0f}°", font(30), WHITE)
    if rain >= 0.1:
        text_c(d, 182, f"{rain:.1f} mm", font(20, False), DIM)
    return np.asarray(img)


def clock_pages(now):
    a, da = canvas()
    text_c(da, 70, now.strftime("%H:%M"), font(64), WHITE)
    text_c(da, 150, "kello", font(22, False), DIM)
    b, db = canvas()
    text_c(db, 62, PAIVAT[now.weekday()], font(26), AMBER)
    text_c(db, 100, str(now.day) + ".", font(54), WHITE)
    text_c(db, 162, KUUT[now.month - 1], font(22, False), DIM)
    return np.asarray(a), np.asarray(b)


def battery_ring(d, pct):
    box = (28, 28, SIZE - 29, SIZE - 29)
    d.arc(box, 0, 360, fill=(45, 35, 20), width=14)
    col = (90, 220, 120) if pct >= 50 else (240, 200, 60) if pct >= 20 else (240, 80, 60)
    if pct > 0:
        d.arc(box, -90, -90 + 3.6 * pct, fill=col, width=14)


def hhmm(iso):
    try:
        return dt.datetime.fromisoformat(iso).astimezone().strftime("%H:%M")
    except Exception:
        return "?"


def departure_pages(car):
    when = dt.datetime.fromisoformat(car["lahto"]["aika"])
    today = dt.date.today()
    if when.date() == today:
        paiva = "tänään"
    elif when.date() == today + dt.timedelta(days=1):
        paiva = "huomenna"
    else:
        paiva = PAIVAT[when.weekday()]
    a, da = canvas()
    text_c(da, 46, "lähtö", font(24), AMBER)
    text_c(da, 80, when.strftime("%H:%M"), font(50), WHITE)
    text_c(da, 140, paiva, font(22, False), DIM)
    if car["lahto"].get("ilmasto"):
        text_c(da, 172, car["lahto"]["ilmasto"], font(19, False), (255, 150, 90))
    b = car_pages(car)[0]          # oikealle akku-rengas
    return np.asarray(a), b


def car_pages(car):
    a, da = canvas()
    try:
        pct = float(car["akku"])
    except (TypeError, ValueError):
        pct = 0
    battery_ring(da, pct)
    text_c(da, 62, "akku", font(22, False), DIM)
    text_c(da, 88, f"{pct:.0f} %", font(50), WHITE)
    try:
        text_c(da, 152, f"{float(car['matka']):.0f} km", font(22, False), DIM)
    except (TypeError, ValueError):
        pass
    b, db = canvas()
    text_c(db, 50, "lataus", font(24), AMBER)
    if car["lataa"]:
        text_c(db, 100, "LATAA", font(40), (90, 220, 120))
        text_c(db, 152, "nyt", font(22, False), DIM)
    elif car["suunniteltu"] and car["alku"]:
        text_c(db, 92, hhmm(car["alku"]), font(40), WHITE)
        text_c(db, 140, "– " + hhmm(car["loppu"]), font(30), WHITE)
    elif car.get("status") == "charged":
        text_c(db, 100, "valmis", font(36), (90, 220, 120))
    elif car["kytketty"]:
        text_c(db, 100, "ei tarvetta", font(28), WHITE)
    else:
        text_c(db, 100, "ei johtoa", font(28), DIM)
    return np.asarray(a), np.asarray(b)


def is_alarm(text):
    return "herät" in text.lower()


def upcoming_reminders(hours=24):
    """Tulevat muistutukset vuorokauden sisällä aikajärjestyksessä: [(datetime, teksti)]."""
    try:
        items = json.loads(MUISTUTUS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    now = dt.datetime.now()
    out = []
    for i in items:
        try:
            when = dt.datetime.fromisoformat(i["aika"])
        except (KeyError, ValueError):
            continue
        if now - dt.timedelta(minutes=1) <= when <= now + dt.timedelta(hours=hours):
            out.append((when, str(i.get("teksti", ""))))
    return sorted(out)


def bell_icon(d, cx, cy, s, fill):
    d.pieslice((cx - s * 0.55, cy - s * 0.6, cx + s * 0.55, cy + s * 0.5), 180, 360, fill=fill)
    d.polygon([(cx - s * 0.55, cy - s * 0.06), (cx + s * 0.55, cy - s * 0.06), (cx + s * 0.75, cy + s * 0.4),
               (cx - s * 0.75, cy + s * 0.4)], fill=fill)
    d.ellipse((cx - s * 0.16, cy + s * 0.38, cx + s * 0.16, cy + s * 0.66), fill=fill)
    d.ellipse((cx - s * 0.1, cy - s * 0.78, cx + s * 0.1, cy - s * 0.56), fill=fill)


def alarm_icon(d, cx, cy, s, fill):
    for side in (-1, 1):                                   # kellot päällä
        bx = cx + side * s * 0.55
        d.pieslice((bx - s * 0.32, cy - s * 0.95, bx + s * 0.32, cy - s * 0.35), 180 if side < 0 else 270,
                   270 if side < 0 else 360, fill=fill)
        d.line((cx + side * s * 0.45, cy + s * 0.55, cx + side * s * 0.65, cy + s * 0.8), fill=fill, width=max(2, int(s * 0.1)))
    d.ellipse((cx - s * 0.62, cy - s * 0.62, cx + s * 0.62, cy + s * 0.62), outline=fill, width=max(3, int(s * 0.13)))
    d.line((cx, cy, cx, cy - s * 0.38), fill=fill, width=max(2, int(s * 0.1)))
    d.line((cx, cy, cx + s * 0.28, cy + s * 0.12), fill=fill, width=max(2, int(s * 0.1)))


def wrap_lines(d, text, f, max_lines=5):
    """Rivitys pyöreään näyttöön: keskirivit saavat olla leveämpiä kuin ylä- ja alarivit."""
    widths = [150, 185, 200, 185, 150][:max_lines]
    words, lines, cur = text.split(), [], ""
    for w in words:
        width = widths[min(len(lines), len(widths) - 1)]
        trial = (cur + " " + w).strip()
        if d.textlength(trial, font=f) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
            if len(lines) == max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    elif len(lines) == max_lines and " ".join(lines) != " ".join(words):
        lines[-1] = lines[-1].rstrip(".,") + "…"
    return lines


def day_word(when):
    today = dt.date.today()
    if when.date() == today:
        return "tänään"
    if when.date() == today + dt.timedelta(days=1):
        return "huomenna"
    return PAIVAT[when.weekday()]


def reminder_pages(when, text, more=0, now_saying=False):
    alarm = is_alarm(text)
    col = (255, 120, 80) if alarm else AMBER
    a, da = canvas()
    (alarm_icon if alarm else bell_icon)(da, SIZE / 2, 62, 34, col)
    text_c(da, 106, "herätys" if alarm else "muistutus", font(22), col)
    text_c(da, 134, when.strftime("%H:%M"), font(48), WHITE)
    text_c(da, 188, "NYT" if now_saying else day_word(when), font(20, not now_saying), col if now_saying else DIM)
    b, db = canvas()
    f = font(24, False)
    lines = wrap_lines(db, text, f) or ["–"]
    lh = 30
    y0 = SIZE / 2 - len(lines) * lh / 2 - (10 if more else 0)
    for k, line in enumerate(lines):
        text_c(db, y0 + k * lh, line, f, WHITE)
    if more:
        text_c(db, y0 + len(lines) * lh + 8, f"+{more} muuta", font(18, False), DIM)
    return np.asarray(a), np.asarray(b)


def read_saying():
    try:
        return json.loads(SANOO_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


# ---------------------------------------------------------------- pääsilmukka
def read_tila():
    try:
        return json.loads(TILA_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


class Pir:
    """Liike: PS Eye -kamera (kamera.py) ja/tai PIR GPIO17:ssä. rising() palauttaa True kun liike alkaa;
    kirjoittaa LIIKE_FILE:n."""
    def __init__(self):
        self.req = None
        self.cam = None
        try:
            import kamera
            self.cam = kamera.Camera()
            self.cam.start()
        except Exception as ex:
            print("kamera ei käytössä:", ex, flush=True)
        try:
            import gpiod
            from gpiod.line import Bias, Direction
            # alasveto: irrotettu/rikkinäinen tunnistin ei anna haamuliikkeitä
            self.req = gpiod.request_lines("/dev/gpiochip0", consumer="kouhia-pir",
                                           config={PIR_PIN: gpiod.LineSettings(direction=Direction.INPUT,
                                                                                bias=Bias.PULL_DOWN)})
        except Exception as ex:
            print("liiketunnistin ei käytössä:", ex, flush=True)
        self.last = False
        self.last_active = 0.0
        self.motion_secs = []           # sekunnit (int), joina liikettä on nähty
        self.present_written = 0.0

    def rising(self):
        v = bool(self.cam and self.cam.moving())
        if self.req:
            from gpiod.line import Value
            v = v or self.req.get_value(PIR_PIN) == Value.ACTIVE
        now = time.time()
        up = v and not self.last and now - self.last_active > PIR_QUIET   # saapuminen, ei L-tilan toistopulssi
        if v != self.last and os.environ.get("PIR_DEBUG"):
            print(time.strftime("%H:%M:%S"), "liike", "ylös" if v else "alas",
                  f"(kamera {self.cam.amount * 100:.1f} %)" if self.cam else "", flush=True)
        self.last = v
        if v:
            self.last_active = now
        if up:
            try:
                tmp = LIIKE_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps({"aika": time.time()}), encoding="utf-8")
                os.replace(tmp, LIIKE_FILE)
            except OSError:
                pass
        if v:
            sec = int(now)
            if not self.motion_secs or self.motion_secs[-1] != sec:
                self.motion_secs.append(sec)
        self.motion_secs = [x for x in self.motion_secs if now - x <= PAIKALLA_IKKUNA]
        ms = self.motion_secs
        # jos tunnistus toimii, paikalle jääneen pitää olla ihminen (ei koira tai kissa)
        human_ok = not (self.cam and self.cam.detector_ok) or self.cam.seen_within("ihminen", 60.0)
        if (human_ok and len(ms) >= PAIKALLA_SEK and ms[-1] - ms[0] >= PAIKALLA_KESTO
                and now - self.present_written > 5.0 and now - ms[-1] < 5.0):
            self.present_written = now
            try:
                tmp = PAIKALLA_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps({"aika": now}), encoding="utf-8")
                os.replace(tmp, PAIKALLA_FILE)
            except OSError:
                pass
        return up


class TeethThread(threading.Thread):
    """Hammas-LEDit 40 fps: puheen voimakkuus (keskeltä reunoille), miettiessä hidas syke, muuten pimeä."""
    def __init__(self):
        super().__init__(daemon=True)
        self.thinking = False
        self.listening = False
        self.alarm_until = 0.0   # yöllä liike: punainen vilkutus tähän asti
        self.teeth = None
        try:
            import hampaat
            self.teeth = hampaat.Teeth()
            self.n = self.teeth.n
            self.row = min(getattr(hampaat, "ROW", self.n), self.n)
        except Exception as ex:
            print("hammas-LEDit eivät käytössä:", ex, flush=True)
        self.speech, self.mtime = None, 0.0

    def run(self):
        if not self.teeth:
            return
        row = self.row
        mid = (row - 1) / 2
        dist = np.abs(np.arange(self.n) % row - mid) / max(mid, 1)  # joka rivissä 0 keskellä, 1 reunoilla
        level = 0.0
        last, last_t = None, 0.0
        while True:
            now = time.time()
            try:
                m = PUHE_FILE.stat().st_mtime
                if m != self.mtime:
                    self.mtime = m
                    self.speech = json.loads(PUHE_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            target, pulse = 0.0, 0.0
            sp = self.speech
            if sp:
                i = int((now - sp["alku"]) / sp["dt"])
                if 0 <= i < len(sp["env"]):
                    target = sp["env"][i]
            if target == 0.0 and self.thinking:
                pulse = 0.12 + 0.1 * math.sin(now * 3.0)
            level += (target - level) * (0.7 if target > level else 0.35)   # nopea nousu, pehmeä lasku
            b = np.clip(level * 1.8 - dist * 0.7, 0, 1)
            b = np.maximum(b, pulse * (1 - 0.5 * dist))
            frame = np.round(TEETH_COLOR[None, :] * b[:, None])
            if self.listening and target == 0.0 and level < 0.05:
                frame = np.round(np.tile(LISTEN_COLOR, (self.n, 1)))   # tasainen sininen: puhu nyt
            if now < self.alarm_until and target == 0.0:
                on = int(now * 6) % 2 == 0                               # 3 välähdystä sekunnissa
                frame = np.round(np.tile(ALARM_COLOR * on, (self.n, 1)))
            # Lähetetään vain kun kuva muuttuu (+ kerran 5 s välein varmuudeksi): jatkuva SPI-liikenne kuului kaiuttimesta surinana
            if last is None or not np.array_equal(frame, last) or now - last_t > 5.0:
                try:
                    self.teeth.show(frame)
                    last, last_t = frame, now
                except OSError:
                    pass
            time.sleep(0.025)


def is_night(h):
    a, b = NIGHT
    return a <= h < b if a < b else (h >= a or h < b)


def main():
    gc9a01.reset()
    disp = [gc9a01.Display(*LEFT_EYE), gc9a01.Display(*RIGHT_EYE)]   # disp[0] = vasen silmä
    for d in disp:
        d.init()
    eyes = Eyes()
    data = Data()
    pir = Pir()
    teeth = TeethThread()
    teeth.start()
    last_tila, quiet_since = None, time.time()
    next_info, info_i = time.time() + QUIET_BEFORE_INFO, 0
    info, info_until, info_a = None, 0.0, 0.0
    force_until, last_saying = 0.0, read_saying().get("aika")
    last = time.time()
    next_wake = time.time() + WAKE_EVERY
    fx, next_fx = saaefektit.Effects(), 0.0
    print("Silmät käynnissä.", flush=True)
    while True:
        now = time.time()
        dtime, last = now - last, now
        hour = dt.datetime.now().hour
        st = read_tila()
        tila = st.get("tila", "kuuntelee")
        if tila == "puhuu" and now - st.get("aika", now) > 90:
            tila = "kuuntelee"       # puhe jäänyt päälle (kaatunut?) -> lepo
        busy = tila in ("kuulee", "tunnistaa", "groq", "miettii", "puhuu")
        teeth.thinking = tila in ("groq", "miettii")   # "tunnistaa" = vasta tarkistetaan, sanottiinko nimi
        # sininen tasan niin kauan kuin kuuntele.py kuuntelee ilman nimeä ("asti"); vanha versio: 10 s
        asti = st.get("asti")
        alku = float(st.get("alku", 0))
        # "kuulee" = ääni alkoi: sininen palaa edelleen, jos se alkoi kuunteluaikana (puhe otetaan vastaan ilman nimeä)
        teeth.listening = ((tila == "hereilla" and (now < float(asti) if asti is not None else now - alku < LISTEN_S))
                           or (tila == "kuulee" and asti is not None and alku <= float(asti)))

        if tila != last_tila:
            if tila == "kuulee":
                eyes.set_state("liike")
            elif tila in ("groq", "miettii"):
                eyes.set_state("miettii")            # silmät pyörivät hulluna
            elif tila == "tunnistaa":
                pass                                 # nimeä ei ole vielä kuultu (voi olla TV): ei pyöritetä
            elif tila == "puhuu":
                eyes.set_state("puhe")
            elif tila == "virhe":
                eyes.set_state("vika")
            else:
                eyes.set_state("idle")
            last_tila = tila
            if busy:
                info_until = 0.0
            quiet_since = now
        moved = pir.rising()
        night = is_night(hour)
        try:
            if now - YOTESTI_FILE.stat().st_mtime < YOTESTI_S:
                night = True                        # testi: yösilmät heti näkyviin
        except OSError:
            pass
        if (eyes.menace > 0) != night:
            eyes.set_night(night)                   # yöllä pelottavat punaiset hehkusilmät
        if not busy and tila != "virhe" and eyes.state == "yo":
            eyes.set_state("idle")

        # silmät seuraavat kameran näkemää liikettä (KAMERA_PEILI: kamera katsoo samaan suuntaan kuin Kouhia)
        cam = pir.cam
        if cam and cam.moving():
            cx, cy = cam.pos
            eyes.follow((-cx if KAMERA_PEILI else cx) * FOLLOW_X, cy * FOLLOW_Y)
        if cam and (cam.seen_within("kissa", 2.0) or cam.seen_within("koira", 2.0)):
            eyes.suspicious(2.5)                     # eläin: epäluuloinen siristys

        # liike: silmät avautuvat ja katsovat (yöllä toinen silmä raottuu), tietoruutu väistyy
        if moved:
            print(time.strftime("%H:%M:%S"), "liike, silmät:", eyes.state, "kiireinen" if busy else "", flush=True)
        if moved and night and not busy:
            teeth.alarm_until = now + ALARM_S        # yöllä liike: hampaat vilkkuvat punaisena
        if moved and not busy:
            if eyes.state == "yo":
                eyes.peek_until, eyes.peek_eye = now + 2.5, random.randint(0, 1)
            elif eyes.state in ("idle", "liike"):
                eyes.set_state("liike")
                info_until = 0.0
                quiet_since = now

        # muistutus/herätys sanotaan juuri nyt: näytetään silmissä heti, myös puheen aikana ja yöllä
        saying = read_saying()
        if saying.get("aika") and saying.get("aika") != last_saying:
            last_saying = saying["aika"]
            if now - float(saying["aika"]) < REMIND_SHOW:
                try:
                    info = reminder_pages(dt.datetime.now(), saying.get("teksti", ""), now_saying=True)
                    force_until = float(saying["aika"]) + REMIND_SHOW
                    info_until = 0.0
                except Exception as ex:
                    print("muistutusruutu epäonnistui:", ex, flush=True)

        # tietoruutu hiljaisina hetkinä
        if (not busy and not night and now > next_info and now - quiet_since > QUIET_BEFORE_INFO
                and info_until < now and force_until < now):
            pages = []
            rems = upcoming_reminders()
            if rems:
                pages.append("muistutus")                  # muistutus tai herätys vuorokauden sisällä
            if data.weather and len(data.weather) >= 2:
                pages.append("saa")
            pages.append("kello")
            if data.car and data.car.get("kytketty"):     # auto-ruutu vain kun johto on kiinni
                pages.append("auto")
            if data.car and data.car.get("lahto") and \
                    dt.datetime.fromisoformat(data.car["lahto"]["aika"]) - dt.datetime.now() < dt.timedelta(hours=24):
                pages.append("lahto")                      # lähtö vuorokauden sisällä
            kind = pages[info_i % len(pages)]
            info_i += 1
            try:
                if kind == "saa":
                    info = (weather_page(data.weather[0], "tänään"),
                            weather_page(data.weather[1], PAIVAT[dt.date.fromisoformat(data.weather[1][0]).weekday()]))
                elif kind == "kello":
                    info = clock_pages(dt.datetime.now())
                elif kind == "lahto":
                    info = departure_pages(data.car)
                elif kind == "muistutus":
                    info = reminder_pages(rems[0][0], rems[0][1], more=len(rems) - 1)
                else:
                    info = car_pages(data.car)
                info_until = now + INFO_SHOW
            except Exception as ex:
                print("tietoruutu epäonnistui:", ex, flush=True)
            next_info = now + random.uniform(*INFO_EVERY)
        target_a = 1.0 if now < info_until or now < force_until else 0.0
        info_a += (target_a - info_a) * min(1.0, 6.0 * dtime)

        eyes.update(dtime)
        if now > next_fx:                    # sää silmiin (testi: /tmp/kouhia_saatesti.json {"lampo","sade","lumi"})
            next_fx = now + 10
            nw = data.now_weather
            try:
                nw = json.loads(SAATESTI_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            if nw:
                fx.set_weather(nw.get("lampo"), nw.get("sade", 0.0), nw.get("lumi", 0.0))
        fx.update(dtime)
        if info_a > 0.98 and info is not None:
            frames = list(info)
        else:
            f0 = eyes.render(0)
            # sama kuva kelpaa toiselle silmälle vain kun silmät ovat identtiset
            # (yösilmissä luomet ja valopisteet ovat peilikuvia, miettiessä silmät pyörivät eri suuntiin)
            same = (abs(eyes.lid[0] - eyes.lid[1]) < 1e-3 and not eyes.menace
                    and eyes.eye_off[0] == eyes.eye_off[1])
            f1 = f0 if same else eyes.render(1)
            frames = [fx.apply(f0, 0), fx.apply(f1, 1)]       # lumi-/vesisade ja pakkasen huurre
            if info_a > 0.02 and info is not None:
                frames = [(f * (1 - info_a) + p * info_a).astype(np.uint8) for f, p in zip(frames, info)]
        # Näyttöjen herätys: häiriö (johto, sähköpiikki) voi sekoittaa näytön niin, että se pimenee.
        # Alustuskomennot uudelleen muutaman minuutin välein; kuva ei välähdä, vain pieni tauko.
        if now > next_wake:
            next_wake = now + WAKE_EVERY
            for d in disp:
                try:
                    d.init()
                except OSError as ex:
                    print("näytön herätys epäonnistui:", ex, flush=True)
        for d, f in zip(disp, frames):
            d.show(f)
        sleep = 1.0 / FPS - (time.time() - now)
        if sleep > 0:
            time.sleep(sleep)


if __name__ == "__main__":
    main()
