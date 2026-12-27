"""Kouhian oma herätyssanan tunnistin ("Kouhia"), toimii kokonaan paikallisesti.

Äänestä lasketaan openWakeWord-esikäsittelyllä (melspectrogram.onnx + embedding_model.onnx, Apache 2.0)
96-lukuinen tunnusvektori 80 ms välein. Viimeiset 16 vektoria (noin 2 s ääntä) syötetään pieneen
neuroverkkoon (mallit/herate_kouhia.npz, koulutettu herate_koulutus.py:llä), joka antaa todennäköisyyden
0..1 sille, että juuri sanottiin "Kouhia".

Käyttö:  h = Herate();  p = h.feed(int16_näytteet)   # palauttaa suurimman todennäköisyyden tästä palasta
"""
from collections import deque
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
MALLIT = HERE / "mallit"
RATE = 16000
STEP = 1280                 # 80 ms: uusi tunnusvektori näin usein
SEG = 12512                 # melspektrin pätkä yhteen tunnusvektoriin (76 kehystä ≈ 0,78 s)
N_EMB = 16                  # luokittimen ikkuna: 16 vektoria
MEL_OVERLAP = 352           # 1280 + 352 = 1632 näytettä -> täsmälleen 8 uutta melkehystä


class Features:
    """openWakeWordin esikäsittely: ääni (int16-asteikko) -> tunnusvektorit (96)."""

    def __init__(self, threads=1):
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        so.inter_op_num_threads = 1
        prov = ["CPUExecutionProvider"]
        self.mel = ort.InferenceSession(str(MALLIT / "melspectrogram.onnx"), so, providers=prov)
        self.emb = ort.InferenceSession(str(MALLIT / "embedding_model.onnx"), so, providers=prov)

    def embed_segments(self, segs):
        """segs: (B, SEG) float32 int16-asteikossa -> (B, 96)."""
        segs = np.asarray(segs, np.float32)
        m = self.mel.run(None, {"input": segs})[0]           # (B, 1, 76, 32) tai vastaava
        m = m.reshape(len(segs), -1, 32)[:, -76:, :] / 10.0 + 2.0
        e = self.emb.run(None, {"input_1": m[..., None].astype(np.float32)})[0]
        return e.reshape(len(segs), 96)

    def track_embeddings(self, audio, ends, batch=256):
        """Tunnusvektorit kohdissa, joissa SEG-pätkä päättyy näytteeseen ends[k]."""
        audio = np.asarray(audio, np.float32)
        pad = max(0, SEG - min(ends)) if len(ends) else 0
        if pad:
            audio = np.concatenate([np.zeros(pad, np.float32), audio])
        segs = np.stack([audio[e + pad - SEG:e + pad] for e in ends])
        out = [self.embed_segments(segs[i:i + batch]) for i in range(0, len(segs), batch)]
        return np.concatenate(out) if out else np.zeros((0, 96), np.float32)


class Classifier:
    """Pieni MLP (numpy): (16*96) -> todennäköisyys."""

    def __init__(self, path=MALLIT / "herate_kouhia.npz"):
        d = np.load(path)
        self.W = [d[f"W{i}"] for i in range(int(d["n"]))]
        self.b = [d[f"b{i}"] for i in range(int(d["n"]))]
        self.mu, self.sd = d["mu"], d["sd"]

    def prob(self, x):
        h = (np.asarray(x, np.float32).reshape(len(x), -1) - self.mu) / self.sd
        for k, (W, b) in enumerate(zip(self.W, self.b)):
            h = h @ W + b
            if k < len(self.W) - 1:
                h = np.maximum(h, 0)
        return 1 / (1 + np.exp(-h[:, 0]))


class Herate:
    """Jatkuva tunnistus: syötä mikin näytteet, saat todennäköisyyden."""

    def __init__(self):
        self.f = Features()
        self.c = Classifier()
        self.buf = np.zeros(0, np.float32)
        self.tail = np.zeros(MEL_OVERLAP, np.float32)     # edellisen palan loppu (melspektrin ikkunat limittyvät)
        self.mel = np.zeros((0, 32), np.float32)          # viimeiset 76 melkehystä
        self.embs = deque(maxlen=N_EMB)
        self.last = 0.0

    def feed(self, samples):
        """samples: float -1..1 tai int16-asteikko. Palauttaa suurimman todennäköisyyden tältä palalta."""
        x = np.asarray(samples, np.float32)
        if x.size and np.abs(x).max() <= 1.0:
            x = x * 32767.0
        self.buf = np.concatenate([self.buf, x])
        best = 0.0
        while len(self.buf) >= STEP:
            chunk, self.buf = self.buf[:STEP], self.buf[STEP:]
            # melspektri vain uudelle palalle (8 kehystä), sama tulos kuin koko 0,78 s:n pätkästä
            seg = np.concatenate([self.tail, chunk])
            self.tail = seg[-MEL_OVERLAP:]
            m = self.f.mel.run(None, {"input": seg[None]})[0].reshape(-1, 32)[-8:] / 10.0 + 2.0
            self.mel = np.concatenate([self.mel, m])[-76:]
            if len(self.mel) < 76:
                continue
            e = self.f.emb.run(None, {"input_1": self.mel[None, :, :, None].astype(np.float32)})[0]
            self.embs.append(e.reshape(96))
            if len(self.embs) == N_EMB:
                self.last = float(self.c.prob(np.stack(self.embs)[None])[0])
                best = max(best, self.last)
        return best
