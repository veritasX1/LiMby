#!/usr/bin/env python3
"""LiMby-Aufnahmedienst (Pi)

Nimmt Sender aus LiMby/Kodi in voller Qualität auf (ffmpeg, nur kopieren, keine Umrechnung)
und legt sie mit allen erreichbaren Metadaten in die Emby-Bibliothek „TV Aufnahmen“:
  * Metadaten aus Kodi (Auftrag) + EPG (epgshare01 DE1: Beschreibung, Darsteller/Rollen, Regie,
    Produktion, Musik, Genre, Land, Jahr, Folge, IMDb-Wertung, Bild) + Datenstrom (Auflösung usw.)
  * .nfo im Kodi/Emby-Format, Bild als -thumb/poster, Tags in der .mkv
Nur Python-Standardbibliothek. Zustand: ~/limby-aufnahme/zustand.json

HTTP (Kopf „X-Token“, Token in ~/limby-aufnahme/token):
  GET    /status                  Speicher, laufend, geplant
  GET    /aufnahmen               alle Aufträge
  POST   /aufnahmen               {url, ende, [start, sender, tvg_id, titel, untertitel, beschreibung,
                                   genre, staffel, folge, jahr, bild, darsteller, regie, serie, vorlauf, nachlauf]}
  POST   /aufnahmen/<id>/stopp    laufende Aufnahme jetzt beenden (Aufnahme bleibt)
  DELETE /aufnahmen/<id>          geplante Aufnahme streichen / laufende abbrechen und verwerfen
  GET    /regeln, POST /regeln {titel, tvg_id, url, sender}, DELETE /regeln/<id>   Serienaufnahmen
  /live/plaene …                  Live-Radio-Pläne für LiDio (liveradio.py, Karte 37c2cccc)
"""
import datetime as dt
import gzip
import hmac
import json
import os
import re
import shutil
import signal
import socket
import sys
import subprocess
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hoerbuch  # noqa: E402
import liveradio  # noqa: E402  – Karte 37c2cccc (Claude 10.12.): Live-Radio-Pläne für LiDio
import mediathek  # noqa: E402

HEIM = Path(os.environ.get("AUFNAHME_HEIM", Path.home() / "limby-aufnahme"))
ZIEL = Path(os.environ.get("AUFNAHME_ZIEL", "/srv/limby/TV Aufnahmen"))
ARBEIT = Path(os.environ.get("AUFNAHME_ARBEIT", "/srv/limby/tv-aufnahme-arbeit"))
PORT = int(os.environ.get("AUFNAHME_PORT", "8775"))
EPG_URL = "https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz"
EPG_DATEI = HEIM / "epg" / "de1.xml.gz"
EPG_ALTER = 6 * 3600
MAX_PARALLEL = 3
RESERVE_GB = float(os.environ.get("AUFNAHME_RESERVE_GB", "5"))                         # bleibt immer frei (andere Daten können auf derselben Platte liegen)
GB_PRO_STUNDE = float(os.environ.get("AUFNAHME_GB_PRO_STUNDE", "4"))                      # HD-Sender liefern höchstens ~8 Mbit/s
VORLAUF, NACHLAUF = 120, 300          # Sekunden, wie bei Videorekordern üblich
SERIEN_WORTE = ("serie", "soap", "sitcom", "reihe", "telenovela", "zeichentrick")

sperre = threading.RLock()
prozesse = {}                          # id -> subprocess.Popen
weckruf = threading.Event()


def log(text):
    print(time.strftime("%H:%M:%S"), text, flush=True)


# ---------------------------------------------------------------- Zustand
def lade():
    try:
        return json.loads((HEIM / "zustand.json").read_text())
    except (OSError, ValueError):
        return {"aufnahmen": {}, "regeln": {}}


def speichere(z):
    tmp = HEIM / "zustand.json.tmp"
    tmp.write_text(json.dumps(z, ensure_ascii=False, indent=1))
    os.replace(tmp, HEIM / "zustand.json")


zustand = lade()


def frei_gb():
    try:
        return shutil.disk_usage(ZIEL if ZIEL.exists() else ZIEL.parent).free / 1e9
    except OSError:
        return 0.0


# ---------------------------------------------------------------- EPG
def epg_holen():
    EPG_DATEI.parent.mkdir(parents=True, exist_ok=True)
    try:
        if time.time() - EPG_DATEI.stat().st_mtime < EPG_ALTER:
            return True
    except OSError:
        pass
    try:
        tmp = EPG_DATEI.with_suffix(".tmp")
        with urllib.request.urlopen(urllib.request.Request(EPG_URL, headers={"User-Agent": "LiMby-Aufnahme"}),
                                    timeout=60) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(tmp, EPG_DATEI)
        log("EPG erneuert")
        return True
    except Exception as e:  # noqa: BLE001 – ohne EPG geht es mit Kodis Angaben weiter
        log(f"EPG nicht erreichbar: {e}")
        return EPG_DATEI.exists()


def epg_zeit(s):
    return dt.datetime.strptime(s, "%Y%m%d%H%M%S %z").timestamp()


def epg_eintrag(el):
    """Ein <programme> vollständig in ein dict."""
    def texte(tag):
        return [t.text.strip() for t in el.findall(tag) if t.text and t.text.strip()]
    e = {"start": epg_zeit(el.get("start")), "ende": epg_zeit(el.get("stop")), "kanal": el.get("channel"),
         "titel": (texte("title") or [""])[0], "untertitel": (texte("sub-title") or [""])[0],
         "beschreibung": "\n".join(texte("desc")).replace("\\n", "\n"),
         "genre": texte("category"), "land": texte("country"), "jahr": (texte("date") or [""])[0][:4],
         "bild": next((i.get("src") for i in el.findall("icon") if i.get("src")), ""),
         "darsteller": [], "regie": [], "produktion": [], "musik": [], "drehbuch": [], "moderation": [],
         "wertungen": {}, "altersfreigabe": "", "erstausstrahlung": el.find("premiere") is not None,
         "wiederholung": el.find("previously-shown") is not None, "folge_text": ""}
    cr = el.find("credits")
    if cr is not None:
        for c in cr:
            name = (c.text or "").strip()
            if not name:
                continue
            if c.tag == "actor":
                e["darsteller"].append({"name": name, "rolle": c.get("role", "")})
            else:
                key = {"director": "regie", "producer": "produktion", "composer": "musik",
                       "writer": "drehbuch", "presenter": "moderation", "guest": "moderation"}.get(c.tag)
                if key:
                    e[key].append(name)
    for r in el.findall("rating") + el.findall("star-rating"):
        v = r.findtext("value")
        if v:
            if r.tag == "rating" and (r.get("system") or "").upper() in ("FSK", "MPAA", "PEGI", "VCHIP"):
                e["altersfreigabe"] = v
            else:
                e["wertungen"][r.get("system") or "EPG"] = v
    for n in el.findall("episode-num"):
        if n.text:
            e["folge_text"] = n.text.strip()
    return e


