"""Helfer für LiMby: Spurauswahl, Bildformat auf der 4:3-Röhre, Suche und Senderliste."""
import json
import re
from urllib.parse import quote

import xbmc
import xbmcaddon
import xbmcgui

ADDON = xbmcaddon.Addon("script.limby.helfer")
FORMAT_WIDE = "16:9"
FORMAT_FILL = "4:3"

LANGUAGES = {
    "ger": "Deutsch", "deu": "Deutsch", "de": "Deutsch",
    "eng": "Englisch", "en": "Englisch",
    "fre": "Französisch", "fra": "Französisch", "fr": "Französisch",
    "spa": "Spanisch", "es": "Spanisch",
    "ita": "Italienisch", "it": "Italienisch",
    "dut": "Niederländisch", "nld": "Niederländisch", "nl": "Niederländisch",
    "tur": "Türkisch", "tr": "Türkisch",
    "jpn": "Japanisch", "ja": "Japanisch",
    "und": "Unbekannt", "": "Unbekannt",
}
CHANNELS = {1: "Mono", 2: "Stereo", 6: "5.1", 8: "7.1"}


def rpc(method, params=None):
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return json.loads(xbmc.executeJSONRPC(json.dumps(request))).get("result", {})


def video_player_id():
    for player in rpc("Player.GetActivePlayers"):
        if player.get("type") == "video":
            return player["playerid"]
    return None


def language(code):
    return LANGUAGES.get((code or "").lower(), code)


def select_audio():
    pid = video_player_id()
    if pid is None:
        return
    props = rpc("Player.GetProperties", {"playerid": pid, "properties": ["audiostreams", "currentaudiostream"]})
    streams = props.get("audiostreams", [])
    if not streams:
        return
    labels = []
    for s in streams:
        parts = [language(s.get("language"))]
        parts.append(CHANNELS.get(s.get("channels"), "{} Kanäle".format(s.get("channels"))))
        if s.get("codec"):
            parts.append(s["codec"].upper())
        labels.append("  ·  ".join(parts))
    current = props.get("currentaudiostream", {}).get("index", 0)
    choice = xbmcgui.Dialog().select("Tonspur", labels, preselect=current)
    if choice >= 0 and choice != current:
        rpc("Player.SetAudioStream", {"playerid": pid, "stream": streams[choice]["index"]})


def select_subtitle():
    pid = video_player_id()
    if pid is None:
        return
    props = rpc("Player.GetProperties", {"playerid": pid, "properties": ["subtitles", "currentsubtitle", "subtitleenabled"]})
    streams = props.get("subtitles", [])
    labels = ["Aus"]
    for s in streams:
        label = language(s.get("language"))
        if s.get("isforced"):
            label += "  ·  nur Fremdsprache"
        if s.get("isimpaired"):
            label += "  ·  für Hörgeschädigte"
        labels.append(label)
    current = 0
    if props.get("subtitleenabled") and props.get("currentsubtitle"):
        current = props["currentsubtitle"].get("index", -1) + 1
    choice = xbmcgui.Dialog().select("Untertitel", labels, preselect=current)
    if choice == 0:
        rpc("Player.SetSubtitle", {"playerid": pid, "subtitle": "off"})
    elif choice > 0:
        rpc("Player.SetSubtitle", {"playerid": pid, "subtitle": streams[choice - 1]["index"], "enable": True})


def surface_is_wide():
    """Bei 720p zeichnet Kodi auf 16:9, die Röhre staucht das auf 4:3 zusammen."""
    try:
        width = int(xbmc.getInfoLabel("System.ScreenWidth"))
        height = int(xbmc.getInfoLabel("System.ScreenHeight"))
    except ValueError:
        return True
    return width / float(height) > 1.5


