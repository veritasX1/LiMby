"""Mediathek-Modul des LiMby-Aufnahmedienstes

Sucht in allen öffentlich-rechtlichen Mediatheken (Senderliste von MediathekView über die offene
Schnittstelle von mediathekviewweb.de) und lädt Sendungen direkt als Film oder Serienfolge in die
Emby-Bibliotheken „Filme“ und „Serien“:
  Filme:  <FILM_ZIEL>/<Titel>/<Titel>.mp4 (+ .nfo, Untertitel)
  Serien: <SERIEN_ZIEL>/<Serie>/Season NN/<Serie> - SxxEyy - <Titel>.mp4 (+ .nfo, tvshow.nfo, Untertitel)
          ohne Folgennummer: Staffel = Sendejahr, Folge = MMTT (sortiert nach Datum)
Die Ziele liegen auf dem Ziellaufwerk – beide Ordner sind schon in Emby eingetragen, Emby wird gezielt benachrichtigt.
Abos: neue Folgen einer Sendung (Thema + Sender) kommen alle 3 Stunden von selbst.
Nur Python-Standardbibliothek + ffmpeg (nur kopieren, keine Umrechnung – schont den Pi).
"""
import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

HEIM = Path(os.environ.get("AUFNAHME_HEIM", Path.home() / "limby-aufnahme"))
FILM_ZIEL = Path(os.environ.get("MEDIATHEK_FILME", "/srv/limby/Filme"))
TV_ZIEL = Path(os.environ.get("MEDIATHEK_TV", "/srv/limby/TV Aufnahmen"))     # Olaf 07.12.: auch nach „TV Aufnahmen“
SERIEN_ZIEL = Path(os.environ.get("MEDIATHEK_SERIEN", "/srv/limby/Serien"))
ARBEIT = Path(os.environ.get("MEDIATHEK_ARBEIT", "/srv/limby/.mediathek-arbeit"))   # gleiche Platte → verschieben ohne Kopie
ZUSTAND = HEIM / "mediathek-zustand.json"
API = "https://mediathekviewweb.de/api/query"
UA = "LiMby-Archiv/1 (privat)"
RESERVE_GB = 20
MAX_BYTES_S = 8_000_000          # ~64 Mbit/s: Emby/LiDio haben Vorrang
SEITE = 50
ABO_TAKT = 3 * 3600
SENDER = ["ARD", "ZDF", "ARTE.DE", "3Sat", "PHOENIX", "ZDFneo", "ZDF-tivi", "KiKA", "BR", "HR", "MDR", "NDR",
          "Radio Bremen TV", "RBB", "SR", "SWR", "WDR", "ARD-alpha", "tagesschau24", "ONE", "Funk.net", "DW",
          "ORF", "SRF"]
VORRANG = {s: i for i, s in enumerate(SENDER)}                # bei Doppelten den deutschen Sender nehmen
FASSUNG = re.compile(r"audiodeskription|\(ad\)|gebärdensprache|\(dgs\)|hörfassung|originalversion|\(ov\)|"
                     r"französische version|version française|klare sprache|trailer|teaser|vorschau|\((?:englisch|english|omu|originalfassung)\)", re.I)
FILM_THEMA = re.compile(r"film|kino|spielfilm|fernsehfilm|herzkino|sonntagskrimi|samstagskrimi|komödie", re.I)

sperre = threading.RLock()
wecker = threading.Event()
cache = {}


def log(text):
    print(time.strftime("%H:%M:%S"), "Mediathek:", text, flush=True)


def _lade():
    try:
        z = json.loads(ZUSTAND.read_text())
    except (OSError, ValueError):
        z = {}
    z.setdefault("auftraege", {})
    z.setdefault("abos", {})
    return z


zustand = _lade()


def speichere():
    tmp = ZUSTAND.with_suffix(".tmp")
    tmp.write_text(json.dumps(zustand, ensure_ascii=False, indent=1))
    os.replace(tmp, ZUSTAND)


def emby_melden(pfad):
    try:
        k = (HEIM / "emby-schluessel").read_text().strip()
        r = urllib.request.Request("http://127.0.0.1:8096/emby/Library/Media/Updated", method="POST",
                                   data=json.dumps({"Updates": [{"Path": str(pfad), "UpdateType": "Created"}]}).encode(),
                                   headers={"X-Emby-Token": k, "Content-Type": "application/json"})
        urllib.request.urlopen(r, timeout=20).read()
    except Exception as e:  # noqa: BLE001
        log(f"Emby-Meldung fehlgeschlagen: {e}")


def _emby(pfad, methode="GET"):
    k = (HEIM / "emby-schluessel").read_text().strip()
    r = urllib.request.Request("http://127.0.0.1:8096/emby" + pfad, method=methode, data=b"" if methode == "POST" else None,
                               headers={"X-Emby-Token": k})
    with urllib.request.urlopen(r, timeout=30) as a:
        b = a.read()
    return json.loads(b) if b else None


def emby_einlesen(wurzeln):
    """Nur den NAS-Ordner „Filme“ bzw. „Serien“ neu einlesen (kein Gesamtscan, siehe 24.11.).
    Media/Updated allein legt neue Serien nicht an – das brauchte am 07.12. den gezielten Ordner-Refresh."""
    try:
        ordner = {s["Path"]: s["Id"] for b in _emby("/Library/SelectableMediaFolders") for s in b.get("SubFolders", [])}
        for w in wurzeln:
            if str(w) in ordner:
                _emby(f"/Items/{ordner[str(w)]}/Refresh?Recursive=true&MetadataRefreshMode=Default&ImageRefreshMode=Default"
                      "&ReplaceAllMetadata=false&ReplaceAllImages=false", "POST")
                log(f"Emby liest {w} ein")
    except Exception as e:  # noqa: BLE001
        log(f"Emby-Einlesen fehlgeschlagen: {e}")


