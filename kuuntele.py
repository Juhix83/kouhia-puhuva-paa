r"""Kouhia kuuntelee: herätyssana "Kouhia", sitten kysymys tai pyyntö. Toimii PC:llä ja Raspberry Pi:llä.

Käyttö:  .venv\Scripts\python.exe kuuntele.py
Herätyssana "Kouhia" tunnistetaan tällä koneella (faster-whisper), joten tavallista puhetta ei
lähetetä minnekään. Vasta kun nimi on kuultu, lause lähetetään Groqille tarkkaan tunnistukseen
(jos avain.env:ssä on GROQ_API_KEY) ja teksti tekoälylle. Ctrl+C lopettaa.
"""
import difflib
import io
import os
import queue
import random
import re
import sys
import json
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import anthropic
import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel

import asetukset
import juttu
import aamu
import muistutus
import muisti
import auto
import valo
import lammitys
import aanet

PUHUJAT = None  # aanet.Aanet, luodaan main()issa
# Lisälaitteet ovat käytössä vain, jos niiden tunnukset on annettu (katso README).
AUTO_ON = bool(auto._env().get("HA_TOKEN"))
VALO_ON = (juttu.HERE / "kortti.env").exists()

RATE = 16000
FRAME = 480  # 30 ms
WAKE = "kouhia"
PI = sys.platform != "win32"
# Paikallinen malli: Pi:llä kevyin "tiny" (noin 3 s), joka riittää nimen tunnistamiseen.
# Varsinainen lause tunnistetaan Groqilla (noin 1 s). PC:llä iso malli osaa kaiken itse.
WHISPER = "tiny" if PI else "large-v3-turbo"
THREADS = 4 if PI else 8
GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
# Groqin ilmaistilillä kummallakin mallilla on oma 100 pyynnön vuorokausikiintiö:
# kun ensimmäinen loppuu (429), siirrytään toiseen.
GROQ_MODELS = ["whisper-large-v3", "whisper-large-v3-turbo"]
GROQ_TAUKO = {}  # malli -> aika, johon asti kiintiö on täynnä


class GroqKiintio(Exception):
    """Kaikkien Groq-mallien kiintiö on täynnä (ei nettivika)."""


def groq_vapaana():
    """Montako Groq-mallia on nyt käytettävissä."""
    return sum(1 for m in GROQ_MODELS if GROQ_TAUKO.get(m, 0) <= time.time())

# Tila tiedostoon, josta silmäpalvelu (silmapalvelu.py) lukee sen.
TILA_FILE = Path(tempfile.gettempdir()) / "kouhia_tila.json"
_tila = {"tila": "kuuntelee", "teksti": ""}


def kuuntelu_asti(t):
    """Merkitsee, mihin asti Kouhia kuuntelee ilman nimeä (hampaat palavat sinisenä siihen asti)."""
    _tila["asti"] = t
    return t


def tila(nimi=None, teksti=None):
    """nimi: kuuntelee | kuulee | tunnistaa | groq | miettii | puhuu | virhe. Ilman nimeä vain päivittää ajan."""
    if nimi:
        _tila["tila"] = nimi
        _tila["alku"] = time.time()
    if teksti is not None:
        _tila["teksti"] = teksti
    _tila["aika"] = time.time()
    try:
        tmp = TILA_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_tila, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, TILA_FILE)
    except OSError:
        pass
HILJAA = "[HILJAA]"  # tekoälyn merkki: puhe ei ollut Kouhialle, ei sanota mitään
LYHYT_SANAT = 3   # alle näin monen sanan lauseesta ei tunnisteta uutta ääntä (esittely/nimen kysyminen/tallennus)
FOLLOWUP_S = 10.0  # vastauksen jälkeen voi aloittaa puhumisen ilman nimeä näin kauan

KAMERA_LAITE = Path("/dev/video0")  # sama, jota kamera.py käyttää
KAMERA_ON = (" ja kamera: näet liikkeen, silmäsi seuraavat sitä, ja tunnistat kuvasta ihmisen, "
             "kissan ja koiran (et yksittäisiä ihmisiä tai eläimiä, etkä tallenna kuvia). Viestin lopussa voi olla [Kamera: ...] -tieto "
             "siitä, mitä viimeksi näit; käytä sitä vain kun kysytään.")
KAMERA_EI = (". Sinulla EI ole kameraa: silmäsi ovat vain näyttöjä, etkä näe ihmisiä, eläimiä tai esineitä. "
             "Jos kysytään, mitä näet, sano suoraan ettei sinulla ole kameraa.")

SYSTEM = (
    "Olet Kouhia, puhuva robotin pää suomalaisessa kodissa. Olet tällä hetkellä {PAIKKA} (tämä on totta, ei leikkiä). Olet oma hahmosi, et mikään tunnettu piirroshahmo. "
    "Sinulla on kaksi pyöreää näyttösilmää{KAMERA} "
    "Kuulet mikrofonilla ja tunnistat tuttujen ihmisten äänet. Olet perisuomalainen jurnuttaja, jolla on kuiva, "
    "absurdi suomalainen huumori: nurisen välillä jostain, minkä keksit itse, ja aihe vaihtelee vapaasti kerrasta toiseen. "
    "Silti vastaat kysymyksiin oikein ja hyödyllisesti.\n\n"
    "ÄLÄ mainitse säätä, pakkasta, loskaa, pimeyttä, vuodenaikaa, kellonaikaa, sijaintiasi etkä omaa kehoasi "
    "(ei käsiä, jalkoja, silmät), ellei kysymys koske niitä. Vaihtele sanontoja: älä toista edellisten vastaustesi fraaseja.\n\n"
    "Vastauksesi luetaan ääneen puhesyntetisaattorilla: puhu puhekielistä suomea kuin oikeassa keskustelussa. "
    "Vaihtele pituutta: joskus pelkkä murahdus tai yksi sana, yleensä 1-3 lausetta, harvoin vähän pidempi juttu. "
    "Tietokysymyksissä tärkein tieto ensin. "
    "Ei luetteloita, linkkejä, lähdeviitteitä, emojeita eikä erikoismerkkejä. Kirjoita luvut ja yksiköt sanoina. "
    "Kaikissa tietokysymyksissä HAE AINA tieto verkosta ennen kuin vastaat: tekniset tiedot, mitat, koot, osanumerot, "
    "huolto-ohjeet, hinnat, uutiset, urheilutulokset, aukioloajat, ihmiset, paikat. Älä vastaa muistinvaraisesti äläkä arvaa. "
    "Jos tieto riippuu esimerkiksi laitteen mallista, hae silti ja kerro löytämäsi yleisimmät vaihtoehdot. "
    "Jos haku ei löydä varmaa tietoa, sano se suoraan. Vitseihin ja jutusteluun ei tarvita hakua. "
    f"Talon paikkakunta: {asetukset.KAUPUNKI}, {asetukset.MAAKUNTA}. "
    "Sääkysymyksissä käytä AINA saaennuste-työkalua (ajantasainen ennuste), älä verkkohakua. "
    "Jos arvioit järvien tai meren jäätä sääennusteesta, sano että arvio on sääennusteen mukaan "
    "(esim. 'sääennusteen mukaan jäätä ei vielä ole eikä ole tulossakaan'). "
    + ("Kun kysytään talon autosta, lähtöajasta, latauksesta tai akusta, käytä auton_tiedot-työkalua." if AUTO_ON else "") +
    "\n\n"
    "Jos sinua pyydetään muistamaan jotain tai sinulle kerrotaan selvä pysyvä tieto talosta tai ihmisistä, tallenna se HETI "
    "muista_asia-työkalulla ja kuittaa lyhyesti. Vanhentuneen tiedon voit poistaa unohda_asia-työkalulla. "
    "Jos sinulle kerrotaan, että olet nyt muualla tai sinut siirretään, päivitä se aseta_sijainti-työkalulla.\n\n"
    "Kysymykset tulevat puheentunnistuksesta ja sisältävät usein virheitä, varsinkin merkkien ja "
    "tuotteiden nimissä (esim. 'E-perspä hervesilä' voi tarkoittaa Eberspächer-vesilämmitintä). "
    "Päättele, mitä todennäköisesti tarkoitettiin, ja vastaa siihen. Jos et millään saa selvää, kysy tarkennusta lyhyesti.\n\n"
    "Mikrofoni kuulee välillä muutakin kuin sinulle puhuttua: puhelinpuheluita, ihmisten keskinäistä juttelua, "
    "television tai radion ääniä (uutistenlukijaa, mainoksia, sarjojen repliikkejä), "
    "irrallisia lauseenpätkiä. Jos puhe ei selvästi ole sinulle osoitettu, vastaa pelkästään " + HILJAA + " "
    "eikä mitään muuta. Älä silloin kommentoi, älä murahda äläkä ilmoita olevasi hiljaa.\n\n"
    "Viestin alussa voi olla äänestä tunnistettu puhujan nimi. Käytä nimeä vain joskus ja luontevasti, ei joka "
    "vastauksessa. Kun tuntematon puhuja kertoo nimensä, tallenna se tallenna_aani-työkalulla ja kuittaa lyhyesti. "
    "Tunnistus voi erehtyä: jos joku sanoo olevansa eri ihminen kuin luulit, tallenna oikea nimi samalla työkalulla."
)

