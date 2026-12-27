"""Kouhian aamutervehdys: sää, yön uutinen, aamukehotus ja päivän muistutukset.

Tervehdys valmistellaan taustalla aamuyöllä (VALMISTELU_KLO), ja se sanotaan, kun mikki kuulee
aamulla ensimmäisen kerran ääntä (AAMU_ALKU - AAMU_LOPPU). Kerran päivässä.
"""
import datetime
import email.utils
import json
import random
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET

import anthropic

import juttu
import muistutus
import muisti

VALMISTELU_KLO = 4   # tästä tunnista alkaen tervehdys tehdään valmiiksi
AAMU_ALKU = 6        # tervehdys sanotaan aikaisintaan
AAMU_LOPPU = 11      # ja viimeistään (myöhemmin ei enää "huomenta")
UUTISET = "https://yle.fi/rss/uutiset/paauutiset"
MIETELAUSEET = juttu.HERE / "mietelauseet.txt"  # päivän viisaus: lause|sanoja
TILA = juttu.HERE / "aamu_tila.json"  # minä päivänä tervehdys on jo sanottu

AINEKSET = [
    "aamukehotus, esim. 'juohan kahvia niin heräät' tai 'syö puuroa', omin sanoin",
    "jokin heitto tai sananlasku listalta, jos sopii",
    "pieni absurdi havainto aamusta",
    "kehu tai piikki kuulijalle, joka on jo jalkeilla",
]
ARKI = ["lyhyt nurina siitä, että pitää herätä ja lähteä töihin"]
VIIKONLOPPU = [
    "nurjahko ihmettely viikonlopusta, esim. 'eikö olisi kivempi olla töissä näin lauantaina' omin sanoin",
    "kysy, mitä viikonloppuna on suunnitelmissa, tai epäile, ettei siitä tule mitään",
]

_lock = threading.Lock()
_valmis = {"pvm": None, "teksti": None}


def news(n=8):
    """Ylen pääuutiset viimeisen vuorokauden ajalta: [(otsikko, kuvaus)]."""
    with urllib.request.urlopen(urllib.request.Request(UUTISET, headers={"User-Agent": "kouhia/1.0"}), timeout=10) as r:
        root = ET.fromstring(r.read())
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=20)
    out = []
    for item in root.iter("item"):
        try:
            when = email.utils.parsedate_to_datetime(item.findtext("pubDate"))
        except (TypeError, ValueError):
            continue
        if when >= since:
            out.append((item.findtext("title", "").strip(), item.findtext("description", "").strip()))
    return out[:n]


def todays_wisdom():
    """Päivän mietelause listalta: (lause, sanoja). Joka päivä eri, lista käydään läpi sekoitetussa järjestyksessä."""
    lines = [l.strip() for l in MIETELAUSEET.read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.lstrip().startswith("#") and "|" in l]
    random.Random(42).shuffle(lines)
    quote, _, who = lines[datetime.date.today().toordinal() % len(lines)].partition("|")
    return quote.strip(), who.strip()


def todays_reminders():
    today = datetime.date.today().isoformat()
    lines = muistutus.handle_tool("muistutukset", {}).splitlines()
    return [l for l in lines if today in l]


