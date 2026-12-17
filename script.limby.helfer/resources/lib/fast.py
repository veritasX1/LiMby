"""Rakuten TV and Samsung TV Plus (free ad-supported channels) as channel groups in Kodi's Live TV.
Pluto TV is built in as well but switched off (MIT_PLUTO): Pluto refuses Kodi's User-Agent; Samsung
channels that are carried by Pluto are left out for the same reason.

Written as a third IPTV Simple instance ("Pluto & Rakuten", fast.m3u / fast.xml), so the Free-TV
list stays untouched and its channels keep their place. Olaf 01.11.:
- groups per category ("Pluto: Krimi", "Rakuten: Musik"), the main list stays short
- no duplicates: names are compared loosely; Pluto wins over Rakuten, Free-TV over both
- no advertising, device or location ids: Pluto streams without advertisingId/userId/deviceId/
  sid/lat/lon (deviceDNT=1, Pluto then assigns a random session itself); Rakuten's ad parameters
  (ads_ip, ads_*) are cut off the playout address
- tvg-ids never change (pluto.<id>, rakuten.<id>), so Kodi keeps Olaf's own channel order
"""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape, quoteattr

import xbmc
import xbmcvfs

ORDNER = xbmcvfs.translatePath("special://profile/addon_data/script.limby.helfer/")
M3U = os.path.join(ORDNER, "fast.m3u")
EPG = os.path.join(ORDNER, "fast.xml")
ZWISCHENSPEICHER = os.path.join(ORDNER, "fast-sender.json")  # channel list + Rakuten playouts, weekly
FREE_TV = os.path.join(ORDNER, "sender.m3u")
STUNDEN = 12
WOCHE = 7 * 86400
ERSTE_NUMMER = 1000  # backend numbers after the Free-TV list

PLUTO_LISTE = "https://api.pluto.tv/v2/channels?start={start}&stop={stop}"
PLUTO_STREAM = ("https://cfd-v4-service-channel-stitcher-use1-1.prd.pluto.tv/stitch/hls/channel/{id}/master.m3u8?"
                "deviceDNT=1&marketingRegion=DE&appName=web&deviceType=web&deviceMake=web&deviceModel=web"
                "&deviceVersion=unknown&appVersion=unknown&clientTime=0")
RAKUTEN = "https://gizmo.rakuten.tv/v3/"
RAKUTEN_PARAM = {"classification_id": "307", "device_identifier": "web", "locale": "de", "market_code": "de"}
OHNE = {"uid", "ip", "ifa", "deviceid", "userid", "advertisingid", "lat", "lon", "devicelat", "devicelon", "sid"}
MIT_PLUTO = False
STAND = 4  # cache format; older caches are resolved again
# Samsung TV Plus: channel data (name, logo, group, programme) from Matt Huisman's i.mjh.nz;
# jmp2.uk/stvp-<id> answers with a redirect to the real playout. That third-party hop is resolved
# here once a week, so Kodi never goes through it while watching (Olaf/Michelle 01.11.).
SAMSUNG_LISTE = "https://raw.githubusercontent.com/matthuisman/i.mjh.nz/master/SamsungTVPlus/.channels.json.gz"
SAMSUNG_SPRUNG = "https://jmp2.uk/stvp-"
AGENT = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)", "Accept": "application/json"}

KATEGORIEN = {  # Pluto's categories in plain German
    "Action": "Action", "Crime & True Crime": "Krimi", "Dokus + Wissen": "Dokus", "Filme": "Filme",
    "House of Horror": "Horror", "Kids": "Kinder", "Live Sports & Sport": "Sport", "Nachrichten": "Nachrichten",
    "Reality": "Reality", "Sci-Fi & Fantasy": "Sci-Fi", "Serien-Marathon": "Serien", "Sitcoms + Comedy": "Comedy",
    "South Park": "Comedy", "Western": "Western", "Samsung": "Weitere",
}
AUSGELASSEN = {"Sinnliche Fantasien"}  # Pluto categories that are not listed


def _log(text, stufe=xbmc.LOGINFO):
    xbmc.log("LiMby Helfer: Pluto/Rakuten: %s" % text, stufe)


def _holen(url, daten=None):
    anfrage = urllib.request.Request(url, headers=dict(AGENT, **({"Content-Type": "application/json"} if daten else {})),
                                     data=json.dumps(daten).encode() if daten else None)
    with urllib.request.urlopen(anfrage, timeout=30) as antwort:
        return json.loads(antwort.read().decode("utf-8"))


