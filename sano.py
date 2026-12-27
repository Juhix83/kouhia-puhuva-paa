r"""Sanoo annetun tekstin kallon äänellä.

Käyttö:  .venv\Scripts\python.exe sano.py tiedosto.txt
"""
import sys
from pathlib import Path

import juttu

HERE = Path(__file__).parent
OUT = HERE / "sano.wav"


def main():
    text = Path(sys.argv[1]).read_text(encoding="utf-8")
    juttu.speak(text, OUT)


if __name__ == "__main__":
    main()
