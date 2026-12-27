r"""Kallon päivän juttu: välillä heittolistalta (heitot.txt), välillä tekoälyn keksimä.

Käyttö:  .venv\Scripts\python.exe juttu.py [ai|lista] [sää-teksti]
Ilman valintaa arpoo itse. Tulostaa jutun ja sanoo sen ääneen.
"""
import datetime
import json
import os
import random
import re
import sys
import threading
import wave
from pathlib import Path

import anthropic
from piper_tts import PiperVoice, SynthesisConfig

import asetukset

HERE = Path(__file__).parent


def _paikka():
    try:
        import muisti
        return muisti.sijainti()
    except Exception:
        return "kotona"

VOICE = HERE / "voices" / "fi_FI-harri-medium.onnx"
LIST = HERE / "heitot.txt"
GOOD = HERE / "hyvat_vitsit.txt"  # "Kouhia, muista se" tallentaa tänne
KEY_FILE = HERE / "avain.env"
OUT = HERE / "juttu.wav"

# Äänen korkeus: 1.0 = alkuperäinen, pienempi = matalampi (0.88 ≈ kaksi puolisävelaskelta alas).
PITCH = 0.88
LOUD = 2.2   # puheen kompressointi (1 = ei mitään, isompi = kovempi kuulokuva, tanh-pehmeäleikkuri)

MODEL = "claude-sonnet-5-5"

# Hinnat dollareina miljoonaa tokenia kohti (Sonnet 5.5) ja verkkohaku per haku. Päivitä, jos malli vaihtuu.
PRICE_IN, PRICE_OUT, PRICE_CACHE_READ, PRICE_CACHE_WRITE = 2.00, 10.00, 0.10, 4.00  # kirjoitus: tunnin välimuisti = 2x
PRICE_SEARCH = 0.01
COST_LOG = HERE / "kulutus.log"


def log_cost(what, responses):
    """Kirjaa yhden tekoälykutsun (tai kutsuketjun) tokenit ja arvioidun hinnan kulutus.log-tiedostoon."""
    import time
    if not isinstance(responses, (list, tuple)):
        responses = [responses]
    tin = tout = cread = cwrite = searches = 0
    for r in responses:
        u = getattr(r, "usage", None)
        if u is None:
            continue
        tin += getattr(u, "input_tokens", 0) or 0
        tout += getattr(u, "output_tokens", 0) or 0
        cread += getattr(u, "cache_read_input_tokens", 0) or 0
        cwrite += getattr(u, "cache_creation_input_tokens", 0) or 0
        stu = getattr(u, "server_tool_use", None)
        searches += (getattr(stu, "web_search_requests", 0) or 0) if stu else 0
    usd = (tin * PRICE_IN + tout * PRICE_OUT + cread * PRICE_CACHE_READ + cwrite * PRICE_CACHE_WRITE) / 1e6 \
        + searches * PRICE_SEARCH
    try:
        with open(COST_LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{what}\t{usd:.4f} $\tsisään {tin + cread + cwrite}"
                    f"\tulos {tout}\thakuja {searches}\n")
    except OSError:
        pass
    return usd

STYLES = [
    "tyhmä ja hölmö, lapsellisen yksinkertainen",
    "rajumpi ja röyhkeämpi, mutta ei ilkeä kenellekään oikealle ihmiselle",
    "todella kuiva, lähes ilmeetön toteamus",
    "absurdi, logiikka lähtee lapasesta",
    "valeviisaus: kuulostaa syvälliseltä mutta ei tarkoita mitään",
    "perinteinen vitsi kertomuksena, esim. 'Mies meni lääkäriin...' tai 'Savolainen, hämäläinen ja turkulainen...'",
    "vanha sananlasku väännettynä hölmöksi",
    "arkinen havainto, jonka jokainen tunnistaa",
    "oikea, järkevä elämänviisaus, jossa on pieni pilke silmäkulmassa",
]
# Harvoin: Kouhia puhuu itsestään.
SELF_STYLE = ("Kouhia irvailee omalle elämälleen (pelkkä pää ilman kroppaa, ei käsiä eikä jalkoja, muovia ja johtoja, samassa paikassa "
              "seisominen, näkee kaiken mitä ympärillä tehdään)")
