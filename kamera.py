"""Kouhian liiketunnistus PS Eye -kameralla (PIR-anturin sijaan tai rinnalle).

Pieni harmaasävykuva 10 kertaa sekunnissa, verrataan hitaasti päivittyvään taustakuvaan.
Jos riittävän suuri osa kuvasta muuttuu, on liikettä. Kuva käsitellään vain muistissa:
mitään ei tallenneta eikä lähetetä minnekään.
Testi: python kamera.py   (tulostaa liikemäärän, Ctrl+C lopettaa)
"""
import json
import os
import tempfile
import threading
import time
from pathlib import Path

LEVEYS, KORKEUS = 320, 240
FPS = 10
KYNNYS = 25          # pikselin kirkkausmuutos (0-255), joka lasketaan muutokseksi
LIIKE_OSUUS = 0.02   # näin suuri osa kuvasta muuttunut = liikettä (2 %)
VALO_OSUUS = 0.6     # yli tämän muuttunut kerralla = valot päälle/pois, ei liikettä

# Kuka liikkuu: SSD-MobileNet (COCO, ONNX Model Zoo), ajetaan vain liikkeen aikana, kerran 1,5 s:ssa.
MALLI = Path(__file__).resolve().parent / "mallit" / "ssd_mobilenet_v1_12.onnx"
LAJIT = {1: "ihminen", 17: "kissa", 18: "koira"}     # COCO-luokat
VARMUUS = {"ihminen": 0.42, "kissa": 0.6, "koira": 0.6}
IHMINEN_PEITTO = 0.30   # näin varma ihminen samassa kohdassa -> eläin on todennäköisesti ihminen (parta, villapaita...)
TUNNISTUS_VALI = 1.5
NAKEE_FILE = Path(tempfile.gettempdir()) / "kouhia_nakee.json"   # {laji: viimeksi nähty (aika)}


def _overlap(a, b):
    """Laatikoiden (ymin, xmin, ymax, xmax) leikkaus suhteessa pienempään laatikkoon."""
    h = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    w = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])) + 1e-6
    return h * w / area


