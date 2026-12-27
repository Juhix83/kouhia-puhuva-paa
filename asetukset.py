"""Kouhian asetukset: muuta nämä omaan kotiisi sopiviksi. Salaiset avaimet EIVÄT kuulu tänne vaan avain.env:iin."""

KAUPUNKI = "Helsinki"     # sää ja verkkohaut
MAAKUNTA = "Uusimaa"
HA_URL = "http://homeassistant.local:8123"   # Home Assistant (valinnainen); avain.env:n HA_URL ohittaa tämän

# Väliheitot: Kouhia kommentoi joskus huoneen juttelua, vaikka sen nimeä ei sanota. True = noin 10 minuutin välein
# (klo 6-20) muutama viimeinen lause lähetetään Groqille ja Claudelle. Kerro siitä kaikille, jotka ovat huoneessa.
VALIHEITOT = False
