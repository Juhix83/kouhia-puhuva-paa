"""Kouhian puhujantunnistus: kuka puhuu?

Jokaisesta Kouhialle puhutusta lauseesta lasketaan tällä koneella äänen "sormenjälki"
(192 luvun vektori, CAM++-malli sherpa-onnx-kirjastolla). Sormenjäljet tallennetaan vain
aanet.json-tiedostoon tällä koneella, eikä niitä lähetetä minnekään.

Tuntematon ääni -> Kouhia kysyy, kuka puhuu, ja tekoäly tallentaa nimen työkalulla tallenna_aani.
"""
import json
import threading
import time

import numpy as np

import juttu

MODEL = juttu.HERE / "mallit" / "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
FILE = juttu.HERE / "aanet.json"
RATE = 16000

MATCH = 0.45      # tätä samankaltaisempi = tuttu ääni
UNKNOWN = 0.30    # tätä erilaisempi kuin kaikki tutut = tuntematon (välissä: epävarma, ei kysytä)
LEARN = 0.60      # näin varma tunnistus lisätään henkilön näytteisiin (ääni oppii pikkuhiljaa)
MIN_S = 1.0       # lyhyemmistä pätkistä ei tunnisteta
MAX_PER = 30      # näytteitä per henkilö
ASK_EVERY = 600   # tuntemattomalta kysytään nimeä enintään kerran 10 minuutissa
PENDING_S = 180   # tuntemattomat näytteet odottavat nimeä 3 minuuttia

TOOLS = [{
    "name": "tallenna_aani",
    "description": "Tallentaa juuri puhuneen ihmisen äänen annetulla nimellä, jotta Kouhia tunnistaa hänet jatkossa. "
                   "Käytä, kun tuntematon puhuja kertoo nimensä (esim. 'Maija' tai 'mä oon Maija'), tai kun puhuja "
                   "sanoo, että tunnistit hänet väärin, ja kertoo oikean nimensä.",
    "input_schema": {
        "type": "object",
        "properties": {"nimi": {"type": "string", "description": "Puhujan etunimi, esim. Maija"}},
        "required": ["nimi"],
    },
}]


class Aanet:
    def __init__(self, log=print):
        self.log = log
        self.extractor = None
        self.people = {}
        self.pending = []      # [(aika, vektori)] tuntemattomat, odottavat nimeä
        self.current = None    # viimeisimmän lauseen vektori
        self.last_asked = 0.0
        self.lock = threading.Lock()
        if not MODEL.exists():
            log(f"puhujantunnistus pois: mallia {MODEL.name} ei ole")
            return
        try:
            import sherpa_onnx
            self.extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
                sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(MODEL), num_threads=2))
        except Exception as e:  # kirjasto puuttuu tms.: Kouhia toimii ilman tunnistusta
            log(f"puhujantunnistus pois: {e}")
            return
        try:
            data = json.loads(FILE.read_text(encoding="utf-8"))
            self.people = {n: [np.array(v, dtype=np.float32) for v in vs] for n, vs in data.items()}
        except (OSError, ValueError):
            self.people = {}

    @property
    def enabled(self):
        return self.extractor is not None

    def _save(self):
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({n: [[round(float(x), 5) for x in v] for v in vs] for n, vs in self.people.items()}),
                       encoding="utf-8")
        tmp.replace(FILE)

    def embed(self, audio):
        """Laskee äänen vektorin. None, jos pätkä on liian lyhyt tai tunnistus on pois."""
        if not self.enabled or len(audio) < MIN_S * RATE:
            return None
        s = self.extractor.create_stream()
        s.accept_waveform(RATE, np.ascontiguousarray(audio, dtype=np.float32))
        s.input_finished()
        v = np.array(self.extractor.compute(s), dtype=np.float32)
        return v / (np.linalg.norm(v) + 1e-9)

    def _score(self, v):
        best, best_s = None, -1.0
        for name, vs in self.people.items():
            c = np.mean(vs, axis=0)
            s = float(v @ (c / (np.linalg.norm(c) + 1e-9)))
            if s > best_s:
                best, best_s = name, s
        return best, best_s

    def identify(self, v, short=False):
        """Palauttaa (nimi tai None, pisteet, tila). Tila: tuttu / tuntematon / epävarma / lyhyt / ei.
        short: lyhyt äännähdys (esim. "Joo", "Huh"): siitä ei opita, ei tallenneta eikä kysytä nimeä,
        koska ääni ei erotu luotettavasti."""
        with self.lock:
            self.current = None if short else v
            if v is None:
                return None, 0.0, "ei"
            name, score = self._score(v)
            now = time.time()
            self.pending = [(t, p) for t, p in self.pending if now - t < PENDING_S]
            if short:
                return name, score, ("tuttu" if name and score >= MATCH else "lyhyt")
            if name and score >= MATCH:
                if score >= LEARN:
                    self.people[name] = (self.people[name] + [v])[-MAX_PER:]
                    self._save()
                return name, score, "tuttu"
            self.pending.append((now, v))
            return name, score, ("tuntematon" if score < UNKNOWN else "epävarma")

    def should_ask(self):
        """True korkeintaan kerran ASK_EVERY-ajassa."""
        if time.time() - self.last_asked < ASK_EVERY:
            return False
        self.last_asked = time.time()
        return True

    def handle_tool(self, name, args):
        if name != "tallenna_aani":
            return f"Tuntematon työkalu {name}."
        nimi = (args.get("nimi") or "").strip().strip(".").capitalize()
        if not nimi:
            return "Virhe: nimi puuttuu."
        with self.lock:
            samples = [p for _, p in self.pending]
            if self.current is not None and not any(self.current is p for p in samples):
                samples.append(self.current)
            if not samples:
                return "Ääntä ei saatu talteen (lause oli liian lyhyt). Pyydä sanomaan pidempi lause."
            self.people[nimi] = (self.people.get(nimi, []) + samples)[-MAX_PER:]
            self.pending = []
            self._save()
        self.log(f"ääni tallennettu: {nimi} ({len(samples)} näytettä)")
        return f"Tallennettu {nimi}: {len(samples)} ääninäytettä. Nyt tunnistat hänet jatkossa."

    def names(self):
        return sorted(self.people)
