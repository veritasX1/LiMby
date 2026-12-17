#!/usr/bin/env python3
"""Builds the generated parts of skin.limby: textures, icons and the tab bar.

The skin lays out a 960 x 720 (4:3) canvas. Kodi stretches it onto the 16:9 output and the
tube TV squeezes that back to 4:3, so everything drawn here keeps its true shape on screen.
the reference app sizes carry over at 1 dp = 4/3 units (the reference app: 720 x 540 dp on the same screen).
"""
import math
from pathlib import Path

import cairo
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent / "skin.limby"
MEDIA = ROOT / "media"
FONTS = ROOT / "fonts"
S = 4  # supersampling for smooth edges


def dp(v):
    return round(v * 4 / 3)


def save(img, name):
    MEDIA.mkdir(parents=True, exist_ok=True)
    img.save(MEDIA / name, optimize=True)


def rounded(w, h, r, fill=255):
    """Antialiased white rounded rectangle as an alpha mask (RGBA white)."""
    big = Image.new("L", (w * S, h * S), 0)
    ImageDraw.Draw(big).rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=r * S, fill=fill)
    mask = big.resize((w, h), Image.LANCZOS)
    out = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    out.putalpha(mask)
    return out


def textures():
    save(Image.new("RGBA", (8, 8), (255, 255, 255, 255)), "weiss.png")
    # Capsules, one per height so the 9-slice border is exactly half the height (true semicircles).
    for h in (8, 10, 12, 45, 51, 56, 61, 64, 65, 72):  # 65: tab bar (tab 51 + 2 x 7)
        save(rounded(h * 2 + 2, h, h / 2), f"kapsel{h}.png")
    # Rounded rectangles for cards, fields and panels (border = radius).
    for r in (10, 13, 16, 24):
        save(rounded(r * 4, r * 4, r), f"ecke{r}.png")
    # Image masks (diffuse) at the exact size they are used, corner radius 16 (the reference app 12 dp).
    for name, (w, h) in {"karte": (256, 144), "poster": (141, 211), "folge": (224, 126), "sender": (176, 99)}.items():
        save(rounded(w, h, dp(12)), f"maske_{name}.png")
    # Soft shadow under lifted items: blurred dark rounded rect, used as a 9-slice with border 40.
    w = h = 160
    pad = 40
    img = Image.new("L", (w, h), 0)
    ImageDraw.Draw(img).rounded_rectangle([pad, pad + 10, w - pad, h - pad + 10], radius=16, fill=200)
    img = img.filter(ImageFilter.GaussianBlur(16))
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.putalpha(img)
    save(out, "schatten.png")
    # Scrims for text over pictures (detail page, player panel).
    grad = Image.new("RGBA", (8, 256))
    for y in range(256):
        t = y / 255
        grad.putpixel((0, y), (0, 0, 0, round(255 * min(1, t * 1.25) ** 1.6)))
    grad = grad.resize((8, 256))
    for x in range(8):
        for y in range(256):
            grad.putpixel((x, y), grad.getpixel((0, y)))
    save(grad, "verlauf_unten.png")
    save(grad.rotate(90, expand=True).transpose(Image.FLIP_LEFT_RIGHT), "verlauf_links.png")


def icon(name, draw, size=96):
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    c = cairo.Context(surf)
    c.scale(size / 24, size / 24)
    c.set_source_rgb(1, 1, 1)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    draw(c)
    surf.write_to_png(str(MEDIA / f"symbol_{name}.png"))


