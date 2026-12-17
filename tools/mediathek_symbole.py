#!/usr/bin/env python3
"""Pictures for plugin.video.limby.mediathek – the skin stays untouched.

- icon.png: the add-on's app tile (tvOS: colour gradient, white glyph)
- resources/media/blatt_*.png: square colour tiles for the choice sheet (DialogSelect list 6 shows ListItem.Icon
  at 100 x 56 left of the text, on dark glass and on the white focus row – coloured tiles read on both).
  Symbols instead of „Als Film / Als Serie“.
- resources/media/karte_*.png: 16:9 cards for the non-programme items in the picture rows (view 52), which
  otherwise stay empty because LiMby has no DefaultFolder.png
Drawn like tools/bauen.py: 24-unit glyph grid, round caps, white.
"""
import math
from pathlib import Path

import cairo

ADDON = Path(__file__).resolve().parent.parent / "plugin.video.limby.mediathek"
MEDIA = ADDON / "resources" / "media"

# Apple system colours, dark appearance (as in skin.limby/colors: blau = 0A84FF)
BLAU = (0x0A, 0x84, 0xFF)
INDIGO = (0x5E, 0x5C, 0xE6)
GRUEN = (0x30, 0xD1, 0x58)
ORANGE = (0xFF, 0x9F, 0x0A)
GRAU = (0x63, 0x63, 0x66)
TUERKIS = (0x40, 0xC8, 0xE0)
LILA = (0xBF, 0x5A, 0xF2)
ROT = (0xFF, 0x45, 0x3A)
PINK = (0xFF, 0x37, 0x5F)


def rgb(c, f=1.0):
    return tuple(min(1.0, x / 255 * f) for x in c)


# ---- glyphs (24 x 24 grid, white, drawn on the current path) ------------------------------------
def film(c):  # film strip: frame with perforation on both sides
    c.set_line_width(2)
    kante(c, 3.5, 3, 17, 18, 2.5)
    c.stroke()
    c.move_to(7.5, 3)
    c.line_to(7.5, 21)
    c.move_to(16.5, 3)
    c.line_to(16.5, 21)
    c.move_to(3.5, 12)
    c.line_to(20.5, 12)
    c.move_to(3.5, 7.5)
    c.line_to(7.5, 7.5)
    c.move_to(3.5, 16.5)
    c.line_to(7.5, 16.5)
    c.move_to(16.5, 7.5)
    c.line_to(20.5, 7.5)
    c.move_to(16.5, 16.5)
    c.line_to(20.5, 16.5)
    c.stroke()


def tv(c):  # screen on a stand (SF „tv“), used for series as in the Apple TV app
    c.set_line_width(2)
    kante(c, 2.5, 4, 19, 13, 2.5)
    c.stroke()
    c.move_to(8, 20.5)
    c.line_to(16, 20.5)
    c.stroke()


def play(c):
    c.move_to(8, 5)
    c.line_to(19, 12)
    c.line_to(8, 19)
    c.close_path()
    c.set_line_width(1.6)
    c.fill_preserve()
    c.stroke()


def liste(c):  # list.bullet
    c.set_line_width(2)
    for y in (6, 12, 18):
        c.arc(4.5, y, 1.4, 0, 2 * math.pi)
        c.fill()
        c.move_to(9, y)
        c.line_to(20.5, y)
        c.stroke()


def haken(c):
    c.set_line_width(2.8)
    c.move_to(5, 12.5)
    c.line_to(10, 17.5)
    c.line_to(19.5, 6.5)
    c.stroke()


def laden(c):  # arrow down into a tray: „auf den Server“
    c.set_line_width(2.2)
    c.move_to(12, 3)
    c.line_to(12, 14.5)
    c.stroke()
    c.move_to(7, 10)
    c.line_to(12, 15)
    c.line_to(17, 10)
    c.stroke()
    c.move_to(3.5, 15)
    c.line_to(3.5, 20.5)
    c.line_to(20.5, 20.5)
    c.line_to(20.5, 15)
    c.stroke()


def uhr(c):  # waiting / on its way
    c.set_line_width(2)
    c.arc(12, 12, 9, 0, 2 * math.pi)
    c.stroke()
    c.move_to(12, 6.5)
    c.line_to(12, 12)
    c.line_to(16, 14.5)
    c.stroke()


def stapel(c, n):  # square.stack: front card, n-1 shorter edges behind it (Staffel 2, ganze Serie 3)
    c.set_line_width(2)
    kante(c, 3, 9, 18, 12, 2.5)
    c.stroke()
    for k in range(1, n):
        y = 9 - k * 3
        c.move_to(3 + k * 2.2, y)
        c.line_to(21 - k * 2.2, y)
        c.stroke()


def staffel(c):
    stapel(c, 2)


def ganze_serie(c):
    stapel(c, 3)


def glocke(c):  # bell: new episodes come by themselves
    c.set_line_width(2)
    c.move_to(5, 17)
    c.curve_to(6.5, 15.5, 6.5, 13, 6.5, 11)
    c.curve_to(6.5, 7.5, 9, 5, 12, 5)
    c.curve_to(15, 5, 17.5, 7.5, 17.5, 11)
    c.curve_to(17.5, 13, 17.5, 15.5, 19, 17)
    c.close_path()
    c.stroke()
    c.move_to(12, 3)
    c.line_to(12, 5)
    c.stroke()
    c.move_to(9.8, 19.6)
    c.curve_to(10.4, 21.2, 13.6, 21.2, 14.2, 19.6)
    c.stroke()