def schluessel(name):
    """Loose name for duplicates: case, spaces, punctuation and words like "TV", "Live" or "Deutsch"
    do not count ("Euronews LIVE" = "Euronews Deutsch", "The Wicked Tuna Channel" = "Wicked Tuna")."""
    name = name.lower().replace("&", "and")
    name = re.sub(r"\b(the|tv|hd|fast|channel|kanal|live|deutsch|german|de)\b", " ", name)
    return re.sub(r"[^0-9a-zäöüß]+", "", name)


def _free_tv_namen():
    try:
        with open(FREE_TV, encoding="utf-8") as datei:
            return {schluessel(z.rsplit(",", 1)[1]) for z in datei if z.startswith("#EXTINF") and "," in z}
    except OSError:
        return set()


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))


def _zeit(text):
    """'2026-11-01T08:30:33.000Z' or '...+01:00' -> epoch seconds."""
    text = text.replace("Z", "+00:00")
    basis, zone = text[:19], text[-6:]
    t = time.mktime(time.strptime(basis, "%Y-%m-%dT%H:%M:%S")) - time.timezone
    vorzeichen = 1 if zone[0] == "+" else -1
    return t - vorzeichen * (int(zone[1:3]) * 3600 + int(zone[4:6]) * 60)


def _xmltv(t):
    return time.strftime("%Y%m%d%H%M%S +0000", time.gmtime(t))


# ---------- sources ----------

def pluto(start, stop):
    """Channels with their programme for the window."""
    daten = _holen(PLUTO_LISTE.format(start=_iso(start), stop=_iso(stop)))
    sender = []
    for c in daten:
        if not c.get("isStitched", True) or not c.get("_id") or c.get("category") in AUSGELASSEN:
            continue
        sendungen = []
        for z in c.get("timelines") or []:
            folge = z.get("episode") or {}
            sendungen.append((_zeit(z["start"]), _zeit(z["stop"]), z.get("title") or folge.get("name", ""),
                              folge.get("name", ""), folge.get("description", "")))
        sender.append({
            "id": "pluto." + c["_id"], "name": c["name"].strip(), "quelle": "Pluto",
            "gruppe": "Pluto: " + KATEGORIEN.get(c.get("category"), c.get("category") or "Weitere"),
            "logo": (c.get("colorLogoPNG") or {}).get("path", ""), "nummer": c.get("number", 0),
            "url": PLUTO_STREAM.format(id=c["_id"]), "sendungen": sendungen,
        })
    return sender


def _rakuten_seiten(extra=None):
    alle, seite = [], 1
    while True:
        param = dict(RAKUTEN_PARAM, per_page="50", page=str(seite), **(extra or {}))
        daten = _holen(RAKUTEN + "live_channels?" + urllib.parse.urlencode(param))
        alle += daten.get("data", [])
        if seite >= daten.get("meta", {}).get("pagination", {}).get("total_pages", 1):
            return alle
        seite += 1


def _rakuten_stream(c):
    """Playout address without the ad parameters (ads_ip, ads_* ...), which only serve targeting."""
    sprache = ((c.get("labels") or {}).get("languages") or [{}])[0].get("id", "ENG")
    daten = _holen(RAKUTEN + "avod/streamings?" + urllib.parse.urlencode(dict(
        RAKUTEN_PARAM, device_stream_audio_quality="2.0", device_stream_hdr_type="NONE",
        device_stream_video_quality="FHD", disable_dash_legacy_packages="false")), {
        "audio_language": sprache, "audio_quality": "2.0", "classification_id": 307, "content_id": c["id"],
        "content_type": "live_channels", "device_serial": "not implemented", "player": "web:HLS-NONE:NONE",
        "subtitle_language": "MIS", "video_type": "stream"})
    return sauber(daten["data"]["stream_infos"][0]["url"])


def sauber(adresse):
    """Keep what the playout needs (country, optout=1, vendor, the channel's own id such as
    ads.xumo_channelId), drop ads targeting and every device/user/session id."""
    url = urllib.parse.urlsplit(adresse)
    rest = [(k, v) for k, v in urllib.parse.parse_qsl(url.query, keep_blank_values=True)
            if (not k.lower().startswith("ads") or k.lower().endswith("channelid")) and k.lower() not in OHNE]
    return urllib.parse.urlunsplit(url._replace(query=urllib.parse.urlencode(rest)))