SELF_SHARE = 0.10

TOPICS = [
    "keittiö ja ruoanlaitto", "kahvi", "jääkaappi ja yölliset jääkaappiretket", "naapuri", "sauna", "mökki",
    "kalastus", "metsästys", "sienestys ja marjastus", "autot ja korjaamo", "traktorit ja maatila",
    "kauppareissu", "työpaikka ja työkaverit", "työstä valittaminen","maanantait", "lääkärissä käynti", "verottaja ja Kela",
    "posti ja paketit", "tekniikka ja tekoäly", "kännykät ja sovellukset", "robotit", "jääkiekko", "hiihto",
    "mopot ja moottorikelkat", "avaruus ja ufot", "historia", "eläimet", "kissat ja koirat", "hyttyset",
    "lomamatkat ja Kanariansaaret", "remontti ja rautakauppa", "terveysvillitykset ja kuntosali",
    "sukujuhlat ja serkut", "TV-ohjelmat", "musiikki ja karaoke", "rahat ja säästäminen", "nuoriso ja nykymaailma",
    "filosofia ja elämän tarkoitus", "kaupunkilaiset maalla", "vanhat hyvät ajat",
]

SEASONS = {12: "talvi", 1: "talvi", 2: "talvi", 3: "kevät", 4: "kevät", 5: "kevät",
           6: "kesä", 7: "kesä", 8: "kesä", 9: "syksy", 10: "syksy", 11: "syksy"}


def load_key():
    if os.environ.get("ANTHROPIC_API_KEY"):
        return
    for line in KEY_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("ANTHROPIC_API_KEY="):
            os.environ["ANTHROPIC_API_KEY"] = line.split("=", 1)[1].strip()


def quote_entries():
    """Heittolista muodossa {sitaatti: selitys}. Selityksen voi kirjoittaa samalle riville
    risuaidan perään ("Sitaatti # selitys") tai #-riville heti sitaatin alle. Muut #-rivit ohitetaan."""
    entries, last = {}, None
    lines = LIST.read_text(encoding="utf-8").splitlines()
    if GOOD.exists():  # Kouhian itse muistamat hyvät vitsit
        lines += [""] + GOOD.read_text(encoding="utf-8").splitlines()
    for line in lines:
        line = line.strip()
        if not line:
            last = None
        elif line.startswith("#"):
            if last:  # selitys edellisen rivin sitaatille
                entries[last] = (entries[last] + " " + line.lstrip("# ")).strip()
        else:
            quote, _, note = line.partition("#")
            last = quote.strip()
            if last:
                entries.setdefault(last, "")
                if note.strip():
                    entries[last] = (entries[last] + " " + note.strip()).strip()
    return entries


def quotes():
    return list(quote_entries())


# Heittojen kierrätys: kuinka monta pistettä kullakin heitolla on. Tarjoaminen tekoälylle = 1 piste,
# ääneen sanominen = SANOTTU_PISTEET lisää. Valitaan aina ne, joilla on vähiten pisteitä, joten
# jo sanottu heitto palaa vasta, kun muut on tarjottu moneen kertaan.
KIERTO = HERE / "heitot_tila.json"  # vain Pi:llä
SANOTTU_PISTEET = 3
_kierto_lukko = threading.Lock()


def _avain(text):
    """Heitto vertailumuodossa: pienet kirjaimet, ei välimerkkejä."""
    return " ".join(re.findall(r"\w+", text.lower()))


def _lue_kierto():
    try:
        d = json.loads(KIERTO.read_text(encoding="utf-8"))
        return {k: int(v) for k, v in d.items()}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def _tallenna_kierto(pisteet):
    try:
        tmp = KIERTO.with_suffix(".tmp")
        tmp.write_text(json.dumps(pisteet, ensure_ascii=False, indent=0), encoding="utf-8")
        os.replace(tmp, KIERTO)
    except OSError as e:
        print(f"  heittojen kierto ei tallentunut: {e}")


