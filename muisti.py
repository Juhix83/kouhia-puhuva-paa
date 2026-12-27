"""Kouhian pysyvä muisti: asiat muistikirjaan heti (ei vasta yöllä) ja oma sijainti talossa.

muistikirja.txt ja sijainti.txt: oikeat kopiot ovat vain Pi:llä (älä kirjoita PC:ltä päälle).
Yöllinen muistikirja.py tiivistää muistikirjan edelleen (max 40 riviä).
"""
import datetime
import threading
from pathlib import Path

HERE = Path(__file__).parent
BOOK = HERE / "muistikirja.txt"
PLACE = HERE / "sijainti.txt"
DEFAULT_PLACE = "olohuoneen pöydällä"
_lock = threading.Lock()

TOOLS = [
    {
        "name": "muista_asia",
        "description": "Tallentaa pysyvän tiedon talosta tai ihmisistä muistikirjaan HETI (esim. 'Matti on lomalla ensi viikon', "
                       "'Maija ei tykkää korianterista'). Käytä, kun sinua pyydetään muistamaan jotain tai kun sinulle "
                       "kerrotaan selvä pysyvä tieto. Älä tallenna arkaluonteisia asioita (terveys, salasanat, rahat).",
        "input_schema": {
            "type": "object",
            "properties": {"teksti": {"type": "string", "description": "Lyhyt asiallinen lause muistikirjaan"}},
            "required": ["teksti"],
        },
    },
    {
        "name": "unohda_asia",
        "description": "Poistaa muistikirjasta rivit, joissa esiintyy annettu hakusana. Käytä, kun tieto on vanhentunut tai väärä.",
        "input_schema": {
            "type": "object",
            "properties": {"hakusana": {"type": "string"}},
            "required": ["hakusana"],
        },
    },
    {
        "name": "aseta_sijainti",
        "description": "Päivittää, missä päin taloa sinä (Kouhia) olet, kun joku kertoo sinun olevan muualla tai siirtävän sinut "
                       "(esim. 'olohuoneen pöydällä', 'keittiössä sivupöydällä'). Tämä on totta, ei leikkiä.",
        "input_schema": {
            "type": "object",
            "properties": {"paikka": {"type": "string", "description": "Paikka lyhyesti, sanamuoto 'missä': esim. 'keittiössä'"}},
            "required": ["paikka"],
        },
    },
]


def sijainti():
    try:
        p = PLACE.read_text(encoding="utf-8").strip()
        return p or DEFAULT_PLACE
    except OSError:
        return DEFAULT_PLACE


def handle_tool(name, args):
    with _lock:
        if name == "muista_asia":
            text = " ".join(str(args.get("teksti", "")).split())
            if not text:
                return "Tyhjä teksti, ei tallennettu."
            lines = BOOK.read_text(encoding="utf-8").splitlines() if BOOK.exists() else []
            if any(text.lower() in l.lower() for l in lines):
                return "Tämä on jo muistikirjassa."
            d = datetime.date.today()
            stamp = f"{d.day}.{d.month}."
            lines.append(f"- {text} ({stamp})")
            BOOK.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return "Tallennettu muistikirjaan."
        if name == "unohda_asia":
            word = str(args.get("hakusana", "")).strip().lower()
            if len(word) < 3 or not BOOK.exists():
                return "Ei poistettavaa."
            lines = BOOK.read_text(encoding="utf-8").splitlines()
            keep = [l for l in lines if word not in l.lower()]
            BOOK.write_text("\n".join(keep) + "\n", encoding="utf-8")
            return f"Poistettu {len(lines) - len(keep)} riviä."
        if name == "aseta_sijainti":
            place = " ".join(str(args.get("paikka", "")).split())
            if not place:
                return "Paikka puuttuu."
            PLACE.write_text(place + "\n", encoding="utf-8")
            return f"Sijainti päivitetty: {place}."
    return f"Tuntematon työkalu {name}."