def epg_durchlaufen(passt):
    """Ruft passt(el) für jeden Eintrag; liefert alle Einträge, für die passt True ergibt."""
    if not epg_holen():
        return []
    treffer = []
    try:
        with gzip.open(EPG_DATEI) as f:
            wurzel = None
            for ereignis, el in ET.iterparse(f, events=("start", "end")):
                if wurzel is None:
                    wurzel = el
                if ereignis == "end" and el.tag in ("programme", "channel"):
                    if el.tag == "programme" and passt(el):
                        treffer.append(epg_eintrag(el))
                    wurzel.clear()               # sonst hält der Baum alle 23 000 Einträge im Speicher
    except (OSError, ET.ParseError) as e:
        log(f"EPG unlesbar: {e}")
    return treffer


def norm(s):
    s = re.sub(r"[\u24b6-\u24e9\u2460-\u24ff]", "", s or "")     # Ⓖ Ⓨ … aus Free-TV-Namen
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


_kanaele = {"zeit": 0, "index": {}}


def epg_kanaele():
    """vereinheitlichte Kanal-ID/Anzeigename → EPG-Kanal-ID"""
    try:
        mt = EPG_DATEI.stat().st_mtime
    except OSError:
        epg_holen()
        mt = EPG_DATEI.stat().st_mtime if EPG_DATEI.exists() else 0
    if mt != _kanaele["zeit"]:
        idx = {}
        try:
            with gzip.open(EPG_DATEI) as f:
                for _, el in ET.iterparse(f):
                    if el.tag == "channel":
                        cid = el.get("id")
                        idx.setdefault(norm(cid), cid)
                        idx.setdefault(norm(cid.rsplit(".", 1)[0]), cid)
                        for d in el.findall("display-name"):
                            for teil in [d.text or ""] + (d.text or "").split("/"):
                                idx.setdefault(norm(teil), cid)
                    elif el.tag == "programme":
                        break
        except (OSError, ET.ParseError):
            pass
        _kanaele.update(zeit=mt, index=idx)
    return _kanaele["index"]


def kanal_zu_epg(tvg_id, name):
    idx = epg_kanaele()
    tid = (tvg_id or "").split("@")[0]
    for k in (norm(tid), norm(tid.rsplit(".", 1)[0]) if "." in tid else ""):
        if k and k in idx:
            return idx[k]
    name = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", "", name or "")    # (720p) [Not 24/7] (Germany)
    worte = name.split()
    while worte:                                                   # „NDR Hamburg“ → „NDR“
        k = norm(" ".join(worte))
        if k in idx:
            return idx[k]
        worte.pop()
    return ""


def epg_suchen(a):
    """Passenden EPG-Eintrag zu einem Auftrag (Kanal-ID oder Sendername, Zeitpunkt, Titel)."""
    kanal = kanal_zu_epg(a.get("tvg_id"), a.get("sender"))
    if not kanal:
        return None
    mitte = (a["start"] + a["ende"]) / 2

    def passt(el):
        if el.get("channel") != kanal:
            return False
        try:
            return epg_zeit(el.get("start")) <= mitte <= epg_zeit(el.get("stop"))
        except (TypeError, ValueError):
            return False
    t = epg_durchlaufen(passt)
    if a.get("titel"):
        t = [e for e in t if norm(e["titel"]) == norm(a["titel"])] or t
    return t[0] if t else None


# ---------------------------------------------------------------- Metadaten und Namen
def folge_lesen(text):
    m = re.search(r"S\s*(\d+)\s*E\s*(\d+)", text or "", re.I)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"E\s*(\d+)", text or "", re.I)
    return (None, int(m.group(1))) if m else (None, None)


def zusammenfuehren(a, e):
    """Kodis Angaben haben Vorrang, das EPG füllt alles Fehlende."""
    m = dict(e or {})
    for k, v in a.items():
        if v not in (None, "", [], {}):
            m[k] = v
    for k in ("genre", "land", "regie", "produktion", "musik", "drehbuch", "moderation"):
        if isinstance(m.get(k), str):
            m[k] = [x.strip() for x in re.split(r"[/,]", m[k]) if x.strip()]
    if m.get("darsteller") and isinstance(m["darsteller"][0], str):
        m["darsteller"] = [{"name": n, "rolle": ""} for n in m["darsteller"]]
    if not m.get("staffel") and not m.get("folge"):
        s, f = folge_lesen(m.get("folge_text"))
        m["staffel"], m["folge"] = s, f
    genres = " ".join(m.get("genre") or []).lower()
    if m.get("serie") is None:
        m["serie"] = bool(m.get("folge")) or any(w in genres for w in SERIEN_WORTE)
    m["titel"] = m.get("titel") or m.get("sender") or "Aufnahme"
    return m


def sauber(s, n=90):
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", s or "").strip().strip(".")
    return re.sub(r"\s+", " ", s)[:n].strip() or "Aufnahme"


def ziel_pfad(m):
    """Emby-gerechte Namen: Serien unter Titel/Staffel NN, sonst eigener Ordner je Aufnahme."""
    beginn = dt.datetime.fromtimestamp(m["start"])
    titel = sauber(m["titel"])
    if m["serie"]:
        ordner = ZIEL / titel
        if m.get("staffel") and m.get("folge"):
            ordner = ordner / f"Staffel {int(m['staffel']):02d}"
            name = f"{titel} - S{int(m['staffel']):02d}E{int(m['folge']):02d}"
        else:  # Folgen ohne Staffel (Soaps, Nachrichten-Reihen): nach Sendedatum
            name = f"{titel} - {beginn:%Y-%m-%d}"
            if m.get("folge"):
                name += f" - Folge {m['folge']}"
        if m.get("untertitel"):
            name += f" - {sauber(m['untertitel'], 60)}"
    else:
        jahr = m.get("jahr") or ""
        film = jahr and jahr != str(beginn.year)
        name = f"{titel} ({jahr})" if film else f"{titel} ({sauber(m.get('sender') or '', 30)}, {beginn:%Y-%m-%d %H.%M})"
        ordner = ZIEL / name
    pfad = ordner / f"{name}.mkv"
    i = 2
    while pfad.exists():
        pfad = ordner / f"{name} ({i}).mkv"
        i += 1
    return pfad


def x(tag, wert):
    return f"  <{tag}>{escape(str(wert))}</{tag}>\n" if wert not in (None, "", []) else ""


