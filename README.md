# Kouhia puhuva pää

[In English](README.en.md)

![Kouhia](kuvat/kouhia.jpg)

Kouhia on suomea puhuva, jurnuttava robottipää. Sen sisällä on Raspberry Pi 4. Sano "Kouhia" ja kysy jotain, niin se vastaa ääneen.

## Mitä se osaa

- Herätyssana "Kouhia" tunnistetaan laitteessa itsessään
- Vastaa kysymyksiin tekoälyllä (Claude), hakee tietoa verkosta ja kertoo sään
- Kertoo vitsejä ja heittoja omalta listalta, ja sanomattomat tulevat ensin
- Pitää aamutervehdyksen: sää, uutinen, muistutukset ja päivän viisaus
- Heittää omia juttujaan keskustelun väliin (valinnainen, oletuksena pois: `VALIHEITOT` tiedostossa `asetukset.py`)
- Yrittää tunnistaa puhelun ja television ja olla silloin hiljaa. Vieraskielisestä televisiosta väliheitot menevät 20 minuutin tauolle, ja sanomalla "Kouhia, puhelu" ne saa pois tunniksi
- Muistaa asioita ja muistuttaa ajallaan
- Tunnistaa tutut puhujat äänestä
- Näyttösilmät seuraavat liikettä ja näyttävät kellon ja sään; hampaat hehkuvat puheen tahdissa
- Tunnistaa ihmisen, kissan ja koiran, jos kamera on kytketty (valinnainen)
- Home Assistant -integraatio (valinnainen): esim. auton lataustiedot ja lämmitys

## Osat

| Osa | Huomio |
|---|---|
| Raspberry Pi 4 | Raspberry Pi OS 64-bit |
| 2 × GC9A01 1,28" pyöreä näyttö (240×240, SPI) | silmät |
| WS2812B-LED-nauha, 8 LEDiä | hampaat |
| USB-mikrofoni | tai PS Eye -kameran oma mikrofoni |
| PAM8403-vahvistin ja 8 Ω 3 W kaiutin | Pin 3,5 mm:n liitännästä |
| HC-SR501-liiketunnistin | huomaa liikkeen |
| PS Eye -kamera | valinnainen |
| 3D-tulostettu pää | katso alla |

Kamera ei ole pakollinen. Alkuperäisessä suunnitelmassa oli vain liiketunnistin, ja PS Eye on käytössä vain siksi, että sellainen sattui olemaan valmiina. Päätä ei ole suunniteltu sille, joten sitä ei kannata hankkia tätä varten. Ilman kameraa silmät eivät seuraa liikkeen suuntaa, eikä Kouhia tunnista ihmistä, kissaa tai koiraa.

### Suositus: USB-äänikortti ja mikrofoni antenniin

Paras ratkaisu olisi USB-äänikortti ja siihen kytketty pieni mikrofoni pään antennissa. Antennissa mikrofoni on kauempana kaiuttimesta eikä jää pään sisään, joten sen pitäisi kuulla puhe paremmin. Tätä ei ole vielä kokeiltu tässä päässä.

- Mikrofoni: ohjelma käyttää USB-äänikorttia, jos PS Eye ei ole kytkettynä. Kortin pitää tukea 48 kHz:n äänitystä.
- Kaiutin: ääni menee oletuksena Pin 3,5 mm:n liitäntään. Jos kytket vahvistimen USB-äänikorttiin, vaihda `juttu.py`:n kahteen `aplay`-komentoon `Headphones`-nimen tilalle oman korttisi nimi (näet sen komennolla `aplay -l`). Äänenvoimakkuuden säätö puheella toimii vain Pin omassa liitännässä.

## Kytkennät

| Laite | Pin nasta |
|---|---|
| Näytöt SDA / SCL | 19 (GPIO10) / 23 (GPIO11), yhteiset |
| Näytöt DC / RST | 22 (GPIO25) / 18 (GPIO24), yhteiset |
| Näyttöjen CS | 24 (CE0) ja 26 (CE1) |
| Näytöt VCC / GND | 3,3 V / GND |
| Hampaat DIN | 38 (GPIO20), nauhan virta 5 V / GND |
| Liiketunnistin OUT | 11 (GPIO17) |

Irrota virta ennen kuin kytket mitään. Ohjelma rajoittaa hampaiden virran 500 mA:iin.