def icons():
    def lupe(c):
        c.set_line_width(2.6)
        c.arc(10.2, 10.2, 6.4, 0, 2 * math.pi)
        c.stroke()
        c.move_to(15, 15)
        c.line_to(20.5, 20.5)
        c.stroke()

    def zahnrad(c):
        teeth, ro, ri = 8, 10.6, 8.2
        for i in range(teeth * 2):
            a0 = 2 * math.pi * i / (teeth * 2) - math.pi / (teeth * 2)
            a1 = a0 + 2 * math.pi / (teeth * 2)
            r = ro if i % 2 == 0 else ri
            c.arc(12, 12, r, a0, a1)
        c.close_path()
        c.new_sub_path()
        c.arc_negative(12, 12, 3.6, 2 * math.pi, 0)
        c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        c.fill()

    def play(c):
        c.move_to(7, 4.5)
        c.line_to(19.5, 12)
        c.line_to(7, 19.5)
        c.close_path()
        c.set_line_width(1.5)
        c.stroke_preserve()
        c.fill()

    def pause(c):
        c.rectangle(6, 4.5, 4, 15)
        c.rectangle(14, 4.5, 4, 15)
        c.fill()

    def haken(c):
        c.set_line_width(2.8)
        c.move_to(5, 12.5)
        c.line_to(10, 17.5)
        c.line_to(19.5, 6.5)
        c.stroke()

    def zurueck(c):  # backspace key
        c.set_line_width(2)
        c.move_to(8.5, 5.5)
        c.line_to(21, 5.5)
        c.line_to(21, 18.5)
        c.line_to(8.5, 18.5)
        c.line_to(2.5, 12)
        c.close_path()
        c.stroke()
        c.move_to(11.5, 9)
        c.line_to(17.5, 15)
        c.move_to(17.5, 9)
        c.line_to(11.5, 15)
        c.stroke()

    def leer(c):  # space bar
        c.set_line_width(2.2)
        c.move_to(4, 11)
        c.line_to(4, 16)
        c.line_to(20, 16)
        c.line_to(20, 11)
        c.stroke()

    def tv(c):
        c.set_line_width(2.2)
        c.rectangle(2.5, 4.5, 19, 12.5)
        c.stroke()
        c.move_to(8, 20.5)
        c.line_to(16, 20.5)
        c.stroke()

    def ton(c):  # speech bubble for audio/subtitle tracks
        c.set_line_width(2)
        c.move_to(4, 5)
        c.line_to(20, 5)
        c.line_to(20, 16)
        c.line_to(11, 16)
        c.line_to(6, 20)
        c.line_to(6, 16)
        c.line_to(4, 16)
        c.close_path()
        c.stroke()

    def bild(c):  # aspect: rectangle with corner arrows
        c.set_line_width(2)
        c.rectangle(2.5, 5, 19, 14)
        c.stroke()
        for (x, y, dx, dy) in ((6, 8.5, 1, 1), (18, 15.5, -1, -1)):
            c.move_to(x, y + 3.5 * dy)
            c.line_to(x, y)
            c.line_to(x + 3.5 * dx, y)
            c.stroke()

    def vor(c):  # skip forward 30
        c.set_line_width(2.2)
        c.arc(12, 13, 7.5, -math.pi * 0.95, math.pi * 0.7)
        c.stroke()
        c.move_to(4.2, 4.5)
        c.line_to(4.6, 10.2)
        c.line_to(10, 9)
        c.stroke()

    def stop(c):
        c.rectangle(5.5, 5.5, 13, 13)
        c.fill()

    def lautsprecher(c):
        c.move_to(3.5, 9)
        c.line_to(7.5, 9)
        c.line_to(12.5, 4.5)
        c.line_to(12.5, 19.5)
        c.line_to(7.5, 15)
        c.line_to(3.5, 15)
        c.close_path()
        c.fill()
        c.set_line_width(2)
        c.arc(13, 12, 4.5, -0.9, 0.9)
        c.stroke()
        c.arc(13, 12, 8, -0.9, 0.9)
        c.stroke()

    def untertitel(c):
        c.set_line_width(2)
        c.rectangle(2.5, 5, 19, 14)
        c.stroke()
        for (x0, x1, y) in ((6, 11, 11.5), (13, 18, 11.5), (6, 15, 15.5)):
            c.move_to(x0, y)
            c.line_to(x1, y)
            c.stroke()

    def aufnahme(c):  # record: ring around a dot, as on Apple TV
        c.set_line_width(2)
        c.arc(12, 12, 9.5, 0, 2 * math.pi)
        c.stroke()
        c.arc(12, 12, 5.5, 0, 2 * math.pi)
        c.fill()

    for name, f in dict(aufnahme=aufnahme, lupe=lupe, lautsprecher=lautsprecher, untertitel=untertitel, zahnrad=zahnrad, play=play, pause=pause, haken=haken, zurueck=zurueck,
                        leer=leer, tv=tv, ton=ton, bild=bild, vor=vor, stop=stop).items():
        icon(name, f)