def check_output():
    """Warnt, wenn der Stick nicht mehr auf 1080p 50 Hz ausgibt.

    Bei 720p verliert die MediaTek-Videoebene beim Zoomen den Mittelpunkt, das Bild sitzt dann
    linksbündig. Kodi selbst sieht nur seine 720p-Oberfläche, daher die Fire-OS-Eigenschaft
    (5 = 720p 50 Hz, 14 = 1080p 50 Hz).
    """
    try:
        import subprocess
        value = subprocess.check_output(["getprop", "persist.sys.hdmi.resolution"], timeout=3).decode().strip()
    except Exception as err:
        xbmc.log("LiMby: getprop geht nicht: {}".format(err), xbmc.LOGWARNING)
        return
    xbmc.log("LiMby: persist.sys.hdmi.resolution = {}".format(value), xbmc.LOGINFO)
    if value and value != "14":
        xbmcgui.Dialog().notification(
            "Bildausgabe nicht 1080p 50 Hz",
            "Bild sitzt sonst links. Einstellungen › Töne und Bildschirm › Bildschirm › Videoauflösung",
            xbmcgui.NOTIFICATION_WARNING, 12000)


def video_aspect():
    try:
        return float(xbmc.getInfoLabel("VideoPlayer.VideoAspect"))
    except ValueError:
        return 16 / 9.0


def apply_format():
    pid = video_player_id()
    if pid is None:
        return
    mode = ADDON.getSetting("bildformat") or FORMAT_WIDE
    pixelratio = 4 / 3.0 if surface_is_wide() else 1.0
    zoom = 1.0
    if mode == FORMAT_FILL:
        # Höhe der Röhre ausfüllen, Seiten abschneiden
        zoom = min(max(video_aspect() / (4 / 3.0), 1.0), 2.0)
    rpc("Player.SetViewMode", {"viewmode": {"zoom": zoom, "pixelratio": pixelratio}})
    xbmcgui.Window(10000).setProperty("limby.bildformat", "4:3 voll" if mode == FORMAT_FILL else "16:9")


def select_format():
    labels = ["16:9  ·  ganzes Bild", "4:3  ·  Bildschirm ausgefüllt"]
    current = 1 if ADDON.getSetting("bildformat") == FORMAT_FILL else 0
    choice = xbmcgui.Dialog().select("Bildformat", labels, preselect=current)
    if choice >= 0:
        ADDON.setSetting("bildformat", FORMAT_FILL if choice == 1 else FORMAT_WIDE)
        apply_format()


def _filtered_path(kind, term):
    """videodb-Pfad, der nur Titel mit dem Suchbegriff zeigt."""
    xsp = {"type": kind, "order": {"method": "sorttitle", "direction": "ascending"},
           "rules": {"and": [{"field": "title", "operator": "contains", "value": [term]}]}}
    return "videodb://{}/titles/?xsp={}".format(kind, quote(json.dumps(xsp)))


def search():
    term = xbmcgui.Dialog().input("Suche").strip()
    if not term:
        return
    title_filter = {"field": "title", "operator": "contains", "value": term}
    shows = rpc("VideoLibrary.GetTVShows", {"filter": title_filter, "limits": {"end": 1}}).get("limits", {}).get("total", 0)
    movies = rpc("VideoLibrary.GetMovies", {"filter": title_filter, "limits": {"end": 1}}).get("limits", {}).get("total", 0)
    if not shows and not movies:
        xbmcgui.Dialog().notification("Suche", "Nichts gefunden für „{}“".format(term), xbmcgui.NOTIFICATION_INFO, 4000)
        return
    kind = "tvshows" if shows else "movies"
    if shows and movies:
        choice = xbmcgui.Dialog().select("Suche: {}".format(term), ["Serien  ·  {}".format(shows), "Filme und Videos  ·  {}".format(movies)])
        if choice < 0:
            return
        kind = "tvshows" if choice == 0 else "movies"
    xbmc.executebuiltin("ActivateWindow(Videos,{},return)".format(_filtered_path(kind, term)))


