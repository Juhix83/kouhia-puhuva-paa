r"""Kouhian muistikirja: lukee uudet keskustelut kuuntele.log-tiedostosta ja päivittää
muistikirja.txt:n tekoälyllä. Ajetaan kerran yössä (Pi:llä cron, kello 3.30).

Käyttö:  .venv/bin/python muistikirja.py
"""
import datetime
import json

import anthropic

import juttu
import muisti

LOG = juttu.HERE / "kuuntele.log"
BOOK = juttu.HERE / "muistikirja.txt"
STATE = juttu.HERE / "muistikirja_tila.json"  # mihin kohtaan lokia asti on jo luettu
MAX_LINES = 40

SYSTEM = (
    "Olet Kouhian muisti. Kouhia on puhuva robotin pää suomalaisessa kodissa, nyt " + muisti.sijainti() + ". "
    "Saat Kouhian nykyisen muistikirjan ja uusimmat keskustelut. Kirjoita päivitetty muistikirja.\n\n"
    "Muistikirjaan kuuluu: talon ihmiset ja eläimet (nimet, työt, harrastukset, kiinnostuksen kohteet), "
    "mistä jutuista ja vitseistä tykätään ja mistä ei, mitä on pyydetty muistamaan, tulevat menot päivämäärineen, "
    "Kouhian lupaukset ja toistuvat puheenaiheet.\n"
    "ÄLÄ tallenna arkaluonteisia asioita: terveys, salasanat, raha-asiat, riidat, muiden ihmisten yksityisasiat.\n"
    "Puheentunnistus on epätarkka ja mikki kuulee välillä sivullisten puhetta: ohita epäselvät ja merkityksettömät pätkät, "
    "äläkä päättele niistä mitään.\n\n"
    f"Muoto: enintään {MAX_LINES} lyhyttä riviä, jokainen alkaa viivalla. Yhdistä samat asiat, poista vanhentuneet "
    "(esim. menneet menot) ja säilytä vanhat tiedot, jotka ovat yhä voimassa. Kirjoita vain muistikirja, ei mitään muuta."
)


def new_conversations():
    """Palauttaa (uudet rivit, uusi kohta). Vain kysymys/vastaus- ja muisti-rivit."""
    if not LOG.exists():
        return [], 0
    pos = json.loads(STATE.read_text(encoding="utf-8"))["pos"] if STATE.exists() else 0
    data = LOG.read_bytes()
    if pos > len(data):  # loki on tyhjennetty
        pos = 0
    lines = data[pos:].decode("utf-8", errors="replace").splitlines()
    keep = [l for l in lines if " kysymys: " in l or " muisti: " in l]
    return keep, len(data)


def main():
    lines, end = new_conversations()
    if not lines:
        print("Ei uusia keskusteluja.")
        return
    book = BOOK.read_text(encoding="utf-8") if BOOK.exists() else "(tyhjä)"
    today = datetime.date.today()
    juttu.load_key()
    client = anthropic.Anthropic()
    response = client.messages.create(
        model=juttu.MODEL, max_tokens=16000, system=SYSTEM, output_config={"effort": "low"},
        messages=[{"role": "user", "content":
                   f"Tänään on {today.day}.{today.month}.{today.year}.\n\nNYKYINEN MUISTIKIRJA:\n{book}\n\n"
                   f"UUDET KESKUSTELUT (kellonaika, kysymys ja Kouhian vastaus):\n" + "\n".join(lines)}])
    juttu.log_cost("muistikirja", response)
    if response.stop_reason == "refusal":
        print("Tekoäly kieltäytyi, muistikirjaa ei muutettu.")
        return
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    rows = [l.strip() for l in text.splitlines() if l.strip().startswith("-")][:MAX_LINES]
    if not rows:
        print("Tyhjä vastaus, muistikirjaa ei muutettu.")
        return
    BOOK.write_text("\n".join(rows) + "\n", encoding="utf-8")
    STATE.write_text(json.dumps({"pos": end, "paivitetty": today.isoformat()}), encoding="utf-8")
    print(f"Muistikirja päivitetty ({len(lines)} uutta keskustelua, {len(rows)} riviä):")
    print("\n".join(rows))


if __name__ == "__main__":
    main()