def quote_lines(n):
    """n vähiten käytettyä sitaattia (tasatilanteessa arvotaan) tekoälylle, selityksineen."""
    e = quote_entries()
    with _kierto_lukko:
        vanhat = _lue_kierto()
        avaimet = {}
        for q in e:  # sama heitto kahdesti listalla = yksi, selityksellinen voittaa
            if _avain(q) not in avaimet or e[q]:
                avaimet[_avain(q)] = q
        pohja = min((vanhat[a] for a in avaimet if a in vanhat), default=0)  # uusi heitto aloittaa kärjestä
        pisteet = {a: vanhat.get(a, pohja) for a in avaimet}
        valitut = sorted(avaimet, key=lambda a: (pisteet[a], random.random()))[:n]
        for a in valitut:
            pisteet[a] += 1
        _tallenna_kierto(pisteet)
    return "\n".join(f"{q}  (merkitys: {e[q]})" if e[q] else q for q in (avaimet[a] for a in valitut))


def merkitse_sanotut(text):
    """Antaa lisäpisteet listan heitoille, jotka Kouhia sanoi (vähintään kaksi sanaa, sanasta sanaan)."""
    puhe = f" {_avain(text)} "
    with _kierto_lukko:
        pisteet = _lue_kierto()
        sanotut = [a for a in pisteet if " " in a and f" {a} " in puhe]
        for a in sanotut:
            pisteet[a] += SANOTTU_PISTEET
        if sanotut:
            _tallenna_kierto(pisteet)
    return sanotut


def from_list():
    return random.choice(quotes())


CITY = asetukset.KAUPUNKI

WMO = {0: "selkeää", 1: "enimmäkseen selkeää", 2: "puolipilvistä", 3: "pilvistä", 45: "sumua", 48: "huurtavaa sumua",
       51: "heikkoa tihkua", 53: "tihkusadetta", 55: "kovaa tihkua", 56: "jäätävää tihkua", 57: "jäätävää tihkua",
       61: "heikkoa sadetta", 63: "sadetta", 65: "rankkasadetta", 66: "jäätävää sadetta", 67: "jäätävää sadetta",
       71: "heikkoa lumisadetta", 73: "lumisadetta", 75: "sakeaa lumisadetta", 77: "lumijyväsiä",
       80: "sadekuuroja", 81: "sadekuuroja", 82: "rankkoja sadekuuroja", 85: "lumikuuroja", 86: "sakeita lumikuuroja",
       95: "ukkosta", 96: "ukkosta ja raekuuroja", 99: "ukkosta ja raekuuroja"}


def weather_text(city=CITY):
    """Sää Open-Meteosta suomeksi, esim. 'Helsinki: nyt -3 astetta, lumisadetta, tuulta 4 m/s, päivän ylin -1, alin -6'."""
    import json
    import urllib.parse
    import urllib.request

    def get(url):
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.load(r)

    g = get("https://geocoding-api.open-meteo.com/v1/search?count=1&language=fi&name=" + urllib.parse.quote(city))
    place = g["results"][0]
    w = get(
        "https://api.open-meteo.com/v1/forecast?latitude={}&longitude={}"
        "&current=temperature_2m,weather_code,wind_speed_10m&daily=temperature_2m_max,temperature_2m_min"
        "&wind_speed_unit=ms&timezone=auto&forecast_days=1".format(place["latitude"], place["longitude"])
    )
    c, d = w["current"], w["daily"]
    return "{}: nyt {:.0f} astetta, {}, tuulta {:.0f} m/s, päivän ylin {:.0f} ja alin {:.0f} astetta".format(
        place["name"], c["temperature_2m"], WMO.get(c["weather_code"], "sää tuntematon"), c["wind_speed_10m"],
        d["temperature_2m_max"][0], d["temperature_2m_min"][0])