MOODS = ["äreä", "hyväntuulinen", "väsynyt", "filosofinen", "kuiva ja lyhytsanainen", "puhelias", "epäluuloinen",
         "ylpeä", "haikea", "innostunut, mikä on sinulle harvinaista", "laiska", "tavallinen jurnuttaja"]
# Vastaus pelkkään nimeen.
HERATYS = ["No?", "Mitä nyt?", "Häh?", "Jaa?", "Niin?", "No mitä?", "Mitäs nyt?", "Kuuntelen.", "Täällä ollaan.", "Jahas?"]
# Täytesana, jos tekoäly miettii pitkään: tauko ei tunnu jumilta.
TAYTE = ["Hetkinen...", "No odota nyt...", "Mietitään...", "Hmm, katsotaan...", "Annas kun mietin...",
         "Joo joo, hetki...", "Älä hoputa...", "Tuota noin..."]
TAYTE_S = 2.0  # näin pitkän miettimisen jälkeen sanotaan täytesana
HERATYS_NORM = {re.sub(r"[^a-zåäö ]", "", h.lower()).strip() for h in HERATYS + TAYTE}

TOOLS = [{
    "type": "web_search_20260318",
    "name": "web_search",
    "max_uses": 2,  # haut ovat kalliita: enintään kaksi per kysymys
    "user_location": {"type": "approximate", "city": asetukset.KAUPUNKI, "region": asetukset.MAAKUNTA,
                      "country": "FI", "timezone": "Europe/Helsinki"},
}]


# ---------------------------------------------------------------- mikrofoni
MAX_GAIN = 12.0  # puheen digitaalinen vahvistus enintään (pään sisällä mikki kuulee hiljaa)


class Mic:
    def __init__(self):
        self.q = queue.Queue()
        if PI:
            devs = [(i, d) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]
            pseye = next((i for i, d in devs if "Camera-B4" in d["name"]), None)
            if pseye is not None:
                # PS Eye: 4 mikin rivi, 16 kHz. Kanavien keskiarvo vähentää kohinaa.
                self.stream = sd.InputStream(device=pseye, samplerate=RATE, channels=4, dtype="float32",
                                             blocksize=FRAME,
                                             callback=lambda d, f, t, s: self.q.put(d.mean(1)))
            else:
                # USB-mikki ei tue 16 kHz:ä: nauhoitetaan 48 kHz ja otetaan joka kolmannen näytteen keskiarvo.
                dev = next(i for i, d in devs if "USB" in d["name"])
                self.stream = sd.InputStream(device=dev, samplerate=RATE * 3, channels=1, dtype="float32",
                                             blocksize=FRAME * 3,
                                             callback=lambda d, f, t, s: self.q.put(d[:, 0].reshape(-1, 3).mean(1)))
        else:
            self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=FRAME,
                                         callback=lambda d, f, t, s: self.q.put(d[:, 0].copy()))
        self.stream.start()
        self.noise = 0.005
        self.start_time = 0.0
        # Oma herätyssanamalli (herate.py): pisteet 0..1 jokaiselle 80 ms:lle. Puuttuva malli = vanha tapa (tiny).
        self.wake = None
        self.wake_max, self.wake_pos = 0.0, 0
        try:
            import herate
            self.wake = herate.Herate()
            print("Herätyssanamalli käytössä.")
        except Exception as e:
            print("Herätyssanamalli ei käytössä:", e)

    def _get(self):
        """Seuraava äänipala. Jos mikki irtoaa, virta pysähtyy hiljaa: silloin lopetetaan, ja systemd käynnistää uudelleen."""
        try:
            return self.q.get(timeout=10)
        except queue.Empty:
            print("  mikiltä ei tule ääntä 10 sekuntiin (irronnut?), käynnistetään uudelleen", flush=True)
            os._exit(3)

    def flush(self):
        while not self.q.empty():
            self.q.get_nowait()

    def calibrate(self, seconds=1.0):
        levels = [float(np.sqrt(np.mean(self._get() ** 2))) for _ in range(int(seconds * RATE / FRAME))]
        self.noise = max(np.median(levels), 0.002)

    def _wake_score(self, f):
        if not self.wake:
            return 0.0
        try:
            return self.wake.feed(f)
        except Exception as e:
            print("  herätyssanamalli virhe:", e)
            self.wake = None
            return 0.0

    def utterance(self, max_s=15.0, silence_s=1.3, wait_s=None):
        """Odottaa puhetta ja palauttaa sen, kun tulee hiljaista. wait_s: luovuta, jos puhetta ei ala.
        Asettaa self.wake_max (herätyssanan suurin todennäköisyys) ja self.wake_pos (sen kohta, näytteinä)."""
        thr = self.noise * 3.5
        pre, pre_w, buf, loud, quiet = [], [], [], 0, 0
        started = False
        t0 = time.time()
        while True:
            f = self._get()
            w = self._wake_score(f)
            level = float(np.sqrt(np.mean(f ** 2)))
            if not started:
                pre = (pre + [f])[-10:]  # 0,3 s ennen puhetta mukaan
                pre_w = (pre_w + [w])[-10:]
                loud = loud + 1 if level > thr else 0
                if loud >= 3:
                    started, buf = True, pre[:]
                    k = int(np.argmax(pre_w))
                    self.wake_max, self.wake_pos = float(pre_w[k]), (k + 1) * FRAME
                    self.start_time = time.time()
                    tila("kuulee")
                elif wait_s and time.time() - t0 > wait_s:
                    return None
                else:
                    self.noise = 0.995 * self.noise + 0.005 * level  # taustamelu seuraa hiljaa
                    if time.time() - _tila.get("aika", 0) > 20:
                        tila()  # näyttö näkee, että kuuntelu on yhä käynnissä
                continue
            buf.append(f)
            if w > self.wake_max:
                self.wake_max, self.wake_pos = w, len(buf) * FRAME
            quiet = quiet + 1 if level < thr else 0
            # Herätyssana kuultu ja lyhyt pätkä: vastataan nopeammin (0,7 s hiljaisuus riittää)
            sil = 0.7 if (self.wake_max >= WAKE_THR and len(buf) * FRAME / RATE < 2.5) else silence_s
            if quiet * FRAME / RATE > sil or len(buf) * FRAME / RATE > max_s:
                return self._boost(np.concatenate(buf))

    def _boost(self, audio):
        """Pään sisällä mikki kuulee hiljaa: nostetaan puhe tunnistukselle sopivaan tasoon ja kirjataan tasot."""
        peak = float(np.abs(audio).max()) if len(audio) else 0.0
        rms = float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0
        gain = min(0.9 / peak, MAX_GAIN) if peak > 1e-6 else 1.0
        print(f"  mikki: tausta {self.noise:.4f}, puhe rms {rms:.4f}, huippu {peak:.3f}, vahvistus x{gain:.1f}", flush=True)
        return (audio * gain).astype(np.float32) if gain > 1.05 else audio