# ===== Live-TV: offizielle, frei empfangbare Sender (Liste des Projekts Free-TV) =====
SENDER_QUELLE = "https://raw.githubusercontent.com/Free-TV/IPTV/master/playlists/playlist_germany.m3u8"
EPG_QUELLE = "https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz"
# Free-TV-Kennung → Kennung in der Programmdatei
EPG_IDS = {
    "DasErste.de": "Das.Erste.de", "ARDalpha.de": "ARD.alpha.de", "ARTEDeutsch.de": "ARTE.de",
    "DeluxeMusic.de": "DELUXE.MUSIC.de", "EuronewsGerman.fr": "euronews.(ger).de", "One.de": "ONE.de",
    "Phoenix.de": "PHOENIX.de", "Welt.de": "WELT.de",
    "BRFernsehenNord.de": "BR.de", "BRFernsehenSud.de": "BR.de", "HRFernsehen.de": "HR.de",
    "MDRFernsehenSachsen.de": "MDR.de", "MDRFernsehenSachsenAnhalt.de": "MDR.de", "MDRFernsehenThuringen.de": "MDR.de",
    "NDRFernsehenHamburg.de": "NDR.de", "NDRFernsehenMecklenburgVorpommern.de": "NDR.de",
    "NDRFernsehenNiedersachsen.de": "NDR.de", "NDRFernsehenSchleswigHolstein.de": "NDR.de",
    "NDRFernsehenInternational.de": "NDR.de", "RBBBerlin.de": "RBB.de", "RBBBrandenburg.de": "RBB.de",
    "SRFernsehen.de": "SWR/SR.de", "SWRFernsehenBadenWurttemberg.de": "SWR/SR.de", "SWRFernsehenRheinlandPfalz.de": "SWR/SR.de",
}


# Reihenfolge: Hauptprogramme, Spartenkanäle, Dritte, zum Schluss Nachrichten und Musik
SENDER_REIHENFOLGE = ["Das Erste", "ZDF", "3sat", "ARTE", "Phoenix", "Tagesschau24", "ZDFinfo", "ZDFneo",
                      "ONE", "ARD Alpha", "KiKa", "NDR", "Radio Bremen", "BR", "HR", "MDR", "RBB", "SR",
                      "SWR", "WDR", "Welt", "Euronews", "DELUXE", "SCHLAGER"]


# Von den Regionalfenstern der Dritten bleibt je Sender eines, mit kurzem Namen (NDR: Schleswig-Holstein)
REGIONALFENSTER = {
    "BR Süd": "BR", "MDR Sachsen": "MDR", "NDR Schleswig-Holstein": "NDR",
    "RBB Berlin": "RBB", "SWR Baden-Württemberg": "SWR", "Radio Bremen": "Radio Bremen TV",
}
AUSGEBLENDET = ("BR Nord", "MDR Sachsen-Anhalt", "MDR Thüringen", "NDR Hamburg", "NDR International",
                "NDR Mecklenburg-Vorpommern", "NDR Niedersachsen", "RBB Brandenburg", "SWR Rheinland-Pfalz")


def sender_name(info):
    return re.sub(r"\s*[ⒼⓎ]\s*$", "", info.rsplit(",", 1)[-1]).strip()


def sender_rang(info):
    name = sender_name(info)
    for rang, anfang in enumerate(SENDER_REIHENFOLGE):
        if name.startswith(anfang):
            return (rang, name)
    return (len(SENDER_REIHENFOLGE), name)


def sender_datei():
    import xbmcvfs
    ordner = xbmcvfs.translatePath("special://profile/addon_data/script.limby.helfer/")
    xbmcvfs.mkdirs(ordner)
    return ordner + "sender.m3u"