def forecast_text(city=CITY, days=7):
    """Päiväkohtainen ennuste Open-Meteosta (Kouhian sää-työkalu). Palauttaa rivin per päivä."""
    import json
    import urllib.parse
    import urllib.request

    def get(url):
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.load(r)

    g = get("https://geocoding-api.open-meteo.com/v1/search?count=1&language=fi&countryCode=FI&name="
            + urllib.parse.quote(city or CITY))
    if not g.get("results"):
        return f"Paikkaa {city} ei löytynyt."
    place = g["results"][0]
    days = max(1, min(int(days or 7), 14))
    w = get(
        "https://api.open-meteo.com/v1/forecast?latitude={}&longitude={}"
        "&current=temperature_2m,weather_code,wind_speed_10m"
        "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,wind_speed_10m_max"
        "&wind_speed_unit=ms&timezone=auto&forecast_days={}".format(place["latitude"], place["longitude"], days))
    c, d = w["current"], w["daily"]
    lines = ["{} nyt: {:.0f} astetta, {}, tuulta {:.0f} m/s".format(
        place["name"], c["temperature_2m"], WMO.get(c["weather_code"], "?"), c["wind_speed_10m"])]
    for i, day in enumerate(d["time"]):
        lines.append("{}: {}, ylin {:.0f}, alin {:.0f} astetta, sadetta {:.1f} mm, tuuli enintään {:.0f} m/s".format(
            day, WMO.get(d["weather_code"][i], "?"), d["temperature_2m_max"][i], d["temperature_2m_min"][i],
            d["precipitation_sum"][i] or 0, d["wind_speed_10m_max"][i]))
    return "\n".join(lines)


def morning_from_ai(weather):
    """Aamutervehdys: sää lyhyesti + päivän juttu."""
    return from_ai(weather, task=(
        "Pidä aamutervehdys: tervehdi, kerro sää lyhyesti ja selkeästi oikeilla luvuilla "
        "(lämpötila nyt, millainen sää, päivän ylin ja alin) ja nurise säästä, sillä sää ei ole sinusta koskaan hyvä: "
        "helteellä liian kuuma, pakkasella liian kylmä. Heitä perään päivän juttu. "
        "Yhteensä 3-5 lyhyttä lausetta. Kirjoita luvut sanoina, esim. 'kolme astetta pakkasta'."))


# Sanat, jotka eivät kerro pyynnön aihetta ("kerro joku hauska vitsi" = ei aihetta).
YLEISSANAT = {"kouhia", "kerro", "kerrotko", "kerropa", "kerroppa", "sano", "keksi", "voisitko", "voitko", "osaatko",
              "mulle", "minulle", "meille", "nyt", "joku", "jokin", "yksi", "yks", "uusi", "toinen", "vielä", "taas",
              "hauska", "hyvä", "huono", "tyhmä", "lyhyt", "vitsi", "vitsin", "juttu", "jutun", "viisaus", "viisauden",
              "päivän", "pliis", "kiitos", "no", "niin", "ja", "se", "sitten", "vähän", "jotain", "hassu", "kunnon"}


def request_topic(request):
    """Palauttaa pyynnön aiheen tai None, jos pyyntö on pelkkä 'kerro vitsi'."""
    words = [w for w in re.findall(r"[a-zåäö0-9-]+", (request or "").lower()) if w not in YLEISSANAT]
    return request.strip() if words else None