class Camera(threading.Thread):
    """Taustasäie. moving() = oliko liikettä viimeisen 0,5 s aikana. amount = viimeisin muutososuus."""

    def __init__(self, debug=False):
        super().__init__(daemon=True)
        self.debug = debug
        self.amount = 0.0
        self.last_motion = 0.0
        self.pos = (0.0, 0.0)  # liikkeen painopiste kuvassa: x -1 (vasen) .. 1 (oikea), y -1 (ylä) .. 1 (ala)
        self.ok = False
        self.frame = None        # viimeisin kuva (vain muistissa)
        self.seen = {}           # laji -> milloin viimeksi tunnistettu
        self.detector_ok = False
        self.candidate = {}      # eläin nähty kerran: odottaa vahvistusta

    def moving(self):
        return time.time() - self.last_motion < 0.5

    def seen_within(self, laji, seconds):
        return time.time() - self.seen.get(laji, 0.0) < seconds

    def _detect_loop(self):
        """Toinen säie: tunnistaa liikkeen aikana, onko kuvassa ihminen, kissa vai koira."""
        try:
            import numpy as np
            import onnxruntime as ort
            so = ort.SessionOptions()
            so.intra_op_num_threads = 2          # jätetään ytimiä silmille ja puheelle
            sess = ort.InferenceSession(str(MALLI), so, providers=["CPUExecutionProvider"])
            name = sess.get_inputs()[0].name
        except Exception as ex:
            print("eläintunnistus ei käytössä:", ex, flush=True)
            return
        self.detector_ok = True
        print("tunnistus käytössä: ihminen, kissa, koira", flush=True)
        while True:
            if self.frame is None or time.time() - self.last_motion > 2.0:
                time.sleep(0.3)
                continue
            t0 = time.time()
            img = self.frame[:, :, ::-1][None].copy()       # BGR -> RGB, (1, h, w, 3) uint8
            try:
                boxes, classes, scores, num = sess.run(None, {name: img})
            except Exception as ex:
                print("tunnistusvirhe:", ex, flush=True)
                time.sleep(5)
                continue
            dets = [(LAJIT.get(int(classes[0, k])), float(scores[0, k]), boxes[0, k])
                    for k in range(int(num[0]))]
            people = [b for l, sc, b in dets if l == "ihminen" and sc >= IHMINEN_PEITTO]
            found = {}
            for laji, sc, box in dets:
                if not laji or sc < VARMUUS[laji]:
                    continue
                if laji != "ihminen" and any(_overlap(box, p) > 0.3 for p in people):
                    if self.debug:
                        print(f"  {laji} {sc:.2f} hylätty: ihmisen kohdalla", flush=True)
                    continue
                found[laji] = max(found.get(laji, 0.0), sc)
            now = time.time()
            # eläin hyväksytään vasta kun se näkyy kahdesti peräkkäin (alle 4 s välein)
            for laji in list(found):
                if laji != "ihminen":
                    prev = self.candidate.get(laji, 0.0)
                    self.candidate[laji] = now
                    if now - prev > 4.0:
                        del found[laji]
            if found:
                for laji in found:
                    self.seen[laji] = now
                try:
                    tmp = NAKEE_FILE.with_suffix(".tmp")
                    tmp.write_text(json.dumps(self.seen), encoding="utf-8")
                    os.replace(tmp, NAKEE_FILE)
                except OSError:
                    pass
                if self.debug or any(l != "ihminen" for l in found):
                    print(time.strftime("%H:%M:%S"), "näkee:",
                          ", ".join(f"{l} {v:.2f}" for l, v in found.items()), flush=True)
            time.sleep(max(0.0, TUNNISTUS_VALI - (time.time() - t0)))

    def _open(self):
        import cv2
        for dev in ("/dev/video0", 0):
            cap = cv2.VideoCapture(dev, cv2.CAP_V4L2)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, LEVEYS)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, KORKEUS)
                cap.set(cv2.CAP_PROP_FPS, 15)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                return cap
            cap.release()
        return None

    def run(self):
        try:
            import cv2
            import numpy as np
        except Exception as ex:
            print("kamera ei käytössä (opencv puuttuu):", ex, flush=True)
            return
        if MALLI.exists():
            threading.Thread(target=self._detect_loop, daemon=True).start()
        while True:
            cap = self._open()
            if cap is None:
                self.ok = False
                time.sleep(10)          # kamera irti: yritetään myöhemmin uudelleen
                continue
            print("kamera käytössä: liiketunnistus päällä", flush=True)
            self.ok = True
            bg, fails, frames = None, 0, 0
            while True:
                t0 = time.time()
                ok, img = cap.read()
                if not ok:
                    fails += 1
                    if fails > 20:
                        print("kamerasta ei tule kuvaa, avataan uudelleen", flush=True)
                        break
                    time.sleep(0.1)
                    continue
                fails = 0
                self.frame = img
                g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                g = cv2.resize(g, (160, 120), interpolation=cv2.INTER_AREA)
                g = cv2.GaussianBlur(g, (5, 5), 0).astype(np.float32)
                frames += 1
                if bg is None or frames < 3 * FPS:     # alussa kamera säätää valotusta: ei vielä liikettä
                    bg = g
                    continue
                diff = np.abs(g - bg)
                amount = float((diff > KYNNYS).mean())
                self.amount = amount
                if amount > VALO_OSUUS:
                    bg = g                                  # valaistus vaihtui: uusi tausta heti
                else:
                    if amount > LIIKE_OSUUS:
                        self.last_motion = time.time()
                        ys, xs = np.nonzero(diff > KYNNYS)
                        h, w = diff.shape
                        x, y = xs.mean() / (w - 1) * 2 - 1, ys.mean() / (h - 1) * 2 - 1
                        px, py = self.pos
                        self.pos = (px + (x - px) * 0.6, py + (y - py) * 0.6)   # pehmennys
                    bg += (g - bg) * 0.05                   # tausta seuraa hitaita muutoksia
                if self.debug:
                    print(f"{time.strftime('%H:%M:%S')} muutos {amount * 100:5.1f} %"
                          + (f"  LIIKE x {self.pos[0]:+.2f} y {self.pos[1]:+.2f}" if amount > LIIKE_OSUUS else ""),
                          flush=True)
                time.sleep(max(0.0, 1.0 / FPS - (time.time() - t0)))
            cap.release()
            self.ok = False
            time.sleep(2)


if __name__ == "__main__":
    c = Camera(debug=True)
    c.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
