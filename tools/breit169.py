#!/usr/bin/env python3
"""Builds the 16:9 copy of skin.limby for a 16:9 TV into build/169/skin.limby.

skin.limby itself stays exactly as it is: its 960 x 720 (4:3) canvas is stretched by Kodi and squeezed back by a 4:3
TV stays untouched. This copy only changes what a
16:9 screen needs and leaves every layout value of the 4:3 skin alone:

- one canvas of 1280 x 720 (16:9), so nothing is stretched;
- every window keeps its 960 layout and gets an origin: 160 (centred), 320 for the glass sheets from the right (tvOS:
  they sit at the screen's edge);
- surfaces and scrims behind it reach across the whole width, the detail picture fills the screen.

Run tools/bauen.py first (media), then this; tools/aufspielen.sh does both with BREIT=169.
"""
import re
import shutil
from pathlib import Path

HIER = Path(__file__).resolve().parent.parent
QUELLE = HIER / "skin.limby"
ZIEL = HIER / "build" / "169" / "skin.limby"

# windows with the glass sheet from the right (include „Blatt“): origin 320 puts its right edge on the screen's
SHEET_ORIGIN, ORIGIN = 320, 160
# surfaces whose horizontal extent does not matter (plain colour, vertical scrims): far wider than any origin needs
WEIT = "<left>-320</left>\n\t\t\t<width>1600</width>"


def ersetzen(text, alt, neu, anzahl, datei):
    gefunden = text.count(alt)
    if gefunden != anzahl:
        raise SystemExit(f"{datei}: „{alt.strip()[:60]}…“ {gefunden}× statt {anzahl}× – skin.limby geändert? breit169.py anpassen")
    return text.replace(alt, neu)


def main():
    if ZIEL.exists():
        shutil.rmtree(ZIEL)
    shutil.copytree(QUELLE, ZIEL, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    addon = ZIEL / "addon.xml"
    text = addon.read_text(encoding="utf-8")
    text = ersetzen(text, '<res width="960" height="720" aspect="4:3" default="true" folder="xml" />',
                    '<res width="1280" height="720" aspect="16:9" default="true" folder="xml" />', 1, "addon.xml")
    text = ersetzen(text, "<!-- One 4:3 canvas: Kodi stretches it onto the 16:9 output, the tube TV squeezes it back. -->",
                    "<!-- 16:9 copy (tools/breit169.py): the 960 layout centred on a 1280 x 720 canvas, nothing stretched. -->",
                    1, "addon.xml")
    text = text.replace("am 4:3-Röhrenfernseher", "am 16:9-Fernseher")
    addon.write_text(text, encoding="utf-8")

    xml = ZIEL / "xml"
    fenster = 0
    for datei in sorted(xml.glob("*.xml")):
        text = datei.read_text(encoding="utf-8")
        name = datei.name
        if name == "Includes.xml":
            text = ersetzen(text, "<include name=\"Hintergrund\">\n\t\t<control type=\"image\">\n\t\t\t<width>960</width>",
                            "<include name=\"Hintergrund\">\n\t\t<control type=\"image\">\n\t\t\t" + WEIT, 1, name)
        elif name == "IncludesDialoge.xml":
            text = ersetzen(text, "<include name=\"Abdunkeln\">\n\t\t<control type=\"image\">\n\t\t\t<width>960</width>",
                            "<include name=\"Abdunkeln\">\n\t\t<control type=\"image\">\n\t\t\t" + WEIT, 1, name)
        elif name == "IncludesSpieler.xml":
            text = ersetzen(text, "<top>360</top>\n\t\t\t\t<width>960</width>",
                            "<left>-320</left>\n\t\t\t\t<top>360</top>\n\t\t\t\t<width>1600</width>", 1, name)
        elif name == "DialogVideoInfo.xml":
            text = ersetzen(text, "<control type=\"image\">\n\t\t\t<width>960</width>\n\t\t\t<height>720</height>\n\t\t\t<aspectratio>scale</aspectratio>",
                            "<control type=\"image\">\n\t\t\t<left>-160</left>\n\t\t\t<width>1280</width>\n\t\t\t<height>720</height>\n\t\t\t<aspectratio>scale</aspectratio>", 1, name)
            text = ersetzen(text, "<width>720</width>\n\t\t\t<height>720</height>\n\t\t\t<texture>verlauf_links.png</texture>",
                            "<left>-160</left>\n\t\t\t<width>880</width>\n\t\t\t<height>720</height>\n\t\t\t<texture>verlauf_links.png</texture>", 1, name)
            text = ersetzen(text, "<top>240</top>\n\t\t\t<width>960</width>",
                            "<left>-320</left>\n\t\t\t<top>240</top>\n\t\t\t<width>1600</width>", 1, name)
        elif name == "MyPVRGuide.xml":
            # the guide uses the whole width (origin 0 below): more time on screen, the clock at the right edge, and the
            # date in a row of its own – in the ruler it ran into the first time mark („November30“)
            text = ersetzen(text, "<left>696</left>", "<left>1016</left>", 1, name)
            text = ersetzen(text, "<left>48</left>\n\t\t\t<top>124</top>\n\t\t\t<width>864</width>",
                            "<left>48</left>\n\t\t\t<top>124</top>\n\t\t\t<width>1184</width>", 1, name)
            text = ersetzen(text, "<timeblocks>18</timeblocks>", "<timeblocks>26</timeblocks>", 1, name)
            text = ersetzen(text, "\t\t\t<rulerlayout height=\"40\" width=\"38\">",
                            "\t\t\t<rulerdatelayout height=\"36\" width=\"1184\">\n\t\t\t\t<control type=\"label\">\n"
                            "\t\t\t\t\t<left>8</left>\n\t\t\t\t\t<width>1168</width>\n\t\t\t\t\t<height>36</height>\n"
                            "\t\t\t\t\t<aligny>center</aligny>\n\t\t\t\t\t<font>klein_fett</font>\n"
                            "\t\t\t\t\t<textcolor>sekundaer</textcolor>\n\t\t\t\t\t<label>$INFO[ListItem.Label]</label>\n"
                            "\t\t\t\t</control>\n\t\t\t</rulerdatelayout>\n"
                            "\t\t\t<rulerlayout height=\"40\" width=\"38\">", 1, name)
        if re.search(r"^<window\b", text, re.M) and name != "Pointer.xml":     # the pointer follows the screen
            if "<coordinates>" in text:
                raise SystemExit(f"{name}: hat schon <coordinates> – breit169.py anpassen")
            ursprung = SHEET_ORIGIN if "<include>Blatt</include>" in text else ORIGIN
            if name == "MyPVRGuide.xml":
                ursprung = 0
            text = re.sub(r"^(<window\b[^>]*>)\n", rf"\1\n\t<coordinates>\n\t\t<left>{ursprung}</left>\n\t\t<top>0</top>\n\t</coordinates>\n",
                          text, count=1, flags=re.M)
            fenster += 1
        datei.write_text(text, encoding="utf-8")
    print(f"16:9-Fassung: {ZIEL.relative_to(HIER)} ({fenster} Fenster mit Ursprung)")


if __name__ == "__main__":
    main()