# ---------------------------------------------------------------- Suche
def abfrage(anfragen, seite=0, groesse=SEITE, dauer_min=0):
    d = {"queries": anfragen, "sortBy": "timestamp", "sortOrder": "desc", "future": False,
         "offset": seite * groesse, "size": groesse}
    if dauer_min:
        d["duration_min"] = dauer_min
    r = urllib.request.Request(API, data=json.dumps(d).encode(), headers={"Content-Type": "text/plain", "User-Agent": UA})
    with urllib.request.urlopen(r, timeout=25) as a:
        j = json.loads(a.read())
    if j.get("err"):
        raise RuntimeError(str(j["err"]))
    return j["result"]


def eid(r):
    """Feste Kennung eines Eintrags (Sender + Thema + Titel + Dauer) – überlebt neue Filmlisten."""
    return hashlib.sha1(f'{r["channel"]}|{r["topic"]}|{r["title"]}|{r.get("duration")}'.encode()).hexdigest()[:14]


def _rein(s):
    return re.sub(r"\s+", " ", re.sub(r"[^\w]+", " ", (s or "").lower())).strip()


def einordnen(r):
    """Film oder Serie? Dazu Serienname, Folgentitel, Staffel/Folge. Reine Regeln, nachvollziehbar."""
    thema, titel, dauer = r["topic"] or "", r["title"] or "", r.get("duration") or 0
    serie = re.sub(r"\s*[-–(]?\s*staffel\s*\d+\)?\s*$", "", thema, flags=re.I).strip() or thema
    staffel = folge = None
    m = re.search(r"\(?\bS(\d{1,4})\s*/?\s*E(\d{1,4})\b\)?", titel, re.I)            # (S2026/E06), S01E02
    if m:
        staffel, folge = int(m.group(1)), int(m.group(2))
    else:
        m = re.search(r"staffel\s*(\d+)", thema + " " + titel, re.I)
        staffel = int(m.group(1)) if m else None
        m = (re.search(r"\((\d{1,3})\s*/\s*\d{1,3}\)", titel) or re.search(r"\bfolge\s*(\d{1,4})\b", titel, re.I)
             or re.search(r"\bteil\s*(\d{1,3})\b", titel, re.I))
        folge = int(m.group(1)) if m else None
        if folge and not staffel:
            staffel = 1
    # Folgentitel: Serienname vorn, Nummern und Klammerzusätze weg
    ft = re.sub(r"\(?\bS\d{1,4}\s*/?\s*E\d{1,4}\b\)?", "", titel, flags=re.I)
    ft = re.sub(r"\(\d{1,3}\s*/\s*\d{1,3}\)", "", ft)
    ft = re.sub(r"^\s*folge\s*\d+\s*:\s*", "", ft, flags=re.I)                      # „Folge 1037: …“ (laufende Nummer)
    for v in (serie, thema):
        if ft.lower().startswith(v.lower()) and len(ft) > len(v) + 2:
            ft = ft[len(v):]
    ft = re.sub(r"\s+[-–|]\s+" + re.escape(serie) + r"\b.*$", "", ft, flags=re.I)        # „… - Wintersport 2026/27“
    ft = re.sub(r"^[\s:–\-|]+|[\s:–\-|]+$", "", ft).strip() or titel
    film_thema = bool(FILM_THEMA.search(thema)) and not re.search(r"tatort|polizeiruf|krimi\b", thema, re.I)
    if film_thema and dauer >= 55 * 60 and not (staffel and folge):
        art = "film"
    elif _rein(titel) == _rein(thema) and dauer >= 70 * 60:
        art = "film"                                                                  # Einzelstück in Spielfilmlänge
    else:
        art = "serie"
    filmtitel = re.sub(r"\s*\((film|spielfilm|fernsehfilm)\)\s*$", "", titel, flags=re.I).strip()
    return {"art": art, "serie": serie, "folgentitel": ft, "staffel": staffel, "folge": folge, "filmtitel": filmtitel}


LAENDER = (r"Deutschland|Österreich|Schweiz|Frankreich|USA|Großbritannien|GB|Italien|Spanien|Dänemark|Schweden|Norwegen|"
           r"Finnland|Belgien|Niederlande|Polen|Tschechien|Kanada|Australien|Irland|Island|Japan|Israel|Luxemburg|DDR|BRD|UdSSR")


def produktionsjahr(r):
    """Jahr der Herstellung, nur wenn es ausdrücklich dasteht – das Mediathek-Datum ist oft eine Wiederholung."""
    t, d = r.get("title") or "", r.get("description") or ""
    for m in (re.search(r"\(((?:19|20)\d\d)\)", t),
              re.search(r"(?:" + LAENDER + r")(?:\s*[/,]\s*(?:" + LAENDER + r"))*\s+((?:19|20)\d\d)\b", d),
              re.search(r"\b(?:aus dem Jahr|Produktion|produziert|gedreht)\s+((?:19|20)\d\d)\b", d, re.I),
              re.search(r"\b(?:Spielfilm|Fernsehfilm|Film|Komödie|Drama|Krimi|Western|Thriller)\b[^.]{0,40}?\b(?:von|aus)\s+((?:19|20)\d\d)\b", d)):
        if m and 1920 <= int(m.group(1)) <= dt.date.today().year:
            return int(m.group(1))
    return None


def _status(i):
    a = zustand["auftraege"].get(i)
    return a["status"] if a else ""


def eintrag(r):
    e = einordnen(r)
    return {"id": eid(r), "sender": r["channel"], "thema": r["topic"], "titel": r["title"], "beschreibung": r.get("description") or "",
            "zeit": r.get("timestamp") or 0, "jahr": produktionsjahr(r), "dauer": r.get("duration") or 0, "groesse": r.get("size") or 0,
            "hd": bool(r.get("url_video_hd")), "untertitel": bool(r.get("url_subtitle")), "seite": r.get("url_website") or "",
            "vorschlag": e["art"], "serie": e["serie"], "staffel": e["staffel"], "folge": e["folge"], "status": _status(eid(r)),
            "_roh": r}