def nfo_text(m, technik):
    beginn = dt.datetime.fromtimestamp(m["start"])
    wurzel = "episodedetails" if m["serie"] else "movie"
    t = [f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<{wurzel}>\n']
    t.append(x("title", m["untertitel"] if m["serie"] and m.get("untertitel") else m["titel"]))
    if m["serie"]:
        t.append(x("showtitle", m["titel"]))
        t.append(x("season", m.get("staffel")))
        t.append(x("episode", m.get("folge")))
    else:
        t.append(x("originaltitle", m["titel"]))
        t.append(x("tagline", m.get("untertitel")))
    t.append(x("plot", m.get("beschreibung")))
    t.append(x("outline", (m.get("beschreibung") or "").split("\n")[0]))
    t.append(x("year", m.get("jahr")))
    t.append(x("aired", f"{beginn:%Y-%m-%d}"))
    t.append(x("premiered", f"{beginn:%Y-%m-%d}"))
    t.append(x("dateadded", f"{beginn:%Y-%m-%d %H:%M:%S}"))
    t.append(x("runtime", round((technik.get("dauer") or (m["ende"] - m["start"])) / 60)))
    t.append(x("mpaa", m.get("altersfreigabe")))
    for g in m.get("genre") or []:
        t.append(x("genre", g))
    for l in m.get("land") or []:
        t.append(x("country", {"D": "Deutschland", "A": "Österreich", "CH": "Schweiz", "USA": "USA"}.get(l, l)))
    t.append(x("studio", m.get("sender")))
    for r in m.get("regie") or []:
        t.append(x("director", r))
    for r in (m.get("drehbuch") or []) + (m.get("produktion") or []):
        t.append(x("credits", r))
    for system, wert in (m.get("wertungen") or {}).items():
        try:
            float(str(wert).split("/")[0].replace(",", "."))
            t.append(f'  <ratings><rating name="{escape(system.lower())}" max="10"><value>'
                     f'{escape(str(wert).split("/")[0].replace(",", "."))}</value></rating></ratings>\n')
            t.append(x("rating", str(wert).split("/")[0].replace(",", ".")))
            break
        except ValueError:
            pass
    tags = ["TV-Aufnahme", m.get("sender") or ""]
    if m.get("erstausstrahlung"):
        tags.append("Erstausstrahlung")
    if m.get("wiederholung"):
        tags.append("Wiederholung")
    for tg in tags:
        t.append(x("tag", tg))
    for i, d in enumerate(m.get("darsteller") or []):
        t.append(f"  <actor>\n    <name>{escape(d['name'])}</name>\n    <role>{escape(d.get('rolle') or '')}</role>\n"
                 f"    <type>Actor</type>\n    <order>{i}</order>\n  </actor>\n")
    for name, typ in [(n, "Composer") for n in m.get("musik") or []] + \
                     [(n, "Producer") for n in m.get("produktion") or []] + \
                     [(n, "Writer") for n in m.get("drehbuch") or []] + \
                     [(n, "GuestStar") for n in m.get("moderation") or []]:
        t.append(f"  <actor>\n    <name>{escape(name)}</name>\n    <type>{typ}</type>\n  </actor>\n")
    if m.get("bild"):
        t.append(f'  <thumb aspect="thumb">{escape(m["bild"])}</thumb>\n')
    # Aufnahme-Daten, damit nichts verloren geht
    t.append(x("source", "TV"))
    t.append(f"  <!-- LiMby-Aufnahme {escape(m['id'])}: Sender {escape(m.get('sender') or '')}"
             f" ({escape(m.get('tvg_id') or '')}), {beginn:%d.%m.%Y %H:%M}–"
             f"{dt.datetime.fromtimestamp(m['ende']):%H:%M}, Folge-Angabe {escape(m.get('folge_text') or '')} -->\n")
    if technik.get("streams"):
        t.append("  <fileinfo>\n    <streamdetails>\n")
        for s in technik["streams"]:
            if s.get("codec_type") == "video":
                t.append(f"      <video><codec>{escape(s.get('codec_name', ''))}</codec><width>{s.get('width', '')}"
                         f"</width><height>{s.get('height', '')}</height></video>\n")
            elif s.get("codec_type") == "audio":
                t.append(f"      <audio><codec>{escape(s.get('codec_name', ''))}</codec><language>"
                         f"{escape((s.get('tags') or {}).get('language', ''))}</language><channels>"
                         f"{s.get('channels', '')}</channels></audio>\n")
            elif s.get("codec_type") == "subtitle":
                t.append(f"      <subtitle><language>{escape((s.get('tags') or {}).get('language', ''))}"
                         f"</language></subtitle>\n")
        t.append("    </streamdetails>\n  </fileinfo>\n")
    t.append(f"</{wurzel}>\n")
    return "".join(t)


def tvshow_nfo(ordner, m):
    p = ordner / "tvshow.nfo"
    if not p.exists():
        p.write_text('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<tvshow>\n'
                     + x("title", m["titel"]) + "".join(x("genre", g) for g in m.get("genre") or [])
                     + x("studio", m.get("sender")) + "</tvshow>\n", encoding="utf-8")


def bild_laden(url, ziel):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "LiMby-Aufnahme"}),
                                    timeout=20) as r:
            daten = r.read(20_000_000)
        if daten[:3] == b"\xff\xd8\xff" or daten[:8] == b"\x89PNG\r\n\x1a\n":
            ziel.write_bytes(daten)
    except Exception as e:  # noqa: BLE001
        log(f"Bild nicht geladen: {e}")


def bilder_ablegen(url, pfad, serie):
    """EPG-Bilder sind meist Szenenfotos im Querformat: als Vorschaubild + Hintergrund, Hochformat als Plakat."""
    tmp = pfad.parent / ".bild.tmp"
    bild_laden(url, tmp)
    if not tmp.exists():
        return
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(tmp)],
                           capture_output=True, text=True, timeout=20)
        b, h = (int(v) for v in r.stdout.strip().split(",")[:2])
    except (ValueError, subprocess.SubprocessError):
        b, h = 16, 9
    endung = ".png" if tmp.read_bytes()[:4] == b"\x89PNG" else ".jpg"
    if serie:
        namen = [pfad.stem + "-thumb"]
    elif h > b:
        namen = ["poster"]
    else:
        namen = ["fanart", "landscape"]
    for n in namen:
        shutil.copyfile(tmp, pfad.parent / (n + endung))
    tmp.unlink()


# ---------------------------------------------------------------- Aufnehmen
def url_und_kopf(url):
    """Kodi-Schreibweise url|Kopf=Wert&… → ffmpeg-Optionen (Köpfe so, wie die Liste sie vorgibt)."""
    opt = []
    if "|" in url:
        url, rest = url.split("|", 1)
        koepfe = []
        for teil in rest.split("&"):
            if "=" in teil:
                k, v = teil.split("=", 1)
                v = urllib.parse.unquote(v)
                if k.lower() == "user-agent":
                    opt += ["-user_agent", v]
                else:
                    koepfe.append(f"{k}: {v}\r\n")
        if koepfe:
            opt += ["-headers", "".join(koepfe)]
    return url, opt


