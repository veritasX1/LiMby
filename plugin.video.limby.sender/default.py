"""plugin://plugin.video.limby.sender/?sender=<programm|kennung> – stream URL of the own Live-TV channels.

The channel itself plays nothing: the URL is resolved as "not playable" and the helper starts the
Abendprogramm or the playlist as a Kodi playlist instead ("auf Abruf": continues where it stopped).
"""
import sys
from urllib.parse import parse_qs

import xbmc
import xbmcgui
import xbmcplugin

griff = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].lstrip("-").isdigit() else -1
werte = parse_qs(sys.argv[2].lstrip("?")) if len(sys.argv) > 2 else {}
kennung = (werte.get("sender") or [""])[0]
if griff >= 0:
    xbmcplugin.setResolvedUrl(griff, False, xbmcgui.ListItem())
if kennung:
    xbmc.executebuiltin("RunScript(script.limby.helfer,sender,%s)" % kennung)
