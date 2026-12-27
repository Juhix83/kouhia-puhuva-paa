"""Kouluttaa Kouhian herätyssanamallin (mallit/herate_kouhia.npz) PC:llä.

Aineisto tehdään Piper-äänellä (fi_FI-harri) satoina muunnelmina: nopeus, sävelkorkeus, äänenvoimakkuus,
taustakohina ja kaiku vaihtelevat. Positiiviset: "Kouhia" (myös "hei Kouhia", perään jatkuva lause).
Negatiiviset: muita suomenkielisiä lauseita, samalta kuulostavia sanoja ("kauhia", "Kouvola"...) ja kohinaa.
Lisäksi mukaan otetaan Pi:n keräämät oikeat näytteet hakemistosta herate_naytteet/ (jos on).

Ajo:  .venv\\Scripts\\python.exe herate_koulutus.py   (noin 10-20 min, 16 ydintä)
"""
import io
import math
import random
import re
import sys
import time
import wave
from multiprocessing import Pool
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import herate  # noqa: E402

RATE = herate.RATE
STEP = herate.STEP
VOICE = HERE / "voices" / "fi_FI-harri-medium.onnx"
OUT = herate.MALLIT / "herate_kouhia.npz"
CACHE = HERE / "herate_aineisto.npz"     # tehty aineisto (välimuisti, ei gittiin); --uusi tekee uudelleen
NAYTTEET = HERE / "herate_naytteet"      # Pi:ltä kopioidut oikeat "Kouhia"-näytteet (wav 16 kHz), valinnainen

N_POS = 2600
POS_OFFSETS = 5           # ikkunan loppu sanan lopun jälkeen: 0, 80, 160, 240, 320 ms
LEAD_S = 2.3              # ääntä ennen tarkasteltavaa kohtaa (16 vektorin ikkuna tarvitsee ~2 s)

ETULIITTEET = ["", "", "", "", "Hei ", "No ", "Kuule ", "Hei ", "Moi ", "Ai "]
NIMET = ["Kouhia", "Kouhia!", "Kouhia?", "Kouhia.", "Kouhia,", "Kouhiaa!"]
VAIKEAT = ["kauhea", "kauhia", "kohina", "Kouvola", "Kuopio", "koukku", "koiria", "kahvia", "kohta", "koulu",
           "koulua", "kuohu", "Kauhava", "Lohja", "Kokkola", "Kosovo", "Kauhajoki", "Kouta", "Sofia", "Jukka",
           "Anna", "Musti", "Mirri", "Maria", "Lahja", "Oulu", "Kouri", "koira", "koivu", "oikea", "kauhistus",
           "houkutus", "kova", "Kuhmo", "Lahti", "hoikka", "joulua", "Kirsi", "koukkua", "Kaija", "Kalja",
           "kuulut", "kuuluu", "kohti", "korjaa", "Tuija", "Saija", "Pouta", "kouluun", "hei kaikki"]

_voice = None


def _get_voice():
    global _voice
    if _voice is None:
        from piper import PiperVoice
        _voice = PiperVoice.load(str(VOICE))
    return _voice


def synth(text, rng):
    """Piper-puhe satunnaisilla asetuksilla -> float32 (16 kHz, sävelkorkeus muunneltu)."""
    from piper import SynthesisConfig
    v = _get_voice()
    cfg = SynthesisConfig(length_scale=rng.uniform(0.72, 1.45), noise_scale=rng.uniform(0.35, 1.0),
                          noise_w_scale=rng.uniform(0.3, 1.2))
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setframerate(v.config.sample_rate)
        wf.setsampwidth(2)
        wf.setnchannels(1)
        v.synthesize_wav(text, wf, syn_config=cfg, set_wav_format=False)
    bio.seek(0)
    with wave.open(bio, "rb") as wf:
        x = np.frombuffer(wf.readframes(wf.getnframes()), np.int16).astype(np.float32) / 32768
        sr = wf.getframerate()
    pitch = rng.uniform(0.78, 1.32)                       # >1 = korkeampi ääni (ja vähän nopeampi)
    n = int(len(x) * RATE / sr / pitch)
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def trim(x, thr=0.02):
    """Hiljaisuus pois alusta ja lopusta (puheen alku- ja loppukohta)."""
    e = np.convolve(np.abs(x), np.ones(160) / 160, "same")
    idx = np.nonzero(e > thr * max(e.max(), 1e-6) * 3)[0]
    if not len(idx):
        return x
    return x[max(0, idx[0] - 160): idx[-1] + 160]