def beste_variante(url, opt):
    """Bei HLS mit mehreren Qualitäten: Programm mit der höchsten Datenrate."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-rw_timeout", "15000000", *opt, "-show_programs",
                            "-of", "json", url], capture_output=True, text=True, timeout=40)
        progs = json.loads(r.stdout or "{}").get("programs") or []
    except (subprocess.SubprocessError, ValueError):
        progs = []
    if len(progs) < 2:
        return ["-map", "0", "-map", "-0:d"]
    best = max(progs, key=lambda p: int((p.get("tags") or {}).get("variant_bitrate", 0) or 0))
    return ["-map", f"0:p:{best['program_id']}", "-map", "-0:d"]


def tags_fuer_mkv(m):
    t = {"title": m["titel"] + (f" – {m['untertitel']}" if m.get("untertitel") else ""),
         "description": m.get("beschreibung") or "", "genre": ", ".join(m.get("genre") or []),
         "date": dt.datetime.fromtimestamp(m["start"]).strftime("%Y-%m-%d"),
         "network": m.get("sender") or "", "show": m["titel"] if m["serie"] else "",
         "episode_id": m.get("folge_text") or "", "comment": "LiMby-Aufnahme",
         "director": ", ".join(m.get("regie") or []),
         "actor": ", ".join(d["name"] for d in m.get("darsteller") or [])}
    out = []
    for k, v in t.items():
        if v:
            out += ["-metadata", f"{k}={v}"]
    return out


def aufnehmen(aid):
    with sperre:
        a = zustand["aufnahmen"][aid]
        a["status"] = "läuft"
        speichere(zustand)
    arbeit = ARBEIT / aid
    arbeit.mkdir(parents=True, exist_ok=True)
    # Metadaten gleich zu Beginn sammeln (das EPG kann später schon weitergerückt sein)
    if not a.get("meta"):
        e = epg_suchen(a)
        m = zusammenfuehren({k: a.get(k) for k in a if k not in ("status", "teile", "meta")}, e)
        m["epg_gefunden"] = bool(e)
        with sperre:
            a["meta"] = m
            speichere(zustand)
        log(f"{aid}: {m['titel']} – EPG {'gefunden' if e else 'nicht gefunden'}")
    m = a["meta"]
    url, opt = url_und_kopf(a["url"])
    karte = beste_variante(url, opt)
    ende = a["ende"] + a.get("nachlauf", NACHLAUF)
    while time.time() < ende - 5 and zustand["aufnahmen"][aid]["status"] == "läuft":
        teil = arbeit / f"teil{len(a.get('teile', [])) + 1:03d}.mkv"
        with sperre:
            a.setdefault("teile", []).append(teil.name)
            speichere(zustand)
        dauer = max(5, int(ende - time.time()))
        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "warning", "-rw_timeout", "20000000",
               *opt, "-i", url, "-t", str(dauer), *karte, "-c", "copy", "-ignore_unknown",
               *tags_fuer_mkv(m), "-f", "matroska", str(teil)]
        with open(arbeit / "ffmpeg.log", "a") as logf:
            p = subprocess.Popen(cmd, stdout=logf, stderr=logf, stdin=subprocess.DEVNULL)
            prozesse[aid] = p
            p.wait()
        prozesse.pop(aid, None)
        if zustand["aufnahmen"][aid]["status"] != "läuft":
            break
        if time.time() < ende - 5:
            log(f"{aid}: Datenstrom abgerissen (Code {p.returncode}), neuer Versuch")
            time.sleep(5)
    abschliessen(aid)


def abschliessen(aid):
    a = zustand["aufnahmen"][aid]
    arbeit = ARBEIT / aid
    if a["status"] == "verworfen":
        shutil.rmtree(arbeit, ignore_errors=True)
        return
    teile = [arbeit / t for t in a.get("teile", []) if (arbeit / t).exists() and (arbeit / t).stat().st_size > 100_000]
    if not teile:
        with sperre:
            a["status"] = "fehlgeschlagen"
            a["fehler"] = (arbeit / "ffmpeg.log").read_text()[-600:] if (arbeit / "ffmpeg.log").exists() else ""
            speichere(zustand)
        log(f"{aid}: fehlgeschlagen")
        return
    if len(teile) > 1:
        liste = arbeit / "teile.txt"
        liste.write_text("".join(f"file '{t.name}'\n" for t in teile))
        voll = arbeit / "voll.mkv"
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "concat", "-safe", "0",
                            "-i", str(liste), "-map", "0", "-c", "copy", *tags_fuer_mkv(a["meta"]), str(voll)],
                           cwd=arbeit, capture_output=True, timeout=3600)
        datei = voll if r.returncode == 0 and voll.exists() else max(teile, key=lambda t: t.stat().st_size)
    else:
        datei = teile[0]
    technik = {}
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(datei)],
                           capture_output=True, text=True, timeout=60)
        j = json.loads(r.stdout)
        technik = {"streams": j.get("streams", []), "dauer": float(j.get("format", {}).get("duration") or 0)}
    except (subprocess.SubprocessError, ValueError):
        pass
    m = a["meta"]
    m["id"] = aid
    pfad = ziel_pfad(m)
    pfad.parent.mkdir(parents=True, exist_ok=True)
    if m["serie"]:
        tvshow_nfo(ZIEL / sauber(m["titel"]), m)
    if m.get("bild"):
        bilder_ablegen(m["bild"], pfad, m["serie"])
    pfad.with_suffix(".nfo").write_text(nfo_text(m, technik), encoding="utf-8")
    (pfad.parent / (pfad.stem + ".limby.json")).write_text(json.dumps(m, ensure_ascii=False, indent=1))
    os.replace(datei, pfad)                     # gleiche Platte → sofort, Emby sieht nur fertige Dateien
    hoerbuch.emby_melden(pfad.parent)
    shutil.rmtree(arbeit, ignore_errors=True)
    with sperre:
        a["status"] = "fertig" if a["status"] == "läuft" else a["status"].replace("gestoppt", "fertig")
        a["datei"] = str(pfad)
        a["groesse_mb"] = round(pfad.stat().st_size / 1e6)
        speichere(zustand)
    log(f"{aid}: fertig → {pfad}")


# ---------------------------------------------------------------- Planer
def laufende():
    return [k for k, v in zustand["aufnahmen"].items() if v["status"] == "läuft"]


def platzbedarf(a):
    """Platz für diese Aufnahme + alle laufenden + Reserve (GB)."""
    def gb(x):
        return GB_PRO_STUNDE * max(0, x["ende"] + x.get("nachlauf", NACHLAUF) - max(time.time(), x["start"])) / 3600
    return RESERVE_GB + gb(a) + sum(gb(zustand["aufnahmen"][k]) for k in laufende() if k != a["id"])


def konflikt(start, ende, ohne=None):
    n = 0
    for k, v in zustand["aufnahmen"].items():
        if k != ohne and v["status"] in ("geplant", "läuft"):
            if v["start"] - v.get("vorlauf", VORLAUF) < ende and start < v["ende"] + v.get("nachlauf", NACHLAUF):
                n += 1
    return n >= MAX_PARALLEL


def planer():
    letzte_regelrunde = 0
    while True:
        jetzt = time.time()
        with sperre:
            for aid, a in list(zustand["aufnahmen"].items()):
                if a["status"] == "geplant" and a["start"] - a.get("vorlauf", VORLAUF) <= jetzt:
                    if jetzt > a["ende"] + a.get("nachlauf", NACHLAUF):
                        a["status"] = "verpasst"
                        speichere(zustand)
                    elif frei_gb() < platzbedarf(a):
                        if a.get("hinweis") != "kein Platz":
                            a["hinweis"] = "kein Platz"
                            log(f"{aid}: kein Platz ({frei_gb():.1f} GB frei, {platzbedarf(a):.1f} GB nötig)")
                            speichere(zustand)
                        if jetzt > a["ende"]:
                            a["status"] = "kein Platz"
                            speichere(zustand)
                    elif len(laufende()) < MAX_PARALLEL:
                        threading.Thread(target=aufnehmen, args=(aid,), daemon=True).start()
                        a["status"] = "läuft"
            # Aufräumen: Erledigtes nach 30 Tagen aus der Liste (Dateien bleiben); in Emby Gelöschtes sofort
            for aid, a in list(zustand["aufnahmen"].items()):
                if a["status"] == "fertig" and a.get("datei") and not Path(a["datei"]).exists():
                    del zustand["aufnahmen"][aid]
                    speichere(zustand)
                    continue
                if a["status"] in ("fertig", "fehlgeschlagen", "verpasst", "gestrichen", "kein Platz", "verworfen") and jetzt - a["ende"] > 30 * 86400:
                    del zustand["aufnahmen"][aid]
        if zustand["regeln"] and jetzt - letzte_regelrunde > 1800:
            letzte_regelrunde = jetzt
            threading.Thread(target=regeln_anwenden, daemon=True).start()
        weckruf.wait(5)
        weckruf.clear()


def neue_aufnahme(d):
    jetzt = time.time()
    start = float(d.get("start") or jetzt)
    ende = float(d["ende"])
    if not d.get("url") or ende <= max(start, jetzt):
        raise ValueError("url und ende (in der Zukunft) nötig")
    for v in zustand["aufnahmen"].values():
        if v["status"] in ("geplant", "läuft") and v["url"] == d["url"] and abs(v["start"] - start) < 120:
            return v["id"], False
    if konflikt(start, ende):
        raise RuntimeError(f"schon {MAX_PARALLEL} Aufnahmen zu dieser Zeit")
    if frei_gb() < platzbedarf({"id": "", "start": start, "ende": ende, "nachlauf": int(d.get("nachlauf", NACHLAUF))}):
        raise RuntimeError(f"nicht genug Platz ({frei_gb():.0f} GB frei)")
    aid = uuid.uuid4().hex[:10]
    a = {k: d.get(k) for k in ("url", "sender", "tvg_id", "titel", "untertitel", "beschreibung", "genre", "staffel",
                                "folge", "folge_text", "jahr", "bild", "darsteller", "regie", "serie", "regel")}
    a.update(id=aid, start=start, ende=ende, status="geplant", angelegt=jetzt,
             vorlauf=int(d.get("vorlauf", VORLAUF)), nachlauf=int(d.get("nachlauf", NACHLAUF)))
    if start <= jetzt:
        a["vorlauf"] = 0
    with sperre:
        zustand["aufnahmen"][aid] = a
        speichere(zustand)
    weckruf.set()
    return aid, True


def regeln_anwenden():
    """Serienaufnahme: alle kommenden Folgen eines Titels auf einem Sender einplanen."""
    regeln = list(zustand["regeln"].values())
    if not regeln:
        return
    jetzt = time.time()
    schluessel = {(r["tvg_id"], norm(r["titel"])): r for r in regeln if r.get("tvg_id")}

    def passt(el):
        r = schluessel.get((el.get("channel"), norm(el.findtext("title"))))
        return bool(r) and epg_zeit(el.get("start")) > jetzt
    def folge(titel, untertitel, folge_text):
        return norm(titel), norm(untertitel) or norm(folge_text)
    schon = set()
    for a in zustand["aufnahmen"].values():
        if a["status"] in ("geplant", "läuft", "fertig", "gestoppt"):
            m = a.get("meta") or a
            f = folge(m.get("titel"), m.get("untertitel"), m.get("folge_text"))
            if f[1]:
                schon.add(f)
    for e in sorted(epg_durchlaufen(passt), key=lambda e: e["start"]):
        r = schluessel[(e["kanal"], norm(e["titel"]))]
        f = folge(e["titel"], e["untertitel"], e["folge_text"])
        if f[1] and f in schon:            # Wiederholung einer schon geplanten/aufgenommenen Folge
            continue
        schon.add(f)
        try:
            neue_aufnahme({"url": r["url"], "sender": r.get("sender"), "tvg_id": e["kanal"], "titel": e["titel"],
                           "untertitel": e["untertitel"], "folge_text": e["folge_text"],
                           "start": e["start"], "ende": e["ende"], "serie": True, "regel": r["id"]})
        except (ValueError, RuntimeError) as err:
            log(f"Regel {r['id']}: {e['titel']} {dt.datetime.fromtimestamp(e['start']):%d.%m. %H:%M} nicht geplant: {err}")


# ---------------------------------------------------------------- Sender und Programm (für die Webseite)
SENDER_QUELLEN = [  # dieselben Listen wie in LiMby; obere Liste gewinnt bei gleicher tvg-id
    "https://raw.githubusercontent.com/Free-TV/IPTV/master/playlists/playlist_germany.m3u8",
    "http://127.0.0.1:8096/web/webstreams/deu.m3u",
]
_sender = {"zeit": 0, "liste": {}}


def sender_liste():
    if time.time() - _sender["zeit"] < EPG_ALTER and _sender["liste"]:
        return _sender["liste"]
    liste = {}
    for q in SENDER_QUELLEN:
        try:
            with urllib.request.urlopen(urllib.request.Request(q, headers={"User-Agent": "LiMby-Aufnahme"}),
                                        timeout=30) as r:
                text = r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            log(f"Senderliste {q} nicht erreichbar: {e}")
            continue
        info = None
        for zeile in text.splitlines():
            zeile = zeile.strip()
            if zeile.startswith("#EXTINF"):
                attr = dict(re.findall(r'([\w-]+)="([^"]*)"', zeile))
                name = re.sub(r"[\u2460-\u24ff]", "", zeile.rsplit(",", 1)[-1])
                name = re.sub(r"\s*\((\d+p|Germany)\)|\s*\[[^\]]*\]", "", name).strip()
                info = {"tvg_id": attr.get("tvg-id", ""), "logo": attr.get("tvg-logo", ""), "sender": name}
            elif zeile and not zeile.startswith("#") and info:
                eid = kanal_zu_epg(info["tvg_id"], info["sender"])
                if eid and eid not in liste:            # nur Sender mit Programm; obere Liste gewinnt
                    liste[eid] = info | {"tvg_id": eid, "url": zeile}
                info = None
    if liste:
        _sender.update(zeit=time.time(), liste=liste)
    return _sender["liste"]


_programm = {"zeit": 0, "liste": []}


def programm_cache():
    """Programm aller aufnehmbaren Sender, einmal je EPG-Stand ausgelesen (≈ 8 MB statt 2 s je Suche)."""
    epg_holen()
    sender = sender_liste()
    try:
        mt = EPG_DATEI.stat().st_mtime
    except OSError:
        return []
    if mt != _programm["zeit"] or not _programm["liste"]:
        liste = epg_durchlaufen(lambda el: el.get("channel") in sender)
        for e in liste:
            s = sender[e["kanal"]]
            e.update(sender=s["sender"], url=s["url"], logo=s["logo"], tvg_id=e["kanal"],
                     suche=norm(e["titel"]) + "|" + norm(e["untertitel"]))
        liste.sort(key=lambda e: e["start"])
        _programm.update(zeit=mt, liste=liste)
    return _programm["liste"]


def programm_suchen(q="", kanal="", tage=7):
    jetzt = time.time()
    bis = jetzt + tage * 86400
    qn = norm(q)
    t = [e for e in programm_cache() if e["ende"] > jetzt and e["start"] < bis
         and (not kanal or e["kanal"] == kanal) and (not qn or qn in e["suche"])][:300]
    return [{k: (v[:600] if k == "beschreibung" else v[:6] if k == "darsteller" else v)
             for k, v in e.items() if k != "suche"} for e in t]


# ---------------------------------------------------------------- HTTP
TOKEN = ""
SEITE = Path(__file__).with_name("seite.html")


class Dienst(BaseHTTPRequestHandler):
    server_version = "LiMby-Aufnahme/1"

    def log_message(self, *args):
        pass

    def antwort(self, code, daten):
        b = json.dumps(daten, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def keks(self):
        for teil in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = teil.strip().partition("=")
            if k == "limby_aufnahme":
                return v
        return ""

    def erlaubt(self):
        if hmac.compare_digest(self.headers.get("X-Token", "") or self.keks(), TOKEN):
            return True
        self.antwort(401, {"fehler": "Token fehlt"})
        return False

    def seite(self):
        """Webseite: einmal mit ?t=<Token> öffnen, danach merkt sich der Browser den Schlüssel."""
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        mit_link = bool(q.get("t")) and hmac.compare_digest(q["t"][0], TOKEN)
        if mit_link or hmac.compare_digest(self.keks(), TOKEN):
            # Seite gleich ausliefern (keine Weiterleitung: Strict-Cookies gehen nach Links aus anderen Apps verloren)
            b = SEITE.read_bytes().replace(b"<script>", b"<script>history.replaceState(null, '', '/' + location.hash);\n", 1)
        else:
            b = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Aufnahmen</title>"
                 "<body style='font:17px system-ui;padding:40px'>Bitte den Link mit Schlüssel öffnen "
                 "(steht auf dem Server in ~/limby-aufnahme/link.txt).").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        if mit_link:
            self.send_header("Set-Cookie", f"limby_aufnahme={TOKEN}; Max-Age=315360000; Path=/; HttpOnly; SameSite=Lax")
        self.end_headers()
        self.wfile.write(b)

    def koerper(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(min(n, 1_000_000)) or b"{}")

    def datei_senden(self, datei):
        """Audiodatei mit Range-Unterstützung (Spulen im Browser-Player)."""
        groesse = datei.stat().st_size
        anfang, ende = 0, groesse - 1
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                anfang = int(m.group(1))
                ende = int(m.group(2)) if m.group(2) else groesse - 1
            else:
                anfang = groesse - int(m.group(2))
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {anfang}-{ende}/{groesse}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", "audio/mp4" if datei.suffix == ".m4a" else "audio/mpeg")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(ende - anfang + 1))
        self.end_headers()
        with open(datei, "rb") as f:
            f.seek(anfang)
            rest = ende - anfang + 1
            try:
                while rest > 0:
                    b = f.read(min(rest, 1 << 16))
                    if not b:
                        break
                    self.wfile.write(b)
                    rest -= len(b)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_GET(self):
        pfad = urllib.parse.urlsplit(self.path)
        if pfad.path in ("/", "/index.html"):
            return self.seite()
        if not self.erlaubt():
            return
        if pfad.path == "/live/plaene":
            return self.antwort(200, liveradio.liste())
        if pfad.path == "/hb/katalog":
            q = urllib.parse.parse_qs(pfad.query)
            return self.antwort(200, hoerbuch.katalog_suchen((q.get("q") or [""])[0], (q.get("kat") or [""])[0],
                                                             int((q.get("seite") or ["0"])[0]), bool(q.get("neu"))))
        if pfad.path == "/radio/katalog":
            q = urllib.parse.parse_qs(pfad.query)
            return self.antwort(200, hoerbuch.radio_suchen((q.get("q") or [""])[0], (q.get("kat") or [""])[0],
                                                           int((q.get("seite") or ["0"])[0])))
        if pfad.path == "/radio/sendung":
            q = urllib.parse.parse_qs(pfad.query)
            try:
                return self.antwort(200, hoerbuch.radio_folgen((q.get("id") or [""])[0], int((q.get("seite") or ["0"])[0])))
            except Exception as e:  # noqa: BLE001
                return self.antwort(502, {"fehler": f"ARD Sounds nicht erreichbar: {e}"})
        if pfad.path == "/hb/datei":
            q = urllib.parse.parse_qs(pfad.query)
            datei = hoerbuch.lokale_datei((q.get("werk") or [""])[0])
            if not datei:
                return self.antwort(404, {"fehler": "nicht auf dem Server"})
            return self.datei_senden(datei)
        if pfad.path == "/pc/katalog":
            q = urllib.parse.parse_qs(pfad.query)
            return self.antwort(200, hoerbuch.pc_suchen((q.get("q") or [""])[0], (q.get("kat") or [""])[0],
                                                        int((q.get("seite") or ["0"])[0])))
        if pfad.path == "/pc/sendung":
            q = urllib.parse.parse_qs(pfad.query)
            try:
                return self.antwort(200, hoerbuch.pc_folgen((q.get("id") or [""])[0], int((q.get("seite") or ["0"])[0])))
            except Exception as e:  # noqa: BLE001
                return self.antwort(502, {"fehler": f"Feed nicht lesbar: {e}"})
        if pfad.path == "/radio/abos":
            return self.antwort(200, list(hoerbuch.zustand["abos"].values()))
        if pfad.path == "/hb/auftraege":
            return self.antwort(200, sorted(hoerbuch.zustand["auftraege"].values(), key=lambda a: -a["angelegt"])[:200])
        if pfad.path.startswith("/mt/"):
            q = {k: v[0] for k, v in urllib.parse.parse_qs(pfad.query).items()}
            try:
                if pfad.path == "/mt/suche":
                    return self.antwort(200, mediathek.suchen(q.get("q", ""), q.get("sender", ""), int(q.get("seite", "0")),
                                                              q.get("lang") == "1", q.get("alle") == "1"))
                if pfad.path == "/mt/sendung":
                    return self.antwort(200, mediathek.sendung(q.get("thema", ""), q.get("sender", "")))
                if pfad.path == "/mt/sender":
                    return self.antwort(200, mediathek.sender_liste())
                if pfad.path == "/mt/rubriken":
                    return self.antwort(200, mediathek.rubriken(q.get("sender", "")))
                if pfad.path == "/mt/sendungen":
                    return self.antwort(200, mediathek.sendungen_liste(q.get("sender", ""), q.get("rubrik", ""), int(q.get("seite", "0"))))
            except Exception as e:  # noqa: BLE001
                return self.antwort(502, {"fehler": f"Mediathek nicht erreichbar: {e}"})
            if pfad.path == "/mt/video":
                try:
                    return self.antwort(200, mediathek.video(q.get("id", "")))
                except KeyError:
                    return self.antwort(404, {"fehler": "Bitte neu suchen"})
                except RuntimeError as e:
                    return self.antwort(409, {"fehler": str(e)})
            if pfad.path == "/mt/details":
                try:
                    return self.antwort(200, mediathek.details(q.get("id", "")))
                except KeyError:
                    return self.antwort(404, {"fehler": "unbekannt"})
            if pfad.path == "/mt/bild":
                try:
                    url = mediathek.details(q.get("id", ""))["bild"]
                    if not url:
                        return self.antwort(404, {"fehler": "kein Bild"})
                    daten, art = mediathek.bild_holen(url.replace("w=1280", "w=640"))
                except Exception:  # noqa: BLE001
                    return self.antwort(404, {"fehler": "kein Bild"})
                self.send_response(200)
                self.send_header("Content-Type", art)
                self.send_header("Content-Length", str(len(daten)))
                self.send_header("Cache-Control", "private, max-age=604800")
                self.end_headers()
                self.wfile.write(daten)
                return
            if pfad.path == "/mt/logo":
                datei = mediathek.LOGOS / (re.sub(r"[^\w.-]", "_", q.get("sender", "")) + ".png")
                if not datei.exists():
                    return self.antwort(404, {"fehler": "kein Logo"})
                daten = datei.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(daten)))
                self.send_header("Cache-Control", "private, max-age=2592000")
                self.end_headers()
                self.wfile.write(daten)
                return
            if pfad.path == "/mt/auftraege":
                return self.antwort(200, mediathek.auftraege())
            if pfad.path == "/mt/abos":
                return self.antwort(200, list(mediathek.zustand["abos"].values()))
        if pfad.path == "/epg":
            q = urllib.parse.parse_qs(pfad.query)
            return self.antwort(200, programm_suchen((q.get("q") or [""])[0], (q.get("kanal") or [""])[0]))
        if pfad.path == "/sender":
            return self.antwort(200, sorted(sender_liste().values(), key=lambda s: s["sender"].lower()))
        if self.path == "/status":
            self.antwort(200, {"frei_gb": round(frei_gb(), 1), "stunden_frei": round(max(0, frei_gb() - RESERVE_GB) / GB_PRO_STUNDE), "laufend": laufende(),
                               "geplant": [k for k, v in zustand["aufnahmen"].items() if v["status"] == "geplant"],
                               "max_parallel": MAX_PARALLEL, "ziel": str(ZIEL),
                               "mt_frei_gb": round(shutil.disk_usage(mediathek.FILM_ZIEL).free / 1e9, 1) if mediathek.FILM_ZIEL.exists() else 0})
        elif self.path == "/aufnahmen":
            liste = sorted(zustand["aufnahmen"].values(), key=lambda a: a["start"])
            self.antwort(200, [{k: v for k, v in a.items() if k != "meta"} | {"titel": (a.get("meta") or a).get("titel")}
                               for a in liste])
        elif self.path == "/regeln":
            self.antwort(200, list(zustand["regeln"].values()))
        else:
            self.antwort(404, {"fehler": "unbekannt"})

    def do_POST(self):
        if not self.erlaubt():
            return
        try:
            d = self.koerper()
            if self.path == "/live/plaene":
                try:
                    return self.antwort(200, liveradio.anlegen(d))
                except (ValueError, TypeError) as e:
                    return self.antwort(400, {"fehler": str(e)})
            m = re.fullmatch(r"/live/laeufe/([\w-]+)/stopp", self.path)
            if m:
                try:
                    return self.antwort(200, liveradio.stoppen(m.group(1)))
                except KeyError:
                    return self.antwort(404, {"fehler": "läuft nicht"})
            if self.path in ("/radio/aufnehmen", "/pc/aufnehmen"):
                return self.antwort(200, {"neu": hoerbuch.radio_aufnehmen(d.get("ids") or [])})
            if self.path in ("/radio/abo", "/pc/abo"):
                pc = self.path.startswith("/pc")
                hoerbuch.abo_setzen(str(d["id"]), bool(d.get("an")), d.get("titel", ""), d.get("sender", ""), "pc" if pc else "radio")
                folgen = hoerbuch.pc_folgen if pc else hoerbuch.radio_folgen
                if d.get("an"):
                    threading.Thread(target=lambda: hoerbuch.radio_aufnehmen(
                        [f["id"] for f in folgen(str(d["id"]))["folgen"][:1] if not f["status"]]),
                        daemon=True).start()
                return self.antwort(200, {"abo": bool(d.get("an"))})
            if self.path == "/mt/holen":
                ids = d.get("ids") or [d["id"]]
                return self.antwort(200, {"neu": sum(mediathek.neuer_auftrag(i, d.get("art")) for i in ids)})
            if self.path == "/mt/details":
                return self.antwort(200, mediathek.details_viele([str(i) for i in d.get("ids") or []]))
            if self.path == "/mt/senderfolge":
                return self.antwort(200, {"folge": mediathek.senderfolge_setzen(d.get("folge") or [])})
            if self.path == "/mt/abo":
                return self.antwort(200, {"id": mediathek.abo_setzen(d["thema"], d["sender"], bool(d.get("an")), d.get("art") or "serie")})
            if self.path == "/hb/uebertragen":
                aid = hoerbuch.neuer_auftrag(d["id"])
                return self.antwort(200, {"id": aid, "schon_da": aid is None})
            if self.path == "/hb/import":
                pfad = Path(d.get("pfad", "")).resolve()
                if not str(pfad).startswith(str(hoerbuch.ARBEIT.resolve())) or not pfad.is_dir():
                    return self.antwort(400, {"fehler": "nur Ordner im Arbeitsbereich"})
                return self.antwort(200, {"buecher": len(hoerbuch.import_ordner(pfad, d.get("quelle") or "Eigene Dateien"))})
            if self.path == "/hb/katalog/neu":
                threading.Thread(target=hoerbuch.katalog_bauen, daemon=True).start()
                return self.antwort(200, {"baut": True})
            if self.path == "/hb/hochladen":
                return self.antwort(201, {"id": hoerbuch.hochladen_anfangen(d)})
            if re.fullmatch(r"/hb/hochladen/\w+/fertig", self.path):
                return self.antwort(200, {"buecher": len(hoerbuch.hochladen_fertig(self.path.split("/")[3]))})
            if self.path == "/aufnahmen":
                aid, neu = neue_aufnahme(d)
                self.antwort(201 if neu else 200, {"id": aid, "neu": neu})
            elif re.fullmatch(r"/aufnahmen/\w+/stopp", self.path):
                aid = self.path.split("/")[2]
                with sperre:
                    a = zustand["aufnahmen"].get(aid)
                    if not a or a["status"] not in ("läuft", "geplant"):
                        return self.antwort(404, {"fehler": "keine laufende Aufnahme"})
                    if a["status"] == "geplant":
                        a["status"] = "gestrichen"
                    else:
                        a["status"] = "gestoppt"
                    speichere(zustand)
                p = prozesse.get(aid)
                if p:
                    p.send_signal(signal.SIGINT)      # ffmpeg schließt die Datei sauber ab
                self.antwort(200, {"id": aid})
            elif self.path == "/regeln":
                if not (d.get("titel") and d.get("url")):
                    return self.antwort(400, {"fehler": "titel und url nötig"})
                d["tvg_id"] = kanal_zu_epg(d.get("tvg_id"), d.get("sender"))
                if not d["tvg_id"]:
                    return self.antwort(409, {"fehler": "für diesen Sender gibt es kein Programm – Serienaufnahme nicht möglich"})
                rid = uuid.uuid4().hex[:8]
                with sperre:
                    zustand["regeln"][rid] = {"id": rid, "titel": d["titel"], "tvg_id": d["tvg_id"],
                                              "url": d["url"], "sender": d.get("sender"), "angelegt": time.time()}
                    speichere(zustand)
                threading.Thread(target=regeln_anwenden, daemon=True).start()
                self.antwort(201, {"id": rid})
            else:
                self.antwort(404, {"fehler": "unbekannt"})
        except (ValueError, KeyError, TypeError) as e:
            self.antwort(400, {"fehler": str(e)})
        except RuntimeError as e:
            self.antwort(409, {"fehler": str(e)})

    def do_PUT(self):
        """Datei-Upload: PUT /hb/hochladen/<id>?name=<Dateiname>, Inhalt roh im Körper."""
        if not self.erlaubt():
            return
        pfad = urllib.parse.urlsplit(self.path)
        m = re.fullmatch(r"/live/plaene/(\w+)", pfad.path)
        if m:
            try:
                return self.antwort(200, liveradio.aendern(m.group(1), self.koerper()))
            except KeyError:
                return self.antwort(404, {"fehler": "unbekannt"})
            except (ValueError, TypeError) as e:
                return self.antwort(400, {"fehler": str(e)})
        m = re.fullmatch(r"/hb/hochladen/(\w+)", pfad.path)
        laenge = int(self.headers.get("Content-Length") or 0)
        if not m or laenge <= 0 or laenge > 8_000_000_000:
            return self.antwort(400, {"fehler": "ungültiger Upload"})
        if hoerbuch.shutil.disk_usage(hoerbuch.ARBEIT).free < laenge + 5e9:
            return self.antwort(409, {"fehler": "nicht genug Platz"})
        name = (urllib.parse.parse_qs(pfad.query).get("name") or ["datei"])[0]
        try:
            self.antwort(200, {"name": hoerbuch.hochladen_datei(m.group(1), name, self.rfile, laenge)})
        except ValueError as e:
            self.antwort(400, {"fehler": str(e)})

    def do_DELETE(self):
        if not self.erlaubt():
            return
        teile = self.path.strip("/").split("/")
        if len(teile) == 3 and teile[:2] == ["live", "plaene"]:
            try:
                return self.antwort(200, liveradio.loeschen(teile[2]))
            except KeyError:
                return self.antwort(404, {"fehler": "unbekannt"})
        if len(teile) == 3 and teile[:2] == ["mt", "auftraege"]:
            return self.antwort(200, {"id": teile[2]}) if mediathek.entfernen(teile[2]) else self.antwort(409, {"fehler": "läuft schon oder unbekannt"})
        if len(teile) == 3 and teile[:2] == ["hb", "auftraege"]:
            with hoerbuch.sperre:
                a = hoerbuch.zustand["auftraege"].get(teile[2])
                if a and a["status"] in ("wartet", "fehlgeschlagen", "lädt hoch"):
                    del hoerbuch.zustand["auftraege"][teile[2]]
                    hoerbuch.speichere()
                    return self.antwort(200, {"id": teile[2]})
            return self.antwort(409, {"fehler": "läuft schon oder unbekannt"})
        with sperre:
            if len(teile) == 2 and teile[0] == "regeln" and teile[1] in zustand["regeln"]:
                del zustand["regeln"][teile[1]]
                for a in zustand["aufnahmen"].values():
                    if a.get("regel") == teile[1] and a["status"] == "geplant":
                        a["status"] = "gestrichen"
                speichere(zustand)
                return self.antwort(200, {"id": teile[1]})
            a = zustand["aufnahmen"].get(teile[1]) if len(teile) == 2 and teile[0] == "aufnahmen" else None
            if not a:
                return self.antwort(404, {"fehler": "unbekannt"})
            if a["status"] == "geplant":
                a["status"] = "gestrichen"
            elif a["status"] == "läuft":
                a["status"] = "verworfen"
            speichere(zustand)
        p = prozesse.get(teile[1])
        if p:
            p.send_signal(signal.SIGINT)
        self.antwort(200, {"id": teile[1]})


def main():
    global TOKEN
    HEIM.mkdir(parents=True, exist_ok=True)
    ARBEIT.mkdir(parents=True, exist_ok=True)
    ZIEL.mkdir(parents=True, exist_ok=True)
    tokdatei = HEIM / "token"
    if not tokdatei.exists():
        tokdatei.write_text(uuid.uuid4().hex + uuid.uuid4().hex)
        tokdatei.chmod(0o600)
    TOKEN = tokdatei.read_text().strip()
    (HEIM / "link.txt").write_text(f"http://{os.environ.get('AUFNAHME_HOST', socket.gethostname())}:{PORT}/?t={TOKEN}\n")
    (HEIM / "link.txt").chmod(0o600)
    # Nach einem Neustart: Unterbrochenes fortsetzen (neuer Teil) bzw. abschließen
    with sperre:
        for aid, a in zustand["aufnahmen"].items():
            if a["status"] == "läuft":
                a["status"] = "geplant"
            elif a["status"] == "gestoppt":
                threading.Thread(target=abschliessen, args=(aid,), daemon=True).start()
        speichere(zustand)
    threading.Thread(target=planer, daemon=True).start()
    threading.Thread(target=programm_cache, daemon=True).start()
    hoerbuch.start()
    mediathek.start()
    liveradio.start(hoerbuch.emby_melden)
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Dienst)
    log(f"LiMby-Aufnahme bereit auf :{PORT}, Ziel {ZIEL}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
