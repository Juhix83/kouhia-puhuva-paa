"""Eteisen valon ohjaus suoraan kotiverkossa: KinCony KC868-A6 -relekortti, rele 6.

Selvä käsky ("laita eteisen valo päälle", "sammuta eteisen valo", "onko eteisen valo päällä") hoidetaan ilman
tekoälyä. Epäselvästi kuultu käsky menee tekoälylle, joka voi käyttää työkalua eteisen_valo.
Tarvitsee kortti.env: KORTTI_IP, KORTTI_AVAIN (kortin Protocol-sivun HTTP Server / request secret).
"""
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

RELE = 6

TOOLS = [{
    "name": "eteisen_valo",
    "description": "Sytyttää tai sammuttaa eteisen valon tai kertoo, onko se päällä. Sytytä tai sammuta VAIN, kun sinulle "
                   "puhuva pyytää sitä selvästi; älä koskaan kuullun keskustelun, puhelun tai television perusteella.",
    "input_schema": {
        "type": "object",
        "properties": {"toiminto": {"type": "string", "enum": ["paalle", "pois", "tila"]}},
        "required": ["toiminto"],
    },
}]

# Puheentunnistus kuulee "eteisen" joskus muodossa "eteen sen" tai "etäisen".
_VALO = re.compile(r"\bet[eä]\w*\W+(\w+\W+)?(valo|lamp)\w*|\beteisenvalo\w*|\b(valo|lamp)\w*\W+(\w+\W+)?etei\w*", re.I)
_POIS = re.compile(r"\b(sammu\w*|pois|kiinni)\b", re.I)
_PAALLE = re.compile(r"\b(päälle|sytyt\w*|palamaan)\b", re.I)
_EI = re.compile(r"\b(älä|onko|oliko|palaako|miksi|kuka|milloin|jos|kun|että)\b", re.I)
_TILA = re.compile(r"\b(onko|palaako)\b", re.I)


def kasky(text):
    """True = sytytä, False = sammuta, None = ei selvä valokäsky."""
    if len(text.split()) > 9 or not _VALO.search(text) or _EI.search(text):
        return None
    pois, paalle = bool(_POIS.search(text)), bool(_PAALLE.search(text))
    return None if pois == paalle else paalle


def kysyy_tilaa(text):
    return len(text.split()) <= 9 and bool(_VALO.search(text) and _TILA.search(text))


def _kortti(cmd, id_=0, value=0):
    e = dict(r.strip().split("=", 1) for r in (Path(__file__).parent / "kortti.env").read_text().splitlines() if "=" in r)
    q = urllib.parse.urlencode({"secret": e["KORTTI_AVAIN"], "cmd": cmd, "id": id_, "value": value})
    with urllib.request.urlopen(f"http://{e['KORTTI_IP']}/ctrl.cgi?{q}", timeout=5) as r:
        d = json.load(r)
    if d.get("status") != "success":
        raise RuntimeError(f"kortti: {d.get('status')}")
    return d


def paalla():
    """Onko valo nyt päällä (releen todellinen tila)."""
    return _kortti("get_outputs")["outputs"][RELE - 1] == 1


def aseta(paalle):
    """Kytkee valon ja tarkistaa, että rele vaihtui. Heittää poikkeuksen, jos ei onnistunut."""
    _kortti("set_output", RELE, int(paalle))
    if paalla() != paalle:
        raise RuntimeError("rele ei vaihtunut")


def handle_tool(name, args):
    t = args.get("toiminto")
    if t in ("paalle", "pois"):
        aseta(t == "paalle")
    return "Eteisen valo on nyt " + ("päällä." if paalla() else "pois päältä.")