def noise(n, rng):
    kind = rng.random()
    w = rng.standard_normal(n).astype(np.float32)
    if kind < 0.3:
        return w
    if kind < 0.6:                                        # vaaleanpunainen / ruskea
        f = np.fft.rfft(w)
        f /= np.maximum(np.arange(len(f)), 1) ** rng.uniform(0.5, 1.0)
        y = np.fft.irfft(f, n).astype(np.float32)
        return y / (y.std() + 1e-9)
    if kind < 0.8:                                        # verkkohurina + vähän kohinaa
        t = np.arange(n) / RATE
        y = sum(np.sin(2 * np.pi * 50 * k * t + rng.uniform(0, 6)) / k for k in (1, 2, 3, 5))
        return (y + 0.3 * w).astype(np.float32)
    return w * 0.05                                       # lähes hiljaista


def reverb(x, rng):
    if rng.random() > 0.45:
        return x
    n = int(RATE * rng.uniform(0.08, 0.45))
    ir = rng.standard_normal(n) * np.exp(-np.arange(n) / (n / rng.uniform(3, 7)))
    ir[0] = 1.0
    y = np.convolve(x, ir.astype(np.float32))[:len(x)]
    return (y / (np.abs(y).max() + 1e-9) * np.abs(x).max()).astype(np.float32)


def mix(speech, rng):
    """Taso, kohina (SNR 3-30 dB) ja kaiku. Palauttaa int16-asteikon float32."""
    s = reverb(speech, rng)
    rms = np.sqrt(np.mean(s ** 2)) + 1e-9
    s = s / rms * rng.uniform(250, 5500)
    snr = rng.uniform(3, 30)
    nz = noise(len(s), rng)
    s = s + nz * (np.sqrt(np.mean(s ** 2)) / 10 ** (snr / 20))
    return np.clip(s, -32767, 32767).astype(np.float32)


def window_ends(target_end, extra=0):
    """16 vektorin ikkuna, joka päättyy target_end:iin; extra = montako lisäikkunaa perään (80 ms välein)."""
    first = target_end - STEP * (herate.N_EMB - 1)
    return [first + STEP * k for k in range(herate.N_EMB + extra)]


def make_positive(seed, feats):
    rng = np.random.default_rng(seed)
    rr = random.Random(seed)
    name = trim(synth(rr.choice(ETULIITTEET) + rr.choice(NIMET), rng))
    lead = np.zeros(int(RATE * LEAD_S), np.float32)
    if rng.random() < 0.4:                                # edellä toista puhetta
        other = trim(synth(rr.choice(VAIKEAT + ["Mitä kuuluu", "No niin", "Kato tätä"]), rng))[-len(lead):]
        lead[-len(other) - int(RATE * rng.uniform(0.1, 0.6)):][:len(other)] = other * 0.7
    tail_len = int(RATE * 0.6) + STEP * POS_OFFSETS
    if rng.random() < 0.45:                               # perään jatkuu kysymys ("Kouhia, mikä sää...")
        tail = synth(rr.choice(["mikä sää on", "kerro vitsi", "mitä kuuluu", "laita ajastin", "onko liukasta",
                                "millainen ilma huomenna", "sano jotain", "mitä kello on"]), rng)
        gap = np.zeros(int(RATE * rng.uniform(0.04, 0.35)), np.float32)
        tail = np.concatenate([gap, tail])
    else:
        tail = np.zeros(0, np.float32)
    tail = np.concatenate([tail, np.zeros(max(0, tail_len - len(tail)), np.float32)])
    audio = mix(np.concatenate([lead, name, tail]), rng)
    name_end = len(lead) + len(name) - 160 + int(rng.integers(-640, 640))
    ends = window_ends(name_end, POS_OFFSETS - 1)
    emb = feats.track_embeddings(audio, ends)
    return [emb[k:k + herate.N_EMB] for k in range(POS_OFFSETS)]


