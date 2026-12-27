# Kouhia, the talking head

[Suomeksi](README.md)

![Kouhia](kuvat/kouhia.jpg)

Kouhia is a grumpy robot head that speaks Finnish. It runs on a Raspberry Pi 4 inside a 3D-printed head. Say "Kouhia", ask something, and it answers out loud.

**Note:** Kouhia listens and speaks only in Finnish, and the code comments and prompts are in Finnish. To use another language you would need to change the prompts, the voice, the speech recognition language, the voice commands and the wake word model.

## What it does

- Detects the wake word "Kouhia" on the device itself
- Answers questions with AI (Claude), searches the web and tells the weather
- Tells jokes and one-liners from your own list, unused ones first
- Gives a morning greeting: weather, a news item, reminders and a quote of the day
- Makes its own remarks during conversations (optional, off by default: `VALIHEITOT` in `asetukset.py`)
- Tries to recognise phone calls and television and stay quiet. Foreign-language TV pauses the remarks for 20 minutes, and saying "Kouhia, puhelu" ("phone call") turns them off for an hour
- Remembers things and gives reminders on time
- Recognises familiar speakers by voice
- Display eyes follow movement and show the time and weather; the teeth glow in time with the speech
- Recognises a person, a cat and a dog if a camera is connected (optional)
- Home Assistant integration (optional), e.g. car charging status and heating

## Parts

| Part | Notes |
|---|---|
| Raspberry Pi 4 | Raspberry Pi OS 64-bit |
| 2 × GC9A01 1.28" round display (240×240, SPI) | eyes |
| WS2812B LED strip, 8 LEDs | teeth |
| USB microphone | or the microphone in a PS Eye camera |
| PAM8403 amplifier and 8 Ω 3 W speaker | from the Pi's 3.5 mm jack |
| HC-SR501 motion sensor | detects movement |
| PS Eye camera | optional |
| 3D-printed head | see below |

The camera is not required. The original plan had only a motion sensor, and the PS Eye is used only because one happened to be lying around. The head was not designed for it, so there is no need to buy one for this. Without a camera the eyes do not follow the direction of movement, and Kouhia does not recognise people, cats or dogs.

### Suggestion: USB sound card and a microphone in the antenna

The best setup would probably be a USB sound card with a small microphone in the head's antenna. There it is further from the speaker and not enclosed in the head, so it should hear speech better. This has not been tried in this head yet.

- Microphone: the program uses a USB sound card if no PS Eye is connected. The card must support 48 kHz recording.
- Speaker: sound goes to the Pi's 3.5 mm jack by default. If you connect the amplifier to the USB sound card, replace the name `Headphones` in the two `aplay` commands in `juttu.py` with the name of your card (see `aplay -l`). Changing the volume by voice only works with the Pi's own jack.

## Wiring

| Device | Pi pin |
|---|---|
| Displays SDA / SCL | 19 (GPIO10) / 23 (GPIO11), shared |
| Displays DC / RST | 22 (GPIO25) / 18 (GPIO24), shared |
| Displays CS | 24 (CE0) and 26 (CE1) |
| Displays VCC / GND | 3.3 V / GND |
| Teeth DIN | 38 (GPIO20), strip power 5 V / GND |
| Motion sensor OUT | 11 (GPIO17) |

Disconnect the power before wiring anything. The program limits the teeth to 500 mA.

Add this to `/boot/firmware/config.txt` and reboot the Pi:

```
dtparam=spi=on
dtoverlay=spi6-1cs
core_freq=500
core_freq_min=500
```

## The head

The head is the [Modular Bender Head](https://www.thingiverse.com/thing:4384974) by xbost, printed at 120 %. Its parts are not included here: download them from the author's page and follow their licence.

The `tulosteet` folder has our own eye rings and locking rings for the GC9A01 displays. They are already the right size, so print them at 100 %.

## Installation

1. Copy this folder to `/home/kouhia/kouhia` on the Pi (user `kouhia`).
2. Install the software:
   ```
   sudo apt install python3-venv libportaudio2 alsa-utils fonts-dejavu-core
   cd ~/kouhia
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
3. Download the models (below).
4. Copy `avain.env.esimerkki` to `avain.env` and fill in the keys: [Claude](https://console.anthropic.com) (paid) and [Groq](https://console.groq.com).
5. Set your town in `asetukset.py`.
6. Try it: `.venv/bin/python silmatesti.py molemmat` (eyes), `.venv/bin/python hampaat.py` (teeth) and `.venv/bin/python kuuntele.py` (Kouhia itself).
7. Start automatically at boot:
   ```
   sudo cp palvelut/*.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now kouhia kouhia-silmat
   ```
8. Nightly notebook update (optional), `crontab -e`:
   ```
   30 3 * * * cd /home/kouhia/kouhia && .venv/bin/python muistikirja.py
   ```

### Models

| File | Folder | Source |
|---|---|---|
| `fi_FI-harri-medium.onnx` and `.onnx.json` | `voices/` | [piper-voices](https://huggingface.co/rhasspy/piper-voices/tree/main/fi/fi_FI/harri/medium) |
| `melspectrogram.onnx`, `embedding_model.onnx` | `mallit/` | [openWakeWord](https://github.com/dscripka/openWakeWord/releases) |
| `3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx` | `mallit/` | [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models) |
| `ssd_mobilenet_v1_12.onnx` | `mallit/` | [ONNX Model Zoo](https://github.com/onnx/models/tree/main/validated/vision/object_detection_segmentation/ssd-mobilenetv1) |
| `herate_kouhia.npz` | `mallit/` | train it yourself on a PC: `python herate_koulutus.py` |

Only the voice is required. Without the wake word model the name is detected more slowly with Whisper, and if another model is missing, that feature is off.

## Privacy

- The wake word, speaker recognition and camera images are processed on the device. Camera images are not saved.
- When the device thinks it heard its name, the sentence is sent to Groq for transcription and the text to Claude. It can sometimes mishear the name.
- After an answer Kouhia listens for about 10 seconds without the name, and speech heard then is also sent.
- Without a Groq key, speech is transcribed on the device, but less accurately on the Pi.
- The remarks (`VALIHEITOT`) are off by default. When on, they send speech from the room even if nobody said the name.
- Conversations (`kuuntele.log`), the notebook, voice fingerprints and wake word samples are stored on the device. The notebook and new conversations are sent to Claude when it updates the notebook and answers.
- Tell your family and guests that the device is listening.

Never publish `avain.env` or `kortti.env`. `.gitignore` leaves them and your household's own data out.

## Licence

MIT, see [LICENSE](LICENSE). The original head model and the downloadable models have their own licences.