def bereinigen(liste, alle_fassungen=False):
    """Hörfassungen/Gebärdensprache/OV ausblenden und Doppelte (gleiche Sendung bei mehreren Sendern) zusammenfassen."""
    aus, gesehen = [], {}
    for r in liste:
        if not alle_fassungen and FASSUNG.search(r["title"] or ""):
            continue
        k = (_rein(re.sub(r"^.*?:\s*", "", r["title"] or "")), round((r.get("duration") or 0) / 120))
        if k in gesehen:
            alt = gesehen[k]
            if VORRANG.get(r["channel"], 99) < VORRANG.get(aus[alt]["channel"], 99):
                aus[alt] = r
            continue
        gesehen[k] = len(aus)
        aus.append(r)
    return aus


def _merken(roh):
    """Gefundene Einträge nur im Speicher halten (für „Auf den Server“), höchstens 3000."""
    with sperre:
        for r in roh:
            cache[eid(r)] = r
        if len(cache) > 3000:
            for k in list(cache)[:-2000]:
                del cache[k]


def suchen(q="", sender="", seite=0, lang=False, alle_fassungen=False):
    anfragen = []
    if q.strip():
        anfragen.append({"fields": ["title", "topic"], "query": q.strip()})
    if sender:
        anfragen.append({"fields": ["channel"], "query": sender})
    if not anfragen:
        anfragen.append({"fields": ["topic"], "query": "filme"})                   # leere Suche: neueste Spielfilme
        lang = True
    res = abfrage(anfragen, seite, dauer_min=55 * 60 if lang else 0)
    roh = bereinigen(res["results"], alle_fassungen)
    _merken(roh)
    return {"treffer": [{k: v for k, v in eintrag(r).items() if k != "_roh"} for r in roh],
            "gesamt": res["queryInfo"]["totalResults"], "mehr": (seite + 1) * SEITE < res["queryInfo"]["totalResults"],
            "stand": res["queryInfo"].get("filmlisteTimestamp")}


sendung_cache = {}


def sendung(thema, sender):
    if KATALOG.exists():
        try:
            return katalog_sendung(thema, sender)
        except sqlite3.Error as e:
            log(f"Katalog: {e}")
    return sendung_netz(thema, sender)


def sendung_netz(thema, sender):
    """Alle verfügbaren Folgen einer Serie bei einem Sender – über alle Staffeln.
    Der ORF führt jede Staffel als eigenes Thema („Soko Donau Staffel 10“), deshalb nach Seriennamen zusammenfassen."""
    serie = einordnen({"topic": thema, "title": "", "duration": 0})["serie"]
    k = (serie.lower(), sender)
    if k in sendung_cache and time.time() - sendung_cache[k][0] < 600:
        roh = sendung_cache[k][1]
    else:
        roh = []
        for s in range(15):                                                             # höchstens 3000 Einträge
            res = abfrage([{"fields": ["topic"], "query": serie}, {"fields": ["channel"], "query": sender}], s, groesse=200)
            roh += [r for r in res["results"] if r["channel"] == sender and einordnen(r)["serie"].lower() == serie.lower()]
            if (s + 1) * 200 >= res["queryInfo"]["totalResults"]:
                break
        roh = bereinigen(roh)
        sendung_cache[k] = (time.time(), roh)
    _merken(roh)
    abo = any(a["sender"] == sender and einordnen({"topic": a["thema"], "title": "", "duration": 0})["serie"].lower() == serie.lower()
              for a in zustand["abos"].values())
    return {"thema": thema, "serie": serie, "sender": sender, "abo": abo,
            "folgen": [{k: v for k, v in eintrag(r).items() if k != "_roh"} for r in roh]}


# ---------------------------------------------------------------- Bild + volle Beschreibung (Olaf 07.12.)
# Die Senderliste kürzt Beschreibungen (endet dann mit „....“) und hat keine Bilder → von der Senderseite holen.
BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
details_cache = {}


def _seite_lesen(url, n=2_000_000):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept-Language": "de"}), timeout=15) as r:
        return r.read(n).decode("utf-8", "replace")


def _meta(d, name):
    for m in re.finditer(r"<meta\b[^>]*>", d):
        t = m.group(0)
        if re.search(r"(?:property|name)=[\"']" + re.escape(name) + r"[\"']", t):
            c = re.search(r"content=[\"']([^\"']*)", t)
            if c:
                return html.unescape(c.group(1)).strip()
    return ""


def details(i):
    """{bild, beschreibung} zu einem Eintrag; Fehler → was die Senderliste hat."""
    if i in details_cache:
        return details_cache[i]
    r = cache.get(i) or (zustand["auftraege"].get(i) or {}).get("roh")
    if not r:
        raise KeyError("unbekannt")
    texte = [re.sub(r"\s*\.{3,}\s*$", " …", r.get("description") or "")]
    bild = ""
    u = r.get("url_website") or ""
    try:
        m = re.search(r"ardmediathek\.de/video/(?:.*/)?([A-Za-z0-9_-]{20,})", u)
        if m:
            j = json.loads(urllib.request.urlopen(urllib.request.Request(
                f"https://api.ardmediathek.de/page-gateway/pages/ard/item/{m.group(1)}?embedded=true",
                headers={"User-Agent": BROWSER_UA}), timeout=15).read())
            w = j["widgets"][0]
            texte.append(w.get("synopsis") or "")
            bild = ((w.get("image") or {}).get("src") or "").replace("{width}", "1280")
        elif u:
            d = _seite_lesen(u)
            texte.append(_meta(d, "og:description"))
            texte.append(_meta(d, "description"))
            for x in re.findall(r'"description"\s*:\s*"((?:[^"\\]|\\.){40,4000})"', d)[:5]:
                try:
                    texte.append(json.loads(f'"{x}"'))
                except ValueError:
                    pass
            bild = _meta(d, "og:image")
    except Exception as e:  # noqa: BLE001
        log(f"Details {u}: {e}")
    texte = [html.unescape(re.sub(r"<[^>]+>", " ", t)).strip() for t in texte if t]
    voll = max(texte, key=lambda t: (not t.endswith("…"), len(t)), default="")
    if texte and texte[0].endswith("…") and len(max(texte, key=len)) > len(voll):
        voll = max(texte, key=len)
    erg = {"bild": bild if bild.startswith("http") else "", "beschreibung": re.sub(r"[ \t]+", " ", voll)}
    details_cache[i] = erg
    if len(details_cache) > 3000:
        for k in list(details_cache)[:1000]:
            del details_cache[k]
    return erg


