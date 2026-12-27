"""Auton (Ioniq 5) lämmityksen käynnistys ja lopetus Home Assistantin kautta (kia_uvo).

Selvä käsky ("laita auton lämmitys päälle", "sammuta auton lämmitys") hoidetaan ilman tekoälyä (kasky()).
Jos käskyssä on asteita tai minuutteja, se menee tekoälylle, joka käyttää työkalua auton_lammitys.
Käsky kulkee Hyundain palvelimen kautta ja kestää, joten se lähetetään taustalla. Kouhia ilmoittaa ääneen,
jos käsky epäonnistuu tai auto ei vahvista sitä. Ei force_updatea: se kuluttaisi auton 12 V akkua.
"""
import json
import re
import threading
import time
import urllib.error
import urllib.request

import asetukset
import auto

ASTEET, MINUUTIT = 22, 20        # oletukset
KYTKIN = "switch.ioniq_5_climate"
ILMASTOINTI = "climate.ioniq_5_climate_control"
ilmoita = None                   # kuuntele.main asettaa: puhuu ilmoituksen ääneen
_kesken = threading.Lock()
_oma = 0.0                       # milloin Kouhia itse viimeksi käynnisti lämmityksen (siitä ei ilmoiteta uudestaan)
HILJAISTA = (22, 6)              # näinä tunteina muualta käynnistetystä lämmityksestä ei ilmoiteta

TOOLS = [{
    "name": "auton_lammitys",
    "description": "Käynnistää tai lopettaa talon auton (Ioniq 5) lämmityksen HETI. Ei osaa ajastaa: jos pyydetään "
                   "myöhemmäksi, kerro se äläkä käynnistä. Käytä VAIN, kun sinulle puhuva pyytää sitä selvästi; älä koskaan "
                   "kuullun keskustelun tai television perusteella. Käsky menee perille noin minuutissa: sano, että "
                   "käsky lähti, älä väitä lämmityksen jo olevan päällä.",
    "input_schema": {
        "type": "object",
        "properties": {
            "toiminto": {"type": "string", "enum": ["paalle", "pois"]},
            "asteet": {"type": "number", "description": f"Lämpötila 16-28, oletus {ASTEET}"},
            "minuutit": {"type": "integer", "description": f"Kesto 5-30, oletus {MINUUTIT}"},
        },
        "required": ["toiminto"],
    },
}]

_AUTO = re.compile(r"\b(auto(n|a|on)?|aato(n|a)?|aaton|aatto(n|a)?|ioni\w*)\b", re.I)
_LAMPO = re.compile(r"\b(esi)?(lämmi\w*|lämpi\w*)|\bilmastoin\w*", re.I)
_POIS = re.compile(r"\b(sammuta\w*|pois|lopeta\w*|kiinni)\b", re.I)
_PAALLE = re.compile(r"\b(päälle|käynnistä|laita|pistä|aloita|lämmitä)\b", re.I)
_EI = re.compile(r"\d|\b(älä|onko|oliko|miksi|kuka|milloin|koska|jos|kun|että|aste\w*|minuut\w*|tunni\w*|tunti\w*|kello\w*|"
                 r"huomen\w*|aamu\w*|ill\w*|yöll\w*|kohta|myöhemmin|ajasta\w*)\b", re.I)


def kasky(text):
    """True = käynnistä, False = lopeta, None = ei selvä lämmityskäsky."""
    if len(text.split()) > 9 or not (_AUTO.search(text) and _LAMPO.search(text)) or _EI.search(text):
        return None
    if _POIS.search(text):
        return False
    return True if _PAALLE.search(text) else None


