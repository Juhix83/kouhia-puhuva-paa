"""Auton (Ioniq 5) ja laturin tiedot Home Assistantista Kouhialle. VAIN LUKU: lämmitystä ohjaa lammitys.py.

Tarvitsee avain.env: HA_URL, HA_TOKEN.
"""
import datetime as dt
import json
import urllib.request
from pathlib import Path

import asetukset

HERE = Path(__file__).parent
PAIVAT = ["maanantai", "tiistai", "keskiviikko", "torstai", "perjantai", "lauantai", "sunnuntai"]

TOOLS = [{
    "name": "auton_tiedot",
    "description": "Hakee talon sähköauton (Hyundai Ioniq 5) tiedot Home Assistantista: seuraava ajastettu lähtöaika "
                   "ja esilämmitys, akun varaus ja toimintamatka, onko auto laturissa, milloin lataus on ajastettu ja onko auton lämmitys päällä. "
                   "Käytä aina, kun kysytään autosta, lähtöajasta, latauksesta tai akusta. Vain luku.",
    "input_schema": {"type": "object", "properties": {}},
}]


def _env():
    d = {}
    p = HERE / "avain.env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                d[k.strip()] = v.strip().strip('"')
    return d


def _ha(entity):
    e = _env()
    req = urllib.request.Request(f"{e.get('HA_URL', asetukset.HA_URL)}/api/states/{entity}",
                                 headers={"Authorization": "Bearer " + e["HA_TOKEN"]})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def _when_text(when):
    today = dt.date.today()
    if when.date() == today:
        day = "tänään"
    elif when.date() == today + dt.timedelta(days=1):
        day = "huomenna"
    else:
        day = PAIVAT[when.weekday()]
    return f"{day} kello {when:%H.%M}"


def departures():
    """Päällä olevat lähdöt: lista (seuraava aika, päivät-teksti, ilmasto)."""
    now = dt.datetime.now()
    out = []
    for n, nimi in ((1, "first"), (2, "second")):
        if _ha(f"switch.ioniq_5_ev_scheduled_departure_{n}")["state"] != "on":
            continue
        hh, mm = _ha(f"sensor.ioniq_5_ev_{nimi}_scheduled_departure_time")["state"].split(":")[:2]
        days = sorted({int(d) for d in _ha(f"sensor.ioniq_5_{nimi}_departure_days")["state"].replace(" ", "").split(",") if d})
        nxt = None
        for add in range(8):
            day = now.date() + dt.timedelta(days=add)
            when = dt.datetime.combine(day, dt.time(int(hh), int(mm)))
            if when > now and (day.weekday() + 1) % 7 in days:
                nxt = when
                break
        ilmasto = []
        try:
            if _ha(f"switch.ioniq_5_{nimi}_departure_climate")["state"] == "on":
                t = _ha(f"sensor.ioniq_5_{nimi}_departure_climate_temperature")["state"]
                ilmasto.append(f"esilämmitys {round(float(t))} astetta")
            if _ha(f"switch.ioniq_5_{nimi}_departure_defrost")["state"] == "on":
                ilmasto.append("huurteenpoisto")
        except Exception:
            pass
        # päivät 0 = su ... 6 = la
        names = [PAIVAT[(d - 1) % 7] for d in days]
        days_txt = "arkipäivisin" if days == [1, 2, 3, 4, 5] else "joka päivä" if len(days) == 7 else ", ".join(names)
        out.append((nxt, days_txt, ", ".join(ilmasto)))
    return out


def summary():
    lines = []
    try:
        bat = _ha("sensor.ioniq_5_ev_battery_level")["state"]
        rng = _ha("sensor.ioniq_5_ev_range")["state"]
        lines.append(f"Akku {bat} prosenttia, toimintamatka noin {float(rng):.0f} kilometriä.")
    except Exception as e:
        lines.append(f"Akun tietoa ei saatu ({e}).")
    try:
        lampo = {"on": "päällä", "off": "pois päältä"}.get(_ha("switch.ioniq_5_climate")["state"])
        if lampo:
            lines.append(f"Auton lämmitys on viimeisimmän tiedon mukaan {lampo}.")
    except Exception:
        pass
    try:
        deps = departures()
        if not deps:
            lines.append("Autoon ei ole ajastettu lähtöaikaa.")
        for nxt, days_txt, ilmasto in deps:
            t = f"Ajastettu lähtö {days_txt}"
            t += f", seuraava {_when_text(nxt)}" if nxt else ""
            t += f" ({ilmasto})." if ilmasto else "."
            lines.append(t)
    except Exception as e:
        lines.append(f"Lähtöaikoja ei saatu ({e}).")
    try:
        status = _ha("sensor.laturi_status")["state"]
        if status == "available":
            lines.append("Auto ei ole laturissa.")
        else:
            plan = _ha("sensor.ev_smart_charging_charging")
            a = plan["attributes"]
            if plan["state"] == "on" or status == "charging":
                lines.append("Auto latautuu parhaillaan.")
            elif status == "charged":
                lines.append("Auto on laturissa ja lataus on valmis.")
            elif str(a.get("charging_is_planned")) == "True" and a.get("charging_start_time"):
                s = dt.datetime.fromisoformat(a["charging_start_time"]).astimezone().replace(tzinfo=None)
                e = dt.datetime.fromisoformat(a["charging_stop_time"]).astimezone().replace(tzinfo=None)
                lines.append(f"Auto on laturissa, lataus ajastettu {_when_text(s)} - {e:%H.%M}.")
            else:
                lines.append("Auto on laturissa, latausta ei tarvita nyt.")
    except Exception as e:
        lines.append(f"Laturin tietoa ei saatu ({e}).")
    return " ".join(lines)


def handle_tool(name, args):
    return summary()


if __name__ == "__main__":
    print(summary())