Lisää tiedostoon `/boot/firmware/config.txt` ja käynnistä Pi uudelleen:

```
dtparam=spi=on
dtoverlay=spi6-1cs
core_freq=500
core_freq_min=500
```

## Pää

Pää on xbostin [Modular Bender Head](https://www.thingiverse.com/thing:4384974) tulostettuna 120 % koossa. Sen osat eivät ole tässä
projektissa: lataa ne tekijän sivulta ja noudata sen lisenssiä.

Kansiossa `tulosteet` ovat itse suunnitellut silmärenkaat ja lukitusrenkaat GC9A01-näytöille. Ne ovat valmiiksi oikean kokoisia, joten tulosta ne 100 % koossa.

## Asennus

1. Kopioi tämä kansio Pi:lle paikkaan `/home/kouhia/kouhia` (käyttäjä `kouhia`).
2. Asenna ohjelmat:
   ```
   sudo apt install python3-venv libportaudio2 alsa-utils fonts-dejavu-core
   cd ~/kouhia
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
3. Lataa mallit (alla).
4. Kopioi `avain.env.esimerkki` nimelle `avain.env` ja täytä avaimet: [Claude](https://console.anthropic.com) (maksullinen) ja [Groq](https://console.groq.com).
5. Vaihda paikkakunta tiedostoon `asetukset.py`.
6. Kokeile: `.venv/bin/python silmatesti.py molemmat`, `.venv/bin/python hampaat.py` ja `.venv/bin/python kuuntele.py`.
7. Käynnistymään itsestään:
   ```
   sudo cp palvelut/*.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now kouhia kouhia-silmat
   ```
8. Muistikirjan yöllinen päivitys (valinnainen), `crontab -e`:
   ```
   30 3 * * * cd /home/kouhia/kouhia && .venv/bin/python muistikirja.py
   ```

### Mallit

| Tiedosto | Kansio | Mistä |
|---|---|---|
| `fi_FI-harri-medium.onnx` ja `.onnx.json` | `voices/` | [piper-voices](https://huggingface.co/rhasspy/piper-voices/tree/main/fi/fi_FI/harri/medium) |
| `melspectrogram.onnx`, `embedding_model.onnx` | `mallit/` | [openWakeWord](https://github.com/dscripka/openWakeWord/releases) |
| `3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx` | `mallit/` | [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models) |
| `ssd_mobilenet_v1_12.onnx` | `mallit/` | [ONNX Model Zoo](https://github.com/onnx/models/tree/main/validated/vision/object_detection_segmentation/ssd-mobilenetv1) |
| `herate_kouhia.npz` | `mallit/` | kouluta itse PC:llä: `python herate_koulutus.py` |

Vain puheääni on pakollinen. Ilman herätyssanamallia nimi tunnistetaan hitaammin Whisperillä, ja muiden mallien puuttuessa kyseinen toiminto on pois.

## Yksityisyys

- Herätyssana, puhujan tunnistus ja kamerakuva käsitellään laitteessa. Kamerakuvia ei tallenneta.
- Kun laite tulkitsee kuulleensa nimen, lause lähetetään Groqille tekstiksi ja teksti Claudelle. Laite voi joskus kuulla nimen väärin.
- Vastauksen jälkeen Kouhia kuuntelee noin 10 sekuntia ilman nimeä, ja silloinkin kuultu puhe lähetetään.
- Jos Groq-avainta ei ole, puhe tunnistetaan laitteessa, mutta Pi:llä huonommin.
- Väliheitot (`VALIHEITOT`) ovat oletuksena pois. Päällä ne lähettävät huoneen puhetta ilman nimeäkin.
- Keskustelut (`kuuntele.log`), muistikirja, äänten sormenjäljet ja herätyssananäytteet jäävät laitteeseen. Muistikirja ja uudet keskustelut lähetetään Claudelle, kun se päivittää muistikirjan ja vastaa.
- Kerro kodin väelle ja vieraille, että laite kuuntelee.

Älä julkaise tiedostoja `avain.env` ja `kortti.env`. `.gitignore` jättää ne ja talon omat tiedot pois.

## Lisenssi

MIT, katso [LICENSE](LICENSE). Pään alkuperäisellä mallilla ja ladattavilla malleilla on omat lisenssinsä.