def video(i):
    """Beste abspielbare Adresse zum sofort Ansehen (Kodi), dazu Untertitel als Adresse."""
    r = cache.get(i) or (zustand["auftraege"].get(i) or {}).get("roh")
    if not r:
        raise KeyError("unbekannt")
    u = next((x for x in (r.get("url_video_hd"), r.get("url_video"), r.get("url_video_low")) if _url_ok(x)), None)
    if not u:
        raise RuntimeError("Video beim Sender nicht mehr abrufbar")
    return {"url": u, "untertitel": r.get("url_subtitle") if (r.get("url_subtitle") or "").endswith(".vtt") else ""}


def details_viele(ids):
    """Für Kodi: volle Texte + Bild für eine ganze Liste auf einmal (8 gleichzeitig, danach aus dem Zwischenspeicher)."""
    from concurrent.futures import ThreadPoolExecutor

    def eins(i):
        try:
            return i, details(i)
        except Exception:  # noqa: BLE001
            return i, {}
    with ThreadPoolExecutor(8) as pool:
        return dict(pool.map(eins, ids[:200]))


def bild_holen(url, n=6_000_000):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": BROWSER_UA}), timeout=20) as r:
        return r.read(n), r.headers.get("Content-Type") or "image/jpeg"


# ---------------------------------------------------------------- Katalog (Olaf 07.12.: Sender als Kacheln, Rubriken)
# Grundlage: filmliste.db, gebaut von filmliste.py (Benutzer-Timer limby-filmliste, alle 6 Stunden).
import sqlite3  # noqa: E402

KATALOG = Path(os.environ.get("MEDIATHEK_KATALOG", "/srv/limby/limby-mediathek/filmliste.db"))
LOGOS = HEIM / "logos"
SENDERNAME = {"ARD": "Das Erste", "ZDF": "ZDF", "ARTE.DE": "arte", "3Sat": "3sat", "PHOENIX": "phoenix", "ZDFneo": "ZDFneo",
              "ZDF-tivi": "ZDFtivi", "KiKA": "KiKA", "BR": "BR", "HR": "hr", "MDR": "MDR", "NDR": "NDR", "Radio Bremen TV": "Radio Bremen",
              "RBB": "rbb", "SR": "SR", "SWR": "SWR", "WDR": "WDR", "ARD-alpha": "ARD alpha", "tagesschau24": "tagesschau24",
              "ONE": "ONE", "Funk.net": "funk", "DW": "DW", "ORF": "ORF", "SRF": "SRF"}
RUBRIKEN = ["Serien", "Filme", "Dokumentationen", "Shows", "Kinder", "Sport", "Nachrichten & Magazine", "Weiteres"]
SEITE_K = 60


def _db():
    return sqlite3.connect(f"file:{KATALOG}?mode=ro", uri=True, timeout=10)


def _roh(z):
    """Zeile aus filme → gleiches Format wie die Such-Schnittstelle (damit eid/einordnen/holen gleich bleiben)."""
    (i, sender, thema, titel, beschr, zeit, dauer, groesse, url, url_hd, url_klein, url_ut, seite) = z
    return {"channel": sender, "topic": thema, "title": titel, "description": beschr, "timestamp": zeit, "duration": dauer,
            "size": groesse, "url_video": url, "url_video_hd": url_hd, "url_video_low": url_klein, "url_subtitle": url_ut,
            "url_website": seite}


def _ausgabe(zeilen):
    roh = [_roh(z) for z in zeilen]
    _merken(roh)
    return [{k: v for k, v in eintrag(r).items() if k != "_roh"} for r in roh]


def katalog_stand():
    try:
        with _db() as db:
            return db.execute("select wert from stand").fetchone()[0]
    except Exception:  # noqa: BLE001
        return 0


def sender_liste():
    with _db() as db:
        n = dict(db.execute("select sender, sum(anzahl) from sendungen group by sender"))   # kleine Tabelle: ms statt 53 s auf dem Pi
    folge = [x for x in zustand.get("senderfolge", []) if x in n] + [x for x in SENDER if x in n and x not in zustand.get("senderfolge", [])]
    return {"stand": katalog_stand(), "sender": [{"id": s, "name": SENDERNAME.get(s, s), "anzahl": n[s], "logo": (LOGOS / f"{s.replace(' ', '_')}.png").exists()}
                                                  for s in folge]}


def senderfolge_setzen(folge):
    """Olaf 07.12.: Sender selbst anordnen – gilt für Webseite und Kodi gleich."""
    with sperre:
        zustand["senderfolge"] = [str(x) for x in folge if str(x) in SENDER]
        speichere()
    return zustand["senderfolge"]


