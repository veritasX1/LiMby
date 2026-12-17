"""TV recordings from LiMby : your own recording server (server/limby-aufnahme) does the work.

Kodi's IPTV Simple has no timers, so the helper talks to the recording server (port 8775, header X-Token):
- „Aufnehmen“ / „Serie aufnehmen“ on a show in the guide, „Jetzt aufnehmen“ on a channel or while watching;
  everything Kodi's EPG knows about the show goes along (the service fills the rest from its own EPG).
- „Aufnahmen“: planned and running recordings, cancel / stop them; series recordings; finished ones are in
  Emby's library „TV Aufnahmen“ (Home tab „Rekorder“).
- Window(Home) properties for the skin (refreshed by the service). Kodi 21 does not resolve $INFO[] inside
  conditions (tested on .26), but compares two infolabels: String.IsEqual(ListItem.ChannelName,Window(Home).Property(x)).
  So every planned show gets a slot:
    limby.aufn.k1…k20 / .d1…d20 / .z1…z20   channel, StartDate, StartTime of the planned or running shows (red dot)
    limby.aufn.l1…l3                         channels being recorded right now (at most 3 at a time)
    limby.aufn.lokal                         own channels (Mein Programm), „~“-separated: nothing to record
    limby.aufn.anzahl                        number of planned and running recordings (Home button)
Address and key: addon_data/script.limby.helfer/aufnahme.json, or the add-on settings (not in the repo).
"""
import json
import os
import time
import urllib.error
import urllib.request

import xbmc
import xbmcgui
import xbmcvfs

ORDNER = xbmcvfs.translatePath("special://profile/addon_data/script.limby.helfer/")
LISTEN = ("sender.m3u", "fast.m3u", "eigene.m3u")
HOME = xbmcgui.Window(10000)
OHNE_EPG_STUNDEN = 2  # „Jetzt aufnehmen“ on a channel without programme data
STATUS_TEXT = {"geplant": "geplant", "läuft": "● nimmt auf", "fertig": "fertig", "gestoppt": "gestoppt",
               "gestrichen": "gestrichen", "fehlgeschlagen": "fehlgeschlagen", "verpasst": "verpasst",
               "kein Platz": "kein Platz", "verworfen": "verworfen"}


# ---------- service ----------

def _einstellung():
    """Address and key of your own recording server: add-on settings first, else aufnahme.json."""
    try:
        import xbmcaddon
        a = xbmcaddon.Addon("script.limby.helfer")
        if a.getSetting("aufnahme_adresse"):
            return {"adresse": a.getSetting("aufnahme_adresse"), "token": a.getSetting("aufnahme_token")}
    except Exception:
        pass
    try:
        with open(os.path.join(ORDNER, "aufnahme.json"), encoding="utf-8") as datei:
            return json.load(datei)
    except (OSError, ValueError):
        return {}