def aufnahme(c):  # record: ring around a dot, as LiMby's symbol_aufnahme (Emby „TV Aufnahmen“)
    c.set_line_width(2)
    c.arc(12, 12, 9.5, 0, 2 * math.pi)
    c.stroke()
    c.arc(12, 12, 5.5, 0, 2 * math.pi)
    c.fill()


def lupe(c):
    c.set_line_width(2.6)
    c.arc(10.2, 10.2, 6.4, 0, 2 * math.pi)
    c.stroke()
    c.move_to(15, 15)
    c.line_to(20.5, 20.5)
    c.stroke()


def mehr(c):  # „Weitere Treffer“: three dots
    for x in (5, 12, 19):
        c.arc(x, 12, 2, 0, 2 * math.pi)
        c.fill()


def mediathek(c):  # app glyph: screen with a play triangle
    c.set_line_width(1.8)
    kante(c, 2.5, 4, 19, 13, 2.5)
    c.stroke()
    c.move_to(10, 7.5)
    c.line_to(15, 10.5)
    c.line_to(10, 13.5)
    c.close_path()
    c.fill()
    c.move_to(8, 20.5)
    c.line_to(16, 20.5)
    c.stroke()


def kante(c, x, y, w, h, r):
    c.new_sub_path()
    c.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    c.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    c.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    c.close_path()


def glyph(c, zeichne, x, y, groesse):
    c.save()
    c.translate(x, y)
    c.scale(groesse / 24, groesse / 24)
    c.set_source_rgb(1, 1, 1)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    zeichne(c)
    c.restore()


def kachel(name, farbe, zeichne, groesse=112):
    """Square colour tile, iOS corner (22.5 %), light from above, white glyph at 58 %."""
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, groesse, groesse)
    c = cairo.Context(s)
    kante(c, 0, 0, groesse, groesse, groesse * 0.225)
    verlauf = cairo.LinearGradient(0, 0, 0, groesse)
    verlauf.add_color_stop_rgb(0, *rgb(farbe, 1.18))
    verlauf.add_color_stop_rgb(1, *rgb(farbe, 0.88))
    c.set_source(verlauf)
    c.fill()
    g = groesse * 0.58
    glyph(c, zeichne, (groesse - g) / 2, (groesse - g) / 2, g)
    MEDIA.mkdir(parents=True, exist_ok=True)
    s.write_to_png(str(MEDIA / f"{name}.png"))


def karte(name, zeichne, text_farbe=(0xEB, 0xEB, 0xF5)):
    """16:9 card (the skin masks the corners): zelle_hell grey, glyph in the middle."""
    w, h = 512, 288
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    c = cairo.Context(s)
    verlauf = cairo.LinearGradient(0, 0, 0, h)
    verlauf.add_color_stop_rgb(0, *rgb((0x3A, 0x3A, 0x3C)))
    verlauf.add_color_stop_rgb(1, *rgb((0x2C, 0x2C, 0x2E)))
    c.set_source(verlauf)
    c.paint()
    g = 112
    glyph(c, zeichne, (w - g) / 2, (h - g) / 2, g)
    s.write_to_png(str(MEDIA / f"{name}.png"))


def symbol():
    """Add-on icon: tvOS app tile, blue to indigo."""
    n = 512
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, n, n)
    c = cairo.Context(s)
    kante(c, 0, 0, n, n, n * 0.225)
    verlauf = cairo.LinearGradient(0, 0, n, n)
    verlauf.add_color_stop_rgb(0, *rgb(BLAU, 1.1))
    verlauf.add_color_stop_rgb(1, *rgb(INDIGO, 0.95))
    c.set_source(verlauf)
    c.fill()
    g = n * 0.6
    glyph(c, mediathek, (n - g) / 2, (n - g) / 2 + n * 0.01, g)
    s.write_to_png(str(ADDON / "icon.png"))


if __name__ == "__main__":
    symbol()
    kachel("blatt_film", BLAU, film)
    kachel("blatt_serie", INDIGO, tv)
    kachel("blatt_ansehen", GRAU, play)
    kachel("blatt_folgen", GRAU, liste)
    kachel("blatt_fertig", GRUEN, haken)
    kachel("blatt_unterwegs", ORANGE, uhr)
    kachel("blatt_staffel", TUERKIS, staffel)
    kachel("blatt_ganze_serie", LILA, ganze_serie)
    kachel("blatt_abo", ROT, glocke)
    kachel("blatt_aufnahme", PINK, aufnahme)
    karte("karte_mehr", mehr)
    karte("karte_staffel", laden)
    # start page (Olaf 07.12.: senders as tiles – these come first in the same row)
    karte("karte_suche", lupe)
    karte("karte_letzte", uhr)
    karte("karte_filme", film)
    karte("karte_abo", glocke)
    karte("karte_uebertragungen", laden)
    karte("karte_sender", tv)  # sender without a logo, programme without a picture
    print("Symbole in", MEDIA)