# ---- tab bar ------------------------------------------------------------------------------------
TABS = [  # (id, label or icon, property value, onclick)
    (9101, "@lupe", "suche", "RunScript(script.limby.helfer,search)"),
    (9102, "Start", "start", "SetFocus(2000)"),
    (9103, "Serien", "serien", "SetFocus(2100)"),
    (9104, "Filme", "filme", "SetFocus(2200)"),
    (9105, "Videos", "videos", "SetFocus(2300)"),
    (9106, "Rekorder", "rekorder", "SetFocus(2400)"),
    (9107, "Internet", "internet", "SetFocus(2500)"),
    (9108, "Live-TV", "tv", "SetFocus(2600)"),
    (9109, "@zahnrad", "einstellungen", "ActivateWindow(Settings)"),
]
TAB_FONT = FONTS / "Inter-SemiBold.ttf"
TAB_SIZE = dp(16)       # the reference app Mass.TEXT - 1
TAB_H = dp(38)
TAB_PAD = 14            # the reference app 16 dp did not fit nine tabs into the safe area
ICON_PAD = 14
ICON = 26
BAR_PAD = dp(5)
BAR_TOP = dp(34)


def tabbar():
    font = ImageFont.truetype(str(TAB_FONT), TAB_SIZE)
    widths = []
    for _, label, _, _ in TABS:
        if label.startswith("@"):
            widths.append(ICON + 2 * ICON_PAD)
        else:
            widths.append(math.ceil(font.getlength(label)) + 2 * TAB_PAD)
    total = sum(widths) + 2 * BAR_PAD
    left = (960 - total) / 2
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by tools/bauen.py: tvOS tab bar, a glass capsule centred at the top. -->",
           "<includes>", '\t<include name="Reiterleiste">',
           '\t\t<control type="group" id="9100">',
           f"\t\t\t<left>{left:.0f}</left><top>{BAR_TOP}</top><width>{total}</width><height>{TAB_H + 2 * BAR_PAD}</height>",
           f'\t\t\t<control type="image"><width>{total}</width><height>{TAB_H + 2 * BAR_PAD}</height>'
           f'<texture border="{(TAB_H + 2 * BAR_PAD) // 2}" colordiffuse="glas">kapsel{TAB_H + 2 * BAR_PAD}.png</texture></control>']
    x = BAR_PAD
    for i, ((cid, label, prop, click), w) in enumerate(zip(TABS, widths)):
        prev_id = TABS[i - 1][0] if i > 0 else TABS[-1][0]
        next_id = TABS[i + 1][0] if i + 1 < len(TABS) else TABS[0][0]
        sel = f"String.IsEqual(Window(Home).Property(limby.reiter),{prop})"
        out.append(f'\t\t\t<control type="group"><left>{x}</left><top>{BAR_PAD}</top>')
        # selected tab while the bar is not focused: soft fill, white label (tvOS)
        out.append(f'\t\t\t\t<control type="image"><width>{w}</width><height>{TAB_H}</height>'
                   f'<texture border="{TAB_H // 2}" colordiffuse="fuellung">kapsel{TAB_H}.png</texture>'
                   f'<visible>{sel} + !Control.HasFocus({cid})</visible>'
                   f'<animation effect="fade" time="200">VisibleChange</animation></control>')
        down = click[9:-1] if click.startswith("SetFocus(") else "noop"
        btn = [f'\t\t\t\t<control type="button" id="{cid}">',
               f"\t\t\t\t\t<width>{w}</width><height>{TAB_H}</height>",
               f'\t\t\t\t\t<texturefocus border="{TAB_H // 2}" colordiffuse="text">kapsel{TAB_H}.png</texturefocus>',
               "\t\t\t\t\t<texturenofocus />",
               "\t\t\t\t\t<font>reiter</font><align>center</align><aligny>center</aligny><textoffsetx>0</textoffsetx>",
               "\t\t\t\t\t<textcolor>sekundaer</textcolor><focusedcolor>schwarz</focusedcolor>",
               f"\t\t\t\t\t<onleft>{prev_id}</onleft><onright>{next_id}</onright><ondown>{down}</ondown><onup>noop</onup>",
               f"\t\t\t\t\t<onfocus>SetProperty(limby.reiter,{prop},Home)</onfocus>",
               f"\t\t\t\t\t<onclick>{click}</onclick>",
               '\t\t\t\t\t<animation effect="zoom" start="100" end="106" center="auto" time="200" tween="cubic" easing="inout">Focus</animation>',
               '\t\t\t\t\t<animation effect="zoom" start="106" end="100" center="auto" time="200" tween="cubic" easing="inout">Unfocus</animation>']
        if label.startswith("@"):
            btn.append("\t\t\t\t\t<label></label>")
        else:
            btn.append(f"\t\t\t\t\t<label>{label}</label>")
        btn.append("\t\t\t\t</control>")
        out += btn
        if label.startswith("@"):
            # icon on top of the button: dark when focused, secondary otherwise, white when selected
            out.append(f'\t\t\t\t<control type="image"><left>{(w - ICON) / 2:.1f}</left><top>{(TAB_H - ICON) / 2:.1f}</top>'
                       f'<width>{ICON}</width><height>{ICON}</height><aspectratio>keep</aspectratio>'
                       f'<texture colordiffuse="$VAR[ReiterSymbol{cid}]">symbol_{label[1:]}.png</texture>'
                       f'<animation effect="zoom" start="100" end="106" center="{w / 2:.1f},{TAB_H / 2:.1f}" time="200" tween="cubic" easing="inout" condition="Control.HasFocus({cid})">Conditional</animation></control>')
        else:
            # selected but unfocused tab: white label drawn over the secondary one
            out.append(f'\t\t\t\t<control type="label"><width>{w}</width><height>{TAB_H}</height><font>reiter</font>'
                       f'<align>center</align><aligny>center</aligny><textcolor>text</textcolor><label>{label}</label>'
                       f'<visible>{sel} + !Control.HasFocus({cid})</visible></control>')
        out.append("\t\t\t</control>")
        x += w
    out += ["\t\t</control>", "\t</include>"]
    # icon colours
    for cid, label, prop, _ in TABS:
        if label.startswith("@"):
            sel = f"String.IsEqual(Window(Home).Property(limby.reiter),{prop})"
            out += [f'\t<variable name="ReiterSymbol{cid}">',
                    f'\t\t<value condition="Control.HasFocus({cid})">schwarz</value>',
                    f'\t\t<value condition="{sel}">text</value>',
                    "\t\t<value>sekundaer</value>", "\t</variable>"]
    out.append("</includes>")
    (ROOT / "xml" / "IncludesReiter.xml").write_text("\n".join(out) + "\n", encoding="utf-8")
    return left, total