def make_negative(args, feats):
    seed, text = args
    rng = np.random.default_rng(seed)
    if text is None:
        speech = np.zeros(int(RATE * rng.uniform(2, 5)), np.float32)
        speech += 1e-4
    else:
        speech = trim(synth(text, rng))
    audio = mix(np.concatenate([np.zeros(int(RATE * LEAD_S), np.float32), speech,
                                np.zeros(int(RATE * 0.5), np.float32)]), rng)
    first = STEP * herate.N_EMB + herate.SEG
    ends = list(range(first, len(audio), STEP))
    if len(ends) < 1:
        return []
    allends = list(range(ends[0] - STEP * (herate.N_EMB - 1), ends[-1] + 1, STEP))
    emb = feats.track_embeddings(audio, allends)
    return [emb[k:k + herate.N_EMB] for k in range(len(ends))]


_feats = None


def _work(job):
    global _feats
    if _feats is None:
        _feats = herate.Features(threads=1)
    kind, arg = job
    try:
        if kind == "pos":
            return kind, make_positive(arg, _feats), "Kouhia"
        return kind, make_negative(arg, _feats), (arg[1] or "(kohina)")
    except Exception as e:  # yksittäinen virhe ei kaada koulutusta
        print("virhe:", e, flush=True)
        return kind, [], ""


def sentences():
    lines = []
    for f in ("heitot.txt", "mietelauseet.txt", "hyvat_vitsit.txt"):
        p = HERE / f
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.split("#")[0].split("|")[0].strip()
                if len(line) > 3 and "kouhi" not in line.lower():
                    lines.extend(s.strip() for s in re.split(r"(?<=[.!?])\s+", line) if len(s.strip()) > 3)
    return lines


def real_samples(feats, laji="kylla"):
    """Pi:n keräämät oikeat näytteet (wav, 16 kHz, kohta lopussa): kylla = "Kouhia", ei = väärä hälytys."""
    out = []
    d = NAYTTEET / laji
    for p in sorted(d.glob("*.wav")) if d.exists() else []:
        with wave.open(str(p), "rb") as wf:
            x = np.frombuffer(wf.readframes(wf.getnframes()), np.int16).astype(np.float32)
        x = np.concatenate([np.zeros(int(RATE * LEAD_S), np.float32), x])
        end = len(x) - int(RATE * 0.15)
        emb = feats.track_embeddings(x, window_ends(end, POS_OFFSETS - 1))
        out.extend(emb[k:k + herate.N_EMB] for k in range(POS_OFFSETS))
    return out


