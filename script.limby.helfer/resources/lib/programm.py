"""Playlists and the "Abendprogramm" (evening programme) for LiMby.

Playlists: named lists of films and episodes, played in the order they were added.
Abendprogramm: runs like a TV channel. Entries are series and films in a fixed order; each series
contributes a block of the next 2 unwatched episodes, each film plays once and then leaves the
programme. Playback is a Kodi video playlist the service tops up one block at a time, so the
"next unwatched" episodes are always read from the library when they are needed.

Both are stored as JSON in the add-on's profile folder, so they survive Kodi restarts.
"""
import copy
import json
import os
import time
import urllib.parse
import uuid
from xml.sax.saxutils import escape, quoteattr

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib.limby import rpc, _springen

ADDON = xbmcaddon.Addon("script.limby.helfer")
ORDNER = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
PROGRAMM_ALT = os.path.join(ORDNER, "programm.json")   # single programme until 01.11. midday
PROGRAMME = os.path.join(ORDNER, "programme.json")
PLAYLISTS = os.path.join(ORDNER, "playlists.json")
SENDER_M3U = os.path.join(ORDNER, "eigene.m3u")      # second IPTV Simple instance "Mein Programm"
SENDER_EPG = os.path.join(ORDNER, "eigene.xml")
EPG_STUNDEN = 12
KARTEN = xbmcvfs.translatePath("special://home/addons/script.limby.helfer/resources/karten/")
BLOCK = 2  # episodes per series block (Olaf 01.11.)
VIDEO = 1  # Kodi's video playlist
HOME = xbmcgui.Window(10000)
# destructive questions never have "Ja" preselected (Apple HIG)
NEIN = getattr(xbmcgui, "DLG_YESNO_NO_BTN", 10)


# ---------- storage ----------

def _laden(pfad, leer):
    try:
        with open(pfad, encoding="utf-8") as datei:
            return json.load(datei)
    except (OSError, ValueError):
        return leer


def _speichern(pfad, daten, sender=True):
    os.makedirs(ORDNER, exist_ok=True)
    neu = pfad + ".neu"
    with open(neu, "w", encoding="utf-8") as datei:
        json.dump(daten, datei, ensure_ascii=False, indent=1)
    os.replace(neu, pfad)
    skin_zustand(sender)


def programme_laden():
    """All programmes (Olaf 01.11.: more than one). The first one, "Abendprogramm" (kennung
    "programm"), always exists: its channel keeps the Live-TV list loadable."""
    progs = _programme_roh()
    _karten_verteilen(progs, _playlists_roh())
    return progs


def _programme_roh():
    progs = _laden(PROGRAMME, None)
    if progs is None:
        alt = _laden(PROGRAMM_ALT, {"eintraege": [], "weiter": 0})
        progs = [dict(alt, name="Abendprogramm", kennung="programm")]
    if not progs:
        progs = [{"name": "Abendprogramm", "kennung": "programm", "eintraege": [], "weiter": 0}]
    for p in progs:
        p.setdefault("weiter", 0)
        p.setdefault("eintraege", [])
    return progs


def programme_speichern(progs, sender=True):
    _speichern(PROGRAMME, progs, sender)


def programm_laden(kennung=None):
    """One programme: the given one, else the one playing, else the first."""
    progs = programme_laden()
    kennung = kennung or HOME.getProperty("limby.programm.laeuft")
    return next((p for p in progs if p["kennung"] == kennung), progs[0])


def programm_speichern(prog, sender=True):
    """sender=False on the playback path: the guide (hundreds of library calls) is written after
    playback has started, not before (Olaf 01.11.: "braucht ganz schön lange zum starten")."""
    progs = programme_laden()
    for i, p in enumerate(progs):
        if p["kennung"] == prog["kennung"]:
            progs[i] = prog
            break
    else:
        progs.append(prog)
    programme_speichern(progs, sender)


def playlists_laden():
    listen = _playlists_roh()
    _karten_verteilen(_programme_roh(), listen)  # same inputs, same order: same cards as above
    return listen


def _playlists_roh():
    listen = _laden(PLAYLISTS, [])
    for liste in listen:  # stable id for the TV channel (Kodi keeps Olaf's channel order per id)
        liste.setdefault("kennung", uuid.uuid4().hex[:8])
    return listen


# ---------- channel cards (Olaf 01.11.: no plain white tile, each card used only once) ----------

def karten():
    """[{datei, name}] of the 50 cards shipped with the helper."""
    return _laden(os.path.join(KARTEN, "karten.json"), [])


def karte_pfad(datei):
    return os.path.join(KARTEN, datei) if datei else ""


def _belegt(progs, listen, ausser=None):
    return {x.get("karte") for x in list(progs) + list(listen) if x is not ausser and x.get("karte")}


def _karten_verteilen(progs, listen):
    """Programmes and playlists without a card get the first free one (stable: same data, same
    result, until it is saved with the card)."""
    alle = [k["datei"] for k in karten()]
    belegt = _belegt(progs, listen)
    for x in list(progs) + list(listen):
        if not x.get("karte"):
            frei = [k for k in alle if k not in belegt]
            if frei:
                x["karte"] = frei[0]
                belegt.add(frei[0])


def karte_waehlen(belegt, aktuell=None):
    """Sheet with the free cards as pictures; returns the file name (None = cancelled)."""
    frei = [k for k in karten() if k["datei"] not in belegt or k["datei"] == aktuell]
    if not frei:
        return aktuell
    zeilen = []
    for k in frei:
        eintrag = xbmcgui.ListItem(k["name"] + ("  ✓" if k["datei"] == aktuell else ""))
        eintrag.setArt({"icon": karte_pfad(k["datei"]), "thumb": karte_pfad(k["datei"])})
        zeilen.append(eintrag)
    vor = next((i for i, k in enumerate(frei) if k["datei"] == aktuell), 0)
    wahl = xbmcgui.Dialog().select("Bild für den Sender", zeilen, preselect=vor, useDetails=True)
    return frei[wahl]["datei"] if wahl >= 0 else None


