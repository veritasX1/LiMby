"""LiMby Mediathek.

Alle öffentlich-rechtlichen Mediatheken über den eigenen Aufnahme-Server (server/limby-aufnahme, Port 8775, /mt/…):
suchen, sofort ansehen oder auf den Server laden – Filme nach Emby „Filme“, Folgen nach Emby „Serien“.
Serien nach Staffeln, Abos (neue Folgen kommen von selbst), Übertragungen.
Adresse + Schlüssel: addon_data/script.limby.helfer/aufnahme.json oder die Einstellungen von „LiMby Helfer“.
Listen mit Bildern laufen als „episodes“ → LiMby zeigt sie als Bildkarten mit Text darunter (Ansicht 52).
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

BASIS = sys.argv[0]
GRIFF = int(sys.argv[1])
ARGS = {k: v[0] for k, v in urllib.parse.parse_qs(sys.argv[2][1:]).items()}
HELFER = xbmcvfs.translatePath("special://profile/addon_data/script.limby.helfer/aufnahme.json")
EIGEN = xbmcvfs.translatePath("special://profile/addon_data/plugin.video.limby.mediathek/")
ZIEL = {"film": "Emby „Filme“", "serie": "Emby „Serien“", "aufnahme": "Emby „TV Aufnahmen“"}
ARTEN = ("serie", "film", "aufnahme")  # Reihenfolge der Kacheln im Blatt (der Vorschlag kommt nach vorn)
MEDIEN = os.path.join(xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo("path")), "resources", "media")
STATUS = {"fertig": "in Emby", "wartet": "wartet auf den Server", "läuft": "wird geladen", "fehlgeschlagen": "fehlgeschlagen"}


def einstellung():
    try:
        a = xbmcaddon.Addon("script.limby.helfer")
        if a.getSetting("aufnahme_adresse"):
            return {"adresse": a.getSetting("aufnahme_adresse"), "token": a.getSetting("aufnahme_token")}
    except Exception:
        pass
    try:
        with open(HELFER, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


E = einstellung()


def api(pfad, daten=None, zeit=40):
    if not E.get("adresse"):
        raise RuntimeError("Aufnahmedienst nicht eingerichtet")
    r = urllib.request.Request(E["adresse"].rstrip("/") + pfad, data=json.dumps(daten).encode() if daten is not None else None,
                               headers={"X-Token": E["token"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=zeit) as a:
            return json.loads(a.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as f:
        try:
            raise RuntimeError(json.loads(f.read().decode("utf-8")).get("fehler") or "HTTP %d" % f.code)
        except ValueError:
            raise RuntimeError("HTTP %d" % f.code)
    except urllib.error.URLError:
        raise RuntimeError("Server nicht erreichbar")


def url(**k):
    return BASIS + "?" + urllib.parse.urlencode(k)


def hinweis(text, fehler=False):
    xbmcgui.Dialog().notification("Mediathek", text, xbmcgui.NOTIFICATION_WARNING if fehler else xbmcgui.NOTIFICATION_INFO,
                                  4000 if fehler else 2500, sound=False)


def bild(i):
    return "%s/mt/bild?id=%s|X-Token=%s" % (E["adresse"].rstrip("/"), i, E["token"])


def medien(name):
    """Bilder aus tools/mediathek_symbole.py (Kacheln fürs Auswahlblatt, Karten für die Bildreihen)."""
    return os.path.join(MEDIEN, name + ".png")


def datum(t):
    return time.strftime("%d.%m.%Y", time.localtime(t)) if t else ""


def nummer(f):
    return "S%02dE%02d" % (f["staffel"], f["folge"]) if f.get("staffel") is not None and f.get("folge") is not None else ""


# ---------------------------------------------------------------- Bausteine
def ordner(titel, ziel, text="", symbol="DefaultFolder.png", kontext=None):
    li = xbmcgui.ListItem(titel)
    li.setArt({"icon": symbol, "thumb": symbol})
    if text:
        li.getVideoInfoTag().setPlot(text)
    if kontext:
        li.addContextMenuItems(kontext)
    xbmcplugin.addDirectoryItem(GRIFF, ziel, li, isFolder=True)


def sendung_eintrag(f, info, im_serienblatt=False):
    """Eine Sendung als Bildkarte. OK = sofort ansehen (Olaf 07.12.); Menütaste ☰ = auf den Server laden
    (als Film, als Folge, ganze Staffel, ganze Serie, Abo)."""
    d = info.get(f["id"]) or {}
    art = f.get("vorschlag")
    titel = f["titel"]
    zusatz = STATUS.get(f.get("status"), "")
    li = xbmcgui.ListItem(titel + ("  ·  " + zusatz if zusatz else ""))
    tag = li.getVideoInfoTag()
    tag.setTitle(titel + ("  ·  " + zusatz if zusatz else ""))
    # Raster 53 (KarteQuer): Folge → Serienname + „S10, F10 · Titel“; sonst Titel + „Jahr · Min.“ (ohne leeres „S, F“)
    if art == "serie" and f.get("staffel") is not None and f.get("folge") is not None:
        # Folgentitel ohne „(S26/E01)“ – die Karte zeigt „S26, F1“ schon darunter (Michelle 07.12.)
        rein = f.get("folgentitel") or re.sub(r"\s*[\(\[]\s*S\d+\s*/\s*E\d+\s*[\)\]]", "", titel).strip() or titel
        tag.setTitle(rein + ("  ·  " + zusatz if zusatz else ""))
        tag.setMediaType("episode")
        tag.setSeason(int(f["staffel"]))
        tag.setEpisode(int(f["folge"]))
    else:
        tag.setMediaType("movie" if art == "film" else "video")
    tag.setTvShowTitle(f.get("serie") or f.get("thema") or "")
    tag.setDuration(int(f.get("dauer") or 0))
    kopf = [f["sender"], str(f["jahr"]) if f.get("jahr") else "", "online seit " + datum(f.get("zeit")),
            ]
    hilfe = "OK: ansehen  ·  Menütaste: auf den Server laden" if not f.get("status") else "OK: ansehen  ·  ist " + STATUS.get(f["status"], "")
    tag.setPlot(hilfe + "\n" + " · ".join(x for x in kopf if x) + "\n" + (d.get("beschreibung") or f.get("beschreibung") or ""))
    if f.get("jahr"):
        tag.setYear(int(f["jahr"]))
    tag.setStudios([f["sender"]])
    li.setArt({"thumb": bild(f["id"]), "fanart": bild(f["id"]), "icon": "DefaultVideo.png"})
    li.setProperty("IsPlayable", "true")
    ziel = url(a="abspielen", id=f["id"], titel=titel)
    # ☰: ein Eintrag, der das Kachelblatt öffnet (Film, Serie, Staffel, ganze Serie, Abo, alle Folgen)
    blatt = url(a="waehle", id=f["id"], art=art, thema=f["thema"], sender=f["sender"], titel=titel, nr=nummer(f),
                status=f.get("status") or "", st="" if f.get("staffel") is None else f["staffel"], im_blatt="1" if im_serienblatt else "")
    kontext = [("Auf den Server laden …", "RunPlugin(%s)" % blatt)]
    li.addContextMenuItems(kontext)
    xbmcplugin.addDirectoryItem(GRIFF, ziel, li, isFolder=False)


def mit_details(folgen):
    try:
        return api("/mt/details", {"ids": [f["id"] for f in folgen]}, zeit=60)
    except RuntimeError:
        return {}


def ende(inhalt="files", cache=False):
    xbmcplugin.setContent(GRIFF, inhalt)
    xbmcplugin.endOfDirectory(GRIFF, cacheToDisc=cache)


# ---------------------------------------------------------------- Seiten
def karte(titel, ziel, text, bildname, kontext=None, kopf="Mediathek"):
    """Eine Bildkarte in der Reihe (Ansicht 52) – Funktionen der Startseite, Sender, Sendungen.
    kopf: LiMby nimmt die Seitenüberschrift in Bildreihen aus TVShowTitle der gewählten Karte."""
    li = xbmcgui.ListItem(titel)
    bild_ = bildname if "://" in bildname else medien(bildname)
    li.setArt({"thumb": bild_, "fanart": bild_, "icon": bild_})
    tag = li.getVideoInfoTag()
    tag.setTitle(titel)
    tag.setPlot(text)
    tag.setTvShowTitle(kopf)
    if kontext:
        li.addContextMenuItems(kontext)
    xbmcplugin.addDirectoryItem(GRIFF, ziel, li, isFolder=True)


def start():
    """Startseite als Raster, 3 Karten je Zeile (LiMby-Ansicht 53, Olaf 07.12.): oben Suchen, Neueste Spielfilme,
    Übertragungen; darunter die Sender in der eigenen Reihenfolge (Kontextmenü: nach vorn/hinten, an den Anfang)."""
    letzte_ = letzte_suchen()
    karte("Suchen", url(a="letzte") if letzte_ else url(a="suche"),
          "Film, Serie oder Sendung in allen Mediatheken suchen." + ("\nZuletzt: " + " · ".join(letzte_) if letzte_ else ""), "karte_suche")
    karte("Neueste Spielfilme", url(a="liste", q=""), "Die neuesten Filme aus allen Mediatheken.", "karte_filme")
    try:
        offen = [x for x in api("/mt/auftraege") if x["status"] in ("wartet", "läuft", "fehlgeschlagen")]
    except RuntimeError:
        offen = []
    karte("Übertragungen" + (" · %d" % len(offen) if offen else ""), url(a="uebertragungen"),
          "Was gerade auf den Server geladen wird, was zuletzt angekommen ist – und die Abos.", "karte_uebertragungen")
    for x in sender_liste():
        k = lambda wie, i=x["id"]: "RunPlugin(%s)" % url(a="senderfolge", sender=i, wie=wie)
        karte(x["name"], url(a="sender", sender=x["id"], name=x["name"]),
              "%s Beiträge in der Mediathek · Serien, Filme, Dokumentationen, Shows …" % tausend(x.get("anzahl") or 0),
              logo(x["id"]) if x.get("logo") else "karte_sender",
              [("Nach vorn", k("vor")), ("Nach hinten", k("zurueck")), ("An den Anfang", k("anfang")), ("Ans Ende", k("ende"))])
    ende("videos")


def sender_liste():
    try:
        return api("/mt/sender").get("sender", [])
    except RuntimeError:
        return []  # Dienst ohne Senderliste (vor seinem Neustart) oder nicht erreichbar: Startseite ohne Sender, kein Hinweis


def senderfolge():
    """Eigene Senderreihenfolge (POST /mt/senderfolge, gilt auch für die Webseite)."""
    if GRIFF >= 0:  # als Verzeichnis geöffnet (Kodi liest es dann mehrmals) – nur RunPlugin aus dem Kontextmenü verschiebt
        return xbmcplugin.endOfDirectory(GRIFF, succeeded=False)
    folge = [x["id"] for x in sender_liste()]
    i, wie = folge.index(ARGS["sender"]) if ARGS.get("sender") in folge else -1, ARGS.get("wie")
    if i < 0:
        return
    s = folge.pop(i)
    ziel = {"vor": max(i - 1, 0), "zurueck": i + 1, "anfang": 0, "ende": len(folge)}.get(wie, i)
    folge.insert(ziel, s)
    try:
        api("/mt/senderfolge", {"folge": folge})
    except RuntimeError:
        return hinweis("Anordnen geht erst nach dem Neustart des Aufnahmedienstes")
    xbmc.executebuiltin("Container.Refresh")


def letzte():
    xbmcplugin.setPluginCategory(GRIFF, "Suchen")
    ordner("Neue Suche …", url(a="suche"), "Film, Serie oder Sendung in allen Mediatheken suchen.")
    for q in letzte_suchen():
        ordner("„%s“" % q, url(a="liste", q=q), "Frühere Suche", kontext=[("Aus der Liste entfernen", "RunPlugin(%s)" % url(a="vergessen", q=q))])
    ende()


def sender():
    """Ein Sender: seine Rubriken (Serien, Filme, Dokumentationen, Shows, …) mit Anzahl."""
    try:
        j = api("/mt/rubriken?" + urllib.parse.urlencode({"sender": ARGS["sender"]}))
    except RuntimeError as e:
        hinweis(str(e), True)
        return xbmcplugin.endOfDirectory(GRIFF, succeeded=False)
    xbmcplugin.setPluginCategory(GRIFF, ARGS.get("name", ARGS["sender"]))
    for r in j.get("rubriken", []):
        n = r.get("sendungen") or 0
        zahl = ("%s Filme" % tausend(r.get("beitraege") or n)) if r["rubrik"] == "Filme" else ("%s Sendungen" % tausend(n))
        ordner("%s  ·  %s" % (r["rubrik"], zahl), url(a="rubrik", sender=ARGS["sender"], name=ARGS.get("name", ""), rubrik=r["rubrik"]),
               "%s bei %s" % (r["rubrik"], ARGS.get("name", "")))
    ende()


def rubrik():
    """Sendungen einer Rubrik als Bildkarten (Filme direkt als abspielbare Einträge)."""
    seite = int(ARGS.get("seite", "0"))
    try:
        j = api("/mt/sendungen?" + urllib.parse.urlencode({"sender": ARGS["sender"], "rubrik": ARGS["rubrik"], "seite": seite}))
    except RuntimeError as e:
        hinweis(str(e), True)
        return xbmcplugin.endOfDirectory(GRIFF, succeeded=False)
    kopf = "%s · %s" % (ARGS.get("name", ""), ARGS["rubrik"])
    xbmcplugin.setPluginCategory(GRIFF, kopf)
    if j.get("art") == "filme":
        filme = j.get("filme", [])
        info = mit_details(filme)
        for f in filme:
            sendung_eintrag(f, info)
    else:
        for x in j.get("sendungen", []):
            text = "%d Beiträge%s\n%s" % (x.get("anzahl") or 0, (" · neueste vom " + wann(x["neueste"])) if x.get("neueste") else "",
                                           x.get("beschreibung") or "")
            karte(x["thema"], url(a="serie", thema=x["thema"], sender=ARGS["sender"]), text,
                  bild(x["bild_id"]) if x.get("bild_id") else "karte_sender",
                  [("Abonnieren (neue Folgen von selbst)", "RunPlugin(%s)" % url(a="abo", thema=x["thema"], sender=ARGS["sender"], an="1"))],
                  kopf)
    if j.get("mehr"):
        karte("Weitere", url(a="rubrik", sender=ARGS["sender"], name=ARGS.get("name", ""), rubrik=ARGS["rubrik"], seite=seite + 1),
              "Die nächsten Sendungen", "karte_mehr", kopf=kopf)
    ende("videos")  # Raster 53 (Olaf 07.12.: „der untere bereich bleibt … ungenutzt“)


def tausend(n):
    return "{:,}".format(int(n)).replace(",", ".")


def wann(t):
    """/mt/sendungen „neueste“: Zeitstempel oder schon ein Datum."""
    try:
        return datum(float(t))
    except (TypeError, ValueError):
        return str(t)


def logo(sender_id):
    return "%s/mt/logo?sender=%s|X-Token=%s" % (E["adresse"].rstrip("/"), urllib.parse.quote(sender_id), E["token"])


def letzte_suchen():
    try:
        with open(os.path.join(EIGEN, "suchen.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def suche_merken(q, weg=False):
    alt = [x for x in letzte_suchen() if x.lower() != q.lower()]
    neu = alt if weg else [q] + alt
    os.makedirs(EIGEN, exist_ok=True)
    with open(os.path.join(EIGEN, "suchen.json"), "w", encoding="utf-8") as f:
        json.dump(neu[:8], f, ensure_ascii=False)


def suche():
    q = xbmcgui.Dialog().input("Mediathek durchsuchen", type=xbmcgui.INPUT_ALPHANUM).strip()
    xbmcplugin.endOfDirectory(GRIFF, succeeded=False)
    if q:
        suche_merken(q)
        xbmc.executebuiltin("Container.Update(%s)" % url(a="liste", q=q))


def liste():
    q, seite = ARGS.get("q", ""), int(ARGS.get("seite", "0"))
    try:
        j = api("/mt/suche?" + urllib.parse.urlencode({"q": q, "seite": seite}))
    except RuntimeError as e:
        hinweis(str(e), True)
        return xbmcplugin.endOfDirectory(GRIFF, succeeded=False)
    xbmcplugin.setPluginCategory(GRIFF, "„%s“" % q if q else "Neueste Spielfilme")
    info = mit_details(j["treffer"])
    for f in j["treffer"]:
        sendung_eintrag(f, info)
    if j.get("mehr"):
        ordner("Weitere Treffer", url(a="liste", q=q, seite=seite + 1), "%d Treffer insgesamt" % j["gesamt"], medien("karte_mehr"))
    if not j["treffer"]:
        hinweis("Nichts gefunden")
    ende("videos")  # Raster 53 (Olaf 07.12.: „der untere bereich bleibt … ungenutzt“)


def waehle():
    """Auswahlblatt „Auf den Server laden …“ (Menütaste ☰ auf einer Sendung; OK spielt ab, Olaf 07.12.).
    Farbkacheln statt „Als Film/Als Serie“ (Olaf); neben der Kachel hat die Zeile nur 262 Punkte, die Folgennummer
    steht deshalb im Blatttitel."""
    a, art, status = dict(ARGS), ARGS.get("art", "serie"), ARGS.get("status", "")
    art = art if art in ARTEN else "serie"
    k = dict(thema=a.get("thema", ""), sender=a.get("sender", ""))
    wahl = []
    if status in ("", "fehlgeschlagen"):
        # Serien, Filme, TV Aufnahmen (Olaf 07.12.: „manche sachen gar nicht in filme oder serien packen“) – Vorschlag zuerst
        for ziel in sorted(ARTEN, key=lambda z: z != art):
            wahl.append((ZIEL[ziel], "blatt_" + ziel, lambda z=ziel: holen(a["id"], z)))
    elif status == "fertig":
        wahl.append(("Schon in Emby", "blatt_fertig", None))
    else:
        text = STATUS.get(status, status)
        wahl.append((text[:1].upper() + text[1:], "blatt_unterwegs", None))  # capitalize() machte „server“
    if art == "serie":
        if a.get("st", "") != "":
            wahl.append(("Ganze Staffel %s" % a["st"], "blatt_staffel", lambda: weiter("staffel_holen", st=a["st"], **k)))
        wahl.append(("Ganze Serie", "blatt_ganze_serie", lambda: weiter("serie_holen", **k)))
        wahl.append(("Abonnieren", "blatt_abo", lambda: weiter("abo", an="1", **k)))
        if not a.get("im_blatt"):
            wahl.append(("Alle Folgen", "blatt_folgen", lambda: xbmc.executebuiltin("Container.Update(%s)" % url(a="serie", **k))))
    zeilen = []
    for text, kachel, _ in wahl:
        li = xbmcgui.ListItem(text)
        li.setArt({"icon": medien(kachel), "thumb": medien(kachel)})
        zeilen.append(li)
    kopf = a.get("titel", "Mediathek") + (" · " + a["nr"] if art == "serie" and a.get("nr") else "")
    if status in ("", "fehlgeschlagen"):
        kopf = "Auf den Server: " + kopf
    i = xbmcgui.Dialog().select(kopf, zeilen, useDetails=True)
    if i >= 0 and wahl[i][2]:
        wahl[i][2]()


def weiter(seite, **k):
    """Eine andere Seite dieses Add-ons im selben Lauf ausführen (Staffel/Serie mit Sicherheitsfrage, Abo)."""
    ARGS.clear()
    ARGS.update({x: str(y) for x, y in k.items()})
    SEITEN[seite]()


def abspielen():
    """OK auf einer Sendung: sofort vom Sender abspielen (nichts wird gespeichert)."""
    try:
        v = api("/mt/video?" + urllib.parse.urlencode({"id": ARGS["id"]}))
    except RuntimeError as e:
        hinweis(str(e), True)
        return xbmcplugin.setResolvedUrl(GRIFF, False, xbmcgui.ListItem())
    li = xbmcgui.ListItem(ARGS.get("titel", ""), path=v["url"])
    if ".m3u8" in v["url"]:
        li.setMimeType("application/vnd.apple.mpegurl")
        li.setContentLookup(False)
    if v.get("untertitel"):
        li.setSubtitles([v["untertitel"]])
    xbmcplugin.setResolvedUrl(GRIFF, True, li)


def serie_holen():
    try:
        j = api("/mt/sendung?" + urllib.parse.urlencode({"thema": ARGS["thema"], "sender": ARGS["sender"]}), zeit=60)
        ids = [f["id"] for f in j["folgen"] if not f.get("status")]
        if not ids:
            return hinweis("Alle Folgen sind schon da oder unterwegs")
        stunden = sum(f.get("dauer") or 0 for f in j["folgen"] if not f.get("status")) / 3600
        if not xbmcgui.Dialog().yesno("Ganze Serie", "Alle %d Folgen von „%s“ auf den Server laden?\nEtwa %d Stunden Video, ungefähr %d GB.\nSie landen in Emby „Serien“."
                                      % (len(ids), j["serie"], stunden, stunden * 2)):
            return
        r = api("/mt/holen", {"ids": ids, "art": "serie"})
        hinweis("%d Folgen kommen auf den Server" % r["neu"])
        xbmc.executebuiltin("Container.Refresh")
    except RuntimeError as e:
        hinweis(str(e), True)


def holen(i, art):
    try:
        api("/mt/holen", {"id": i, "art": art})
        hinweis("Kommt auf den Server – landet in " + ZIEL[art])
        xbmc.executebuiltin("Container.Refresh")
    except RuntimeError as e:
        hinweis(str(e), True)


def ansehen(i, titel):
    try:
        v = api("/mt/video?" + urllib.parse.urlencode({"id": i}))
    except RuntimeError as e:
        return hinweis(str(e), True)
    li = xbmcgui.ListItem(titel, path=v["url"])
    li.getVideoInfoTag().setTitle(titel)
    li.setArt({"thumb": bild(i)})
    if v.get("untertitel"):
        li.setSubtitles([v["untertitel"]])
    xbmc.Player().play(v["url"], li)


def serie():
    """Staffeln der Serie; ganz oben Abo."""
    try:
        j = api("/mt/sendung?" + urllib.parse.urlencode({"thema": ARGS["thema"], "sender": ARGS["sender"]}), zeit=60)
    except RuntimeError as e:
        hinweis(str(e), True)
        return xbmcplugin.endOfDirectory(GRIFF, succeeded=False)
    xbmcplugin.setPluginCategory(GRIFF, j["serie"])
    zahl = {}
    for f in j["folgen"]:
        zahl.setdefault(f["staffel"] if f["staffel"] is not None else -1, []).append(f)
    abo_text = "Abo beenden" if j["abo"] else "Abonnieren – neue Folgen kommen von selbst"
    li = xbmcgui.ListItem(abo_text)
    li.setArt({"icon": "DefaultAddonsUpdates.png"})
    xbmcplugin.addDirectoryItem(GRIFF, url(a="abo", thema=ARGS["thema"], sender=ARGS["sender"], an="0" if j["abo"] else "1"), li, isFolder=False)
    offen = sum(1 for f in j["folgen"] if not f.get("status"))
    if offen:
        li = xbmcgui.ListItem("Ganze Serie auf den Server  ·  %d Folgen" % offen)
        li.setArt({"icon": "DefaultAddonsUpdates.png"})
        xbmcplugin.addDirectoryItem(GRIFF, url(a="serie_holen", thema=ARGS["thema"], sender=ARGS["sender"]), li, isFolder=False)
    for st in sorted(zahl, key=lambda s: (s < 0, s)):
        fertig = sum(1 for f in zahl[st] if f.get("status") == "fertig")
        name = "Ohne Folgennummer" if st < 0 else "Staffel %d" % st
        ordner("%s  ·  %d Folgen%s" % (name, len(zahl[st]), "  ·  %d in Emby" % fertig if fertig else ""),
               url(a="staffel", thema=ARGS["thema"], sender=ARGS["sender"], st=st),
               "%s bei %s" % (j["serie"], j["sender"]), "DefaultTVShows.png",
               [("Ganze Staffel auf den Server", "RunPlugin(%s)" % url(a="staffel_holen", thema=ARGS["thema"], sender=ARGS["sender"], st=st))])
    ende()


def staffel_folgen():
    j = api("/mt/sendung?" + urllib.parse.urlencode({"thema": ARGS["thema"], "sender": ARGS["sender"]}), zeit=60)
    st = int(ARGS["st"])
    folgen = [f for f in j["folgen"] if (f["staffel"] if f["staffel"] is not None else -1) == st]
    folgen.sort(key=lambda f: (f["folge"] is None, f["folge"] or 0, -(f.get("zeit") or 0)))
    return j, folgen


def staffel():
    try:
        j, folgen = staffel_folgen()
    except RuntimeError as e:
        hinweis(str(e), True)
        return xbmcplugin.endOfDirectory(GRIFF, succeeded=False)
    offen = [f for f in folgen if not f.get("status")]
    if offen:
        li = xbmcgui.ListItem("Ganze Staffel laden")
        li.setArt({"icon": medien("karte_staffel"), "thumb": medien("karte_staffel")})
        li.getVideoInfoTag().setPlot("%d fehlende Folgen dieser Staffel kommen auf den Server – nach Emby „Serien“." % len(offen))
        xbmcplugin.addDirectoryItem(GRIFF, url(a="staffel_holen", thema=ARGS["thema"], sender=ARGS["sender"], st=ARGS["st"]), li, isFolder=False)
    info = mit_details(folgen)
    for f in folgen:
        sendung_eintrag(f, info, im_serienblatt=True)
    st = int(ARGS["st"])
    xbmcplugin.setPluginCategory(GRIFF, "%s · %s" % (j["serie"], "Staffel %d" % st if st >= 0 else "ohne Folgennummer"))
    ende("videos")  # Raster 53 (Olaf 07.12.: „der untere bereich bleibt … ungenutzt“)


def staffel_holen():
    try:
        j, folgen = staffel_folgen()
        ids = [f["id"] for f in folgen if not f.get("status")]
        if not ids:
            return hinweis("Alle Folgen sind schon da oder unterwegs")
        if not xbmcgui.Dialog().yesno("Ganze Staffel", "%d Folgen von „%s“ auf den Server laden?\nSie landen in Emby „Serien“." % (len(ids), j["serie"])):
            return
        r = api("/mt/holen", {"ids": ids, "art": "serie"})
        hinweis("%d Folgen kommen auf den Server" % r["neu"])
        xbmc.executebuiltin("Container.Refresh")
    except RuntimeError as e:
        hinweis(str(e), True)


def abo():
    an = ARGS.get("an") == "1"
    try:
        api("/mt/abo", {"thema": ARGS["thema"], "sender": ARGS["sender"], "an": an})
        hinweis("Abonniert – die neueste Folge kommt sofort" if an else "Abo beendet")
        xbmc.executebuiltin("Container.Refresh")
    except RuntimeError as e:
        hinweis(str(e), True)


def abos():
    xbmcplugin.setPluginCategory(GRIFF, "Abonniert")
    for x in api("/mt/abos"):
        ordner(x["thema"], url(a="serie", thema=x["thema"], sender=x["sender"]), "%s · neue Folgen kommen von selbst" % x["sender"],
               "DefaultTVShows.png", [("Abo beenden", "RunPlugin(%s)" % url(a="abo", thema=x["thema"], sender=x["sender"], an="0"))])
    ende()


def uebertragungen():
    xbmcplugin.setPluginCategory(GRIFF, "Übertragungen")
    try:
        abos_ = api("/mt/abos")
    except RuntimeError:
        abos_ = []
    if abos_:
        ordner("Abonniert · %d" % len(abos_), url(a="abos"), "Neue Folgen kommen von selbst: " + " · ".join(x["thema"] for x in abos_))
    for x in api("/mt/auftraege")[:60]:
        teile = [STATUS.get(x["status"], x["status"]), ZIEL.get(x.get("art"), ""), x.get("fortschritt") or "", x.get("fehler") or ""]
        li = xbmcgui.ListItem("%s  ·  %s" % (x["titel"], " · ".join(t for t in teile[:1] + teile[2:] if t)))
        li.setArt({"thumb": bild(x["id"]), "icon": "DefaultVideo.png"})
        li.getVideoInfoTag().setPlot(" · ".join(t for t in teile + [x.get("sender") or ""] if t))
        ziel = url(a="weg", id=x["id"]) if x["status"] in ("wartet", "fehlgeschlagen") else url(a="nichts")
        xbmcplugin.addDirectoryItem(GRIFF, ziel, li, isFolder=False)
    ende()


def weg():
    if xbmcgui.Dialog().yesno("Übertragung", "Aus der Warteschlange entfernen?"):
        try:
            urllib.request.urlopen(urllib.request.Request(E["adresse"].rstrip("/") + "/mt/auftraege/" + ARGS["id"], method="DELETE",
                                                          headers={"X-Token": E["token"]}), timeout=15).read()
        except Exception:  # noqa: BLE001
            pass
        xbmc.executebuiltin("Container.Refresh")


SEITEN = {"senderfolge": senderfolge, "letzte": letzte, "sender": sender, "rubrik": rubrik, "abspielen": abspielen, "serie_holen": serie_holen, "suche": suche, "liste": liste, "waehle": waehle, "serie": serie, "staffel": staffel, "staffel_holen": staffel_holen,
          "abo": abo, "abos": abos, "uebertragungen": uebertragungen, "weg": weg,
          "holen": lambda: holen(ARGS["id"], ARGS.get("art", "serie")), "ansehen": lambda: ansehen(ARGS["id"], ARGS.get("titel", "")),
          "vergessen": lambda: (suche_merken(ARGS["q"], True), xbmc.executebuiltin("Container.Refresh")), "nichts": lambda: None}

try:
    SEITEN.get(ARGS.get("a"), start)()
except RuntimeError as fehler:
    hinweis(str(fehler), True)