def main():
    t0 = time.time()
    sents = sentences()
    print("lauseita", len(sents))
    jobs = [("pos", 1000 + i) for i in range(N_POS)]
    jobs += [("neg", (5000 + i, s)) for i, s in enumerate(sents * 3)]
    jobs += [("neg", (9000 + i, w)) for i, w in enumerate(VAIKEAT * 10)]
    jobs += [("neg", (12000 + i, (random.choice(ETULIITTEET) + w))) for i, w in enumerate(VAIKEAT * 4)]
    jobs += [("neg", (15000 + i, None)) for i in range(250)]
    random.Random(1).shuffle(jobs)
    pos, neg, pos_grp, neg_grp, neg_txt = [], [], [], [], []
    if CACHE.exists() and "--uusi" not in sys.argv:
        c = np.load(CACHE, allow_pickle=True)
        pos, neg = list(c["pos"]), list(c["neg"])
        pos_grp, neg_grp, neg_txt = list(c["pos_grp"]), list(c["neg_grp"]), list(c["neg_txt"])
        print("aineisto välimuistista", len(pos), len(neg))
    else:
        with Pool(14) as pool:
            for k, (kind, wins, txt) in enumerate(pool.imap_unordered(_work, jobs, chunksize=4)):
                if kind == "pos":
                    pos.extend(wins); pos_grp.extend([k] * len(wins))
                else:
                    neg.extend(wins); neg_grp.extend([k] * len(wins)); neg_txt.extend([txt] * len(wins))
                if k % 500 == 0:
                    print(f"  {k}/{len(jobs)}  pos {len(pos)} neg {len(neg)}  {time.time() - t0:.0f} s", flush=True)
        np.savez_compressed(CACHE, pos=np.array(pos, np.float16), neg=np.array(neg, np.float16),
                            pos_grp=pos_grp, neg_grp=neg_grp, neg_txt=np.array(neg_txt, dtype=object))
    ff = herate.Features(threads=4)
    real = real_samples(ff, "kylla") * 3                  # oikeat näytteet painavat enemmän
    real_neg = real_samples(ff, "ei") * 3
    print("oikeita näytteitä (ikkunoita): kyllä", len(real), "ei", len(real_neg))
    neg = neg + real_neg
    neg_grp = neg_grp + [2 * 10 ** 6 + i for i in range(len(real_neg))]
    neg_txt = neg_txt + ["(oikea väärä hälytys)"] * len(real_neg)
    X = np.stack(pos + real + neg).reshape(-1, herate.N_EMB * 96).astype(np.float32)
    y = np.array([1] * (len(pos) + len(real)) + [0] * len(neg))
    grp = np.array(pos_grp + [10 ** 6 + i for i in range(len(real))] + neg_grp)
    print("ikkunoita", X.shape, "positiivisia", int(y.sum()))

    # jako raidoittain (ei ikkunoittain), ettei sama ääni ole sekä koulutuksessa että testissä
    test = (grp % 5) == 0
    mu, sd = X[~test].mean(0), X[~test].std(0) + 1e-6
    from sklearn.neural_network import MLPClassifier
    # positiiviset x3, vaikeat sanat (kauhia, kohina...) ja oikeat väärät hälytykset x9 (kokeiluissa paras)
    txt_all = np.array(["K"] * (len(pos) + len(real)) + list(neg_txt), dtype=object)
    strip = re.compile(r"^(Hei|No|Kuule|Moi|Ai) ")
    hard = np.array([strip.sub("", t) in VAIKEAT or t == "(oikea väärä hälytys)" for t in txt_all])
    idx = np.where(~test)[0]
    ii = np.concatenate([idx] + [idx[y[idx] == 1]] * 2 + [idx[(y[idx] == 0) & hard[idx]]] * 8)
    Xtr, ytr = (X[ii] - mu) / sd, y[ii]
    clf = MLPClassifier(hidden_layer_sizes=(128, 64), alpha=1e-2, batch_size=512, learning_rate_init=1e-3,
                        max_iter=80, early_stopping=True, n_iter_no_change=8, random_state=0, verbose=False)
    clf.fit(Xtr, ytr)
    p = clf.predict_proba((X[test] - mu) / sd)[:, 1]
    yt = y[test]
    per_hour = 3600 / (STEP / RATE)
    for thr in (0.3, 0.5, 0.7, 0.85, 0.95):
        rec = float((p[yt == 1] >= thr).mean())
        fp = int((p[yt == 0] >= thr).sum())
        hours = (yt == 0).sum() / per_hour
        print(f"  kynnys {thr:.2f}: tunnistaa {rec * 100:5.1f} %  vääriä {fp} ({fp / max(hours, 1e-9):.1f} / h puhetta)")
    # mitkä sanat/lauseet aiheuttavat vääriä hälytyksiä (testijoukossa, kynnys 0.85)
    txt_test = np.array(([""] * (len(pos) + len(real)) + list(neg_txt)), dtype=object)[test]
    from collections import Counter
    bad = Counter(txt_test[(yt == 0) & (p >= 0.85)])
    print("  vääriä hälytyksiä aiheuttaa:", bad.most_common(12))
    n = len(clf.coefs_)
    np.savez(OUT, n=n, mu=mu, sd=sd, **{f"W{i}": clf.coefs_[i].astype(np.float32) for i in range(n)},
             **{f"b{i}": clf.intercepts_[i].astype(np.float32) for i in range(n)})
    print("tallennettu", OUT, f"({time.time() - t0:.0f} s)")


if __name__ == "__main__":
    main()
