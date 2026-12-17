#!/usr/bin/env python3
"""Builds the 50 channel cards for own programmes and playlists (Olaf 01.11.: no plain white tile).

Every card differs in colour and motif: hues are spread over the whole colour wheel in an order
that puts neighbours far apart, each with a diagonal two-tone gradient, and each gets its own
white FontAwesome symbol. 512 x 288 (16:9) with rounded corners, so the skin can show it as the
whole tile. Output: script.limby.helfer/resources/karten/limby-karte-NN.png + karten.json (names).
"""
import colorsys
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ZIEL = Path(__file__).resolve().parent.parent / "script.limby.helfer" / "resources" / "karten"
SCHRIFT = "/usr/share/fonts/truetype/font-awesome/fontawesome-webfont.ttf"
B, H, RADIUS, S = 512, 288, 32, 3  # S = supersampling

# (name shown in the picker, FontAwesome 4 code point)
MOTIVE = [
    ("Film", 0xF008), ("Fernseher", 0xF26C), ("Musik", 0xF001), ("Stern", 0xF005), ("Herz", 0xF004),
    ("Rakete", 0xF135), ("Spiel", 0xF11B), ("Kaffee", 0xF0F4), ("Mond", 0xF186), ("Sonne", 0xF185),
    ("Blitz", 0xF0E7), ("Blatt", 0xF06C), ("Baum", 0xF1BB), ("Pfote", 0xF1B0), ("Käfer", 0xF188),
    ("Anker", 0xF13D), ("Flugzeug", 0xF072), ("Auto", 0xF1B9), ("Fahrrad", 0xF206), ("Schiff", 0xF21A),
    ("Raumfähre", 0xF197), ("Erde", 0xF0AC), ("Feuer", 0xF06D), ("Schneeflocke", 0xF2DC), ("Schirm", 0xF0E9),
    ("Geschenk", 0xF06B), ("Pokal", 0xF091), ("Fahne", 0xF024), ("Diamant", 0xF219), ("Puzzle", 0xF12E),
    ("Zauberstab", 0xF0D0), ("Labor", 0xF0C3), ("Doktorhut", 0xF19D), ("Buch", 0xF02D), ("Kamera", 0xF030),
    ("Kopfhörer", 0xF025), ("Mikrofon", 0xF130), ("Fußball", 0xF1E3), ("Torte", 0xF1FD), ("Besteck", 0xF0F5),
    ("Bier", 0xF0FC), ("Cocktail", 0xF000), ("Lächeln", 0xF118), ("Kind", 0xF1AE), ("Fernglas", 0xF1E5),
    ("Kompass", 0xF14E), ("Glocke", 0xF0F3), ("Haus", 0xF015), ("Wolke", 0xF0C2), ("Pinsel", 0xF1FC),
]


def farben(anzahl):
    """Hues in golden-angle order (neighbours far apart); saturation/brightness in three bands."""
    ergebnis = []
    for i in range(anzahl):
        h = (i * 0.618033988749895) % 1.0
        hell = (0.62, 0.50, 0.72)[i % 3]
        satt = (0.78, 0.88, 0.65)[(i // 3) % 3]
        if 0.13 < h < 0.45:  # yellow-green glows on screen: calmer and a little darker
            satt *= 0.72
            hell -= 0.08
        a = colorsys.hls_to_rgb(h, hell, satt)
        b = colorsys.hls_to_rgb((h + 0.07) % 1.0, hell - 0.18, min(1.0, satt + 0.08))
        ergebnis.append((tuple(int(c * 255) for c in a), tuple(int(c * 255) for c in b)))
    return ergebnis


def verlauf(oben, unten):
    """Diagonal gradient top-left → bottom-right."""
    bild = Image.new("RGB", (B * S, H * S))
    klein = Image.new("RGB", (64, 36))
    px = klein.load()
    for y in range(36):
        for x in range(64):
            t = (x / 63 * 0.6 + y / 35 * 0.4)
            px[x, y] = tuple(int(oben[k] + (unten[k] - oben[k]) * t) for k in range(3))
    return klein.resize(bild.size, Image.BICUBIC)


def karte(nummer, motiv, farbe):
    name, zeichen = motiv
    bild = verlauf(*farbe).convert("RGBA")
    # soft light from the top, as on tvOS cards
    glanz = Image.new("L", bild.size, 0)
    ImageDraw.Draw(glanz).ellipse((-B * S * 0.2, -H * S * 1.1, B * S * 1.2, H * S * 0.55), fill=46)
    glanz = glanz.filter(ImageFilter.GaussianBlur(40 * S))
    bild = Image.composite(Image.new("RGBA", bild.size, (255, 255, 255, 255)), bild, glanz)

    schrift = ImageFont.truetype(SCHRIFT, 132 * S)
    zeichnen = ImageDraw.Draw(bild)
    text = chr(zeichen)
    links, oben, rechts, unten = zeichnen.textbbox((0, 0), text, font=schrift)
    x = (B * S - (rechts - links)) / 2 - links
    y = (H * S - (unten - oben)) / 2 - oben
    schatten = Image.new("RGBA", bild.size, (0, 0, 0, 0))
    ImageDraw.Draw(schatten).text((x, y + 6 * S), text, font=schrift, fill=(0, 0, 0, 70))
    bild = Image.alpha_composite(bild, schatten.filter(ImageFilter.GaussianBlur(8 * S)))
    ImageDraw.Draw(bild).text((x, y), text, font=schrift, fill=(255, 255, 255, 255))

    maske = Image.new("L", bild.size, 0)
    ImageDraw.Draw(maske).rounded_rectangle((0, 0, B * S - 1, H * S - 1), radius=RADIUS * S, fill=255)
    bild.putalpha(maske)
    bild = bild.resize((B, H), Image.LANCZOS)
    datei = "limby-karte-%02d.png" % nummer
    bild.save(ZIEL / datei, optimize=True)
    return {"datei": datei, "name": name}


def main():
    ZIEL.mkdir(parents=True, exist_ok=True)
    liste = [karte(i + 1, m, f) for i, (m, f) in enumerate(zip(MOTIVE, farben(len(MOTIVE))))]
    (ZIEL / "karten.json").write_text(json.dumps(liste, ensure_ascii=False, indent=1), encoding="utf-8")
    # contact sheet for checking (not shipped)
    blatt = Image.new("RGB", (10 * 260 + 10, 5 * 156 + 10), (30, 30, 32))
    for i, k in enumerate(liste):
        b = Image.open(ZIEL / k["datei"]).resize((256, 144))
        blatt.paste(b, (10 + (i % 10) * 260, 10 + (i // 10) * 156), b)
    blatt.save(Path(__file__).resolve().parent.parent / "build-karten-uebersicht.png")
    print(len(liste), "Karten in", ZIEL)


if __name__ == "__main__":
    main()