def from_ai(weather=None, task="Kerro yksi päivän juttu.", request=None):
    """request: kuulijan oma pyyntö, esim. 'kerro putkimiesvitsi'. Jos siinä on aihe, juttu on siitä."""
    load_key()
    client = anthropic.Anthropic()
    now = datetime.datetime.now()
    topic = request_topic(request)
    self_mode = not topic and random.random() < SELF_SHARE
    style = SELF_STYLE if self_mode else random.choice(STYLES)
    about_self = ("" if self_mode else
                  "Juttu kertoo muista ihmisistä ja asioista, EI sinusta itsestäsi: älä mainitse itseäsi, päätäsi, "
                  "silmiä, sijaintiasi tai omaa elämääsi. ")
    examples = quote_lines(15)
    system = (
        "Olet Kouhia, puhuva robotin pää suomalaisessa kodissa (nyt " + _paikka() + ") ja heität päivän juttuja. Sinulla on kaksi pyöreää näyttösilmää ja liiketunnistin. Olet oma hahmosi, et mikään tunnettu piirroshahmo. "
        "Huumorisi on kuivaa, absurdia suomalaista sketsihuumoria. "
        "Olet perisuomalainen jurnuttaja, joka nurisee välillä jostain, mutta eri asiasta joka kerta. "
        "Kerrot enimmäkseen yleisiä vitsejä, juttuja ja viisauksia, et puhu itsestäsi. "
        "Useimmiten keksi oma juttu, mutta jos jokin esimerkkisitaateista sopii aiheeseen, saat sanoa sen sellaisenaan.\n\n"
        "Vastaa VAIN itse jutulla: 1-3 lyhyttä lausetta puhekielistä suomea, ilman lainausmerkkejä, "
        "emojeita, selityksiä tai otsikoita. Teksti luetaan ääneen puhesyntetisaattorilla."
    )
    context = [f"Tänään on {now.strftime('%d.%m.')}, vuodenaika {SEASONS[now.month]}, kello {now.strftime('%H:%M')}."]
    if topic:
        topic_line = (f"Kuulija pyysi: \"{topic}\". Tee juttu juuri siitä aiheesta ja niistä ihmisistä tai asioista, "
                      "joita pyynnössä mainitaan. ÄLÄ mainitse kellonaikaa, päivämäärää tai vuodenaikaa.")
    elif weather:
        context.append(f"Sää nyt: {weather}.")
        topic_line = ""
    elif random.random() < 0.10:  # vain harvoin aika ja päivä mukaan
        topic_line = "Saat halutessasi viitata päivään, vuodenaikaan tai kellonaikaan."
    else:
        topic_line = (f"Tämän kerran aihe: {random.choice(TOPICS)}. "
                      "ÄLÄ mainitse kellonaikaa, päivämäärää, vuodenaikaa, pimeyttä tai säätä.")
    prompt = (
        "\n".join(context)
        + (f"\n{topic_line}" if topic_line else "")
        + f"\n\nTämän kerran tyyli: {style}. {about_self}\n\n"
        + "Esimerkkejä talon asukkaan suosikkisitaateista, tyylimalliksi:\n"
        + examples
        + "\n\n" + task
    )
    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low"},
        system=system,
        messages=[{"role": "user", "content": prompt}],
    )
    log_cost("vitsi", response)
    if response.stop_reason == "refusal":
        return None
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    return text or None


_VOICE = None


def _voice():
    """Ääni ladataan vain kerran (lataus vie Pi:llä ison osan puheen aloitusajasta)."""
    global _VOICE
    if _VOICE is None:
        _VOICE = PiperVoice.load(str(VOICE))
    return _VOICE


def play_start(path):
    """Aloittaa wav-tiedoston soiton ja palauttaa prosessin (Pi), tai soittaa loppuun ja palauttaa None (PC)."""
    if sys.platform == "win32":
        import winsound
        winsound.PlaySound(str(path), winsound.SND_FILENAME)
        return None
    import subprocess
    _ensure_volume()
    _announce(path)
    return subprocess.Popen(["aplay", "-q", "-D", "plughw:CARD=Headphones", str(path)])


_vol_checked = 0.0
VOL_FILE = HERE / "aanenvoimakkuus.txt"   # puheella säädetty taso, säilyy uudelleenkäynnistyksessä
VOL_TASOT = [-2000, -1500, -1000, -500, 0]   # sadasosadesibelejä; 0 = täysi (yli menevä säröytyisi)


def volume():
    """Äänenvoimakkuuden taso 0..4 (4 = täysi, oletus)."""
    try:
        return min(max(int(VOL_FILE.read_text().strip()), 0), len(VOL_TASOT) - 1)
    except (OSError, ValueError):
        return len(VOL_TASOT) - 1


def change_volume(step):
    """Muuttaa tasoa. Palauttaa False, jos oltiin jo ääripäässä."""
    global _vol_checked
    old = volume()
    new = min(max(old + step, 0), len(VOL_TASOT) - 1)
    if new == old:
        return False
    VOL_FILE.write_text(str(new))
    _vol_checked = 0.0   # voimaan heti seuraavassa puheessa
    return True


def _ensure_volume():
    """Pin kuulokelähtö valitulle tasolle (jokin palauttaa sen käynnistyksessä -20 dB:iin). Tarkistus enintään minuutin välein."""
    global _vol_checked
    import subprocess
    import time
    if time.time() - _vol_checked < 60:
        return
    _vol_checked = time.time()
    try:
        subprocess.run(["amixer", "-q", "-c", "Headphones", "cset", "numid=1", "--", str(VOL_TASOT[volume()])], timeout=5, check=False)
    except Exception as e:
        print("  äänenvoimakkuutta ei saatu asetettua:", e)