def rakuten_liste(alt):
    """Channel list; playout addresses are resolved only for channels not known yet."""
    bekannt = {s["id"]: s for s in alt if s["quelle"] == "Rakuten"}
    sender = []
    for c in _rakuten_seiten():
        kennung = "rakuten." + c["id"]
        url = bekannt.get(kennung, {}).get("url")
        if not url:
            try:
                url = _rakuten_stream(c)
            except Exception as fehler:
                _log("%s ohne Stream (%s)" % (c.get("title"), fehler), xbmc.LOGWARNING)
                continue
        tags = (c.get("labels") or {}).get("tags") or [{}]
        sender.append({
            "id": kennung, "name": c["title"].strip(), "quelle": "Rakuten",
            "gruppe": "Rakuten: " + (tags[0].get("name") or "Weitere"),
            "logo": (c.get("images") or {}).get("artwork", ""), "nummer": c.get("channel_number", 0),
            "url": url, "sendungen": [],
        })
    return sender


def rakuten_epg(start, stop):
    sendungen = {}
    for c in _rakuten_seiten({"epg_starts_at": _iso(start), "epg_ends_at": _iso(stop)}):
        sendungen["rakuten." + c["id"]] = [
            (_zeit(p["starts_at"]), _zeit(p["ends_at"]), p.get("title") or "", p.get("subtitle") or "",
             p.get("description") or "")
            for p in c.get("live_programs") or []]
    return sendungen


# ---------- build ----------