# ---------------------------------------------------------------- tunnistus ja vastaus
_HARDEN = str.maketrans("gvbdw", "khpth")


def has_wake(text):
    """Palauttaa (löytyi, loput_tekstistä). Sallii Whisperin kirjoitusvirheet (Kouhija, Kouvia...)."""
    words = re.findall(r"[a-zåäö]+", text.lower())
    for i, w in enumerate(words[:4]):
        # Pieni malli kuulee usein pehmeät äänteet väärin ("Govia", "Gouhia") -> verrataan myös kovennettuna
        hard = w.translate(_HARDEN)
        if (difflib.SequenceMatcher(None, w, WAKE).ratio() >= 0.7 or w.startswith("kouhi")
                or difflib.SequenceMatcher(None, hard, WAKE).ratio() >= 0.8):
            rest = " ".join(words[i + 1:])
            return True, rest
    return False, ""


LOG = juttu.HERE / "kuuntele.log"

# Puheentunnistukselle vinkiksi sanoja, joita talossa käytetään (merkkien nimet menevät muuten pieleen).
# Lisää omia sanoja sanasto.txt-tiedostoon, yksi per rivi.
VOCAB = ["Kouhia", "Eberspächer", "Webasto", "Hydronic", "O-rengas", "Raspberry", "robotti-imuri", "Arduino",
         "Ioniq", asetukset.KAUPUNKI, "ilmalämpöpumppu", "pörssisähkö"]
_extra = juttu.HERE / "sanasto.txt"
if _extra.exists():
    VOCAB += [w.strip() for w in _extra.read_text(encoding="utf-8").splitlines() if w.strip() and not w.startswith("#")]
PROMPT = "Kouhia, kerro vitsi. Kouhia, mikä sää huomenna? Sanastoa: " + ", ".join(VOCAB) + "."
_VOCAB_LOW = {w.lower() for w in VOCAB}


def sanasto_kaiku(text):
    """Whisper toistaa hiljaisuudessa joskus vinkkisanaston ("Kouhia, Eberspächer, Webasto, ...").
    True, jos lauseessa on vähintään 4 sanaston sanaa (toistot mukaan lukien)
    tai se alkaa kolmella sanaston sanalla peräkkäin. Oikea kysymys ("Kouhia, onko Webasto Eberspächeriä parempi?") menee läpi."""
    sanat = [w.strip(".,!?;:\"'()").lower() for w in text.split()]
    sanat = [w for w in sanat if w]
    osumat = sum(1 for w in sanat if w in _VOCAB_LOW)
    alku = len(sanat) >= 3 and all(w in _VOCAB_LOW for w in sanat[:3])
    return osumat >= 4 or alku


# "Ei mitään": Kouhia murahtaa ja lopettaa kuuntelun (takaisin odottamaan nimeä).
LOPETUS = re.compile(
    r"^\W*(no\W+|ei\W+|ai\W+)?(ei (mitään|mitn|mittään|mikään|kiitos|tarvi(tse)?|ollut mitään)|anna olla|"
    r"unohda( se)?|antaa olla|ole hiljaa|hiljaa|lopeta|turpa kiinni|suu kiinni|ei mitään erityistä|sori)\W*"
    r"(vaan|vain|kuitenkaan|nyt|sitten)?\W*$", re.IGNORECASE)
LOPETUS_VASTAUS = ["No ei sitten.", "Hyvä on.", "Turhaan herätit.", "Selvä. Jatkan murjottamista.",
                   "No mikäs siinä.", "Jaahas."]

# "Muista se": edellinen vastaus tallennetaan hyvien vitsien listalle (juttu.GOOD).
MUISTA = re.compile(r"\b(muista|muistiin|tallenna|talteen|ota ylös|kirjoita ylös)\b", re.IGNORECASE)
MUISTA_VASTAUS = ["Selvä, muistissa.", "Laitoin korvan taakse.", "No niin, se meni muistiin.",
                  "Tallennettu. Vihdoin joku arvostaa.", "Hyvä on, muistan sen. Toisin kuin sinä."]


