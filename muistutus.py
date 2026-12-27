"""Kouhian muistutukset: tekoäly tallentaa ne työkalulla, taustasäie sanoo ne ääneen ajallaan.

Muistutukset ovat tiedostossa muistutukset.json (vain Pi:llä on se oikea).
"""
import datetime
import json
import random
import threading
import time

import juttu

FILE = juttu.HERE / "muistutukset.json"
LATE_LIMIT = datetime.timedelta(hours=6)  # jos Pi oli pois päältä, vanhemmat kuin tämä jätetään sanomatta
_lock = threading.Lock()

TOOLS = [
    {
        "name": "aseta_muistutus",
        "description": "Tallentaa muistutuksen, jonka Kouhia sanoo ääneen annettuna aikana. "
                       "Käytä, kun sinua pyydetään muistuttamaan jostain. Jos aika on epätarkka (esim. 'huomenna aamulla'), "
                       "valitse järkevä kellonaika ja kerro se vastauksessasi.",
        "input_schema": {
            "type": "object",
            "properties": {
                "aika": {"type": "string", "description": "Paikallinen aika muodossa YYYY-MM-DDTHH:MM"},
                "teksti": {"type": "string",
                           "description": "Mitä sanotaan ääneen, lyhyesti puhekielellä, esim. 'hammaslääkäri kahdeksalta'"},
            },
            "required": ["aika", "teksti"],
        },
    },
    {
        "name": "muistutukset",
        "description": "Palauttaa tulevat muistutukset numeroineen. Jos annat poista-numeron, poistaa sen muistutuksen.",
        "input_schema": {
            "type": "object",
            "properties": {"poista": {"type": "integer", "description": "Poistettavan muistutuksen numero"}},
        },
    },
]


def _load():
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _save(items):
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FILE)


def handle_tool(name, args):
    """Suorittaa tekoälyn työkalukutsun. Palauttaa tekstin tekoälylle."""
    with _lock:
        items = _load()
        if name == "aseta_muistutus":
            try:
                when = datetime.datetime.fromisoformat(args["aika"])
            except (KeyError, ValueError):
                return "Virhe: aika pitää antaa muodossa YYYY-MM-DDTHH:MM."
            if when < datetime.datetime.now() - datetime.timedelta(minutes=1):
                return "Virhe: aika on jo mennyt."
            same = [i for i in items if i["aika"] == when.isoformat(timespec="minutes")]
            if same:  # ei tuplia: samalle minuutille on jo muistutus
                return f"Muistutus {same[0]['nro']} on jo tallessa samalle ajalle: {same[0]['teksti']}. Uutta ei lisätty."
            num = max((i["nro"] for i in items), default=0) + 1
            items.append({"nro": num, "aika": when.isoformat(timespec="minutes"), "teksti": args.get("teksti", "")})
            _save(items)
            return f"Tallennettu muistutus {num}: {when:%d.%m.%Y %H:%M} {args.get('teksti', '')}"
        if name == "muistutukset":
            if "poista" in args:
                left = [i for i in items if i["nro"] != args["poista"]]
                if len(left) == len(items):
                    return f"Muistutusta {args['poista']} ei ole."
                _save(left)
                return f"Muistutus {args['poista']} poistettu."
            if not items:
                return "Ei muistutuksia."
            return "\n".join(f"{i['nro']}: {i['aika'].replace('T', ' ')} {i['teksti']}" for i in sorted(items, key=lambda i: i["aika"]))
    return f"Tuntematon työkalu {name}."


def due():
    """Ottaa listalta muistutukset, joiden aika on tullut. Palauttaa [(teksti, myöhässä_bool)]."""
    now = datetime.datetime.now()
    with _lock:
        items = _load()
        ready = [i for i in items if datetime.datetime.fromisoformat(i["aika"]) <= now]
        if not ready:
            return []
        _save([i for i in items if i not in ready])
    out = []
    for i in ready:
        late = now - datetime.datetime.fromisoformat(i["aika"])
        if late <= LATE_LIMIT:
            out.append((i["teksti"], late > datetime.timedelta(minutes=5)))
    return out


def _show(text):
    """Silmäpalvelu näyttää sanottavan muistutuksen näytöillä (silmapalvelu.py lukee tämän)."""
    import json as _json
    import tempfile
    from pathlib import Path
    try:
        path = Path(tempfile.gettempdir()) / "kouhia_muistutus.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(_json.dumps({"aika": time.time(), "teksti": text}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


ALKU = ["Muistutus:", "Hei, muistutus:", "Kuulkaas, muistutus:", "Muistatko? Nyt pitäisi:", "Älä sitten unohda:"]


def start(say, log=print):
    """Käynnistää taustasäikeen. say(teksti) sanoo ääneen."""
    def loop():
        while True:
            try:
                for text, late in due():
                    line = (f"Unohtui muistuttaa ajallaan, mutta: {text}" if late
                            else f"{random.choice(ALKU)} {text}")
                    log(f"muistutus: {line}")
                    _show(text)
                    say(line)
            except Exception as e:  # säie ei saa kuolla
                log(f"muistutusvirhe: {e}")
            time.sleep(10)
    threading.Thread(target=loop, daemon=True).start()