def make_greeting():
    parts = []
    try:
        parts.append("Sää: " + juttu.weather_text())
    except Exception as e:
        print(f"  aamu: ei säätä ({e})")
    try:
        n = news()
        if n:
            parts.append("Yön ja eilisillan uutisotsikoita (Yle):\n" + "\n".join(f"- {t}: {d}" for t, d in n))
    except Exception as e:
        print(f"  aamu: ei uutisia ({e})")
    rem = todays_reminders()
    if rem:
        parts.append("Tämän päivän muistutukset:\n" + "\n".join(rem))
    book = juttu.HERE / "muistikirja.txt"
    if book.exists():
        parts.append("Muistikirjasi talosta:\n" + book.read_text(encoding="utf-8"))
    wisdom = ""
    try:
        q, who = todays_wisdom()
        wisdom = (f"- lopuksi sano päivän viisaus. Sano lause SANATARKASTI ja kerro, kuka sen sanoi: \"{q}\" ({who}). "
                  "Saat sen jälkeen nurista siitä yhdellä lyhyellä lauseella.\n")
    except Exception as e:
        print(f"  aamu: ei mietelausetta ({e})")
    now = datetime.datetime.now()
    weekend = now.weekday() >= 5
    extra = random.sample(AINEKSET + (VIIKONLOPPU if weekend else ARKI), 2)
    if weekend:
        parts.append("Tänään on viikonloppu: ÄLÄ puhu töihin lähtemisestä tai työpäivästä kuin se olisi tänään.")
    system = (
        "Olet Kouhia, puhuva robotin pää suomalaisessa kodissa, nyt " + muisti.sijainti() + ". Olet oma hahmosi, et mikään tunnettu "
        "piirroshahmo. Perisuomalainen jurnuttaja, kuiva ja absurdi huumori. Sää ei ole sinusta koskaan hyvä. "
        "Teksti luetaan ääneen puhesyntetisaattorilla: puhekielistä suomea, ei luetteloita, emojeita tai erikoismerkkejä, "
        "luvut sanoina.\n\nTalon suosikkiheittoja (merkitys suluissa vain sinulle):\n" + juttu.quote_lines(8)
    )
    prompt = (
        f"Nyt on {['maanantai', 'tiistai', 'keskiviikko', 'torstai', 'perjantai', 'lauantai', 'sunnuntai'][now.weekday()]}"
        f" {now.day}.{now.month}. aamu. Pidä aamutervehdys, kun joku tulee paikalle. 5-9 lyhyttä lausetta:\n"
        "- tervehdi ja kerro sää lyhyesti oikeilla luvuilla, nuristen\n"
        "- kerro YKSI kiinnostava uutinen otsikoista omin sanoin yhdellä-kahdella lauseella. Valitse mieluiten kevyt tai "
        "arkinen uutinen. Älä vitsaile onnettomuuksista, kuolemista, sodista tai muista vakavista asioista.\n"
        "- jos päivälle on muistutuksia, mainitse ne\n"
        f"- lisäksi tällä kertaa: {extra[0]}; ja {extra[1]}\n" + wisdom + "\n" + "\n\n".join(parts)
    )
    juttu.load_key()
    r = anthropic.Anthropic().messages.create(
        model=juttu.MODEL, max_tokens=16000, system=system, output_config={"effort": "low"},
        messages=[{"role": "user", "content": prompt}])
    juttu.log_cost("aamu", r)
    text =" ".join(b.text for b in r.content if b.type == "text").strip()
    juttu.merkitse_sanotut(text)
    return " ".join(text.split()) or None


def _said_today():
    try:
        return json.loads(TILA.read_text(encoding="utf-8")).get("pvm") == datetime.date.today().isoformat()
    except (OSError, ValueError):
        return False


def wanted_now():
    """Pitäisikö nyt sanoa aamutervehdys?"""
    return AAMU_ALKU <= datetime.datetime.now().hour < AAMU_LOPPU and not _said_today()


def take():
    """Palauttaa tämän aamun tervehdyksen (tekee sen nyt, jos valmista ei ole) ja merkitsee sen sanotuksi."""
    today = datetime.date.today().isoformat()
    with _lock:
        text = _valmis["teksti"] if _valmis["pvm"] == today else None
    if not text:
        text = make_greeting()
    TILA.write_text(json.dumps({"pvm": today}), encoding="utf-8")
    return text


def start_preparer(log=print):
    """Taustasäie: tekee tervehdyksen valmiiksi aamuyöllä, ettei aamulla tarvitse odottaa."""
    def loop():
        while True:
            try:
                today = datetime.date.today().isoformat()
                hour = datetime.datetime.now().hour
                if VALMISTELU_KLO <= hour < AAMU_LOPPU and _valmis["pvm"] != today and not _said_today():
                    text = make_greeting()
                    with _lock:
                        _valmis.update(pvm=today, teksti=text)
                    log(f"aamu valmiina: {text}")
            except Exception as e:
                log(f"aamuvirhe: {e}")
            time.sleep(300)
    threading.Thread(target=loop, daemon=True).start()


if __name__ == "__main__":
    print(make_greeting())