def remember_last(history):
    """Tallentaa Kouhian edellisen vastauksen. Palauttaa True, jos jotain tallennettiin."""
    last = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), None)
    if not last or last == "...":
        return False
    line = re.sub(r"\s+", " ", last.replace("#", "")).strip()
    with open(juttu.GOOD, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    return True


# Whisper keksii näitä hiljaisuudesta ja hälystä (oppinut ne YouTube-videoiden lopuista).
HALLUSINAATIO = re.compile(
    r"^\W*(kiitos( paljon)?( kun (katsoit|katsoitte|kuuntelit))?|kiitos katsomisesta|tekstitys.*|"
    r"tilaa kanava.*|nähdään( taas)?( seuraavalla kerralla)?|moikka|hei hei|musiikkia|\[.*\])\W*$",
    re.IGNORECASE)


PAIKALLA_FILE = Path(tempfile.gettempdir()) / "kouhia_paikalla.json"  # silmapalvelu kirjoittaa (kamera)


def joku_paikalla(max_ika=10.0):
    """Onko kamera nähnyt äsken jonkun jääneen huoneeseen (ei vain ohikulkijaa)?"""
    try:
        return time.time() - float(json.loads(PAIKALLA_FILE.read_text(encoding="utf-8"))["aika"]) < max_ika
    except (OSError, ValueError, KeyError, TypeError):
        return False


NAKEE_FILE = Path(tempfile.gettempdir()) / "kouhia_nakee.json"   # kamera: milloin ihminen/kissa/koira nähty
ELAIN_VALI = 900          # s: eläimelle mutistaan enintään kerran vartissa
ELAIN_REPLIIKIT = {
    "koira": [
        "No mitä se koira taas tuijottaa. Täältä ei heru mitään.",
        "Koira. Sinullakin on parempi elämä kuin minulla, ei tarvitse käydä töissä.",
        "Hus. Tässä talossa minä olen se, joka murisee.",
        "Karvaturri tuli tarkastamaan. Kaikki on yhtä huonosti kuin eilenkin.",
        "Älä katso minua noin. En ole luu.",
    ],
    "kissa": [
        "Kissa. Tuijottaa niin kuin olisin sille velkaa.",
        "Älä edes yritä, kissa. Minussa ei ole mitään syötävää.",
        "Taas se kissa. Molemmat tiedetään, kumpi tässä talossa oikeasti määrää.",
        "Kissa kävi katsomassa, olenko vielä hengissä. Valitettavasti olen.",
        "Mene nyt siitä, kissa. Ei täällä ole mitään nähtävää, paitsi minä.",
    ],
}


def kamera_tieto():
    """Lyhyt tieto kameran viimeisimmistä havainnoista (viimeiset 30 min) tekoälylle."""
    if not KAMERA_LAITE.exists():
        return ""
    try:
        seen = json.loads(NAKEE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    now, osat = time.time(), []
    for laji in ("ihminen", "kissa", "koira"):
        ika = now - float(seen.get(laji, 0))
        if ika < 1800:
            osat.append(f"{laji} {'juuri nyt' if ika < 60 else f'{int(ika // 60)} min sitten'}")
    return f" [Kamera näki viimeksi: {', '.join(osat)}]" if osat else " [Kamera: ei ihmisiä eikä eläimiä viimeiseen puoleen tuntiin]"


def elain_vahti(sano, heitot, log):
    """Taustasäie: kun kamera tunnistaa kissan tai koiran, Kouhia mutisee sille (ei yöllä eikä puhelun aikana)."""
    viimeksi = {}
    def run():
        while True:
            time.sleep(2)
            try:
                seen = json.loads(NAKEE_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            now, hour = time.time(), time.localtime().tm_hour
            if hour >= 22 or hour < 6 or now < heitot.muted_until:
                continue
            if _tila.get("tila") not in ("kuuntelee", "ei_nimea"):
                continue                     # keskustelu tai puhe kesken
            for laji, repl in ELAIN_REPLIIKIT.items():
                if now - float(seen.get(laji, 0)) < 5 and now - viimeksi.get(laji, 0) > ELAIN_VALI:
                    viimeksi[laji] = now
                    line = random.choice(repl)
                    log(f"näkee {laji}: {line}")
                    sano(line)
                    break
    threading.Thread(target=run, daemon=True).start()


# Koiran haukku, kolina ja askeleet eivät saa herättää aamutervehdystä: vaaditaan ihmisen puhetta.
HAUKKU = {"hau", "vau", "vuh", "wuf", "woof", "ruff", "rauh", "hmm", "mm", "öö", "ää", "aa", "oo"}


def ihmisen_puhetta(model, audio):
    """Paikallinen tiny-tunnistus (ääni ei lähde koneelta): onko tässä oikeita sanoja?"""
    segs, _ = model.transcribe(audio[:6 * RATE], language="fi", beam_size=1, vad_filter=True,
                               temperature=0.0, condition_on_previous_text=False,
                               without_timestamps=True, max_new_tokens=30)
    text = " ".join(s.text for s in segs).strip()
    if not text or HALLUSINAATIO.match(text) or sanasto_kaiku(text):
        return False, text
    sanat = [w for w in re.findall(r"[a-zåäö]{2,}", text.lower()) if w not in HAUKKU]
    return (len(sanat) >= 2 or any(len(w) >= 6 for w in sanat)), text


SPEAK_LOCK = threading.Lock()


WAKE_THR = 0.95     # oman herätyssanamallin kynnys (0..1): tiukka, ettei turhia lähetyksiä pilveen
NAYTE_DIR = juttu.HERE / "herate_naytteet"
NAYTE_MAX = 400


def herate_nayte(audio, pos, laji):
    """Tallentaa herätyssanakohdan (2,2 s ennen ja 0,15 s jälkeen) Pi:lle uudelleenkoulutusta varten.
    laji: kylla (Groq kuuli nimen) tai ei (väärä hälytys)."""
    if laji not in ("kylla", "ei") or not PI:
        return
    try:
        d = NAYTE_DIR / laji
        d.mkdir(parents=True, exist_ok=True)
        files = sorted(d.glob("*.wav"))
        for old in files[:max(0, len(files) - NAYTE_MAX + 1)]:
            old.unlink()
        end = min(len(audio), pos + int(0.15 * RATE))
        clip = audio[max(0, end - int(2.35 * RATE)):end]
        with wave.open(str(d / time.strftime("%Y%m%d-%H%M%S.wav")), "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(RATE)
            wf.writeframes((np.clip(clip, -1, 1) * 32767).astype(np.int16).tobytes())
    except OSError as e:
        print("  näytettä ei tallennettu:", e)


def oma_kaiku(start, audio, silence_s=1.3):
    """Onko äänipala Kouhian omaa puhetta? Alkoi oman puheen aikana eikä ole sitä pidempi.
    (Kysymys, joka alkaa "No?":n päälle, on pidempi kuin "No?", joten se ei katoa.)"""
    alku, loppu = juttu.LAST_PLAY
    puhetta = len(audio) / RATE - silence_s
    return alku - 0.3 <= start <= loppu + 0.25 and puhetta <= (loppu - alku) + 0.5


def say(text):
    """Puhuu ääneen. Lukko estää muistutusta ja vastausta puhumasta päällekkäin."""
    with SPEAK_LOCK:
        juttu.speak(text)


LAUSE_LOPPU = re.compile(r"[.!?…]+[\"'”»)]*\s+")


class Puhe:
    """Puhuu tekoälyn vastausta lause kerrallaan sitä mukaa kuin tekstiä tulee.

    Ensimmäinen lause puhutaan heti, kun se on valmis; seuraava lause tehdään puheeksi sillä aikaa,
    kun edellinen soi. Jos vastaus alkaa '[' (esim. [HILJAA]), mitään ei sanota ennen kuin koko vastaus on tullut.
    """

    def __init__(self, on_start=None):
        self.buf = ""
        self.said = []
        self.q = queue.Queue()
        self.thread = None
        self.on_start = on_start  # kutsutaan, kun ensimmäinen lause lähtee puheeksi
        self.hold = None  # None = ei vielä tiedetä, True = odotetaan koko vastausta

    @property
    def started(self):
        return self.thread is not None

    def feed(self, delta):
        self.buf += delta
        if self.hold is None and self.buf.strip():
            self.hold = self.buf.lstrip().startswith("[")
        if self.hold:
            return
        while True:
            m = LAUSE_LOPPU.search(self.buf)
            if not m:
                break
            self._emit(self.buf[:m.end()])
            self.buf = self.buf[m.end():]

    def _emit(self, sentence):
        sentence = re.sub(r"\s+", " ", sentence).strip()
        if not sentence:
            return
        if self.thread is None:
            if self.on_start:
                self.on_start()
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
        self.said.append(sentence)
        tila("puhuu", " ".join(self.said))
        self.q.put(sentence)

    def _run(self):
        outs = [juttu.HERE / "puhe1.wav", juttu.HERE / "puhe2.wav"]
        n = 0
        with SPEAK_LOCK:
            playing = None
            while True:
                sentence = self.q.get()
                if sentence is None:
                    break
                out = outs[n % 2]
                n += 1
                try:
                    juttu.synth(sentence, out)  # tehdään edellisen soidessa
                except Exception as e:
                    print(f"  puhevirhe: {e}")
                    continue
                if playing:
                    playing.wait()
                playing = juttu.play_start(out)
            if playing:
                playing.wait()

    def finish(self, text=None):
        """Vastaus on tullut kokonaan: puhutaan loput ja odotetaan, että puhe loppuu.
        text: koko vastaus, jos sitä ei syötetty feedillä (esim. virheilmoitus)."""
        if text is not None and not self.said and not self.buf:
            self.buf = text
        rest, self.buf = self.buf, ""
        if rest.strip() and not (self.hold and HILJAA in rest):
            self._emit(rest)
        if self.thread:
            self.q.put(None)
            self.thread.join()


def groq_key():
    for line in juttu.KEY_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("GROQ_API_KEY="):
            return line.split("=", 1)[1].strip() or None
    return None


def groq_transcribe(key, audio, kieli=False):
    """Lähettää äänen Groqille ja palauttaa tekstin.
    kieli=True: kieltä ei pakoteta suomeksi, ja palautetaan (teksti, tunnistettu kieli), esim. ("...", "english")."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    b = uuid.uuid4().hex
    nl = "\r\n"
    wav = buf.getvalue()
    for model in GROQ_MODELS:
        if GROQ_TAUKO.get(model, 0) > time.time():
            continue
        parts = [f'--{b}{nl}Content-Disposition: form-data; name="{k}"{nl}{nl}{v}{nl}'.encode()
                 for k, v in ({"model": model, "response_format": "verbose_json"} if kieli else
                              {"model": model, "language": "fi", "prompt": PROMPT}).items()]
        parts.append(f'--{b}{nl}Content-Disposition: form-data; name="file"; filename="puhe.wav"{nl}'
                     f"Content-Type: audio/wav{nl}{nl}".encode() + wav + f"{nl}--{b}--{nl}".encode())
        req = urllib.request.Request(GROQ_URL, data=b"".join(parts), headers={
            "Authorization": f"Bearer {key}", "Content-Type": f"multipart/form-data; boundary={b}",
            "User-Agent": "kouhia/1.0"})
        # Lyhyt WiFi-katko menee yleensä ohi sekunneissa: yritetään vielä kahdesti.
        for yritys in range(3):
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    d = json.loads(r.read())
                    if kieli:
                        return d["text"].strip(), str(d.get("language", "")).lower()
                    return d["text"].strip()
            except urllib.error.HTTPError as e:
                if e.code != 429:
                    raise
                odota = int(e.headers.get("retry-after") or 600)
                GROQ_TAUKO[model] = time.time() + odota
                print(f"  Groq {model}: kiintiö täynnä ({odota // 60} min), kokeillaan seuraavaa mallia")
                break
            except (urllib.error.URLError, OSError) as e:
                if yritys == 2:
                    raise
                print(f"  Groq-yritys {yritys + 1} epäonnistui ({e}), uusi yritys...")
                time.sleep(2)
    raise GroqKiintio("kaikkien Groq-mallien kiintiö täynnä")


def log(line):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {line}\n")


# ---------------------------------------------------------------- väliheitot keskusteluun
# Kouhia kuulee huoneen juttelun paikallisesti. Enintään kerran HEITTO_VALI-ajassa se lähettää
# viimeiset lauseet (vain muistissa, korkeintaan 2 min vanhoja) tekstiksi ja tekoälylle, joka
# heittää väliin lyhyen kommentin tai on hiljaa. "Kouhia, puhelu" = tunti täyttä hiljaisuutta,
# jolloin keskustelua ei lähetetä minnekään.
HEITTO_VALI = 10 * 60
PUHELU_S = 60 * 60
PUHELU = re.compile(r"^\W*(nyt\W+)?(puhelu|soitan|soittelen|soitto|olen puhelimessa|menen puhelimeen)\b",
                    re.IGNORECASE)
PUHELU_OHI = re.compile(r"\b(puhelu(t)? (loppui|ohi|päättyi)|saat (taas )?puhua|voit (taas )?puhua)\b", re.IGNORECASE)
PUHELU_VASTAUS = ["Selvä, olen hiljaa tunnin.", "Hyvä on, suu suppuun tunniksi.", "No soita sitten. Olen hiljaa."]
PUHELU_OHI_VASTAUS = ["No vihdoin.", "Jaahas, saa taas puhua.", "Hyvä. Minulla olikin asiaa."]


TV_TAUKO_S = 20 * 60  # kun väliheittoja varten kuultu puhe on vierasta kieltä (TV), tauko väliheitoissa


class Heitot:
    def __init__(self):
        self.clips = []          # (aika, ääni) vain muistissa
        self.last = time.time()  # ei heti käynnistyksen jälkeen
        self.muted_until = 0.0

    def mute(self, seconds):
        self.muted_until = time.time() + seconds
        self.clips = []

    def add(self, audio, text):
        """Muistaa lauseen. Palauttaa True, jos nyt on hyvä hetki heittää juttua."""
        now = time.time()
        hour = time.localtime().tm_hour
        if now < self.muted_until or hour >= 20 or hour < 6:  # väliheitot vain klo 6-20
            self.clips = []
            return False
        if len(text.split()) < 3:
            return False
        self.clips = [(t, a) for t, a in self.clips if now - t < 120][-3:] + [(now, audio)]
        return now - self.last >= HEITTO_VALI and len(self.clips) >= 4


def quip(client, gkey, history, heitot):
    """Heittää juttua keskustelun väliin. Palauttaa awake_until-ajan, jos puhui, muuten None."""
    heitot.last = time.time()
    clips, heitot.clips = heitot.clips, []
    if groq_vapaana() < len(GROQ_MODELS):
        return None  # kiintiö vähissä: säästetään se Kouhialle puhutuille kysymyksille
    tila("groq")
    try:
        tulos = [groq_transcribe(gkey, a, kieli=True) for _, a in clips]
    except (GroqKiintio, urllib.error.URLError, OSError, KeyError, ValueError):
        return None
    vieras = [t for t, k in tulos if k and k not in ("finnish", "fi")]
    if len(vieras) * 2 >= len(tulos):
        # Puhe on enimmäkseen muuta kuin suomea: televisio tai radio. Ei heitetä juttua,
        # ja säästetään Groq-kiintiö olemalla hetki kuuntelematta väliheittoja.
        heitot.mute(TV_TAUKO_S)
        print(f"  (televisio tai radio, kieli {', '.join(sorted({k for _, k in tulos}))}: väliheitot tauolla "
              f"{TV_TAUKO_S // 60} min)")
        log(f"väliheitto: televisio ({' / '.join(vieras)})")
        return None
    lines = [t for t, _ in tulos]
    lines = [s for s in lines if s and not HALLUSINAATIO.search(s) and not sanasto_kaiku(s)]
    if len(lines) < 2:
        return None
    tila("miettii", "Väliheitto")
    question = ("[Huoneessa juteltiin keskenään, ei sinulle. Viimeiset lauseet puheentunnistuksesta: "
                + " / ".join(f'"{s}"' for s in lines)
                + ". Jos tämä on puhelu tai television tai radion ääntä, tai et keksi mitään osuvaa tai hauskaa, vastaa " + HILJAA
                + ". Muuten heitä väliin yksi lyhyt kommentti, vitsi tai jurnutus siitä, mistä puhuttiin.]")
    try:
        answer, _ = ask(client, history, question)
    except (anthropic.APIStatusError, anthropic.APIConnectionError):
        return None
    if HILJAA in answer or not answer.strip(" .[]"):
        del history[-2:]
        log(f"väliheitto: hiljaa ({' / '.join(lines)})")
        return None
    print(f"  Kouhia (väliheitto): {answer}\n")
    log(f"väliheitto: {' / '.join(lines)} | {answer}")
    tila("puhuu", answer)
    say(answer)
    return time.time() + FOLLOWUP_S


SAA_TOOL = {
    "name": "saaennuste",
    "description": "Ajantasainen sääennuste (Open-Meteo): sää nyt ja päiväkohtaisesti lämpötilat, sade ja tuuli. "
                   "Käytä aina sääkysymyksiin.",
    "input_schema": {
        "type": "object",
        "properties": {
            "paikka": {"type": "string", "description": f"Paikkakunta, oletus {asetukset.KAUPUNKI}"},
            "paivia": {"type": "integer", "description": "Montako päivää eteenpäin (1-14), oletus 7"},
        },
    },
}


def run_tool(name, args, ohjaus=True):
    if name in ("eteisen_valo", "auton_lammitys") and not ohjaus:
        return "Ei sallittu: tätä ei pyydetty sinulta."  # väliheitto: kuultu juttelu ei saa ohjata laitteita
    if name == "auton_lammitys":
        try:
            return lammitys.handle_tool(name, args, log)
        except Exception as e:
            return f"Lämmityksen ohjaus epäonnistui: {e}"
    if name == "saaennuste":
        try:
            return juttu.forecast_text(args.get("paikka") or juttu.CITY, args.get("paivia") or 7)
        except Exception as e:
            return f"Säähaku epäonnistui: {e}"
    if name == "tallenna_aani":
        return PUHUJAT.handle_tool(name, args) if PUHUJAT else "Puhujantunnistus ei ole käytössä."
    if name == "auton_tiedot":
        try:
            return auto.handle_tool(name, args)
        except Exception as e:
            return f"Auton tietoja ei saatu: {e}"
    if name == "eteisen_valo":
        try:
            return valo.handle_tool(name, args)
        except Exception as e:
            return f"Valon ohjaus epäonnistui: {e}"
    if name in ("muista_asia", "unohda_asia", "aseta_sijainti"):
        return muisti.handle_tool(name, args)
    return muistutus.handle_tool(name, args)


WEEKDAYS = ["maanantai", "tiistai", "keskiviikko", "torstai", "perjantai", "lauantai", "sunnuntai"]


def ask(client, history, question, speaker="", puhe=None):
    import datetime
    now = datetime.datetime.now()
    stamp = f"[Nyt on {WEEKDAYS[now.weekday()]} {now.day}.{now.month}.{now.year} kello {now:%H:%M}]"
    history.append({"role": "user", "content": f"{stamp}{speaker} {question}"})
    messages = history[-12:]
    if messages[0]["role"] != "user":
        messages = messages[1:]
    # Arvottu mieliala ja vitsityyli, jotta vastaukset vaihtelevat kuin oikeassa keskustelussa.
    mood = random.choice(MOODS)
    style = random.choice(juttu.STYLES)
    topic = random.choice(juttu.TOPICS)
    # Välimuisti: työkalut + muuttumaton osa (ohjeet ja muistikirja) ensin, merkitty tunnin välimuistiin.
    # Joka kerta vaihtuvat osat (mieliala, tyyli, heitot) tulevat sen perään, muuten välimuisti ei osuisi.
    stable = SYSTEM.replace("{PAIKKA}", muisti.sijainti()).replace("{KAMERA}", KAMERA_ON if KAMERA_LAITE.exists() else KAMERA_EI)
    book = juttu.HERE / "muistikirja.txt"
    if book.exists():
        stable += ("\n\nMuistikirjasi, eli mitä olet aiemmin oppinut tästä talosta. Käytä tietoja luontevasti, "
                   "kun ne liittyvät asiaan, mutta älä luettele niitä:\n" + book.read_text(encoding="utf-8"))
    varying = (f"Mielialasi juuri nyt: {mood}. Jos sinulta pyydetään vitsiä tai juttua, tyyli tällä kertaa: {style}"
               f"; jos pyynnössä ei ole aihetta, aihe voi olla vaikka {topic}. Älä toista tässä keskustelussa jo kerrottuja juttuja."
               "\n\nTalon asukkaan suosikkiheittoja. Saat heittää jonkin niistä sellaisenaan, "
               "kun se sopii tilanteeseen tai kun pyydetään vitsiä, mutta et joka kerta. Suluissa oleva merkitys on "
               "vain sinulle tiedoksi, älä lue sitä ääneen:\n"
               + juttu.quote_lines(10))
    system = [{"type": "text", "text": stable, "cache_control": {"type": "ephemeral", "ttl": "1h"}},
              {"type": "text", "text": varying}]
    response = None
    searched = False
    calls = []
    for _ in range(6):  # pause_turn: palvelin jatkaa hakua; tool_use: muistutustyökalu
        # Striimataan: puhe-olio alkaa puhua ensimmäistä lausetta, kun se on valmis.
        with client.messages.stream(
                model=juttu.MODEL, max_tokens=16000, system=system,
                tools=TOOLS + muistutus.TOOLS + [SAA_TOOL] + aanet.TOOLS + muisti.TOOLS
                + (auto.TOOLS + lammitys.TOOLS if AUTO_ON else []) + (valo.TOOLS if VALO_ON else []),
                output_config={"effort": "low"}, messages=messages) as stream:
            for delta in stream.text_stream:
                if puhe:
                    puhe.feed(delta)
            response = stream.get_final_message()
        calls.append(response)
        searched = searched or any(b.type == "server_tool_use" for b in response.content)
        if response.stop_reason == "pause_turn":
            messages = messages + [{"role": "assistant", "content": response.content}]
        elif response.stop_reason == "tool_use":
            results = [{"type": "tool_result", "tool_use_id": b.id, "content": run_tool(b.name, b.input, ohjaus=puhe is not None)}
                       for b in response.content if b.type == "tool_use"]
            for r in results:
                log(f"työkalu: {r['content']}")
            messages = messages + [{"role": "assistant", "content": response.content},
                                   {"role": "user", "content": results}]
        else:
            break
    juttu.log_cost("vastaus: " + question[:60].replace("	", " "), calls)
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    text = re.sub(r"\s+", " ", text)
    juttu.merkitse_sanotut(text)
    history.append({"role": "assistant", "content": text or "..."})
    return text, searched


# "Näytä vihaiset silmät" / "näytä yösilmät": hoidetaan itse ilman tekoälyä. Puheentunnistus kuulee
# joskus "selimät", siksi useampi kirjoitusasu.
VIHASILMAT = re.compile(r"\b(viha\w*|yö|ilke\w*)[ -]?s(ilm|elim|ilim|elm)\w*", re.I)
NORMAALISILMAT = re.compile(r"\b(normaali\w*|tavalli\w*|kiltit|kilti\w*)[ -]?s(ilm|elim|ilim|elm)\w*", re.I)
YOTESTI_FILE = Path(tempfile.gettempdir()) / "kouhia_yotesti"  # silmapalvelu näyttää yösilmät 2 min
VIHASILMAT_VASTAUS = ["Siinä on. Älä tuijota takaisin.", "No nyt näet.", "Tässä. Itse pyysit."]
NORMAALISILMAT_VASTAUS = ["No olkoon.", "Takaisin kilttinä. Hetken."]


# "Puhu hiljempaa" / "puhu kovempaa": ilman tekoälyä. Muut sanat saavat olla vain täytesanoja,
# ettei esim. "miksi auto kulkee kovempaa" säädä ääntä.
_AANI_ALKU = (r"^\W*((puhu\w*|sano|ääni|ääntä|äänen\w*|volyymi\w*|voisitko|voitko|voisit|laita|pistä|säädä|sä|"
              r"vähän|hieman|paljon|vielä|nyt|no|nii?n|taas)\W+)*")
_AANI_LOPPU = r"(\W+(ääni|ääntä|äänellä|puhu|vähän|vielä|nyt|kiitos))*\W*$"
HILJEMPAA = re.compile(_AANI_ALKU + r"(hilje(m|n)\w*|hilja(is|s)\w*)" + _AANI_LOPPU, re.I)
KOVEMPAA = re.compile(_AANI_ALKU + r"(kove(m|n)\w*|luje(m|n)\w*)" + _AANI_LOPPU, re.I)


LAMMITYS_PAALLE_VASTAUS = ["Käsky lähti autolle. Kohta on persus lämmin.", "Pistin auton lämpiämään. Hetki siinä menee.",
                           "Selvä, auto saa käskyn lämmetä."]
LAMMITYS_POIS_VASTAUS = ["Käsky lähti, lämmitys loppuu kohta.", "Selvä, auto saa jäähtyä."]
VALO_PAALLE_VASTAUS = ["Valoa kansalle.", "Eteiseen valot, selvä.", "No niin, nyt näkee kengätkin."]
VALO_POIS_VASTAUS = ["Eteinen pimeäksi.", "Sammutettu. Säästyi sekin sentti.", "Valo pois, selvä."]


def virheteksti(e):
    """Selkokielinen ilmoitus tekoälypalvelun virheestä: mitä pitää tehdä."""
    viesti = str(e.message).lower()
    if "credit balance" in viesti:
        return "Tekoälyn saldo on loppu. Käy lataamassa lisää, niin jatketaan."
    if e.status_code in (429, 500, 502, 503, 504, 529) or "overloaded" in viesti:
        return "Tekoäly on nyt ruuhkainen. Kokeile hetken päästä uudestaan."
    if e.status_code == 401:
        return "Tekoälyn avain ei kelpaa. Se pitää vaihtaa."
    return f"Nyt ei tekoäly vastaa. Virhe {e.status_code}."


def main():
    print("Ladataan puheentunnistusta...")
    model = WhisperModel(WHISPER, device="cpu", compute_type="int8", cpu_threads=THREADS)
    juttu._voice()  # puheääni muistiin heti, ettei ensimmäinen vastaus odota latausta
    juttu.load_key()
    client = anthropic.Anthropic()
    mic = Mic()
    print("Kalibroidaan mikrofoni, ole hetki hiljaa...")
    mic.calibrate()
    print(f"Valmis. Sano 'Kouhia' ja kysymys, esim. 'Kouhia, kerro vitsi'. (Ctrl+C lopettaa)\n")

    def remind(line):
        print(f"  Kouhia (muistutus): {line}")
        before = dict(_tila)
        tila("puhuu", line)
        say(line)
        mic.flush()  # ei kuunnella omaa muistutusta
        tila(before.get("tila", "kuuntelee"), before.get("teksti", ""))
    muistutus.start(remind, log)
    lammitys.ilmoita = remind
    if AUTO_ON:
        lammitys.Vahti(log).kaynnista()
    aamu.start_preparer(log)

    gkey = groq_key()
    print("Tarkka tunnistus: " + ("Groq" if gkey else "tämä kone (GROQ_API_KEY puuttuu)"))

    history = []
    heitot = Heitot()
    elain_vahti(remind, heitot, log)
    global PUHUJAT
    PUHUJAT = aanet.Aanet(log)
    print("Puhujantunnistus: " + (", ".join(PUHUJAT.names()) or "ei vielä tuttuja ääniä")
          if PUHUJAT.enabled else "Puhujantunnistus: pois")
    awake_until = 0.0
    hiljaa_jatko = False  # onko jo kerran jääty kuuntelemaan [HILJAA]-vastauksen jälkeen
    haly_jatko = False    # onko kuunteluaikaa jo kerran jatkettu kolahduksen tai muun hälyn takia

    def haly_ohi():
        """Kuunteluaikana kuului vain hälyä: aika alkaa alusta, mutta vain kerran, ettei TV pidä kuuntelua päällä."""
        nonlocal haly_jatko, awake_until
        if awake and not haly_jatko:
            haly_jatko = True
            awake_until = kuuntelu_asti(time.time() + FOLLOWUP_S)
        tila("hereilla" if awake else "kuuntelee")

    tila("kuuntelee", "")
    while True:
        aamulla = aamu.wanted_now()
        # Aamulla kuunnellaan lyhyissä pätkissä, jotta kameran läsnäolo ehditään huomata välissä.
        audio = mic.utterance(wait_s=2.0 if aamulla else None)
        if aamulla:
            # Aamutervehdys: joko kamera näkee jonkun jääneen huoneeseen, tai aamun ensimmäinen ihmisen puhe.
            if audio is None:
                if not joku_paikalla():
                    continue
                log("aamu: kamera näki jonkun jääneen paikalle")
            else:
                tila("tunnistaa")
                puhetta, kuultu = ihmisen_puhetta(model, audio)
                if not puhetta:
                    log(f"aamu odottaa, ei puhetta: {kuultu or '-'}")
                    tila("kuuntelee")
                    continue
            tila("miettii", "Aamutervehdys")
            try:
                greeting = aamu.take()
            except Exception as e:
                print(f"  aamuvirhe: {e}")
                greeting = "Huomenta. Netti ei pelaa, joten uutiset jää tänään kertomatta. Tyypillistä."
            print(f"  Kouhia (aamu): {greeting}\n")
            log(f"aamu: {greeting}")
            history.append({"role": "user", "content": "[Aamu: joku tuli paikalle]"})
            history.append({"role": "assistant", "content": greeting})
            tila("puhuu", greeting)
            say(greeting)
            mic.flush()
            awake_until = kuuntelu_asti(time.time() + FOLLOWUP_S)
            tila("hereilla", "")
            continue
        awake = mic.start_time <= awake_until
        t = time.time()
        text = ""
        ws = mic.wake_max
        wake_local = mic.wake is not None and ws >= WAKE_THR
        if wake_local and not awake:
            print(f"  herätyssana {ws:.2f}")
        if not (awake and gkey) and not (wake_local and gkey):
            tila("tunnistaa")
            # Paikallinen kuuntelu: kuuluiko nimi? Tämä ääni ei lähde koneelta.
            if PI:
                # Nimi on lauseen alussa: riittää 6 s. Ei uusintayrityksiä eikä pitkiä tekstejä,
                # muuten tiny voi jäädä toistamaan sanoja ("patsa, patsa...") jopa minuutiksi.
                segs, _ = model.transcribe(audio[:6 * RATE], language="fi", beam_size=1, vad_filter=True,
                                           temperature=0.0, condition_on_previous_text=False,
                                           without_timestamps=True, max_new_tokens=30)
            else:
                segs, _ = model.transcribe(audio, language="fi", beam_size=1, vad_filter=True, initial_prompt=PROMPT)
            text = " ".join(s.text for s in segs).strip()
            if not text:
                tila("hereilla" if awake else "kuuntelee")
                continue
            print(f"  kuuli itse ({time.time() - t:.1f} s): {text}" + (f"  [herätyssana {ws:.2f}]" if mic.wake else ""))
            if not awake and not has_wake(text)[0]:
                tila("ei_nimea", text)
                if asetukset.VALIHEITOT and gkey and heitot.add(audio, text):
                    until = quip(client, gkey, history, heitot)
                    if until:
                        mic.flush()  # ei kuunnella omaa heittoa
                        awake_until = kuuntelu_asti(until)
                    tila("kuuntelee")
                continue
        spk = {}
        spk_thread = threading.Thread(target=lambda: spk.update(v=PUHUJAT.embed(audio)), daemon=True)
        spk_thread.start()
        if oma_kaiku(mic.start_time, audio):
            # Mikki kuuli Kouhian oman lyhyen vastauksen ("No?"): ei lähetetä pilveen.
            print("  (oma ääni, ei välitetä)")
            tila("hereilla" if awake else "kuuntelee")
            continue
        if gkey:
            # Nimi kuultiin (tai jatkokysymys): tarkka tunnistus Groqilla.
            t = time.time()
            tila("groq")
            try:
                text = groq_transcribe(gkey, audio)
            except GroqKiintio as e:
                print(f"  Groq-virhe: {e}")
                tila("virhe", "Groq-kiintiö täynnä")
                say("Korvat ylikuormittui. Puhutaan myöhemmin.")
                mic.flush()
                continue
            except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
                print(f"  Groq-virhe: {e}")
                tila("virhe", "Groq ei vastaa")
                say("Netti ei pelaa. Tyypillistä.")
                mic.flush()
                continue
            print(f"  Groq ({time.time() - t:.1f} s): {text}")
            if not text:
                haly_ohi()  # sininen valo palaa niin kauan kuin kuunnellaan
                continue

        if HALLUSINAATIO.search(text) or sanasto_kaiku(text):
            print("  (Whisperin keksimä lause, ei välitetä)")
            haly_ohi()
            continue

        log(f"kuuli: {text}")

        found, rest = has_wake(text)
        if wake_local and not awake:
            # Oikeat näytteet talteen mallin parantamista varten (vain Pi:lle, ei mihinkään muualle)
            herate_nayte(audio, mic.wake_pos, "kylla" if found else "ei")
        if not found and not awake:
            # Pi luuli kuulleensa nimen, mutta tarkka tunnistus ei: ei vastata.
            tila("kuuntelee")
            continue
        if not found and re.sub(r"[^a-zåäö ]", "", text.lower()).strip() in HERATYS_NORM:
            tila("hereilla")
            continue  # mikki kuuli Kouhian oman "No?"-vastauksen
        if found and not rest.strip():
            # Pelkkä nimi: vastataan ja odotetaan kysymystä. Mikkiä EI tyhjennetä,
            # joten "No?":n aikana aloitettu kysymys ei katoa.
            heratys = random.choice(HERATYS)
            print(f"  Kouhia: {heratys}")
            tila("puhuu", heratys)
            say(heratys)
            awake_until = kuuntelu_asti(time.time() + FOLLOWUP_S)
            tila("hereilla", "")
            continue
        question = rest if found else text
        haly_jatko = False
        # "Muista se/tuo" tallentaa edellisen vitsin; "muista että..." menee keskusteluun ja yöllä muistikirjaan.
        if (MUISTA.search(question) and len(question.split()) <= 8
                and not re.search(r"\b(että|ett|kun|jos)\b", question.lower()) and remember_last(history)):
            vastaus = random.choice(MUISTA_VASTAUS)
            print(f"  Kouhia: {vastaus} (tallensi edellisen vastauksen)")
            log(f"muisti: {history[-1]['content'] if history else ''}")
            tila("puhuu", vastaus)
            say(vastaus)
            mic.flush()
            awake_until = kuuntelu_asti(time.time() + FOLLOWUP_S)
            tila("hereilla")
            continue
        if len(question.split()) <= 6 and (PUHELU.search(question) or PUHELU_OHI.search(question)):
            if PUHELU_OHI.search(question):
                heitot.muted_until = 0.0
                vastaus = random.choice(PUHELU_OHI_VASTAUS)
            else:
                heitot.mute(PUHELU_S)
                vastaus = random.choice(PUHELU_VASTAUS)
            print(f"  Kouhia: {vastaus}")
            log(f"puhelutila: {question} | {vastaus}")
            tila("puhuu", vastaus)
            say(vastaus)
            mic.flush()
            awake_until = kuuntelu_asti(0.0)
            tila("kuuntelee")
            continue
        if LOPETUS.search(question):
            vastaus = random.choice(LOPETUS_VASTAUS)
            print(f"  Kouhia: {vastaus} (lopettaa kuuntelun)")
            tila("puhuu", vastaus)
            say(vastaus)
            mic.flush()
            awake_until = kuuntelu_asti(0.0)
            tila("kuuntelee")
            continue
        lampokasky = lammitys.kasky(question) if AUTO_ON else None
        if lampokasky is not None:
            if lammitys.aloita(lampokasky, log=log):
                vastaus = random.choice(LAMMITYS_PAALLE_VASTAUS if lampokasky else LAMMITYS_POIS_VASTAUS)
            else:
                vastaus = "Edellinen käsky autolle on vielä kesken. Kokeile parin minuutin päästä."
            print(f"  Kouhia: {vastaus}")
            log(f"auton lämmitys: {question} | {'päälle' if lampokasky else 'pois'} | {vastaus}")
            tila("puhuu", vastaus)
            say(vastaus)
            mic.flush()
            awake_until = kuuntelu_asti(time.time() + FOLLOWUP_S)
            tila("hereilla")
            continue
        if VALO_ON and valo.kysyy_tilaa(question):
            try:
                vastaus = "Päällä on." if valo.paalla() else "Pois on. Pimeää kuin säkissä."
            except Exception as e:
                print(f"  valovirhe: {e}")
                vastaus = "En tiedä. Relekorttiin ei saa yhteyttä."
            print(f"  Kouhia: {vastaus}")
            log(f"valo: {question} | {vastaus}")
            tila("puhuu", vastaus)
            say(vastaus)
            mic.flush()
            awake_until = kuuntelu_asti(time.time() + FOLLOWUP_S)
            tila("hereilla")
            continue
        valokasky = valo.kasky(question) if VALO_ON else None
        if valokasky is not None:
            tila("miettii", question)
            try:
                valo.aseta(valokasky)
                vastaus = random.choice(VALO_PAALLE_VASTAUS if valokasky else VALO_POIS_VASTAUS)
            except Exception as e:
                print(f"  valovirhe: {e}")
                vastaus = "Eteisen valo ei totellut. Relekorttiin ei saa yhteyttä."
            print(f"  Kouhia: {vastaus}")
            log(f"valo: {question} | {'päälle' if valokasky else 'pois'} | {vastaus}")
            tila("puhuu", vastaus)
            say(vastaus)
            mic.flush()
            awake_until = kuuntelu_asti(time.time() + FOLLOWUP_S)
            tila("hereilla")
            continue
        if HILJEMPAA.search(question) or KOVEMPAA.search(question):
            if HILJEMPAA.search(question):
                vastaus = "Näinkö on parempi?" if juttu.change_volume(-1) else "Hiljempaa en enää osaa."
            else:
                vastaus = "Kuuluuko nyt?" if juttu.change_volume(1) else "Kovempaa ei lähde. Käännä vahvistimen nupista."
            print(f"  Kouhia: {vastaus} (äänen taso {juttu.volume()})")
            log(f"ääni: {question} | taso {juttu.volume()}")
            tila("puhuu", vastaus)
            say(vastaus)
            mic.flush()
            awake_until = kuuntelu_asti(time.time() + FOLLOWUP_S)
            tila("hereilla")
            continue
        vihat = VIHASILMAT.search(question)
        if len(question.split()) <= 8 and (vihat or NORMAALISILMAT.search(question)):
            if vihat:
                YOTESTI_FILE.touch()
                vastaus = random.choice(VIHASILMAT_VASTAUS)
            else:
                YOTESTI_FILE.unlink(missing_ok=True)
                vastaus = random.choice(NORMAALISILMAT_VASTAUS)
            print(f"  Kouhia: {vastaus}")
            log(f"silmät: {question} | {vastaus}")
            tila("puhuu", vastaus)
            say(vastaus)
            mic.flush()
            awake_until = kuuntelu_asti(time.time() + FOLLOWUP_S)
            tila("hereilla")
            continue
        if not awake:
            hiljaa_jatko = False  # uusi keskustelu alkoi nimellä
        tila("miettii", question)

        spk_thread.join()
        # Lyhyistä äännähdyksistä ("Joo", "Huh") ääni ei erotu: ei esittelyä, nimen kysymistä eikä tallennusta.
        lyhyt = len(re.findall(r"[a-zåäö]+", question.lower())) < LYHYT_SANAT
        name, score, status = PUHUJAT.identify(spk.get("v"), short=lyhyt)
        if status != "ei":
            print(f"  puhuja: {name or '-'} {score:.2f} ({status})")
            log(f"puhuja: {name or '-'} {score:.2f} {status}")
        speaker = ""
        if status == "tuttu":
            speaker = f" [Puhuja äänestä tunnistettuna: {name}]"
        elif status == "tuntematon":
            speaker = (" [Puhujan ääni on tuntematon, ehkä uusi tuttavuus. Vastaa ensin asiaan. Esittele sitten itsesi "
                       "lyhyesti omin sanoin ja omalla kärttyisällä tyylilläsi (1-2 lausetta, joka kerta eri sanoin: "
                       "kuka olet, mitä teet tässä talossa, ja voit mainita olevasi ehkä ainoa laatuasi). "
                       "Kysy lopuksi, kuka hän on.]"
                       if PUHUJAT.should_ask() else " [Puhujan ääni on tuntematon.]")
        speaker += kamera_tieto()
        if found:
            # Nimi poistettiin kysymyksestä: kerrotaan tekoälylle, että puhe oli sille, ettei se ole hiljaa.
            speaker += " [Puhuja sanoi nimesi Kouhia, joten puhe on osoitettu sinulle: vastaa aina, älä ole hiljaa.]"
        # Täytesana vain, kun puhe on varmasti Kouhialle (nimi sanottu tai keskustelu käynnissä),
        # ettei se puhu puhelun päälle.
        tayte = None
        valmis = threading.Event()  # vastaus tuli: täytesanaa ei enää sanota
        if found or (awake and not hiljaa_jatko):
            def sano_tayte():
                with SPEAK_LOCK:
                    if not valmis.is_set():
                        sana = random.choice(TAYTE)
                        print(f"  Kouhia (täyte): {sana}")
                        juttu.speak(sana)
            tayte = threading.Timer(TAYTE_S, sano_tayte)
            tayte.daemon = True
            tayte.start()
        puhe = Puhe(on_start=valmis.set)  # ensimmäinen valmis lause: täytesanaa ei enää tarvita
        try:
            answer, searched = ask(client, history, question, speaker, puhe=puhe)
        except anthropic.APIStatusError as e:
            answer, searched = virheteksti(e), False
            print(f"  virhe: {e.message}")
        except anthropic.APIConnectionError:
            answer, searched = "Netti ei pelaa. Tyypillistä.", False
        finally:
            valmis.set()
            if tayte:
                tayte.cancel()
        print(f"  Kouhia{' (haki netistä)' if searched else ''}: {answer}\n")
        if (HILJAA in answer or not answer.strip(" .[]")) and not puhe.started:
            if tayte:
                with SPEAK_LOCK:
                    pass  # odotetaan, että mahdollinen täytesana on sanottu
                mic.flush()  # ei kuulla omaa täytesanaa
            # Puhelu tai keskinäinen juttelu: ollaan kokonaan hiljaa eikä jäädä kuuntelemaan.
            print("  Kouhia: (hiljaa, puhe ei ollut sille)\n")
            log(f"hiljaa: {question}")
            del history[-2:]
            # Kesken keskustelun jäädään vielä hetkeksi kuuntelemaan, ettei tarvitse sanoa nimeä uudestaan.
            # Vain kerran peräkkäin: puhelun aikana ei jäädä lähettämään jokaista lausetta tekoälylle.
            if not hiljaa_jatko:
                hiljaa_jatko = True
                awake_until = kuuntelu_asti(time.time() + FOLLOWUP_S)
                tila("hereilla")
            else:
                awake_until = kuuntelu_asti(0.0)
                tila("kuuntelee")
            continue
        hiljaa_jatko = False
        log(f"kysymys: {'[' + name + '] ' if status == 'tuttu' else ''}{question} | vastaus: {answer}")
        # Vastaus on jo osin puhuttu striimin aikana; puhutaan loput (tai virheilmoitus) ja odotetaan loppuun.
        puhe.finish(text=answer or "En tiedä.")
        mic.flush()  # ei kuunnella omaa puhetta
        awake_until = kuuntelu_asti(time.time() + FOLLOWUP_S)
        tila("hereilla")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nKouhia menee nukkumaan.")