def _post(polku, data, timeout):
    e = auto._env()
    req = urllib.request.Request(f"{e.get('HA_URL', asetukset.HA_URL).rstrip('/')}/api/{polku}",
                                 data=json.dumps(data).encode(),
                                 headers={"Authorization": "Bearer " + e["HA_TOKEN"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode()


def _pakkasta():
    """Alle +4 astetta (tai lämpötila ei tiedossa): huurteenpoisto mukaan."""
    try:
        t = _post("template", {"template": "{{ state_attr((states.weather|first).entity_id, 'temperature') }}"}, 10)
        return float(t) < 4
    except Exception:
        return True


def laheta(paalle, asteet=ASTEET, minuutit=MINUUTIT):
    """Lähettää käskyn autolle ja odottaa, että Home Assistant hyväksyy sen."""
    laite = _post("template", {"template": "{{ device_id('" + KYTKIN + "') }}"}, 10).strip()
    data = {"device_id": laite}
    if paalle:
        try:   # Home Assistantin sääntö kytkee laturin päälle, jos johto on kiinni
            _post("events/kouhia_esilammitys", {}, 10)
        except Exception as e:
            print(f"  laturin herätys ei onnistunut: {e}", flush=True)
        kylma = _pakkasta()
        data.update(climate=True, temperature=asteet, duration=minuutit, defrost=kylma, heating="1" if kylma else "0")
    _post("services/kia_uvo/" + ("start_climate" if paalle else "stop_climate"), data, 120)
    return laite


def _tausta(paalle, asteet, minuutit, log):
    sana = "päälle" if paalle else "pois"
    try:
        try:
            laite = laheta(paalle, asteet, minuutit)
        except Exception as e:
            print(f"  auton lämmitys ei onnistunut: {e}", flush=True)
            log(f"auton lämmitys {sana}: VIRHE {e}")
            if ilmoita:
                ilmoita(f"Auton lämmitys ei mennyt {sana}. Auto tai Hyundain palvelu ei totellut.")
            return
        for odota in (45, 60, 75):
            time.sleep(odota)
            try:
                _post("services/kia_uvo/update", {"device_id": laite}, 60)
                if (auto._ha(KYTKIN)["state"] == "on") == paalle:
                    print(f"  auton lämmitys {sana}: auto vahvisti", flush=True)
                    log(f"auton lämmitys {sana}: vahvistettu")
                    return
            except Exception as e:
                print(f"  auton tilaa ei saatu: {e}", flush=True)
        log(f"auton lämmitys {sana}: ei vahvistusta")
        if ilmoita:
            ilmoita(f"En saanut autosta vahvistusta, menikö lämmitys {sana}. Tarkista puhelimesta.")
    finally:
        _kesken.release()


def aloita(paalle, asteet=None, minuutit=None, log=print):
    """Käynnistää lähetyksen taustalla. False = edellinen käsky on vielä kesken."""
    if not _kesken.acquire(blocking=False):
        return False
    global _oma
    if paalle:
        _oma = time.time()
    asteet = min(max(float(asteet or ASTEET), 16), 28)
    minuutit = min(max(int(minuutit or MINUUTIT), 5), 30)
    threading.Thread(target=_tausta, args=(paalle, asteet, minuutit, log), daemon=True).start()
    return True


def ilmoitus(laturi):
    """Mitä sanotaan, kun lämmitys on käynnistetty muualta. laturi = sensor.laturi_status."""
    if laturi == "charging":
        return "Auton lämmitys meni päälle, ja lataus on päällä."
    if laturi in ("available", "fault_unplugged"):
        return "Auton lämmitys meni päälle. Johto ei ole kiinni, joten se syö akkua."
    if laturi in ("waiting", "plugged_in", "paused", "charged"):
        return "Auton lämmitys meni päälle. Johto on kiinni, mutta auto ei juuri nyt lataa."
    return "Auton lämmitys meni päälle."


def nappi(ev):
    """Onko Home Assistantin tapahtuma (call_service) auton lämmityksen käynnistys?"""
    if ev.get("event_type") != "call_service":
        return False
    d = ev.get("data", {})
    palvelu, sd = f"{d.get('domain')}.{d.get('service')}", d.get("service_data") or {}
    if palvelu == "kia_uvo.start_climate":
        return True
    kohde = sd.get("entity_id") or []
    kohde = [kohde] if isinstance(kohde, str) else kohde
    if KYTKIN in kohde:
        return palvelu in ("switch.turn_on", "switch.toggle", "homeassistant.turn_on", "homeassistant.toggle")
    if ILMASTOINTI in kohde:
        return palvelu == "climate.turn_on" or (palvelu == "climate.set_hvac_mode" and sd.get("hvac_mode") != "off")
    return False


class Vahti:
    """Kertoo ääneen, kun lämmitys käynnistetään muualta kuin Kouhiasta.

    Home Assistantin nappi: HA lähettää tiedon heti (kuuntele_nappia). Hyundain sovellus: tieto tulee vasta, kun HA
    hakee auton tilan (30 min välein, seuraa_tilaa). Kouhia ei tee tätä varten omia Bluelink-hakuja."""

    def __init__(self, log):
        self.log = log
        self.lampo = None

    def kaynnista(self):
        for f in (self.kuuntele_nappia, self.seuraa_tilaa):
            threading.Thread(target=f, daemon=True).start()

    def kerro(self, mista):
        global _oma
        _oma = time.time()       # samasta lämmityksestä ei ilmoiteta kahdesti
        time.sleep(10)           # laturisääntö ehtii kytkeä laturin
        teksti = ilmoitus(auto._ha("sensor.laturi_status")["state"])
        self.log(f"auton lämmitys käynnistetty ({mista}): {teksti}")
        h = time.localtime().tm_hour
        if ilmoita and not (h >= HILJAISTA[0] or h < HILJAISTA[1]):
            ilmoita(teksti)

    def askel(self, now, lampo):
        """Palauttaa True, jos auton tila vaihtui päälle eikä siitä ole jo kerrottu."""
        uusi = lampo == "on" and self.lampo == "off" and now - _oma > 1800
        if lampo in ("on", "off"):
            self.lampo = lampo
        return uusi

    def seuraa_tilaa(self):
        while True:
            time.sleep(15)
            try:
                if self.askel(time.time(), auto._ha(KYTKIN)["state"]):
                    self.kerro("auton tila")
            except Exception as e:
                print(f"  lämmitysvahti: {e}", flush=True)
                time.sleep(60)

    def kuuntele_nappia(self):
        """Pysyvä yhteys Home Assistantiin: se lähettää tiedon heti, kun jotain ohjataan."""
        while True:
            try:
                e = auto._env()
                req = urllib.request.Request(
                    f"{e.get('HA_URL', asetukset.HA_URL).rstrip('/')}/api/stream?restrict=call_service",
                    headers={"Authorization": "Bearer " + e["HA_TOKEN"]})
                with urllib.request.urlopen(req, timeout=120) as r:   # HA lähettää elonmerkin 50 s välein
                    for rivi in r:
                        if rivi.startswith(b"data: {") and nappi(json.loads(rivi[6:])) and time.time() - _oma > 60:
                            self.kerro("Home Assistant")
            except Exception as e:
                print(f"  lämmitysnapin kuuntelu katkesi: {e}", flush=True)
            time.sleep(15)


def handle_tool(name, args, log=print):
    t = args.get("toiminto")
    if t not in ("paalle", "pois"):
        return "Puuttuu tieto, käynnistetäänkö vai lopetetaanko."
    if not aloita(t == "paalle", args.get("asteet"), args.get("minuutit"), log):
        return "Edellinen käsky autolle on vielä kesken, uutta ei lähetetty. Pyydä yrittämään parin minuutin päästä."
    return "Käsky lähti autolle, vahvistus voi kestää pari minuuttia. Jos se ei onnistu, siitä ilmoitetaan ääneen."