class _KeinSprung(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _ziel(kennung):
    """Where jmp2.uk sends this Samsung channel (without following it)."""
    try:
        urllib.request.build_opener(_KeinSprung).open(SAMSUNG_SPRUNG + kennung, timeout=20)
    except urllib.error.HTTPError as antwort:
        if antwort.code in (301, 302, 303, 307, 308):
            return antwort.headers.get("Location")
    return None


def _erreichbar(adresse):
    try:
        with urllib.request.urlopen(adresse, timeout=15) as antwort:
            return antwort.status == 200
    except Exception:
        return False


def _samsung_daten():
    import gzip
    with urllib.request.urlopen(SAMSUNG_LISTE, timeout=60) as antwort:
        return json.loads(gzip.decompress(antwort.read()).decode("utf-8"))["regions"]["de"]["channels"]


def samsung(daten, adressen, stop):
    """Samsung channels with their programme; adressen = {id: playout} from the weekly resolve."""
    sender = []
    for kennung, c in daten.items():
        url = adressen.get(kennung)
        if not url:
            continue
        zeiten = c.get("programs") or []
        sendungen = []
        for i, (anfang, titel) in enumerate(zeiten):
            ende = zeiten[i + 1][0] if i + 1 < len(zeiten) else anfang + 3600
            if ende > time.time() - 3600 and anfang < stop:
                sendungen.append((anfang, ende, titel, "", ""))
        sender.append({
            "id": "samsung." + kennung, "name": c["name"].strip(), "quelle": "Samsung",
            "gruppe": "Samsung: " + (c.get("group") or "Weitere"), "logo": c.get("logo", ""),
            "nummer": int(c.get("chno") or 0), "url": url, "sendungen": sendungen,
        })
    return sender


def samsung_aufloesen(daten, alt):
    """Weekly: playout address per channel, ads placeholders removed, checked; Pluto-carried ones
    left out (Pluto refuses Kodi)."""
    adressen = {}
    for kennung in daten:
        ziel = alt.get(kennung) or _ziel(kennung)
        if not ziel or "pluto.tv" in ziel:
            continue
        ziel = sauber(ziel)
        if kennung in alt or _erreichbar(ziel):
            adressen[kennung] = ziel
    return adressen


def ohne_doppel(pluto_sender, rakuten_sender, samsung_sender=()):
    vergeben = _free_tv_namen()
    ergebnis = []
    # Pluto first (switched off), then Rakuten (already there), then Samsung's new ones
    for s in list(pluto_sender) + list(rakuten_sender) + list(samsung_sender):
        k = schluessel(s["name"])
        if not k or k in vergeben:
            continue
        vergeben.add(k)
        ergebnis.append(s)
    return ergebnis


def _laden():
    try:
        with open(ZWISCHENSPEICHER, encoding="utf-8") as datei:
            return json.load(datei)
    except (OSError, ValueError):
        return {"stand": 0, "sender": []}


def aktualisieren(liste_neu=False):
    """Channel list weekly (or when asked), programme every call. Returns number of channels."""
    jetzt = int(time.time())
    stunde = jetzt // 3600 * 3600  # Rakuten only accepts whole hours
    start, stop = stunde - 3600, stunde + STUNDEN * 3600
    gespeichert = _laden()
    # Olaf 01.11.: Pluto blocks Kodi (HTTP 403 on Kodi's User-Agent); faking another client is not
    # an option, so Pluto stays out and the channels both offer come from Rakuten
    pluto_sender = pluto(start, stop) if MIT_PLUTO else []
    if liste_neu or jetzt - gespeichert["stand"] > WOCHE or not gespeichert["sender"] \
            or gespeichert.get("format") != STAND:
        gleich = gespeichert.get("format") == STAND
        rakuten_sender = rakuten_liste(gespeichert["sender"] if gleich else [])
        try:
            adressen = samsung_aufloesen(_samsung_daten(), {})
        except Exception as fehler:
            _log("Samsung nicht aufgelöst (%s)" % fehler, xbmc.LOGWARNING)
            adressen = gespeichert.get("samsung", {}) if gleich else {}
        gespeichert = {"stand": jetzt, "format": STAND, "samsung": adressen,
                       "sender": [dict(s, sendungen=[]) for s in rakuten_sender]}
        os.makedirs(ORDNER, exist_ok=True)
        with open(ZWISCHENSPEICHER + ".neu", "w", encoding="utf-8") as datei:
            json.dump(gespeichert, datei, ensure_ascii=False)
        os.replace(ZWISCHENSPEICHER + ".neu", ZWISCHENSPEICHER)
    rakuten_sender = [dict(s) for s in gespeichert["sender"]]
    try:
        programm = rakuten_epg(start, stop)
        for s in rakuten_sender:
            s["sendungen"] = programm.get(s["id"], [])
    except Exception as fehler:
        _log("Rakuten-Programm nicht geladen (%s)" % fehler, xbmc.LOGWARNING)

    try:
        samsung_sender = samsung(_samsung_daten(), gespeichert.get("samsung", {}), stop)
    except Exception as fehler:
        _log("Samsung-Programm nicht geladen (%s)" % fehler, xbmc.LOGWARNING)
        samsung_sender = []

    sender = ohne_doppel(pluto_sender, rakuten_sender, samsung_sender)
    reihe = {"Pluto": 0, "Rakuten": 1, "Samsung": 2}
    sender.sort(key=lambda s: (reihe[s["quelle"]], s["gruppe"], s["name"].lower()))
    schreiben(sender)
    _log("%d Sender (%d Pluto, %d Rakuten, %d Samsung vor Abgleich)"
         % (len(sender), len(pluto_sender), len(rakuten_sender), len(samsung_sender)))
    return len(sender)


def schreiben(sender):
    m3u = ["#EXTM3U"]
    xml = ['<?xml version="1.0" encoding="UTF-8"?>', '<tv generator-info-name="LiMby">']
    for nummer, s in enumerate(sender, ERSTE_NUMMER):
        m3u.append('#EXTINF:-1 tvg-id="%s" tvg-chno="%d" tvg-logo="%s" group-title="%s",%s'
                   % (s["id"], nummer, s["logo"], s["gruppe"], s["name"]))
        # Kodi's own ffmpeg fails on both: Rakuten's segments come through redirect URLs without .ts,
        # Pluto's stitched HLS ("Error creating demuxer"); inputstream.adaptive plays them
        m3u.append("#KODIPROP:inputstream=inputstream.adaptive")
        m3u.append(s["url"])
        xml.append('  <channel id=%s><display-name>%s</display-name></channel>' % (quoteattr(s["id"]), escape(s["name"])))
    for s in sender:
        for anfang, ende, titel, untertitel, inhalt in s["sendungen"]:
            xml.append('  <programme start="%s" stop="%s" channel=%s><title>%s</title>%s<desc>%s</desc></programme>' % (
                _xmltv(anfang), _xmltv(ende), quoteattr(s["id"]), escape(titel),
                "<sub-title>%s</sub-title>" % escape(untertitel) if untertitel and untertitel != titel else "",
                escape(inhalt)))
    xml.append("</tv>")
    os.makedirs(ORDNER, exist_ok=True)
    for pfad, zeilen in ((M3U, m3u), (EPG, xml)):
        with open(pfad + ".neu", "w", encoding="utf-8") as datei:
            datei.write("\n".join(zeilen) + "\n")
        os.replace(pfad + ".neu", pfad)