def rubriken(sender):
    with _db() as db:
        r = {k: (a, b) for k, a, b in db.execute("select rubrik, count(*), sum(anzahl) from sendungen where sender=? group by rubrik", (sender,))}
        filme = db.execute("""select count(*) from filme where sender=? and dauer >= 3300
                              and thema in (select thema from sendungen where sender=? and rubrik='Filme')""", (sender, sender)).fetchone()[0]
    aus = []
    for k in RUBRIKEN:
        if k in r:
            aus.append({"rubrik": k, "sendungen": r[k][0], "beitraege": filme if k == "Filme" else r[k][1]})
    return {"sender": sender, "name": SENDERNAME.get(sender, sender), "rubriken": aus}


def sendungen_liste(sender, rubrik, seite=0):
    """Sendungen (Themen) einer Rubrik, neueste zuerst; bei „Filme“ gleich die einzelnen Filme."""
    with _db() as db:
        if rubrik == "Filme":
            zeilen = db.execute("""select * from filme where sender=? and thema in (select thema from sendungen where sender=? and rubrik='Filme')
                                   and dauer >= 3300 and zeit <= ? order by zeit desc limit ? offset ?""",      # IN statt JOIN: 0,2 s → 2 ms
                                (sender, sender, int(time.time()) + 60 * 86400, SEITE_K + 1, seite * SEITE_K)).fetchall()
            folgen = _ausgabe(zeilen[:SEITE_K])
            return {"art": "filme", "filme": bereinigt_liste(folgen), "mehr": len(zeilen) > SEITE_K}
        zeilen = db.execute("""select s.thema, s.anzahl, s.neueste, f.* from sendungen s join filme f on f.id = s.bild_id
                               where s.sender=? and s.rubrik=? order by s.neueste desc nulls last limit ? offset ?""",
                            (sender, rubrik, SEITE_K + 1, seite * SEITE_K)).fetchall()
    _merken([_roh(z[3:]) for z in zeilen])
    return {"art": "sendungen", "mehr": len(zeilen) > SEITE_K,
            "sendungen": [{"thema": z[0], "anzahl": z[1], "neueste": z[2], "bild_id": z[3], "beschreibung": z[7] or ""} for z in zeilen[:SEITE_K]]}


def bereinigt_liste(folgen):
    """Hörfassungen/Gebärdensprache aus einer fertigen Liste nehmen."""
    return [f for f in folgen if not FASSUNG.search(f["titel"] or "")]


def katalog_sendung(thema, sender):
    """Alle Folgen einer Sendung aus dem eigenen Verzeichnis (schnell, alle Staffeln; ORF-Staffelthemen zusammengefasst)."""
    serie = einordnen({"topic": thema, "title": "", "duration": 0})["serie"]
    with _db() as db:
        zeilen = db.execute("select * from filme where sender=? and (thema=? or thema like ?) order by zeit desc",
                            (sender, thema, serie + "%")).fetchall()
    roh = [r for r in (_roh(z) for z in zeilen) if r["topic"] == thema or einordnen(r)["serie"].lower() == serie.lower()]
    roh = bereinigen(roh)
    _merken(roh)
    abo = any(a["sender"] == sender and einordnen({"topic": a["thema"], "title": "", "duration": 0})["serie"].lower() == serie.lower()
              for a in zustand["abos"].values())
    return {"thema": thema, "serie": serie, "sender": sender, "abo": abo,
            "folgen": [{k: v for k, v in eintrag(r).items() if k != "_roh"} for r in roh]}


# ---------------------------------------------------------------- Aufträge
def sauber(s, n=100):
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", s or "").replace("..", ".")
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s[:n].strip() or "Ohne Titel"


def neuer_auftrag(i, art=None, abo=None):
    with sperre:
        r = cache.get(i)
        if not r:
            raise KeyError("Eintrag nicht mehr im Zwischenspeicher – bitte neu suchen")
        if i in zustand["auftraege"] and zustand["auftraege"][i]["status"] not in ("fehlgeschlagen",):
            return False
        e = einordnen(r)
        if art not in ("film", "serie", "aufnahme"):
            art = None
        zustand["auftraege"][i] = {"id": i, "status": "wartet", "art": art or e["art"], "roh": r, "angelegt": time.time(),
                                   "titel": r["title"], "sender": r["channel"], "thema": r["topic"], "abo": abo,
                                   "fortschritt": "", "fehler": ""}
        speichere()
    wecker.set()
    return True


def _ziel(a):
    r, e = a["roh"], einordnen(a["roh"])
    tag = dt.datetime.fromtimestamp(r.get("timestamp") or time.time())
    if a["art"] == "aufnahme":                                                       # wie die TV-Aufnahmen: eigener Ordner
        titel = e["filmtitel"] if _rein(r["topic"]) in _rein(r["title"]) else f'{r["topic"]} – {e["filmtitel"]}'
        name = sauber(f'{titel} ({r["channel"]}, {tag:%Y-%m-%d})', 150)
        return TV_ZIEL / name, name, dict(e, filmtitel=titel), tag
    if a["art"] == "film":
        jahr = produktionsjahr(r)
        name = sauber(e["filmtitel"]) + (f" ({jahr})" if jahr and f"({jahr})" not in e["filmtitel"] else "")
        ordner = FILM_ZIEL / name
        return ordner, name, e, tag
    serie = sauber(e["serie"], 80)
    # ohne Nummer nach Datum: Staffel = Sendejahr (falls unbekannt), Folge = MMTT, z. B. S2026E1206
    st = e["staffel"] if e["staffel"] is not None else tag.year
    fo = e["folge"] if e["folge"] is not None else int(tag.strftime("%m%d"))
    nach_datum = e["staffel"] is None or e["folge"] is None
    ordner = SERIEN_ZIEL / serie / f"Season {st:02d}"
    name = sauber(f"{serie} - S{st:02d}E{fo:02d} - {e['folgentitel']}", 150)
    e = dict(e, staffel=st, folge=fo, nach_datum=nach_datum)
    return ordner, name, e, tag


def _x(tag, wert):
    return f"  <{tag}>{escape(str(wert))}</{tag}>\n" if wert not in (None, "") else ""