def senderliste_aktualisieren(force=False):
    """Lädt die Senderliste höchstens einmal pro Woche neu und bereinigt sie."""
    import os, re, time, urllib.request
    from resources.lib import zusatzsender
    ziel = sender_datei()
    if not force and os.path.exists(ziel) and time.time() - os.path.getmtime(ziel) < 7 * 86400:
        return False
    try:
        roh = urllib.request.urlopen(SENDER_QUELLE, timeout=20).read().decode("utf-8")
    except Exception as fehler:
        xbmc.log("LiMby Helfer: Senderliste nicht geladen: {}".format(fehler), xbmc.LOGWARNING)
        return False
    zeilen = ['#EXTM3U x-tvg-url="{}"'.format(EPG_QUELLE)]
    sender = []
    zeilen_roh = [z for z in roh.splitlines()[1:] if z.strip()]
    for info, adresse in zip(zeilen_roh[0::2], zeilen_roh[1::2]):
        name = sender_name(info)
        if name in AUSGEBLENDET:
            continue
        if name in REGIONALFENSTER:
            kurz = REGIONALFENSTER[name]
            info = info.rsplit(",", 1)[0] + "," + kurz
            info = re.sub(r'tvg-name="[^"]*"', 'tvg-name="{}"'.format(kurz), info)
        sender.append((info, adresse))
    sender.sort(key=lambda s: sender_rang(s[0]))
    for nummer, (info, adresse) in enumerate(sender, 1):
        info = re.sub(r'\s*tvg-chno="[^"]*"', "", info)
        info = info.replace("#EXTINF:-1", '#EXTINF:-1 tvg-chno="{}"'.format(nummer), 1)
        for zeile in (info, adresse):
            if zeile.startswith("#EXTINF"):
                zeile = re.sub(r'tvg-id="([^"]*)"', lambda m: 'tvg-id="{}"'.format(EPG_IDS.get(m.group(1), m.group(1))), zeile)
                gruppe = zusatzsender.gruppen(sender_name(zeile))
                zeile = re.sub(r'group-title="[^"]*"', lambda m: 'group-title="{}"'.format(gruppe), zeile)
                zeile = re.sub(r"\s*[ⒼⓎ]\s*$", "", zeile)
            zeilen.append(zeile)
    # Michelle 23.11.: English news, cartoons, public domain, classics and the archive row after Free-TV
    try:
        zeilen += zusatzsender.zeilen(len(sender) + 1)
    except Exception as fehler:
        xbmc.log("LiMby Helfer: Zusatzsender nicht erzeugt: {}".format(fehler), xbmc.LOGWARNING)
    with open(ziel, "w", encoding="utf-8") as datei:
        datei.write("\n".join(zeilen) + "\n")
    xbmc.log("LiMby Helfer: Senderliste aktualisiert", xbmc.LOGINFO)
    return True


FOLGEN_HOECHSTENS = 30  # queue this many episodes; enough for an evening, quick to build


def folge_abspielen(episodeid, fortsetzen=False):
    """Plays an episode and queues the ones after it, so Kodi's autoplaynextitem carries on.

    PlayMedia() on a single file leaves a playlist of one; this builds the video playlist from
    the chosen episode onward (later seasons included, specials only if we start in them).
    """
    try:
        episodeid = int(episodeid)
        folge = rpc("VideoLibrary.GetEpisodeDetails",
                    {"episodeid": episodeid, "properties": ["tvshowid", "season", "episode", "resume"]})["episodedetails"]
        alle = rpc("VideoLibrary.GetEpisodes", {
            "tvshowid": folge["tvshowid"],
            "properties": ["season", "episode"],
            "sort": {"method": "episode", "order": "ascending"},
        }).get("episodes", [])
        alle.sort(key=lambda e: (e["season"], e["episode"]))
        if folge["season"] > 0:
            alle = [e for e in alle if e["season"] > 0]
        ids = [e["episodeid"] for e in alle]
        start = ids.index(episodeid) if episodeid in ids else 0
        reihe = ids[start:start + FOLGEN_HOECHSTENS] or [episodeid]

        xbmcgui.Window(10000).clearProperty("limby.programm.laeuft")  # a single show ends the programme
        rpc("Playlist.Clear", {"playlistid": 1})
        rpc("Playlist.Add", {"playlistid": 1, "item": [{"episodeid": i} for i in reihe]})
        rpc("Player.Open", {"item": {"playlistid": 1, "position": 0}})
        ab = (folge.get("resume") or {}).get("position", 0) if fortsetzen else 0
        if ab > 0:
            _springen(ab)
        xbmc.log("LiMby Helfer: Folge %d mit %d Folgen eingereiht" % (episodeid, len(reihe)), xbmc.LOGINFO)
    except Exception as fehler:  # never leave the user without playback
        xbmc.log("LiMby Helfer: Einreihen fehlgeschlagen (%s), spiele nur die Folge" % fehler, xbmc.LOGWARNING)
        rpc("Player.Open", {"item": {"episodeid": int(episodeid)}, "options": {"resume": bool(fortsetzen)}})


def _springen(sekunden):
    """Seeks once playback runs; Kodi ignores resume when it starts a playlist."""
    spieler = xbmc.Player()
    monitor = xbmc.Monitor()
    for _ in range(100):  # up to 20 s for the stream to open
        if monitor.waitForAbort(0.2):
            return
        if spieler.isPlayingVideo() and spieler.getTotalTime() > 0:
            if spieler.getTime() < sekunden - 5:
                spieler.seekTime(float(sekunden))
            return