def _neue_karte(progs, listen):
    """Card for something new: Olaf chooses; cancelling takes the first free one."""
    belegt = _belegt(progs, listen)
    gewaehlt = karte_waehlen(belegt)
    if gewaehlt:
        return gewaehlt
    frei = [k["datei"] for k in karten() if k["datei"] not in belegt]
    return frei[0] if frei else None


def playlists_speichern(listen):
    _speichern(PLAYLISTS, listen)


def skin_zustand(sender=True):
    """Home shows the buttons only when there is something to play."""
    progs = programme_laden()
    listen = playlists_laden()
    voll = [p for p in progs if p["eintraege"]]
    HOME.setProperty("limby.programm", str(len(voll)) if voll else "")
    HOME.setProperty("limby.playlists", str(len(listen)) if listen else "")
    if not sender:
        return
    try:
        sender_schreiben(progs, listen)
    except Exception as fehler:
        xbmc.log("LiMby Helfer: eigene Sender nicht geschrieben: %s" % fehler, xbmc.LOGWARNING)


# ---------- library ----------

def _titel(typ, dbid):
    if typ == "movie":
        d = rpc("VideoLibrary.GetMovieDetails", {"movieid": dbid, "properties": ["title", "playcount"]})["moviedetails"]
        return d["title"], d.get("playcount", 0)
    if typ == "tvshow":
        d = rpc("VideoLibrary.GetTVShowDetails", {"tvshowid": dbid, "properties": ["title"]})["tvshowdetails"]
        return d["title"], 0
    d = rpc("VideoLibrary.GetEpisodeDetails",
            {"episodeid": dbid, "properties": ["title", "showtitle", "season", "episode", "tvshowid"]})["episodedetails"]
    return "%s – S%d E%d %s" % (d["showtitle"], d["season"], d["episode"], d["title"]), d["tvshowid"]


_ZWISCHEN = None  # dict while a guide is written: the same library answers are asked many times


def _gemerkt(schluessel, holen):
    if _ZWISCHEN is None:
        return holen()
    if schluessel not in _ZWISCHEN:
        _ZWISCHEN[schluessel] = holen()
    return _ZWISCHEN[schluessel]


def alle_folgen(tvshowid):
    """All episodes of a series in viewing order with their playcount (specials only if there is
    nothing else)."""
    return _gemerkt(("folgen", tvshowid), lambda: _alle_folgen(tvshowid))


def _alle_folgen(tvshowid):
    folgen = rpc("VideoLibrary.GetEpisodes", {
        "tvshowid": tvshowid, "properties": ["season", "episode", "playcount"],
    }).get("episodes", [])
    regulaer = [f for f in folgen if f["season"] > 0] or folgen
    regulaer.sort(key=lambda f: (f["season"], f["episode"]))
    return regulaer


def naechste_folgen(e, ausser=()):
    """The series' next BLOCK episodes after the last one queued. Without a mark: the first
    unwatched one ("je nachdem, wie weit ich bin"). After the last episode the series starts
    again at S1 E1 (Olaf 01.11.), so the programme keeps its own mark per series."""
    folgen = alle_folgen(e["id"])
    ids = [f["episodeid"] for f in folgen]
    if not ids:
        return []
    if e.get("eingereiht") in ids:
        start = ids.index(e["eingereiht"]) + 1
    elif e.get("ab") in ids:  # fixed when the series was added
        start = ids.index(e["ab"])
    else:
        start = next((i for i, f in enumerate(folgen) if not f.get("playcount")), 0)
    reihe = ids[start:] + ids[:start]
    return [i for i in reihe if i not in ausser][:BLOCK]


def film_gesehen(eintrag):
    d = rpc("VideoLibrary.GetMovieDetails", {"movieid": eintrag["id"], "properties": ["playcount"]}).get("moviedetails")
    return d is None or d.get("playcount", 0) > eintrag.get("gesehen_vorher", 0)