def nfo(a, e, tag):
    r = a["roh"]
    jahr = produktionsjahr(r)
    gemeinsam = (_x("year", jahr) + _x("plot", a.get("beschreibung") or r.get("description")) + _x("studio", r["channel"]) + _x("runtime", round((r.get("duration") or 0) / 60))
                 + _x("tag", "Mediathek") + _x("source", r.get("url_website")))
    if a["art"] in ("film", "aufnahme"):
        return ('<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n<movie>\n' + _x("title", e["filmtitel"])
                + gemeinsam + "</movie>\n")                         # kein premiered: Mediathek-Datum ist meist Wiederholung
    return ('<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n<episodedetails>\n' + _x("title", e["folgentitel"])
            + _x("showtitle", e["serie"]) + _x("season", e["staffel"]) + _x("episode", e["folge"])
            + (_x("aired", tag.strftime("%Y-%m-%d")) if e.get("nach_datum") else "") + gemeinsam + "</episodedetails>\n")


HAENGT_S = 180          # Olaf 07.12.: steht ein Download so lange still, wird er abgebrochen und neu angesetzt
VERSUCHE = 4


def _dauer_von(datei):
    """Spieldauer einer (auch unfertigen) mp4/ts-Datei in Sekunden, 0 wenn unlesbar."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(datei)],
                           capture_output=True, text=True, timeout=120)
        return float(r.stdout.strip() or 0)
    except (ValueError, subprocess.SubprocessError):
        return 0.0


def _hls_teil(url, ziel, a, gesamt_s, ab_s):
    """Ein HLS-Abschnitt ab Sekunde ab_s. Wächter: wächst die Datei HAENGT_S lang nicht, wird ffmpeg beendet."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-user_agent", UA, "-rw_timeout", "60000000",
           "-reconnect", "1", "-reconnect_on_network_error", "1", "-reconnect_delay_max", "30"]
    if ab_s > 0:
        cmd += ["-ss", f"{ab_s:.2f}"]
    cmd += ["-i", url, "-map", "0:v?", "-map", "0:a?", "-c", "copy", "-f", "mpegts", "-progress", "pipe:1", str(ziel)]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    stand = {"t": time.time(), "groesse": -1, "haengt": False}

    def waechter():
        while p.poll() is None:
            time.sleep(15)
            g = ziel.stat().st_size if ziel.exists() else 0
            if g != stand["groesse"]:
                stand["groesse"], stand["t"] = g, time.time()
            elif time.time() - stand["t"] > HAENGT_S:
                stand["haengt"] = True
                log(f"{a['titel']}: seit {HAENGT_S} s kein Fortschritt – ffmpeg wird beendet")
                p.kill()
                return
    threading.Thread(target=waechter, daemon=True).start()
    for z in p.stdout:
        if z.startswith("out_time_us=") and gesamt_s:
            try:
                a["fortschritt"] = f"{min(99, (ab_s + int(z.split('=')[1]) / 1e6) / gesamt_s * 100):.0f} %"
            except ValueError:
                pass
    rc = p.wait()
    if stand["haengt"]:
        return False
    if rc != 0:
        raise RuntimeError((p.stderr.read() or "ffmpeg-Fehler").strip()[-200:])
    return True


def _holen(url, ziel, a, gesamt_s):
    """Datei- oder HLS-Video nach ziel (.mp4). mp4: Python mit Wiederaufnahme + Drossel; m3u8: ffmpeg kopiert in Abschnitten.
    Bleibt etwas hängen (Server antwortet nicht mehr), geht es nach HAENGT_S an der erreichten Stelle weiter – höchstens VERSUCHE mal."""
    if ".m3u8" in url:
        teile = sorted(ziel.parent.glob(ziel.name + ".teil*.ts"), key=lambda t: int(t.name.rsplit("teil", 1)[1][:-3]))
        for versuch in range(VERSUCHE):
            ab = sum(_dauer_von(t) for t in teile)                        # auch nach Dienst-Neustart: dort weiter, wo es war
            if gesamt_s and ab >= gesamt_s - 20:
                break
            teil = ziel.parent / f"{ziel.name}.teil{len(teile)}.ts"
            if teile:
                a["fortschritt"] = f"setzt bei {int(ab // 60)} min fort"
                log(f"{a['titel']}: setzt bei {ab:.0f} s fort (Versuch {versuch + 1})")
            fertig = _hls_teil(url, teil, a, gesamt_s, ab)
            teile.append(teil)
            if fertig:
                break
        else:
            raise RuntimeError(f"Sender liefert nicht mehr – {VERSUCHE}× hängen geblieben")
        if len(teile) == 1:
            r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(teile[0]), "-c", "copy",
                                "-bsf:a", "aac_adtstoasc", str(ziel)], capture_output=True, text=True)
        else:
            liste = ziel.parent / f"{ziel.name}.liste.txt"
            liste.write_text("".join(f"file '{t.name}'\n" for t in teile))
            r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(liste),
                                "-c", "copy", "-bsf:a", "aac_adtstoasc", str(ziel)], capture_output=True, text=True)
            liste.unlink(missing_ok=True)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or "ffmpeg-Fehler").strip()[-200:])
        for t in teile:
            t.unlink(missing_ok=True)
        return
    for versuch in range(VERSUCHE):
        try:
            return _datei_holen(url, ziel, a)
        except (OSError, TimeoutError) as e:                              # Abriss/Stillstand: mit Range dort weiter
            if "Platz" in str(e) or versuch == VERSUCHE - 1:
                raise
            log(f"{a['titel']}: {e} – setze fort (Versuch {versuch + 2})")
            time.sleep(20)