PUHE_FILE = Path("/tmp/kouhia_puhe.json")   # silmäpalvelu lukee tästä hampaiden tahdin


LAST_PLAY = (0.0, 0.0)   # (alku, loppu): viimeksi soitettu oma puhe


def _announce(path, frame=0.025, latency=0.08):
    """Kirjoittaa soitettavan puheen voimakkuuskäyrän (0..1, 25 ms välein) hammas-LEDeille."""
    try:
        import json
        import time
        import numpy as np
        with wave.open(str(path), "rb") as wf:
            rate = wf.getframerate()
            x = np.frombuffer(wf.readframes(wf.getnframes()), np.int16).astype(np.float32) / 32768
        hop = max(1, int(rate * frame))
        n = len(x) // hop
        env = np.sqrt((x[:n * hop].reshape(n, hop) ** 2).mean(1)) if n else np.zeros(0)
        env = np.clip(env / 0.35, 0, 1)
        global LAST_PLAY
        LAST_PLAY = (time.time() + latency, time.time() + latency + len(x) / rate)   # oman puheen aika (kaikusuoja)
        tmp = PUHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"alku": time.time() + latency, "dt": frame,
                                   "env": [round(float(v), 3) for v in env]}), encoding="utf-8")
        tmp.replace(PUHE_FILE)
    except Exception as e:
        print("  hammastahti ei onnistunut:", e)


def synth(text, out):
    """Tekee puheen wav-tiedostoon, PITCH-kertoimella madallettuna.

    Puhe tehdään PITCH-kertaa nopeammaksi ja tallennetaan PITCH-kertaa
    pienemmällä näytetaajuudella: ääni madaltuu, mutta tahti pysyy ennallaan.
    """
    voice = _voice()
    cfg = SynthesisConfig(length_scale=voice.config.length_scale * PITCH)
    with wave.open(str(out), "wb") as wf:
        wf.setframerate(round(voice.config.sample_rate * PITCH))
        wf.setsampwidth(2)
        wf.setnchannels(1)
        voice.synthesize_wav(text, wf, syn_config=cfg, set_wav_format=False)
    _louder(out)


def _louder(path):
    """Nostaa puheen keskimääräistä voimakkuutta: normalisointi + pehmeä tanh-kompressointi."""
    if LOUD <= 1:
        return
    import numpy as np
    with wave.open(str(path), "rb") as wf:
        params = wf.getparams()
        x = np.frombuffer(wf.readframes(wf.getnframes()), np.int16).astype(np.float32) / 32768
    peak = float(np.abs(x).max()) if len(x) else 0.0
    if peak < 1e-4:
        return
    y = np.tanh(LOUD * x / peak) / np.tanh(LOUD) * 0.97
    with wave.open(str(path), "wb") as wf:
        wf.setparams(params)
        wf.writeframes((y * 32767).astype(np.int16).tobytes())


def speak(text, out=OUT):
    synth(text, out)
    if sys.platform == "win32":
        import winsound
        winsound.PlaySound(str(out), winsound.SND_FILENAME)
    else:
        _ensure_volume()
        _announce(out)
        os.system(f"aplay -q -D plughw:CARD=Headphones {out}")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else random.choice(["ai", "ai", "lista"])
    weather = sys.argv[2] if len(sys.argv) > 2 else None
    text = None
    if mode == "aamu":
        try:
            weather = weather_text()
            print("# " + weather)
            text = morning_from_ai(weather)
        except Exception as e:  # ei säätä tai tekoälyä: tervehdys + listalta
            print(f"# aamu ei onnistunut ({e}), otetaan listalta")
            text = "Huomenta. " + from_list()
    if mode == "ai":
        try:
            text = from_ai(weather)
        except anthropic.AuthenticationError:
            print("# avain ei kelpaa, otetaan listalta")
        except anthropic.APIConnectionError:
            print("# ei nettiyhteyttä, otetaan listalta")
        except anthropic.APIStatusError as e:
            print(f"# tekoälyvirhe {e.status_code}: {e.message}, otetaan listalta")
    if not text:
        text = from_list()
    print(text)
    speak(text)


if __name__ == "__main__":
    main()
