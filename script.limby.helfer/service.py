import time

import xbmc
import xbmcgui

from resources.lib import limby, programm


def _sicher(aufruf):
    try:
        aufruf()
    except Exception as fehler:  # the service must never die over the programme
        xbmc.log("LiMby Helfer: Abendprogramm: %s" % fehler, xbmc.LOGWARNING)


class FormatPlayer(xbmc.Player):
    """Setzt bei jedem Video das gemerkte Bildformat für die Röhre und führt das Abendprogramm fort."""

    def onAVStarted(self):
        if self.isPlayingVideo():
            limby.apply_format()
            limby.check_output()
            _sicher(programm.beim_start)

    def onPlayBackEnded(self):
        _sicher(programm.beim_ende)

    def onPlayBackStopped(self):
        _sicher(programm.beim_ende)


monitor = xbmc.Monitor()
player = FormatPlayer()
_sicher(programm.skin_zustand)


def _fast(liste_neu=False):
    from resources.lib import fast
    fast.aktualisieren(liste_neu)


def _aufnahmen():
    from resources.lib import aufnahme
    aufnahme.markierungen()


def _im_hintergrund(aufruf):
    import threading
    threading.Thread(target=lambda: _sicher(aufruf), daemon=True).start()


_im_hintergrund(_fast)  # Pluto/Rakuten: programme now, channel list weekly
if limby.senderliste_aktualisieren():
    # neue Senderliste: TV-Erweiterung neu laden
    xbmc.executeJSONRPC('{"jsonrpc":"2.0","id":1,"method":"Addons.SetAddonEnabled","params":{"addonid":"pvr.iptvsimple","enabled":"toggle"}}')
    xbmc.executeJSONRPC('{"jsonrpc":"2.0","id":1,"method":"Addons.SetAddonEnabled","params":{"addonid":"pvr.iptvsimple","enabled":"toggle"}}')
# Kodi picks the library view before the new content type is known, so the skin cannot choose by
# visibility. Switch to the view that fits the content; Kodi remembers it per content type.
ANSICHT = {"episodes": "52", "seasons": "51", "tvshows": "51", "movies": "51", "sets": "51"}
NAMEN = {"50": "Liste", "51": "Poster", "52": "Folgen", "53": "Raster"}
KONTEXT = ("movie", "tvshow", "episode")
gemerkt = None


def auswahl_merken():
    """The context menu cannot see ListItem.*: keep the focused library item in Home properties."""
    global gemerkt
    if xbmc.getCondVisibility("Window.IsActive(contextmenu) | Window.IsActive(selectdialog)"):
        return
    typ = xbmc.getInfoLabel("ListItem.DBType")
    dbid = xbmc.getInfoLabel("ListItem.DBID")
    jetzt = (typ, dbid) if typ in KONTEXT and dbid.isdigit() and int(dbid) > 0 else ("", "")
    if jetzt == gemerkt:
        return
    gemerkt = jetzt
    heim = xbmcgui.Window(10000)
    heim.setProperty("limby.k.typ", jetzt[0])
    heim.setProperty("limby.k.id", jetzt[1])
    heim.setProperty("limby.k.serie", xbmc.getInfoLabel("ListItem.TvShowDBID") if jetzt[0] == "episode" else "")
    heim.setProperty("limby.k.titel", xbmc.getInfoLabel("ListItem.Label") if jetzt[0] else "")


EINHEIT = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}
QUELLE_TITEL = ("Medienquelle auswählen", "Select Media Source")
quelle_zuletzt = 0.0


def quelle_waehlen():
    """Emby asks "Medienquelle auswählen" for items with two versions (BluRay 18 GB / tv 3 GB); the
    programme stood still until someone chose. Olaf 01.11.: in programmes and playlists take the
    smaller version automatically (enough for the 4:3 tube, not on the dying 5TB1); elsewhere Emby
    keeps asking. Lines look like "Name - 3GB - /path/file.mp4"."""
    global quelle_zuletzt
    heim = xbmcgui.Window(10000)
    if not (heim.getProperty("limby.programm.laeuft") or heim.getProperty("limby.playlist.laeuft")):
        return
    if not xbmc.getCondVisibility("Window.IsActive(selectdialog)"):
        return
    if xbmc.getInfoLabel("Control.GetLabel(1)") not in QUELLE_TITEL or time.time() - quelle_zuletzt < 3:
        return
    import re
    groessen = []
    for i in range(int(xbmc.getInfoLabel("Container(3).NumItems") or 0)):
        zeile = xbmc.getInfoLabel("Container(3).ListItemAbsolute(%d).Label" % i)
        treffer = re.search(r" - (\d+(?:[.,]\d+)?)\s*([KMGT]?B) - ", zeile)
        groesse = float(treffer.group(1).replace(",", ".")) * EINHEIT[treffer.group(2)] if treffer else float("inf")
        groessen.append((groesse, i, zeile))
    if not groessen:
        return
    _, wahl, zeile = min(groessen)
    quelle_zuletzt = time.time()
    xbmc.log("LiMby Helfer: Medienquelle automatisch: %s" % zeile, xbmc.LOGINFO)
    xbmc.executebuiltin("SetFocus(3,%d,absolute)" % wahl)
    xbmc.sleep(150)
    xbmc.executebuiltin("Action(Select)")


takt = 0
while not monitor.waitForAbort(0.4):
    takt += 1
    _sicher(auswahl_merken)
    _sicher(quelle_waehlen)
    if takt % 2250 == 0:  # every 15 min: the own channels' EPG starts "now" (auf Abruf)
        _sicher(programm.sender_schreiben)
    if takt % 12 == 0:  # every ~5 s: own resume mark of the programme / playlist channels
        _sicher(programm.stelle_merken)
    if takt % 36000 == 0:  # every 4 h: Pluto/Rakuten programme
        _im_hintergrund(_fast)
    # recordings (Pi service): red dots in the guide, OSD button – every 30 s while TV windows are open,
    # otherwise every 5 min; first 40 s after start so the cold start stays as fast as before
    if takt == 100 or takt % 750 == 0 or (takt % 75 == 0 and xbmc.getCondVisibility(
            "Window.IsActive(TVGuide) | Window.IsActive(TVChannels) | Window.IsActive(videoosd)")):
        _im_hintergrund(_aufnahmen)
    if takt == 75 or takt % 9000 == 0:  # 30 s after start, then every hour: group paths for the TV tab
        _sicher(programm.tv_gruppen)
    if not xbmc.getCondVisibility("Window.IsActive(videos)") or xbmc.getCondVisibility("Container.IsUpdating"):
        continue
    ziel = ANSICHT.get(xbmc.getInfoLabel("Container.Content"), "50")
    if ziel == "50" and xbmc.getInfoLabel("Container.PluginName") == "plugin.video.limby.mediathek" \
            and xbmc.getInfoLabel("Container.Content") == "videos":
        ziel = "53"  # Mediathek start: senders as a 3-column grid (Olaf 07.12.)
    if xbmc.getInfoLabel("Container.ViewMode") != NAMEN[ziel]:
        xbmc.executebuiltin("Container.SetViewMode({})".format(ziel))
