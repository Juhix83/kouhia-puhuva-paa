"""GC9A01 240x240 pyöreä SPI-näyttö Raspberry Pi:lle ilman spidev-kirjastoa.

SPI0: SDA=GPIO10 (nasta 19), SCL=GPIO11 (nasta 23); CS vasen=CE0 (nasta 24) /dev/spidev0.0,
oikea=CE1 (nasta 26) /dev/spidev0.1. Yhteiset DC=GPIO25 (nasta 22) ja RST=GPIO24 (nasta 18).
"""
import fcntl
import os
import struct
import time

import gpiod
import numpy as np
from gpiod.line import Direction, Value

DC_PIN, RST_PIN = 25, 24
SPI_HZ = 40_000_000
CHUNK = 4096
# ioctl-koodit linux/spi/spidev.h:sta
SPI_IOC_WR_MODE = 0x40016B01
SPI_IOC_WR_MAX_SPEED_HZ = 0x40046B04

INIT = [
    (0xEF, b""), (0xEB, b"\x14"), (0xFE, b""), (0xEF, b""), (0xEB, b"\x14"),
    (0x84, b"\x40"), (0x85, b"\xFF"), (0x86, b"\xFF"), (0x87, b"\xFF"), (0x88, b"\x0A"),
    (0x89, b"\x21"), (0x8A, b"\x00"), (0x8B, b"\x80"), (0x8C, b"\x01"), (0x8D, b"\x01"),
    (0x8E, b"\xFF"), (0x8F, b"\xFF"), (0xB6, b"\x00\x20"), (0x36, b"\x08"), (0x3A, b"\x05"),
    (0x90, b"\x08\x08\x08\x08"), (0xBD, b"\x06"), (0xBC, b"\x00"), (0xFF, b"\x60\x01\x04"),
    (0xC3, b"\x13"), (0xC4, b"\x13"), (0xC9, b"\x22"), (0xBE, b"\x11"), (0xE1, b"\x10\x0E"),
    (0xDF, b"\x21\x0c\x02"), (0xF0, b"\x45\x09\x08\x08\x26\x2A"), (0xF1, b"\x43\x70\x72\x36\x37\x6F"),
    (0xF2, b"\x45\x09\x08\x08\x26\x2A"), (0xF3, b"\x43\x70\x72\x36\x37\x6F"), (0xED, b"\x1B\x0B"),
    (0xAE, b"\x77"), (0xCD, b"\x63"), (0x70, b"\x07\x07\x04\x0E\x0F\x09\x07\x08\x03"),
    (0xE8, b"\x34"), (0x62, b"\x18\x0D\x71\xED\x70\x70\x18\x0F\x71\xEF\x70\x70"),
    (0x63, b"\x18\x11\x71\xF1\x70\x70\x18\x13\x71\xF3\x70\x70"), (0x64, b"\x28\x29\xF1\x01\xF1\x00\x07"),
    (0x66, b"\x3C\x00\xCD\x67\x45\x45\x10\x00\x00\x00"), (0x67, b"\x00\x3C\x00\x00\x00\x01\x54\x10\x32\x98"),
    (0x74, b"\x10\x85\x80\x00\x00\x4E\x00"), (0x98, b"\x3e\x07"), (0x35, b""), (0x21, b""),
]

_lines = None


def _gpio():
    global _lines
    if _lines is None:
        _lines = gpiod.request_lines(
            "/dev/gpiochip0", consumer="kouhia-silmat",
            config={(DC_PIN, RST_PIN): gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.ACTIVE)})
    return _lines


def reset():
    g = _gpio()
    g.set_value(RST_PIN, Value.INACTIVE); time.sleep(0.02)
    g.set_value(RST_PIN, Value.ACTIVE); time.sleep(0.15)


class Display:
    def __init__(self, cs=0, rot=0):
        self.rot = rot   # kuvan kierto 90° askelin (np.rot90), kun uloke ei osoita alas
        self.fd = os.open(f"/dev/spidev0.{cs}", os.O_RDWR)
        fcntl.ioctl(self.fd, SPI_IOC_WR_MODE, struct.pack("B", 0))
        fcntl.ioctl(self.fd, SPI_IOC_WR_MAX_SPEED_HZ, struct.pack("I", SPI_HZ))
        self.g = _gpio()

    def _write(self, data):
        for i in range(0, len(data), CHUNK):
            os.write(self.fd, data[i:i + CHUNK])

    def cmd(self, c, data=b""):
        self.g.set_value(DC_PIN, Value.INACTIVE); os.write(self.fd, bytes([c]))
        if data:
            self.g.set_value(DC_PIN, Value.ACTIVE); self._write(data)

    def init(self):
        for c, d in INIT:
            self.cmd(c, d)
        self.cmd(0x11); time.sleep(0.12)
        self.cmd(0x29); time.sleep(0.02)

    def show(self, rgb):
        """rgb: numpy (240, 240, 3) uint8."""
        if self.rot:
            rgb = np.rot90(rgb, self.rot)
        a = rgb.astype(np.uint16)
        px = ((a[..., 0] & 0xF8) << 8) | ((a[..., 1] & 0xFC) << 3) | (a[..., 2] >> 3)
        self.cmd(0x2A, b"\x00\x00\x00\xEF"); self.cmd(0x2B, b"\x00\x00\x00\xEF")
        self.cmd(0x2C, px.astype(">u2").tobytes())
