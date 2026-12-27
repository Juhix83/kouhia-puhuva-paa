"""Kouhian hammas-LEDit: WS2812B-nauha SPI6:n kautta (MOSI = GPIO20, nasta 38).

Vaatii /boot/firmware/config.txt: dtoverlay=spi6-1cs  ->  /dev/spidev6.0
WS2812-bitti koodataan neljäksi SPI-bitiksi 3.2 MHz:llä (1 = 1110, 0 = 1000).
SPI6:lla ei ole DMA:ta, joten tavujen väliin voi tulla taukoja kun CPU on kiireinen.
Neljän bitin koodauksessa jokainen tavu loppuu matalaan tilaan, joten tauko vain
pidentää matalaa jaksoa eikä sotke värejä (3-bittisessä tauko osui kesken bitin).
Kirkkaus rajoitetaan (MAX_MA) ettei Pin 5 V -kisko ylikuormitu.
Testi: python hampaat.py
"""
import fcntl
import math
import os
import struct
import time

import numpy as np

N = 8                   # hampaissa 8 LEDiä: ylärivi 4 + alarivi 4 (kouhia-hammaskehys-120, LED-väli 33 mm)
ROW = 4                 # LEDiä / rivi; rivin suunnalla ei väliä (hehku on symmetrinen)
DEV = "/dev/spidev6.0"
SPI_HZ = 3_200_000
MAX_MA = 500            # koko nauhan virta enintään (WS2812B ~20 mA / värikanava täydellä)
SPI_IOC_WR_MODE = 0x40016B01
SPI_IOC_WR_MAX_SPEED_HZ = 0x40046B04

# taulukko: tavu -> 4 SPI-tavua (8 bittiä * 4), jokainen SPI-tavu = 2 kokonaista WS-bittiä
_LUT = np.zeros((256, 4), np.uint8)
for _b in range(256):
    bits = 0
    for i in range(7, -1, -1):
        bits = (bits << 4) | (0b1110 if (_b >> i) & 1 else 0b1000)
    _LUT[_b] = [(bits >> 24) & 0xFF, (bits >> 16) & 0xFF, (bits >> 8) & 0xFF, bits & 0xFF]
_RESET = bytes(120)     # > 280 us nollaa (uudemmat WS2812B)


class Teeth:
    def __init__(self, n=N):
        self.n = n
        self.fd = os.open(DEV, os.O_RDWR)
        fcntl.ioctl(self.fd, SPI_IOC_WR_MODE, struct.pack("B", 0))
        fcntl.ioctl(self.fd, SPI_IOC_WR_MAX_SPEED_HZ, struct.pack("I", SPI_HZ))

    def show(self, rgb):
        """rgb: (n, 3) 0..255 float/int. Rajoitetaan virta MAX_MA:han."""
        a = np.clip(np.asarray(rgb, np.float32), 0, 255)
        ma = a.sum() / 255 * 20
        if ma > MAX_MA:
            a *= MAX_MA / ma
        grb = a[:, [1, 0, 2]].astype(np.uint8).reshape(-1)
        os.write(self.fd, _RESET + _LUT[grb].tobytes() + _RESET)

    def off(self):
        self.show(np.zeros((self.n, 3)))


if __name__ == "__main__":
    t = Teeth()
    try:
        for name, col in (("punainen", (255, 0, 0)), ("vihreä", (0, 255, 0)), ("sininen", (0, 0, 255))):
            print(name, flush=True)
            t.show(np.tile(col, (N, 1)) * 0.5)
            time.sleep(1.2)
        print("juokseva valo", flush=True)
        for k in range(N * 2):
            c = np.zeros((N, 3)); c[k % N] = (255, 160, 40)
            t.show(c); time.sleep(0.04)
        print("puhe-pulssi", flush=True)
        t0 = time.time()
        while time.time() - t0 < 5:
            amp = abs(math.sin((time.time() - t0) * 7)) * (0.5 + 0.5 * abs(math.sin((time.time() - t0) * 2.3)))
            t.show(np.tile((255, 140, 30), (N, 1)) * amp)
            time.sleep(0.03)
    finally:
        t.off()
        print("valmis", flush=True)