def _datei_holen(url, ziel, a):
    hat = ziel.stat().st_size if ziel.exists() else 0
    kopf = {"User-Agent": UA}
    if hat:
        kopf["Range"] = f"bytes={hat}-"
    with urllib.request.urlopen(urllib.request.Request(url, headers=kopf), timeout=60) as rsp:   # 60 s ohne Daten → Abbruch
        if hat and rsp.status != 206:
            hat = 0
        gesamt = hat + int(rsp.headers.get("Content-Length") or 0)
        frei = shutil.disk_usage(ARBEIT).free
        if gesamt and frei - gesamt < RESERVE_GB * 1e9:
            raise RuntimeError("nicht genug Platz auf dem Ziellaufwerk")
        with open(ziel, "ab" if hat else "wb") as f:
            t0, n = time.time(), 0
            while True:
                b = rsp.read(1 << 18)
                if not b:
                    break
                f.write(b)
                n += len(b)
                if gesamt:
                    a["fortschritt"] = f"{(hat + n) / gesamt * 100:.0f} % von {gesamt / 1e9:.1f} GB".replace(".", ",")
                soll = n / MAX_BYTES_S - (time.time() - t0)
                if soll > 0:
                    time.sleep(soll)


def _zeit_ttml(s, tick=10_000_000):
    s = s.strip()
    if s.endswith("t"):
        return int(s[:-1]) / tick
    if s.endswith("ms"):
        return float(s[:-2]) / 1000
    if s.endswith("s"):
        return float(s[:-1])
    teile = s.split(":")
    if len(teile) == 4:                                                               # hh:mm:ss:frames
        teile = teile[:3]
    h, m, sek = teile
    return int(h) * 3600 + int(m) * 60 + float(sek)


def _srt_zeit(t):
    t = max(0, t)
    return f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{int(t % 60):02d},{int(round(t % 1 * 1000)) % 1000:03d}"


def ttml_zu_srt(daten):
    wurzel = ET.fromstring(daten)
    tick = 10_000_000
    for k, v in wurzel.attrib.items():
        if k.endswith("tickRate"):
            tick = int(v)
    stuecke = []
    for p in wurzel.iter():
        if not p.tag.endswith("}p") and p.tag != "p":
            continue
        if "begin" not in p.attrib or "end" not in p.attrib:
            continue
        teile = []

        def lauf(el):
            if el.tag.endswith("br"):
                teile.append("\n")
            if el.text:
                teile.append(el.text)
            for k in el:
                lauf(k)
                if k.tail:
                    teile.append(k.tail)
        lauf(p)
        text = re.sub(r"[ \t]+", " ", "".join(teile)).strip()
        text = "\n".join(z.strip() for z in text.split("\n") if z.strip())
        if text:
            stuecke.append((_zeit_ttml(p.attrib["begin"], tick), _zeit_ttml(p.attrib["end"], tick), text))
    if not stuecke:
        return ""
    versatz = 36000 if stuecke[0][0] >= 36000 else 0                                # ARD-EBU-TT beginnt oft bei 10:00:00
    return "".join(f"{n}\n{_srt_zeit(b - versatz)} --> {_srt_zeit(e - versatz)}\n{t}\n\n" for n, (b, e, t) in enumerate(stuecke, 1))