def zeit(sekunden):
    sekunden = int(sekunden)
    if sekunden >= 3600:
        return "%d:%02d:%02d" % (sekunden // 3600, sekunden % 3600 // 60, sekunden % 60)
    return "%d:%02d" % (sekunden // 60, sekunden % 60)


# ---------- detail page ----------

def detail_vorbereiten(typ, dbid):
    """Called when the detail page opens: resume time for the button label (ListItem.ResumeTime
    stays empty for Emby items) and focus on "Fortsetzen" as on Apple TV."""
    fenster = xbmcgui.Window(12003)  # movieinformation
    fenster.clearProperty("limby.ab")
    try:
        dbid = int(dbid)
    except ValueError:
        return
    if typ == "episode":
        d = rpc("VideoLibrary.GetEpisodeDetails", {"episodeid": dbid, "properties": ["resume"]}).get("episodedetails", {})
    elif typ == "movie":
        d = rpc("VideoLibrary.GetMovieDetails", {"movieid": dbid, "properties": ["resume"]}).get("moviedetails", {})
    else:
        return
    position = (d.get("resume") or {}).get("position", 0)
    if position > 0:
        fenster.setProperty("limby.ab", zeit(position))
        xbmc.sleep(50)
        xbmc.executebuiltin("SetFocus(201)")


def _programm_ziel(typ, dbid):
    """(art, id) of the programme entry an item stands for; an episode stands for its series."""
    if typ == "movie":
        return "film", dbid
    if typ == "episode":
        return "serie", _titel("episode", dbid)[1]
    return "serie", dbid


def _neuer_eintrag(art, pid):
    titel, gesehen = _titel("movie" if art == "film" else "tvshow", pid)
    eintrag = {"typ": art, "id": pid, "titel": titel}
    if art == "film":
        eintrag["gesehen_vorher"] = gesehen
    else:
        # Olaf 01.11.: start at the next unwatched episode as of now; from then on only the
        # programme's own position counts
        folgen = alle_folgen(pid)
        ab = next((f for f in folgen if not f.get("playcount")), folgen[0] if folgen else None)
        if ab:
            eintrag["ab"] = ab["episodeid"]
    return eintrag


def zu_programm(typ, dbid):
    """Sheet with all programmes; a tick shows where the item is in already, choosing toggles it.
    An episode stands for its series. Plus "Neues Programm …"."""
    dbid = int(dbid)
    art, pid = _programm_ziel(typ, dbid)
    progs = programme_laden()
    drin = [any(e["typ"] == art and e["id"] == pid for e in p["eintraege"]) for p in progs]
    zeilen = [p["name"] + ("  ✓" if d else "") for p, d in zip(progs, drin)] + ["Neues Programm …"]
    wahl = xbmcgui.Dialog().select("Serie zu Programm" if typ == "episode" else "Zu Programm", zeilen)
    if wahl < 0:
        return
    if wahl == len(progs):
        name = _name_fragen("Neues Programm", "")
        if not name:
            return
        progs.append({"name": name, "kennung": uuid.uuid4().hex[:8], "eintraege": [], "weiter": 0,
                      "karte": _neue_karte(progs, playlists_laden())})
        drin.append(False)
    prog = progs[wahl]
    if drin[wahl]:
        prog["eintraege"] = [e for e in prog["eintraege"] if not (e["typ"] == art and e["id"] == pid)]
        programme_speichern(progs)
        _hinweis("Aus „%s“ genommen" % prog["name"])
        return
    eintrag = _neuer_eintrag(art, pid)
    prog["eintraege"].append(eintrag)
    programme_speichern(progs)
    _hinweis("In „%s“: %s" % (prog["name"], eintrag["titel"]))


def zu_playlist(typ, dbid):
    """Sheet: existing playlists and "Neue Playlist …". A series adds all its episodes in order."""
    dbid = int(dbid)
    listen = playlists_laden()
    zeilen = ["„%s“" % l["name"] for l in listen] + ["Neue Playlist …"]
    wahl = xbmcgui.Dialog().select("Zu Playlist", zeilen)
    if wahl < 0:
        return
    if wahl == len(listen):
        name = _name_fragen("Neue Playlist", "")
        if not name:
            return
        listen.append({"name": name, "eintraege": [], "kennung": uuid.uuid4().hex[:8],
                       "karte": _neue_karte(programme_laden(), listen)})
    if typ == "tvshow":
        neu = [{"typ": "episode", "id": f["episodeid"], "titel": _titel("episode", f["episodeid"])[0]}
               for f in alle_folgen(dbid)]
    else:
        neu = [{"typ": typ, "id": dbid, "titel": _titel(typ, dbid)[0]}]
    listen[wahl]["eintraege"] += neu
    playlists_speichern(listen)
    _hinweis("Zu „%s“ hinzugefügt" % listen[wahl]["name"] if len(neu) == 1
             else "%d Folgen zu „%s“ hinzugefügt" % (len(neu), listen[wahl]["name"]))


def hinzufuegen(typ, dbid):
    """The detail page's "Hinzufügen" button: the same two choices as in the context menu."""
    wahl = xbmcgui.Dialog().select("Hinzufügen", ["Serie zu Programm …" if typ == "episode" else "Zu Programm …",
                                                  "Zu Playlist …"])
    if wahl == 0:
        zu_programm(typ, dbid)
    elif wahl == 1:
        zu_playlist(typ, dbid)


def _hinweis(text):
    xbmcgui.Dialog().notification("LiMby", text, xbmcgui.NOTIFICATION_INFO, 2500, False)


def _name_fragen(titel, vorgabe):
    name = xbmcgui.Dialog().input(titel, vorgabe).strip()
    return name


# ---------- editing ----------

def _eintraege_bearbeiten(eintraege, titel_fn):
    """Sheet with all entries; choosing one offers up / down / remove. Returns True if changed."""
    geaendert = False
    stelle = 0
    while eintraege:
        zeilen = ["%d. %s" % (i + 1, titel_fn(e)) for i, e in enumerate(eintraege)]
        wahl = xbmcgui.Dialog().select("Reihenfolge", zeilen, preselect=stelle)
        if wahl < 0:
            break
        moeglich = []
        if wahl > 0:
            moeglich.append(("Nach oben", -1))
        if wahl < len(eintraege) - 1:
            moeglich.append(("Nach unten", 1))
        moeglich.append(("Entfernen", 0))
        tat = xbmcgui.Dialog().select(titel_fn(eintraege[wahl]), [m[0] for m in moeglich])
        if tat < 0:
            stelle = wahl
            continue
        richtung = moeglich[tat][1]
        if richtung == 0:
            eintraege.pop(wahl)
            stelle = max(0, wahl - 1)
        else:
            eintraege.insert(wahl + richtung, eintraege.pop(wahl))
            stelle = wahl + richtung
        geaendert = True
    return geaendert


def _programm_titel(e):
    return ("Film: " if e["typ"] == "film" else "") + e["titel"]


def programm_menue():
    """Home button "Programme": choose one, then play / reorder / rename / empty / delete."""
    progs = programme_laden()
    zeilen = ["%s (%d)" % (p["name"], len(p["eintraege"])) for p in progs] + ["Neues Programm …"]
    wahl = xbmcgui.Dialog().select("Programme", zeilen)
    if wahl < 0:
        return
    if wahl == len(progs):
        name = _name_fragen("Neues Programm", "")
        if name:
            progs.append({"name": name, "kennung": uuid.uuid4().hex[:8], "eintraege": [], "weiter": 0,
                          "karte": _neue_karte(progs, playlists_laden())})
            programme_speichern(progs)
            _hinweis("„%s“ angelegt – Serien und Filme über das Kontextmenü hinzufügen" % name)
        return
    prog = progs[wahl]
    taten = ["Abspielen", "Reihenfolge ändern", "Umbenennen", "Bild ändern", "Leeren"] + (["Löschen"] if wahl > 0 else [])
    tat = xbmcgui.Dialog().select(prog["name"], taten)
    if tat == 3:
        neu = karte_waehlen(_belegt(progs, playlists_laden(), ausser=prog), prog.get("karte"))
        if neu:
            prog["karte"] = neu
            programme_speichern(progs)
        return
    if tat > 3:
        tat -= 1  # keep the numbers of "Leeren"/"Löschen" below
    if tat == 0:
        programm_abspielen(prog["kennung"])
    elif tat == 1 and prog["eintraege"]:
        vorher = prog["eintraege"][prog["weiter"] % len(prog["eintraege"])]
        if _eintraege_bearbeiten(prog["eintraege"], _programm_titel):
            # keep "weiter" on the same entry if it is still there
            prog["weiter"] = prog["eintraege"].index(vorher) if vorher in prog["eintraege"] else 0
            programme_speichern(progs)
    elif tat == 2:
        name = _name_fragen("Programm umbenennen", prog["name"])
        if name:
            prog["name"] = name
            programme_speichern(progs)
    elif tat == 3:
        if xbmcgui.Dialog().yesno(prog["name"], "Alle Einträge aus „%s“ nehmen?" % prog["name"], defaultbutton=NEIN):
            progs[wahl] = {"name": prog["name"], "kennung": prog["kennung"], "eintraege": [], "weiter": 0}
            programme_speichern(progs)
    elif tat == 4:
        if xbmcgui.Dialog().yesno("Programm löschen", "„%s“ löschen?" % prog["name"], defaultbutton=NEIN):
            progs.pop(wahl)
            programme_speichern(progs)


def playlists_menue():
    listen = playlists_laden()
    if not listen:
        _hinweis("Noch keine Playlist – auf einer Detailseite „Hinzufügen“ wählen")
        return
    zeilen = ["%s (%d)" % (l["name"], len(l["eintraege"])) for l in listen]
    wahl = xbmcgui.Dialog().select("Playlists", zeilen)
    if wahl < 0:
        return
    liste = listen[wahl]
    tat = xbmcgui.Dialog().select(liste["name"], ["Abspielen", "Reihenfolge ändern", "Umbenennen", "Bild ändern", "Löschen"])
    if tat == 3:
        neu = karte_waehlen(_belegt(programme_laden(), listen, ausser=liste), liste.get("karte"))
        if neu:
            liste["karte"] = neu
            playlists_speichern(listen)
        return
    if tat == 4:
        tat = 3
    if tat == 0:
        playlist_abspielen(liste)
    elif tat == 1:
        if _eintraege_bearbeiten(liste["eintraege"], lambda e: e["titel"]):
            playlists_speichern(listen)
    elif tat == 2:
        name = _name_fragen("Playlist umbenennen", liste["name"])
        if name:
            liste["name"] = name
            playlists_speichern(listen)
    elif tat == 3:
        if xbmcgui.Dialog().yesno("Playlist löschen", "„%s“ löschen?" % liste["name"], defaultbutton=NEIN):
            listen.pop(wahl)
            playlists_speichern(listen)


# ---------- playback ----------

def _item(e):
    return {"movieid": e["id"]} if e["typ"] in ("movie", "film") else {"episodeid": e["id"]}


def playlist_abspielen(liste, fortsetzen=False):
    """Plays a playlist; as a TV channel ("auf Abruf") it continues where it stopped last time."""
    HOME.clearProperty("limby.programm.laeuft")
    if not liste["eintraege"]:
        _hinweis("Die Playlist ist leer")
        return
    ab = liste.get("laeuft", 0) if fortsetzen else 0
    if ab >= len(liste["eintraege"]):
        ab = 0
    rpc("Playlist.Clear", {"playlistid": VIDEO})
    rpc("Playlist.Add", {"playlistid": VIDEO, "item": [_item(e) for e in liste["eintraege"][ab:]]})
    HOME.setProperty("limby.playlist.laeuft", "%s:%d" % (liste["kennung"], ab))
    rpc("Player.Open", {"item": {"playlistid": VIDEO, "position": 0}})
    if fortsetzen:
        _fortsetzen(liste["eintraege"][ab], liste.get("stelle"))


def _resume(e):
    return _gemerkt(("resume", _typ(e["typ"]), e["id"]), lambda: _resume_holen(e))


def _resume_holen(e):
    if e["typ"] in ("movie", "film"):
        d = rpc("VideoLibrary.GetMovieDetails", {"movieid": e["id"], "properties": ["resume", "runtime"]}).get("moviedetails", {})
    else:
        d = rpc("VideoLibrary.GetEpisodeDetails", {"episodeid": e["id"], "properties": ["resume", "runtime"]}).get("episodedetails", {})
    return (d.get("resume") or {}).get("position", 0), d.get("runtime") or (d.get("resume") or {}).get("total", 0)


def _eigene_stelle(e, stelle):
    """Our own mark (seconds) for this item, written by the service while it played."""
    if stelle and stelle.get("id") == e["id"] and _typ(stelle.get("typ")) == _typ(e["typ"]):
        return stelle.get("sekunden", 0)
    return 0


def _typ(typ):
    return "movie" if typ in ("movie", "film") else "episode"


def _fortsetzen(e, stelle=None):
    """Continue where it stopped: the later of Kodi's resume mark and our own mark. Kodi's mark can
    be missing right after stopping (Emby syncs it), and a single seek can be ignored while the
    stream is still opening, so the seek is checked and repeated."""
    position, gesamt = _resume(e)
    eigene = _eigene_stelle(e, stelle)
    if eigene > position and (not gesamt or eigene < gesamt - 30):
        position = eigene
    if position > 0:
        _sicher_springen(position)


def _sicher_springen(sekunden):
    spieler = xbmc.Player()
    monitor = xbmc.Monitor()
    treffer = 0
    for _ in range(60):  # up to 30 s
        if monitor.waitForAbort(0.5):
            return
        if not (spieler.isPlayingVideo() and spieler.getTotalTime() > 0):
            continue
        if spieler.getTime() >= sekunden - 10:
            treffer += 1
            if treffer >= 3:  # stays there for 1.5 s: done
                return
            continue
        treffer = 0
        xbmc.log("LiMby Helfer: springe auf %d s (steht bei %d s)" % (sekunden, spieler.getTime()), xbmc.LOGINFO)
        spieler.seekTime(float(sekunden))
        monitor.waitForAbort(1.5)


def naechster_block(prog, schon_drin, still=False):
    """Items of the next block from prog["weiter"] on; drops watched films, series wrap around.
    Returns (items, index of the entry) or ([], None) when nothing is left."""
    for _ in range(len(prog["eintraege"]) + 1):
        if not prog["eintraege"]:
            return [], None
        stelle = prog["weiter"] % len(prog["eintraege"])
        e = prog["eintraege"][stelle]
        if e["typ"] == "film":
            if film_gesehen(e):
                prog["eintraege"].pop(stelle)
                prog["weiter"] = stelle
                if not still:
                    _hinweis("Film gesehen, aus dem Programm: %s" % e["titel"])
                continue
            if e["id"] in schon_drin.get("movie", ()):
                prog["weiter"] = stelle + 1
                continue
            prog["weiter"] = stelle + 1
            return [{"movieid": e["id"]}], e
        folgen = naechste_folgen(e, schon_drin.get("episode", ()))
        prog["weiter"] = stelle + 1
        if not folgen:  # series without episodes (removed in Emby?) or all already queued
            continue
        e["eingereiht"] = folgen[-1]
        return [{"episodeid": i} for i in folgen], e
    return [], None


def _in_playlist():
    drin = {"movie": set(), "episode": set()}
    for item in rpc("Playlist.GetItems", {"playlistid": VIDEO}).get("items", []):
        if item.get("type") in drin and item.get("id"):
            drin[item["type"]].add(item["id"])
    return drin


def anhaengen(anzahl=1, kennung=None, sender=True):
    """Appends the next block(s) of the programme to the video playlist. Returns items added."""
    prog = programm_laden(kennung)
    neu = 0
    for _ in range(anzahl):
        items, eintrag = naechster_block(prog, _in_playlist())
        if not items:
            break
        rpc("Playlist.Add", {"playlistid": VIDEO, "item": items})
        neu += len(items)
    programm_speichern(prog, sender)
    return neu


def _startzustand(prog):
    """Where the programme continues: the block that ran last; each series from the episode
    really played (again from it if it was stopped halfway). Blocks queued last time but never
    reached are not skipped."""
    if prog.get("laeuft") is not None:
        prog["weiter"] = prog["laeuft"]
    for e in prog["eintraege"]:
        if e["typ"] != "serie":
            continue
        e.pop("eingereiht", None)
        gespielt = e.get("gespielt")
        if not gespielt:
            continue
        ids = [f["episodeid"] for f in alle_folgen(e["id"])]
        if gespielt not in ids:
            continue
        position, gesamt = _resume({"typ": "episode", "id": gespielt})
        eigene = _eigene_stelle({"typ": "episode", "id": gespielt}, prog.get("stelle"))
        halb = position > 0 or (eigene > 0 and (not gesamt or eigene < gesamt - 30))
        e["eingereiht"] = ids[ids.index(gespielt) - 1] if halb else gespielt


def programm_abspielen(kennung=None):
    prog = programm_laden(kennung)
    _startzustand(prog)
    programm_speichern(prog, sender=False)
    rpc("Playlist.Clear", {"playlistid": VIDEO})
    if not anhaengen(2, prog["kennung"], sender=False):
        _hinweis("In „%s“ ist nichts zu sehen" % prog["name"])
        return
    HOME.clearProperty("limby.playlist.laeuft")
    HOME.setProperty("limby.programm.laeuft", prog["kennung"])
    erstes = rpc("Playlist.GetItems", {"playlistid": VIDEO}).get("items", [{}])[0]
    rpc("Player.Open", {"item": {"playlistid": VIDEO, "position": 0}})
    if erstes.get("type") in ("movie", "episode"):
        _fortsetzen({"typ": erstes["type"], "id": erstes["id"]}, prog.get("stelle"))
    # the guide is written by the service (beim_start) – not here as well: two runs at once with
    # hundreds of library calls each stalled Kodi on the stick (01.11. 12:2x)


def filme_aufraeumen(prog, laufend=None):
    """A film that ran through leaves the programme (watched = Kodi's playcount went up).
    An aborted film stays. Keeps "weiter" on the same entry."""
    vorher = list(prog["eintraege"])
    weiter_e = vorher[prog["weiter"] % len(vorher)] if vorher else None
    bleiben = []
    for e in vorher:
        if e["typ"] == "film" and e["id"] != laufend and film_gesehen(e):
            _hinweis("Film gesehen, aus dem Programm: %s" % e["titel"])
            continue
        bleiben.append(e)
    if len(bleiben) == len(vorher):
        return False
    if weiter_e in bleiben:
        prog["weiter"] = bleiben.index(weiter_e)
    else:  # the next entry was the film itself: continue with what came after it
        nach = [e for e in vorher[vorher.index(weiter_e):] if e in bleiben]
        prog["weiter"] = bleiben.index(nach[0]) if nach else 0
    prog["eintraege"] = bleiben
    return True


def beim_start():
    """Service hook on every AV start: tidy up, remember where the programme is, keep a block ahead."""
    _playlist_merken()
    if not HOME.getProperty("limby.programm.laeuft"):
        return
    position = rpc("Player.GetProperties", {"playerid": VIDEO, "properties": ["position", "playlistid"]})
    if position.get("playlistid") != VIDEO or position.get("position", -1) < 0:
        HOME.clearProperty("limby.programm.laeuft")  # something else is playing now
        return
    aktuell = rpc("Player.GetItem", {"playerid": VIDEO, "properties": ["tvshowid"]}).get("item", {})
    prog = programm_laden()
    filme_aufraeumen(prog, aktuell.get("id") if aktuell.get("type") == "movie" else None)
    for stelle, e in enumerate(prog["eintraege"]):
        if (e["typ"] == "film" and aktuell.get("type") == "movie" and aktuell.get("id") == e["id"]) or \
           (e["typ"] == "serie" and aktuell.get("type") == "episode" and aktuell.get("tvshowid") == e["id"]):
            prog["laeuft"] = stelle
            if e["typ"] == "serie":
                e["gespielt"] = aktuell.get("id")
            break
    programm_speichern(prog, sender=False)
    groesse = rpc("Playlist.GetProperties", {"playlistid": VIDEO, "properties": ["size"]}).get("size", 0)
    if position["position"] >= groesse - BLOCK:
        anhaengen(1, sender=False)
    sender_schreiben(spaeter=True)  # EPG anew from "now" at block changes, at most every 2 min


def stelle_merken():
    """Service, every few seconds while the programme or a playlist channel runs: what plays where."""
    if not (HOME.getProperty("limby.programm.laeuft") or HOME.getProperty("limby.playlist.laeuft")):
        return
    spieler = xbmc.Player()
    if not spieler.isPlayingVideo():
        return
    item = rpc("Player.GetItem", {"playerid": VIDEO}).get("item", {})
    if item.get("type") in ("movie", "episode") and item.get("id"):
        HOME.setProperty("limby.stelle", json.dumps({"typ": item["type"], "id": item["id"],
                                                     "sekunden": int(spieler.getTime())}))


def beim_ende():
    """Playback stopped or the list ran out: keep our own mark of where it stopped; a film that
    just ran through leaves the programme now."""
    try:
        stelle = json.loads(HOME.getProperty("limby.stelle") or "null")
    except ValueError:
        stelle = None
    HOME.clearProperty("limby.stelle")
    merke = HOME.getProperty("limby.playlist.laeuft")
    if merke and stelle:
        listen = playlists_laden()
        for liste in listen:
            if liste["kennung"] == merke.split(":")[0]:
                liste["stelle"] = stelle
                playlists_speichern(listen)
    if not HOME.getProperty("limby.programm.laeuft"):
        return
    prog = programm_laden()
    if stelle:
        prog["stelle"] = stelle
    if filme_aufraeumen(prog):
        prog["laeuft"] = None
    programm_speichern(prog)


def _playlist_merken():
    """A playlist started as TV channel: remember the entry that runs, so it continues there."""
    merke = HOME.getProperty("limby.playlist.laeuft")
    if not merke:
        return
    position = rpc("Player.GetProperties", {"playerid": VIDEO, "properties": ["position", "playlistid"]})
    if position.get("playlistid") != VIDEO or position.get("position", -1) < 0:
        HOME.clearProperty("limby.playlist.laeuft")
        return
    kennung, ab = merke.split(":")
    listen = playlists_laden()
    for liste in listen:
        if liste["kennung"] == kennung:
            liste["laeuft"] = int(ab) + position["position"]
            playlists_speichern(listen)
            return


# ---------- Live TV: own channels "auf Abruf" ----------

def _dauer(item):
    """Remaining running time in seconds of a playlist item dict ({movieid}/{episodeid})."""
    e = {"typ": "movie", "id": item["movieid"]} if "movieid" in item else {"typ": "episode", "id": item["episodeid"]}
    position, gesamt = _resume(e)
    gesamt = gesamt or 45 * 60
    return max(60, gesamt - position)


def _item_titel(item):
    return _gemerkt(("titel", tuple(sorted(item.items()))), lambda: _item_titel_holen(item))


def _item_titel_holen(item):
    if "movieid" in item:
        d = rpc("VideoLibrary.GetMovieDetails", {"movieid": item["movieid"], "properties": ["title", "plot"]}).get("moviedetails", {})
        return d.get("title", ""), "Film", d.get("plot", "")
    d = rpc("VideoLibrary.GetEpisodeDetails", {"episodeid": item["episodeid"],
            "properties": ["title", "showtitle", "season", "episode", "plot"]}).get("episodedetails", {})
    return d.get("showtitle", ""), "S%d E%d – %s" % (d.get("season", 0), d.get("episode", 0), d.get("title", "")), d.get("plot", "")


def programm_vorschau(prog):
    """The coming items of the programme as it would play now, without changing anything."""
    sim = copy.deepcopy(prog)
    _startzustand(sim)
    items = []
    gesehen = {"movie": set(), "episode": set()}
    dauer = 0
    for _ in range(40):
        block, eintrag = naechster_block(sim, {}, still=True)
        if not block:
            break
        if eintrag["typ"] == "film":  # a film runs only once
            stelle = sim["eintraege"].index(eintrag)
            sim["eintraege"].pop(stelle)
            sim["weiter"] = stelle
        for item in block:
            items.append(item)
            dauer += _dauer(item)
        if dauer > EPG_STUNDEN * 3600:
            break
    return items


def _xmltv_zeit(t):
    return time.strftime("%Y%m%d%H%M%S ", time.localtime(t)) + time.strftime("%z", time.localtime(t))


def sender_schreiben(progs=None, listen=None, spaeter=False):
    """Writes the M3U and XMLTV of the own channels. Times start "now" (auf Abruf: nothing is
    missed, switching on continues where it stopped). tvg-ids never change, so Kodi keeps
    Olaf's channel order."""
    global _ZWISCHEN
    if isinstance(progs, dict):  # one programme changed (block change): rewrite with all of them
        progs = None
    zuletzt = HOME.getProperty("limby.sender.zuletzt")
    if spaeter and zuletzt and time.time() - float(zuletzt) < 120:
        return  # the guide only has to be roughly right ("ab jetzt"); spare the stick
    laeuft = HOME.getProperty("limby.sender.laeuft")
    if laeuft and time.time() - float(laeuft) < 300:
        return  # another write is running right now (a lock older than 5 min is stale)
    HOME.setProperty("limby.sender.laeuft", str(time.time()))
    HOME.setProperty("limby.sender.zuletzt", str(time.time()))
    beginn = time.time()
    _ZWISCHEN = {}
    try:
        _sender_schreiben(progs, listen)
    finally:
        _ZWISCHEN = None
        HOME.clearProperty("limby.sender.laeuft")
    xbmc.log("LiMby Helfer: Sender und Programmzeitschrift in %.1f s geschrieben" % (time.time() - beginn), xbmc.LOGINFO)


def _sender_schreiben(progs, listen):
    progs = progs if progs is not None else programme_laden()
    listen = listen if listen is not None else playlists_laden()
    sender = []  # (tvg-id, name, plugin url, items)
    # the first programme is always there: IPTV Simple refuses an empty list and would then keep
    # deleted channels; its tvg-id stays "limby.abendprogramm" so Kodi keeps its place
    for p in progs:
        tvg = "limby.abendprogramm" if p["kennung"] == "programm" else "limby.programm." + p["kennung"]
        sender.append((tvg, p["name"], "plugin://plugin.video.limby.sender/?sender=" + p["kennung"],
                       programm_vorschau(p) if p["eintraege"] else [], karte_pfad(p.get("karte"))))
    for liste in listen:
        ab = liste.get("laeuft", 0) if liste.get("laeuft", 0) < len(liste["eintraege"]) else 0
        folge = liste["eintraege"][ab:] + liste["eintraege"][:ab]
        sender.append(("limby.playlist." + liste["kennung"], liste["name"],
                       "plugin://plugin.video.limby.sender/?sender=" + liste["kennung"], [_item(e) for e in folge],
                       karte_pfad(liste.get("karte"))))

    m3u = ["#EXTM3U"]
    xml = ['<?xml version="1.0" encoding="UTF-8"?>', '<tv generator-info-name="LiMby">']
    for nummer, (kennung, name, url, _items, logo) in enumerate(sender, 1):
        m3u.append('#EXTINF:-1 tvg-id="%s" tvg-chno="%d" tvg-logo="%s" group-title="Mein Programm",%s'
                   % (kennung, nummer, logo, name))
        m3u.append(url)
        xml.append('  <channel id=%s><display-name>%s</display-name></channel>' % (quoteattr(kennung), escape(name)))
    jetzt = int(time.time()) // 60 * 60
    for kennung, _name, _url, items, _logo in sender:
        t = jetzt
        for item in items:
            ende = t + _dauer(item)
            titel, untertitel, inhalt = _item_titel(item)
            xml.append('  <programme start="%s" stop="%s" channel=%s><title>%s</title><sub-title>%s</sub-title><desc>%s</desc></programme>'
                       % (_xmltv_zeit(t), _xmltv_zeit(ende), quoteattr(kennung), escape(titel), escape(untertitel), escape(inhalt)))
            t = ende
            if t - jetzt > EPG_STUNDEN * 3600:
                break
    xml.append("</tv>")
    os.makedirs(ORDNER, exist_ok=True)
    for pfad, zeilen in ((SENDER_M3U, m3u), (SENDER_EPG, xml)):
        with open(pfad + ".neu", "w", encoding="utf-8") as datei:
            datei.write("\n".join(zeilen) + "\n")
        os.replace(pfad + ".neu", pfad)


def _kanal_von_kennung(kennung):
    name = next((x["name"] for x in programme_laden() + playlists_laden() if x["kennung"] == kennung), "")
    for c in rpc("PVR.GetChannels", {"channelgroupid": "alltv"}).get("channels", []):
        if c["label"] == name:
            return c["channelid"]
    return None


def _aktueller_kanal():
    """The PVR channel that runs now: a real one, or the own channel behind the running playlist."""
    item = rpc("Player.GetItem", {"playerid": VIDEO}).get("item", {})
    if item.get("type") == "channel":
        return item.get("id")
    if HOME.getProperty("limby.programm.laeuft") or HOME.getProperty("limby.playlist.laeuft"):
        kanal = HOME.getProperty("limby.kanal")
        return int(kanal) if kanal.isdigit() else None
    return None


def taste(was):
    """Volume keys while watching (Olaf 01.11.): up/down = next/previous channel, mute = random
    channel of the same group, never the current one. Outside Live TV they do nothing."""
    import random
    kanal = _aktueller_kanal()
    if kanal is None:
        return
    gruppe = None
    for g in rpc("PVR.GetChannelGroups", {"channeltype": "tv"}).get("channelgroups", []):
        if g["label"] == "Alle Sender" or g["channelgroupid"] == "alltv":
            continue
        ids = [c["channelid"] for c in rpc("PVR.GetChannels", {"channelgroupid": g["channelgroupid"]}).get("channels", [])]
        if kanal in ids:
            gruppe = ids
            break
    if was == "zufall":
        auswahl = [i for i in (gruppe or []) if i != kanal]
        if not auswahl:
            auswahl = [c["channelid"] for c in rpc("PVR.GetChannels", {"channelgroupid": "alltv"}).get("channels", [])
                       if c["channelid"] != kanal]
        ziel = random.choice(auswahl) if auswahl else None
    else:
        alle = [c["channelid"] for c in rpc("PVR.GetChannels", {"channelgroupid": "alltv"}).get("channels", [])]
        if kanal not in alle:
            return
        ziel = alle[(alle.index(kanal) + (1 if was == "hoch" else -1)) % len(alle)]
    if ziel is not None:
        rpc("Player.Open", {"item": {"channelid": ziel}})


def sender_einschalten(kennung):
    """Called by the plugin URL of an own channel."""
    kanal = _kanal_von_kennung(kennung)
    if kanal:
        HOME.setProperty("limby.kanal", str(kanal))
    if any(p["kennung"] == kennung for p in programme_laden()):
        programm_abspielen(kennung)
        return
    for liste in playlists_laden():
        if liste["kennung"] == kennung:
            playlist_abspielen(liste, fortsetzen=True)
            return
    _hinweis("Diese Playlist gibt es nicht mehr")


# ---------- Live TV tab: groups ----------

def tv_gruppen():
    """Kodi's paths of the channel groups (the format differs between Kodi versions), stored for the
    skin: limby.tv.mein (own channels), limby.tv.fernsehen (Free TV). Returns {label: path}."""
    pfade = {}
    try:
        ordner, _ = xbmcvfs.listdir("pvr://channels/tv/")
    except Exception as fehler:
        xbmc.log("LiMby Helfer: Sendergruppen nicht lesbar: %s" % fehler, xbmc.LOGWARNING)
        ordner = []
    for name in ordner:
        label = urllib.parse.unquote(name.split("@")[0])  # Kodi hands the names over URL-encoded
        pfade[label] = "pvr://channels/tv/%s/" % name
    xbmc.log("LiMby Helfer: Sendergruppen %s" % sorted(pfade), xbmc.LOGINFO)
    HOME.setProperty("limby.tv.mein", pfade.get("Mein Programm", ""))
    HOME.setProperty("limby.tv.fernsehen", pfade.get("Fernsehen", "pvr://channels/tv/*/"))
    return pfade


# „Weitere Sender“ in two steps (Olaf 23.11., über Michelle): first the provider, then its genres.
# „Deutsches Fernsehen“ holds the categories of sender.m3u (zusatzsender) 
ANBIETER = (("Samsung TV Plus", "Samsung:"), ("Rakuten TV", "Rakuten:"), ("Pluto TV", "Pluto:"),
            ("Deutsches Fernsehen", None))
WEB_DEUTSCH = "Weitere deutsche Sender"  # label of the web group „Deutsches Fernsehen“ on step 2


def _anbieter_gruppen(gruppen):
    """[(provider, [(label on step 2, group)])] in ANBIETER order, providers without groups left out."""
    from resources.lib import zusatzsender
    nach_label = {g["label"]: g for g in gruppen}
    kategorien = []
    for name in [k for k, _ in zusatzsender.KATEGORIEN] + [f[0] for f in zusatzsender.FESTE] + [zusatzsender.ARCHIV_GRUPPE]:
        if name not in kategorien:
            kategorien.append(name)
    aus = []
    for anbieter, praefix in ANBIETER:
        if praefix:
            unter = sorted(((g["label"][len(praefix):].strip(), g) for g in gruppen if g["label"].startswith(praefix)),
                           key=lambda u: u[0].lower())
        elif anbieter == "Deutsches Fernsehen":
            unter = [(k, nach_label[k]) for k in kategorien if k in nach_label]
            if anbieter in nach_label:
                unter.append((WEB_DEUTSCH, nach_label[anbieter]))
        else:
            unter = [(anbieter, nach_label[anbieter])] if anbieter in nach_label else []
        if unter:
            aus.append((anbieter, unter))
    return aus


def _sender_waehlen(titel, gruppe):
    """Channel list of one group with what is on now; True if a channel was started, False = back."""
    kanaele = rpc("PVR.GetChannels", {"channelgroupid": gruppe["channelgroupid"],
                                      "properties": ["broadcastnow"]}).get("channels", [])
    zeilen = []
    for c in kanaele:
        jetzt = (c.get("broadcastnow") or {}).get("title")
        zeilen.append(c["label"] + (" – " + jetzt if jetzt else ""))
    sender = xbmcgui.Dialog().select(titel, zeilen)
    if sender < 0:
        return False
    rpc("Player.Open", {"item": {"channelid": kanaele[sender]["channelid"]}})
    return True


def weitere_sender():
    """The "Weitere Sender" button: provider → genre → channel; Back goes up one step."""
    anbieter = _anbieter_gruppen(rpc("PVR.GetChannelGroups", {"channeltype": "tv"}).get("channelgroups", []))
    if not anbieter:
        _hinweis("Rakuten und Samsung werden noch geladen")
        return
    while True:
        wahl = xbmcgui.Dialog().select("Weitere Sender", ["%s  ·  %d" % (a, len(u)) if len(u) > 1 else a
                                                          for a, u in anbieter])
        if wahl < 0:
            return
        name, unter = anbieter[wahl]
        if len(unter) == 1:  # a provider with one group: straight to its channels
            if _sender_waehlen(name, unter[0][1]):
                return
            continue
        while True:
            genre = xbmcgui.Dialog().select(name, [u[0] for u in unter])
            if genre < 0:
                break
            if _sender_waehlen("%s: %s" % (name, unter[genre][0]), unter[genre][1]):
                return