def spinner(size=96):
    """tvOS activity indicator: eight spokes fading around the circle."""
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    c = cairo.Context(surf)
    c.translate(size / 2, size / 2)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.set_line_width(size * 0.09)
    for i in range(8):
        a = 2 * math.pi * i / 8
        c.set_source_rgba(1, 1, 1, 0.25 + 0.75 * i / 7)
        c.move_to(math.cos(a) * size * 0.22, math.sin(a) * size * 0.22)
        c.line_to(math.cos(a) * size * 0.42, math.sin(a) * size * 0.42)
        c.stroke()
    surf.write_to_png(str(MEDIA / "laden.png"))


def keyboard():
    """DialogKeyboard.xml: four rows of 13 keys (Kodi fills in the letters) and a row of special keys."""
    rows, cols, key, pitch = 4, 13, 56, 64
    left0 = (960 - (12 * pitch - (pitch - key))) / 2  # German layouts use 12 keys per row; a 13th sits right of centre
    top0 = 214
    specials = [(302, "Groß", 112), (304, "[B]123[/B]", 112), (32, "Leerzeichen", 248), (8, "Löschen", 128), (300, "Fertig", 128)]
    sp_gap = 16
    sp_left0 = (960 - (sum(w for _, _, w in specials) + sp_gap * (len(specials) - 1))) / 2
    sp_top = top0 + rows * pitch + 16
    sp_x = []
    x = sp_left0
    for cid, _, w in specials:
        sp_x.append((cid, x, w))
        x += w + sp_gap

    def nearest_special(xc):
        return min(sp_x, key=lambda t: abs(t[1] + t[2] / 2 - xc))[0]

    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by tools/bauen.py. tvOS grid keyboard: keys without background, white and lifted on focus. -->",
           "<window>", '\t<defaultcontrol always="true">100</defaultcontrol>', "\t<controls>",
           "\t\t<include>Hintergrund</include>",
           '\t\t<control type="group">', "\t\t\t<include>AlarmAuf</include>",
           '\t\t\t<control type="label" id="311"><left>64</left><top>52</top><width>832</width><height>36</height>'
           "<font>ueberschrift</font><align>center</align><textcolor>text</textcolor><scroll>false</scroll></control>",
           '\t\t\t<control type="image"><left>64</left><top>110</top><width>832</width><height>64</height>'
           '<texture border="13" colordiffuse="fuellung">ecke13.png</texture></control>',
           '\t\t\t<control type="edit" id="312"><left>64</left><top>110</top><width>832</width><height>64</height>'
           "<font>taste</font><textoffsetx>24</textoffsetx><aligny>center</aligny><textcolor>text</textcolor>"
           "<texturefocus /><texturenofocus /></control>"]
    for r in range(rows):
        for c in range(cols):
            cid = 100 + r * 20 + c
            x = left0 + c * pitch
            y = top0 + r * pitch
            up = 100 + (r - 1) * 20 + c if r > 0 else "noop"
            down = 100 + (r + 1) * 20 + c if r < rows - 1 else nearest_special(x + key / 2)
            lft = cid - 1 if c > 0 else "noop"
            rgt = cid + 1 if c < cols - 1 else "noop"
            out.append(
                f'\t\t\t<control type="button" id="{cid}"><left>{x:.0f}</left><top>{y}</top><width>{key}</width><height>{key}</height>'
                "<font>taste</font><align>center</align><aligny>center</aligny><textoffsetx>0</textoffsetx>"
                "<textcolor>text</textcolor><focusedcolor>schwarz</focusedcolor>"
                '<texturefocus border="13" colordiffuse="text">ecke13.png</texturefocus><texturenofocus />'
                f"<onup>{up}</onup><ondown>{down}</ondown><onleft>{lft}</onleft><onright>{rgt}</onright>"
                '<animation effect="zoom" start="100" end="112" center="auto" time="150" tween="cubic" easing="inout">Focus</animation>'
                '<animation effect="zoom" start="112" end="100" center="auto" time="150" tween="cubic" easing="inout">Unfocus</animation>'
                "</control>")
    for i, (cid, x, w) in enumerate(sp_x):
        label = specials[i][1]
        kind = "radiobutton" if cid in (302, 304) else "button"
        up = 100 + (rows - 1) * 20 + max(0, min(cols - 1, round((x + w / 2 - left0 - key / 2) / pitch)))
        lft = sp_x[i - 1][0] if i > 0 else "noop"
        rgt = sp_x[i + 1][0] if i + 1 < len(sp_x) else "noop"
        extra = ""
        if kind == "radiobutton":
            extra = (f"<radioposx>{w - 34}</radioposx><radiowidth>22</radiowidth><radioheight>22</radioheight>"
                     '<textureradioonfocus colordiffuse="schwarz">symbol_haken.png</textureradioonfocus>'
                     '<textureradioonnofocus colordiffuse="blau">symbol_haken.png</textureradioonnofocus>'
                     "<textureradioofffocus /><textureradiooffnofocus />")
        out.append(
            f'\t\t\t<control type="{kind}" id="{cid}"><left>{x:.0f}</left><top>{sp_top}</top><width>{w}</width><height>56</height>'
            "<font>text_fett</font><align>center</align><aligny>center</aligny><textoffsetx>0</textoffsetx>"
            "<textcolor>text</textcolor><focusedcolor>schwarz</focusedcolor>"
            '<texturefocus border="28" colordiffuse="text">kapsel56.png</texturefocus>'
            '<texturenofocus border="28" colordiffuse="knopf">kapsel56.png</texturenofocus>'
            f"<label>{label}</label><onup>{up}</onup><ondown>noop</ondown><onleft>{lft}</onleft><onright>{rgt}</onright>"
            f"{extra}"
            '<animation effect="zoom" start="100" end="106" center="auto" time="150" tween="cubic" easing="inout">Focus</animation>'
            '<animation effect="zoom" start="106" end="100" center="auto" time="150" tween="cubic" easing="inout">Unfocus</animation>'
            "</control>")
    out += ["\t\t</control>", "\t</controls>", "</window>"]
    (ROOT / "xml" / "DialogKeyboard.xml").write_text("\n".join(out) + "\n", encoding="utf-8")


if __name__ == "__main__":
    keyboard()
    textures()
    spinner()
    icons()
    print("Reiterleiste", tabbar())