def untertitel(url, basis):
    """Untertitel neben das Video legen (Emby liest .srt/.vtt); Fehler sind kein Abbruchgrund."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30) as r:
            d = r.read()
        if d.lstrip()[:6] == b"WEBVTT":
            ziel = basis.with_name(basis.name + ".de.vtt")
            ziel.write_bytes(d)
            return ziel
        srt = ttml_zu_srt(d)
        if srt:
            ziel = basis.with_name(basis.name + ".de.srt")
            ziel.write_text(srt, encoding="utf-8")
            return ziel
    except Exception as e:  # noqa: BLE001
        log(f"Untertitel übersprungen: {e}")
    return None


def _url_ok(url):
    if not url or ".m3u8" in url:
        return bool(url)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA}), timeout=20) as r:
            return r.status < 400
    except Exception:  # noqa: BLE001
        return False


def ausfuehren(a):
    r = a["roh"]
    ARBEIT.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(ARBEIT).free < RESERVE_GB * 1e9:
        raise RuntimeError("nicht genug Platz auf dem Ziellaufwerk")
    url = next((u for u in (r.get("url_video_hd"), r.get("url_video"), r.get("url_video_low")) if _url_ok(u)), None)
    if not url:
        raise RuntimeError("Video beim Sender nicht mehr abrufbar (abgelaufen oder nur im Ausland)")
    a["qualitaet"] = "HD" if url == r.get("url_video_hd") else "SD" if url == r.get("url_video") else "niedrig"
    try:
        dt_ = details(a["id"])
        a["beschreibung"], a["bild"] = dt_["beschreibung"], dt_["bild"]
    except Exception:  # noqa: BLE001
        pass
    roh = ARBEIT / f"{a['id']}.roh.mp4"
    _holen(url, roh, a, r.get("duration") or 0)
    ordner, name, e, tag = _ziel(a)
    a["fortschritt"] = "wird abgelegt"
    fertig = ARBEIT / f"{a['id']}.mp4"
    beschreibung = (a.get("beschreibung") or r.get("description") or "")[:900]
    meta = ["-metadata", f"title={e['folgentitel'] if a['art'] == 'serie' else e['filmtitel']}", "-metadata", f"comment={beschreibung}",
            "-metadata", f"description={beschreibung}", "-metadata", f"network={r['channel']}", ] + (["-metadata", f"date={produktionsjahr(r)}"] if produktionsjahr(r) else [])
    if a["art"] == "serie":
        meta += ["-metadata", f"show={e['serie']}"]
        if e["staffel"] < 256 and e["folge"] < 256:                                     # mp4-Felder fassen nur ein Byte
            meta += ["-metadata", f"season_number={e['staffel']}", "-metadata", f"episode_sort={e['folge']}"]
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(roh), "-map", "0", "-c", "copy",
                        "-movflags", "+faststart", *meta, str(fertig)], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[-200:] or "ffmpeg-Fehler")
    roh.unlink(missing_ok=True)
    ordner.mkdir(parents=True, exist_ok=True)
    ziel = ordner / f"{name}.mp4"
    n = 2
    while ziel.exists():
        ziel = ordner / f"{name} ({n}).mp4"
        n += 1
    shutil.move(str(fertig), str(ziel))                                             # TV Aufnahmen liegt auf einer anderen Platte
    ziel.with_suffix(".nfo").write_text(nfo(a, e, tag), encoding="utf-8")
    if a["art"] == "serie":
        tv = ordner.parent / "tvshow.nfo"
        if not tv.exists():
            tv.write_text('<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n<tvshow>\n' + _x("title", e["serie"])
                          + _x("studio", r["channel"]) + "</tvshow>\n", encoding="utf-8")
    if r.get("url_subtitle"):
        untertitel(r["url_subtitle"], ziel.with_suffix(""))
    bilder_ablegen(a, ziel)
    a["datei"] = str(ziel)
    a["groesse_mb"] = round(ziel.stat().st_size / 1e6)
    emby_melden(ordner.parent if a["art"] == "serie" else ordner)
    if a["art"] == "aufnahme":
        emby_melden(ziel)
    log(f"fertig: {ziel}")


def bilder_ablegen(a, ziel):
    """Senderbild als Vorschau; fehlt es, ein Standbild aus dem Video (bei 20 %)."""
    bild = ziel.with_name(ziel.stem + "-thumb.jpg")
    try:
        if a.get("bild"):
            daten, _ = bild_holen(a["bild"])
            if len(daten) > 2000:
                bild.write_bytes(daten)
    except Exception as e:  # noqa: BLE001
        log(f"Bild {a.get('bild')}: {e}")
    if not bild.exists():
        lang = (a["roh"].get("duration") or 600) * 0.2
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", str(int(lang)), "-i", str(ziel),
                        "-frames:v", "1", "-vf", "scale=1280:-2", "-q:v", "3", str(bild)], capture_output=True)
    if not bild.exists():
        return
    if a["art"] in ("film", "aufnahme"):
        for name in ("poster.jpg", "fanart.jpg"):                                    # Fernsehfilme kennt TMDb oft nicht
            if not (ziel.parent / name).exists():
                shutil.copyfile(bild, ziel.parent / name)
        bild.unlink()
    else:
        fan = ziel.parent.parent / "fanart.jpg"
        if not fan.exists():
            shutil.copyfile(bild, fan)


def arbeiter():
    while True:
        wecker.wait(60)
        wecker.clear()
        neu = set()
        while True:
            with sperre:
                offen = sorted((x for x in zustand["auftraege"].values() if x["status"] == "wartet"), key=lambda x: x["angelegt"])
                if not offen:
                    if neu:
                        emby_einlesen(neu)                    # einmal, wenn die Warteschlange leer ist
                    break
                a = offen[0]
                a["status"], a["fortschritt"], a["fehler"] = "läuft", "startet", ""
                speichere()
            try:
                ausfuehren(a)
                a["status"], a["fortschritt"] = "fertig", ""
                neu.add({"film": FILM_ZIEL, "aufnahme": TV_ZIEL}.get(a["art"], SERIEN_ZIEL))
            except Exception as e:  # noqa: BLE001
                a["status"], a["fehler"], a["fortschritt"] = "fehlgeschlagen", str(e)[:200], ""
                log(f"fehlgeschlagen {a['titel']}: {e}")
            a["ende"] = time.time()
            with sperre:
                speichere()


# ---------------------------------------------------------------- Abos
def abo_setzen(thema, sender, an, art="serie"):
    k = hashlib.sha1(f"{sender}|{thema}".encode()).hexdigest()[:10]
    with sperre:
        if an:
            zustand["abos"][k] = {"id": k, "thema": thema, "sender": sender, "art": art, "seit": time.time()}
        else:
            zustand["abos"].pop(k, None)
        speichere()
    if an:
        threading.Thread(target=abos_pruefen, args=(k, True), daemon=True).start()
    return k


def abos_pruefen(nur=None, erstes=False):
    for k, ab in list(zustand["abos"].items()):
        if nur and k != nur:
            continue
        try:
            folgen = sendung(ab["thema"], ab["sender"])["folgen"]
        except Exception as e:  # noqa: BLE001
            log(f"Abo {ab['thema']}: {e}")
            continue
        # beim Abschließen nur die neueste Folge, danach alles, was seit dem Abo erschienen ist
        neu = folgen[:1] if erstes else [f for f in folgen if f["zeit"] >= ab["seit"] - 86400]
        for f in neu:
            if not f["status"]:
                neuer_auftrag(f["id"], ab.get("art"), abo=k)


def abo_waechter():
    time.sleep(120)
    while True:
        abos_pruefen()
        time.sleep(ABO_TAKT)


def auftraege():
    with sperre:
        liste = sorted(zustand["auftraege"].values(), key=lambda a: -a["angelegt"])[:150]
        return [{k: v for k, v in a.items() if k != "roh"} for a in liste]


def entfernen(i):
    with sperre:
        a = zustand["auftraege"].get(i)
        if a and a["status"] in ("wartet", "fehlgeschlagen"):
            del zustand["auftraege"][i]
            speichere()
            return True
    return False


def start():
    HEIM.mkdir(parents=True, exist_ok=True)
    with sperre:
        for a in zustand["auftraege"].values():
            if a["status"] == "läuft":                # nach Neustart: weitermachen (mp4 lädt ab der Abbruchstelle)
                a["status"] = "wartet"
        speichere()
    threading.Thread(target=arbeiter, daemon=True).start()
    threading.Thread(target=abo_waechter, daemon=True).start()
    wecker.set()
