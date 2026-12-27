r"""Lukee heittolistalta muutaman satunnaisen sitaatin kallon äänellä.

Käyttö:  .venv\Scripts\python.exe lue.py [määrä]
"""
import random
import sys
from pathlib import Path

import juttu

HERE = Path(__file__).parent
OUT = HERE / "lue.wav"


def quotes():
    return juttu.quotes()  # selitykset (# ...) jätetään pois


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    all_quotes = list(dict.fromkeys(quotes()))  # duplicates removed
    picked = random.sample(all_quotes, min(count, len(all_quotes)))
    for q in picked:
        print(q)
    # Each quote as its own sentence, so there is a short pause between them.
    text = " ".join(q if q[-1] in ".!?" else q + "." for q in picked)
    juttu.speak(text, OUT)


if __name__ == "__main__":
    main()