def _api(methode, pfad, daten=None, timeout=10):
    """(HTTP status, answer as dict/list). Status 0 = service not reachable or not set up."""
    e = _einstellung()
    if not e.get("adresse") or not e.get("token"):
        return 0, {"fehler": "Aufnahmedienst nicht eingerichtet"}
    koerper = json.dumps(daten).encode() if daten is not None else None
    anfrage = urllib.request.Request(e["adresse"].rstrip("/") + pfad, data=koerper, method=methode,
                                     headers={"X-Token": e["token"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(anfrage, timeout=timeout) as antwort:
            return antwort.status, json.loads(antwort.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as fehler:
        try:
            return fehler.code, json.loads(fehler.read().decode("utf-8") or "{}")
        except ValueError:
            return fehler.code, {"fehler": "HTTP %d" % fehler.code}
    except Exception as fehler:
        xbmc.log("LiMby Aufnahme: %s %s: %s" % (methode, pfad, fehler), xbmc.LOGWARNING)
        return 0, {"fehler": "Aufnahmedienst nicht erreichbar"}


def _hinweis(titel, text, fehler=False):
    xbmcgui.Dialog().notification(titel, text, xbmcgui.NOTIFICATION_WARNING if fehler else xbmcgui.NOTIFICATION_INFO,
                                  4000 if fehler else 2500, sound=False)


def _rpc(methode, params=None):
    antwort = json.loads(xbmc.executeJSONRPC(json.dumps({"jsonrpc": "2.0", "id": 1, "method": methode,
                                                         "params": params or {}})))
    return antwort.get("result") or {}


# ---------- channels: stream address, tvg-id, local or not ----------

def sender_liste():
    """{channel name: {"url", "tvg_id", "lokal"}} from the helper's own m3u files."""
    sender = {}
    for name in LISTEN:
        try:
            with open(os.path.join(ORDNER, name), encoding="utf-8") as datei:
                zeilen = [z.strip() for z in datei if z.strip()]
        except OSError:
            continue
        info = None
        for zeile in zeilen:
            if zeile.startswith("#EXTINF"):
                info = zeile
            elif zeile.startswith("#"):
                continue
            elif info:
                kanal = info.rsplit(",", 1)[-1].strip()
                kennung = info.split('tvg-id="', 1)[1].split('"', 1)[0] if 'tvg-id="' in info else ""
                if kanal not in sender:  # same order as Kodi's client priority: Free TV first
                    sender[kanal] = {"url": zeile, "tvg_id": kennung, "lokal": not zeile.startswith("http")}
                info = None
    return sender


# ---------- Kodi's programme data ----------

FELDER = ["title", "plot", "plotoutline", "starttime", "endtime", "genre", "episodename", "episodenum",
          "seasonnum", "firstaired", "thumbnail", "rating", "originaltitle", "cast", "director", "writer",
          "year", "imdbnumber", "isseries"]


def _utc(text):
    """Kodi's JSON times are UTC 'YYYY-MM-DD HH:MM:SS' → epoch seconds."""
    import calendar
    return calendar.timegm(time.strptime(text, "%Y-%m-%d %H:%M:%S"))


def _kanal(name):
    for c in _rpc("PVR.GetChannels", {"channelgroupid": "alltv", "properties": ["channel"]}).get("channels", []):
        if c.get("label") == name or c.get("channel") == name:
            return c["channelid"]
    return None


def _sendungen(kanalid):
    sendungen = _rpc("PVR.GetBroadcasts", {"channelid": kanalid, "properties": FELDER}).get("broadcasts", [])
    if not sendungen:  # older Kodi without seasonnum
        felder = [f for f in FELDER if f != "seasonnum"]
        sendungen = _rpc("PVR.GetBroadcasts", {"channelid": kanalid, "properties": felder}).get("broadcasts", [])
    return sendungen


def schluessel(sender, start):
    """The guide's text for a show (ChannelName@StartDate StartTime)."""
    t = time.localtime(start)
    return "%s@%s %s" % (sender, kodi_datum(t), kodi_zeit(t))


def _gewaehlte_sendung(kanal):
    """The show focused in the guide: Kodi's broadcast matching ListItem.StartDate/StartTime (or the title)."""
    kanalid = _kanal(kanal)
    if kanalid is None:
        return None
    sendungen = _sendungen(kanalid)
    text = "%s %s" % (xbmc.getInfoLabel("ListItem.StartDate"), xbmc.getInfoLabel("ListItem.StartTime"))
    titel = xbmc.getInfoLabel("ListItem.Title") or xbmc.getInfoLabel("ListItem.EPGEventTitle")
    for s in sendungen:
        if schluessel(kanal, _utc(s["starttime"])) == "%s@%s" % (kanal, text):
            return s
    jetzt = time.time()
    passend = [s for s in sendungen if s.get("title", s.get("label")) == titel and _utc(s["endtime"]) > jetzt]
    return min(passend, key=lambda s: _utc(s["starttime"])) if passend else None


def _laufende_sendung(kanal):
    kanalid = _kanal(kanal)
    jetzt = time.time()
    for s in _sendungen(kanalid) if kanalid is not None else []:
        if _utc(s["starttime"]) <= jetzt < _utc(s["endtime"]):
            return s
    return None


def _auftrag(kanal, quelle, sendung):
    """Request body for POST /aufnahmen: everything Kodi knows about the show."""
    def liste(text):
        return [t.strip() for t in (text or "").replace(" / ", ",").split(",") if t.strip()]
    a = {"url": quelle["url"], "sender": kanal, "tvg_id": quelle["tvg_id"]}
    if not sendung:
        a.update(titel=kanal, ende=time.time() + OHNE_EPG_STUNDEN * 3600)
        return a
    a.update(start=_utc(sendung["starttime"]), ende=_utc(sendung["endtime"]),
             titel=sendung.get("title") or sendung.get("label"),
             untertitel=sendung.get("episodename") or None,
             beschreibung=sendung.get("plot") or sendung.get("plotoutline") or None,
             genre=[g for g in sendung.get("genre") or [] if g] or None,
             bild=sendung.get("thumbnail") or None,
             darsteller=liste(sendung.get("cast")) or None,
             regie=liste(sendung.get("director")) or None,
             drehbuch=liste(sendung.get("writer")) or None,
             originaltitel=sendung.get("originaltitle") or None,
             imdb=sendung.get("imdbnumber") or None,
             wertung=sendung.get("rating") or None,
             erstausstrahlung=sendung.get("firstaired") or None)
    if (sendung.get("seasonnum") or -1) > 0:
        a["staffel"] = sendung["seasonnum"]
    if (sendung.get("episodenum") or -1) > 0:
        a["folge"] = sendung["episodenum"]
    if (sendung.get("year") or 0) > 0:
        a["jahr"] = sendung["year"]
    if sendung.get("isseries"):
        a["serie"] = True
    return {k: v for k, v in a.items() if v is not None}


def _quelle(kanal):
    quelle = sender_liste().get(kanal)
    if not quelle:
        _hinweis("Aufnehmen", "Sender „%s“ nicht gefunden" % kanal, True)
    elif quelle["lokal"]:
        _hinweis("Aufnehmen", "Eigener Sender – läuft ohnehin auf Abruf", True)
        return None
    return quelle


def _senden(auftrag):
    status, antwort = _api("POST", "/aufnahmen", auftrag)
    if status in (200, 201):
        beginn = auftrag.get("start", time.time())
        wann = "läuft" if beginn <= time.time() + 60 else time.strftime("%d.%m. %H:%M", time.localtime(beginn))
        _hinweis("● Aufnahme" if status == 201 else "Schon geplant", "%s · %s" % (auftrag["titel"], wann))
        markierungen()
        return True
    _hinweis("Aufnahme nicht möglich", antwort.get("fehler") or "HTTP %d" % status, True)
    return False


# ---------- actions ----------

def aufnehmen(serie=False):
    """Guide: record the focused show (and with serie=True every coming episode on this channel)."""
    kanal = xbmc.getInfoLabel("ListItem.ChannelName")
    quelle = _quelle(kanal)
    if not quelle:
        return
    sendung = _gewaehlte_sendung(kanal)
    if not sendung:
        _hinweis("Aufnehmen", "Sendung nicht gefunden", True)
        return
    if _utc(sendung["endtime"]) <= time.time():
        _hinweis("Aufnehmen", "Die Sendung ist schon vorbei", True)
        return
    auftrag = _auftrag(kanal, quelle, sendung)
    if serie:
        status, antwort = _api("POST", "/regeln", {"titel": auftrag["titel"], "url": quelle["url"],
                                                   "tvg_id": quelle["tvg_id"], "sender": kanal})
        if status != 201:
            _hinweis("Serie nicht möglich", antwort.get("fehler") or "HTTP %d" % status, True)
            return
        auftrag["serie"] = True
        auftrag["regel"] = antwort.get("id")
    _senden(auftrag)


def jetzt_aufnehmen(kanal=None):
    """Channel list / live TV: record what runs now until its end (no programme data: 2 hours)."""
    kanal = kanal or xbmc.getInfoLabel("VideoPlayer.ChannelName") or xbmc.getInfoLabel("ListItem.ChannelName") \
        or xbmc.getInfoLabel("ListItem.Label")
    quelle = _quelle(kanal)
    if not quelle:
        return
    laeuft = [a for a in _liste() if a["status"] == "läuft" and a.get("sender") == kanal]
    if laeuft:
        stoppen_fragen(laeuft[0])
        return
    auftrag = _auftrag(kanal, quelle, _laufende_sendung(kanal))
    auftrag.pop("start", None)  # from now on; the beginning is gone anyway
    _senden(auftrag)


def streichen():
    """Guide: cancel the focused planned show (or stop it while it is being recorded)."""
    kanal = xbmc.getInfoLabel("ListItem.ChannelName")
    sendung = _gewaehlte_sendung(kanal)
    if not sendung:
        return
    start = _utc(sendung["starttime"])
    for a in _liste():
        if a.get("sender") == kanal and abs(a["start"] - start) < 180 and a["status"] in ("geplant", "läuft"):
            stoppen_fragen(a)
            return
    _hinweis("Aufnahme", "Nicht geplant", True)


def _liste():
    status, antwort = _api("GET", "/aufnahmen")
    return antwort if status == 200 and isinstance(antwort, list) else []


def _zeile(a):
    von = time.localtime(a["start"])
    heute = time.localtime()
    morgen = time.localtime(time.time() + 86400)
    tag = "Heute" if von[:3] == heute[:3] else "Morgen" if von[:3] == morgen[:3] else \
        "%s %s" % (xbmc.getLocalizedString(41 + von.tm_wday), time.strftime("%d.%m.", von))
    titel = a.get("titel") or a.get("sender") or "Aufnahme"
    laeuft = "● " if a["status"] == "läuft" else ""
    return "%s%s  ·  %s %s  ·  %s" % (laeuft, titel, tag, time.strftime("%H:%M", von), a.get("sender") or "")


def stoppen_fragen(a):
    if a["status"] == "läuft":
        wahl = xbmcgui.Dialog().select(a.get("titel") or "Aufnahme", ["Beenden und behalten", "Verwerfen"])
        if wahl == 0:
            status, antwort = _api("POST", "/aufnahmen/%s/stopp" % a["id"])
        elif wahl == 1:
            status, antwort = _api("DELETE", "/aufnahmen/%s" % a["id"])
        else:
            return
    else:
        if not xbmcgui.Dialog().yesno(a.get("titel") or "Aufnahme", "Geplante Aufnahme streichen?",
                                      nolabel="Behalten", yeslabel="Streichen"):
            return
        status, antwort = _api("DELETE", "/aufnahmen/%s" % a["id"])
    if status == 200:
        _hinweis("Aufnahme", "Erledigt")
    else:
        _hinweis("Aufnahme", antwort.get("fehler") or "HTTP %d" % status, True)
    markierungen()


def menue():
    """„Aufnahmen“: running and planned recordings, series recordings, finished ones in Emby."""
    while True:
        alle = _liste()
        offen = sorted((a for a in alle if a["status"] in ("läuft", "geplant")), key=lambda a: a["start"])
        status, regeln = _api("GET", "/regeln")
        regeln = regeln if status == 200 and isinstance(regeln, list) else \
            list(regeln.values()) if status == 200 and isinstance(regeln, dict) else []
        # the two fixed entries on top: the planned list can get long with series recordings
        eintraege, aktionen = ["Fertige Aufnahmen ansehen"], [("fertig", None)]
        if regeln:
            eintraege.append("Serienaufnahmen  ·  %d" % len(regeln))
            aktionen.append(("regeln", regeln))
        for a in offen:
            eintraege.append(_zeile(a))
            aktionen.append(("aufnahme", a))
        if not offen:
            eintraege.append("Keine geplanten Aufnahmen" if _einstellung() else "Aufnahmedienst nicht eingerichtet")
            aktionen.append(("nichts", None))
        wahl = xbmcgui.Dialog().select("Aufnahmen", eintraege)
        if wahl < 0:
            return
        art, wert = aktionen[wahl]
        if art == "aufnahme":
            stoppen_fragen(wert)
        elif art == "regeln":
            _regeln_menue(wert)
        elif art == "fertig":
            fertige_oeffnen()
            return


def _regeln_menue(regeln):
    namen = ["%s  ·  %s" % (r.get("titel"), r.get("sender") or "") for r in regeln]
    wahl = xbmcgui.Dialog().select("Serienaufnahmen", namen)
    if wahl < 0:
        return
    r = regeln[wahl]
    if xbmcgui.Dialog().yesno(r.get("titel") or "Serie", "Serienaufnahme beenden? Geplante Folgen werden gestrichen,"
                              " fertige bleiben.", nolabel="Behalten", yeslabel="Beenden"):
        status, antwort = _api("DELETE", "/regeln/%s" % r["id"])
        _hinweis("Serienaufnahme", "Beendet" if status == 200 else antwort.get("fehler") or "HTTP %d" % status, status != 200)
        markierungen()


def fertige_oeffnen():
    """Finished recordings: the Home tab „Rekorder“ (Emby library „TV Aufnahmen“, synced by emby-next-gen)."""
    xbmc.executebuiltin("ActivateWindow(Home)")
    HOME.setProperty("limby.reiter", "rekorder")
    xbmc.executebuiltin("SetFocus(9106)")


# ---------- skin marks ----------

def kodi_datum(t):
    """The guide's ListItem.StartDate: Kodi's long date with Kodi's own day and month names
    („Dienstag, 24. November 2026“); Python's strftime would give English names."""
    form = xbmc.getRegion("datelong")
    ersatz = {"%A": xbmc.getLocalizedString(11 + t.tm_wday), "%a": xbmc.getLocalizedString(41 + t.tm_wday),
              "%B": xbmc.getLocalizedString(21 + t.tm_mon - 1), "%b": xbmc.getLocalizedString(51 + t.tm_mon - 1)}
    # Kodi writes unpadded fields as %-d (glibc style); the stick's Python does not know them
    ersatz.update({"%-d": str(t.tm_mday), "%-m": str(t.tm_mon), "%-H": str(t.tm_hour),
                   "%-I": str(t.tm_hour % 12 or 12), "%-M": str(t.tm_min)})
    for zeichen, wort in ersatz.items():
        form = form.replace(zeichen, wort.replace("%", "%%"))
    return time.strftime(form, t)


def kodi_zeit(t):
    """ListItem.StartTime: Kodi's time format without seconds."""
    form = xbmc.getRegion("time").replace(":%S", "")
    for zeichen, wert in {"%-H": str(t.tm_hour), "%-I": str(t.tm_hour % 12 or 12), "%-M": str(t.tm_min)}.items():
        form = form.replace(zeichen, wert)
    return time.strftime(form, t)


PLAETZE = 20      # planned shows the guide can mark
PLAETZE_LAUF = 3  # parallel recordings of the service


def markierungen():
    """Home properties for the guide's red dot, the OSD button and hiding the buttons on own channels."""
    sender = sender_liste()
    HOME.setProperty("limby.aufn.lokal", "~" + "~".join(n for n, s in sender.items() if s["lokal"]) + "~")
    if not _einstellung():
        return
    status, alle = _api("GET", "/aufnahmen", timeout=5)
    if status != 200 or not isinstance(alle, list):
        return
    offen = sorted((a for a in alle if a["status"] in ("geplant", "läuft")), key=lambda a: a["start"])
    for i in range(1, PLAETZE + 1):
        a = offen[i - 1] if i <= len(offen) else None
        beginn = time.localtime(a["start"]) if a else None
        HOME.setProperty("limby.aufn.k%d" % i, (a.get("sender") or "") if a else "")
        HOME.setProperty("limby.aufn.d%d" % i, kodi_datum(beginn) if a else "")
        HOME.setProperty("limby.aufn.z%d" % i, kodi_zeit(beginn) if a else "")
    laufend = [a.get("sender") or "" for a in offen if a["status"] == "läuft"]
    for i in range(1, PLAETZE_LAUF + 1):
        HOME.setProperty("limby.aufn.l%d" % i, laufend[i - 1] if i <= len(laufend) else "")
    HOME.setProperty("limby.aufn.anzahl", str(len(offen)) if offen else "")
