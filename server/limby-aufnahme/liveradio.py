"""Live-Radio aufnehmen für LiDio (Karte 37c2cccc, R2) – Claude 🟠, 10.12.2026, mit Michelles Vorgaben vom selben Tag.

Pläne: einmalig · täglich · werktags · an gewählten Wochentagen; bis nie / Datum / Anzahl; „behalten: alle / letzte N“.
Läuft der Dienst zur Startzeit nicht, nimmt er eine noch laufende Sendung beim Hochkommen mit (Nachholen).
Aufnahme: der Strom so, wie der Sender ihn schickt (nur Python, kein Umkodieren); die ICY-Titel werden mit ihrer Zeit
notiert und beim Ablegen per ffmpeg -c copy als Kapitel und Tags eingetragen (nur Umverpacken, kein Umrechnen).
Ablage: <PODCASTS>/<Sendung>/<JJJJ-MM-TT> - <Sendung>.<endung> (+ folder.jpg = Senderlogo), Emby nur gezielt.
Last: höchstens MAX_GLEICHZEITIG zugleich (sonst abgelehnt, nicht verdrängt), Speicherdeckel RESERVE_GB bleibt frei.
Zustand: eigene Datei radio-zustand.json (nicht mit Hörbuch/Mediathek gemischt).

HTTP (X-Token wie der übrige Dienst):
  GET    /live/plaene                → {plaene: […], laeufe: […], frei_gb}
  POST   /live/plaene  {sender, url, sendung, start: "HH:MM", dauer: Minuten, tage: [0..6] (leer = einmalig),
                        datum: "JJJJ-MM-TT" (einmalig), bis: {art: nie|datum|anzahl, wert}, behalten: 0|N,
                        logo, codec, hls}   → {plan, ueberschneidungen}
  PUT    /live/plaene/<id>   (Felder wie POST, dazu pausiert: true/false)
  DELETE /live/plaene/<id>   (Plan weg; eine laufende Aufnahme läuft zu Ende)
  POST   /live/laeufe/<id>/stopp     laufende Aufnahme jetzt beenden (Datei bleibt)
"""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

HEIM = Path(os.environ.get("AUFNAHME_HEIM", Path.home() / "limby-aufnahme"))
ZIEL = Path(os.environ.get("PODCAST_ZIEL", "/srv/limby/Podcasts"))
ARBEIT = Path(os.environ.get("LIVERADIO_ARBEIT", "/srv/limby/radio-aufnahme-arbeit"))
ZUSTAND = HEIM / "radio-zustand.json"
MAX_GLEICHZEITIG = int(os.environ.get("LIVERADIO_MAX", "4"))
RESERVE_GB = float(os.environ.get("LIVERADIO_RESERVE_GB", "20"))      # Speicherdeckel: so viel bleibt immer frei
GB_PRO_STUNDE = 0.16                                                 # 320 kbit/s ≈ 0,144 GB/h
PODCASTS_ID = os.environ.get("LIVERADIO_EMBY_ORDNER", "")    # Michelle 10.12.: beim ersten neuen Ordner gezielt
UA = "LiDio-Aufnahme"
VORLAUF = 30                                                         # Sekunden früher anfangen
KINDS = {"audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/aac": "aac", "audio/aacp": "aac", "audio/x-aac": "aac",
         "audio/ogg": "ogg", "application/ogg": "ogg", "audio/opus": "opus", "audio/flac": "flac", "audio/x-flac": "flac",
         "video/mp2t": "ts", "audio/mp4": "m4a"}
ABLAGE = {"mp3": "mp3", "aac": "m4a", "ogg": "ogg", "opus": "opus", "flac": "flac", "m4a": "m4a", "ts": "m4a"}

sperre = threading.RLock()
stopps = {}                     # lauf-id -> threading.Event
weckruf = threading.Event()
melden = None                   # emby_melden(pfad) – vom Dienst gesetzt


def log(text):
    print(time.strftime("%H:%M:%S"), "Live-Radio:", text, flush=True)


def lade():
    try:
        z = json.loads(ZUSTAND.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        z = {}
    z.setdefault("plaene", {}); z.setdefault("laeufe", {})
    return z


zustand = lade()


def speichere():
    tmp = ZUSTAND.with_suffix(".tmp")
    tmp.write_text(json.dumps(zustand, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, ZUSTAND)


def sauber(s, n=80):
    t = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", s or "").strip(" .")
    return re.sub(r"\s+", " ", t)[:n].strip() or "Radio"


def frei_gb():
    try:
        return shutil.disk_usage(ZIEL if ZIEL.exists() else ZIEL.parent).free / 1e9
    except OSError:
        return 0.0


# ---------------------------------------------------------------- Pläne → Termine
def termine(p, ab, bis):
    """Die Beginnzeiten (Unix-Sekunden) eines Plans zwischen ab und bis, mit seiner Grenze (Datum/Anzahl)."""
    hh, mm = (int(x) for x in p["start"].split(":"))
    dauer = int(p["dauer"]) * 60
    tage = p.get("tage") or []
    grenze = p.get("bis") or {"art": "nie"}
    out = []
    if not tage:
        d = dt.date.fromisoformat(p["datum"])
        t = dt.datetime(d.year, d.month, d.day, hh, mm).timestamp()
        return [t] if ab - dauer < t < bis else []
    tag = dt.date.fromtimestamp(ab - dauer) - dt.timedelta(days=1)
    while True:
        t = dt.datetime(tag.year, tag.month, tag.day, hh, mm).timestamp()
        if t >= bis:
            break
        if tag.weekday() in tage and t > ab - dauer:
            if grenze.get("art") == "datum" and tag > dt.date.fromisoformat(grenze["wert"]):
                break
            out.append(t)
        tag += dt.timedelta(days=1)
    if grenze.get("art") == "anzahl":
        rest = max(0, int(grenze["wert"]) - int(p.get("erledigt", 0)))
        out = out[:rest]
    return out


def ueberschneidungen(start, ende, ohne=None):
    """Wie viele andere Aufnahmen in den nächsten 14 Tagen gleichzeitig liefen (wird beim Planen gezeigt)."""
    n = 0
    jetzt = time.time()
    for p in zustand["plaene"].values():
        if p["id"] == ohne or p.get("pausiert"):
            continue
        for t in termine(p, jetzt, jetzt + 14 * 86400):
            if t < ende and start < t + int(p["dauer"]) * 60:
                n += 1
                break
    return n


# ---------------------------------------------------------------- Aufnehmen
def art_von(content_type, url, codec=""):
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct in KINDS:
        return KINDS[ct]
    ext = Path(urllib.parse.urlparse(url).path).suffix.lower().lstrip(".")
    if ext in ("mp3", "aac", "ogg", "opus", "flac", "m4a"):
        return ext
    return {"MP3": "mp3", "AAC": "aac", "AAC+": "aac", "OGG": "ogg", "OPUS": "opus", "FLAC": "flac"}.get((codec or "").upper(), "mp3")


def icy_titel(block):
    m = re.search(rb"StreamTitle='(.*?)';", block, re.S)
    if not m:
        return None
    for enc in ("utf-8", "latin-1"):
        try:
            return m.group(1).decode(enc).strip()
        except UnicodeDecodeError:
            continue
    return None


def oeffnen(url, icy=True):
    kopf = {"User-Agent": UA}
    if icy:
        kopf["Icy-MetaData"] = "1"
    return urllib.request.urlopen(urllib.request.Request(url, headers=kopf), timeout=20)


def aufnehmen(lid):
    """Läuft in einem eigenen Faden, bis zum Ende des Termins oder bis Stopp; Abbrüche werden überbrückt."""
    with sperre:
        l = zustand["laeufe"][lid]
        l["status"] = "läuft"; l["titel"] = l.get("titel") or []; l["luecken"] = l.get("luecken") or []
        speichere()
    stop = stopps.setdefault(lid, threading.Event())
    arbeit = ARBEIT / lid
    arbeit.mkdir(parents=True, exist_ok=True)
    roh = arbeit / "roh"
    art = l.get("art")
    weg = None
    try:
        with open(roh, "ab") as out:
            while not stop.is_set() and time.time() < l["ende"]:
                try:
                    if l.get("hls") or l["url"].split("?")[0].endswith(".m3u8"):
                        art = art or "aac"
                        hls(l, out, stop)
                    else:
                        with oeffnen(l["url"]) as r:
                            art = art or art_von(r.headers.get("Content-Type"), l["url"], l.get("codec"))
                            if weg:
                                l["luecken"].append({"s": int(weg - l["beginn"]), "dauer": round(time.time() - weg, 1)}); weg = None
                            metaint = int(r.headers.get("icy-metaint") or 0)
                            lesen(r, metaint, out, l, stop)
                except OSError as e:
                    l["fehler"] = str(e)[:200]
                if stop.is_set() or time.time() >= l["ende"]:
                    break
                weg = weg or time.time()
                log(f"{lid}: Strom abgerissen, neuer Versuch")
                stop.wait(5)
    finally:
        l["art"] = art
        abschliessen(lid, roh, art or "mp3")


def lesen(r, metaint, out, l, stop):
    while not stop.is_set() and time.time() < l["ende"]:
        left = metaint or 16384
        while left > 0:
            b = r.read(min(left, 16384))
            if not b:
                return
            out.write(b); left -= len(b)
            if not metaint and (stop.is_set() or time.time() >= l["ende"]):
                return
        if metaint:
            n = r.read(1)
            if not n:
                return
            block = r.read(n[0] * 16) if n[0] else b""
            t = icy_titel(block) if block else None
            if t and (not l["titel"] or l["titel"][-1]["t"] != t):
                l["titel"].append({"s": int(time.time() - l["beginn"]), "t": t})


def hls(l, out, stop):
    seen = set()
    url = l["url"]
    while not stop.is_set() and time.time() < l["ende"]:
        with oeffnen(url, icy=False) as r:
            text = r.read().decode("utf-8", "replace")
        zeilen = [z.strip() for z in text.splitlines() if z.strip()]
        if any(z.startswith("#EXT-X-STREAM-INF") for z in zeilen):
            url = urllib.parse.urljoin(url, next(z for z in zeilen if not z.startswith("#"))); continue
        ziel = 6
        for z in zeilen:
            if z.startswith("#EXT-X-TARGETDURATION:"):
                ziel = max(1, int(float(z.split(":", 1)[1])))
        for z in zeilen:
            if z.startswith("#") or z in seen:
                continue
            seen.add(z)
            with oeffnen(urllib.parse.urljoin(url, z), icy=False) as seg:
                out.write(seg.read())
        if "#EXT-X-ENDLIST" in zeilen:
            return
        stop.wait(ziel / 2)


def ffmeta(l, dauer):
    def esc(s):
        return re.sub(r"([=;#\\\n])", r"\\\1", s or "")
    zeilen = [";FFMETADATA1", f"title={esc(l['sendung'])} – {dt.datetime.fromtimestamp(l['beginn']):%d.%m.%Y}",
              f"artist={esc(l['sender'])}", f"album={esc(l['sendung'])}", f"date={dt.datetime.fromtimestamp(l['beginn']):%Y-%m-%d}",
              f"comment={esc('Aufgenommen von LiDio · ' + l['sender'])}"]
    titel = l.get("titel") or []
    for i, t in enumerate(titel):
        ende = titel[i + 1]["s"] if i + 1 < len(titel) else dauer
        if ende > t["s"]:
            zeilen += ["[CHAPTER]", "TIMEBASE=1/1", f"START={t['s']}", f"END={int(ende)}", f"title={esc(t['t'])}"]
    return "\n".join(zeilen) + "\n"


def abschliessen(lid, roh, art):
    l = zustand["laeufe"][lid]
    arbeit = roh.parent
    stopps.pop(lid, None)
    if not roh.exists() or roh.stat().st_size < 50_000:
        with sperre:
            l["status"] = "fehlgeschlagen"; l.setdefault("fehler", "kein Ton angekommen"); speichere()
        shutil.rmtree(arbeit, ignore_errors=True)
        log(f"{lid}: fehlgeschlagen ({l.get('fehler')})")
        return
    ordner = ZIEL / sauber(l["sendung"])
    neu = not ordner.exists()
    ordner.mkdir(parents=True, exist_ok=True)
    endung = ABLAGE.get(art, "mp3")
    name = f"{dt.datetime.fromtimestamp(l['beginn']):%Y-%m-%d} - {sauber(l['sendung'])}"
    ziel = ordner / f"{name}.{endung}"
    i = 2
    while ziel.exists():
        ziel = ordner / f"{name} ({i}).{endung}"; i += 1
    dauer = max(1, int(time.time() - l["beginn"]))
    meta = arbeit / "meta.txt"
    meta.write_text(ffmeta(l, dauer), encoding="utf-8")
    fertig = arbeit / f"fertig.{endung}"
    try:
        r = subprocess.run(["nice", "-n", "15", "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                            *(["-f", art] if art in ("aac", "mp3", "ogg", "flac") else []), "-i", str(roh), "-i", str(meta),
                            "-map", "0:a", "-map_metadata", "1", "-map_chapters", "1", "-c", "copy", str(fertig)],
                           capture_output=True, text=True, timeout=1800)
        ok = r.returncode == 0 and fertig.exists() and fertig.stat().st_size > 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:                      # Umverpacken ging nicht: der Strom bleibt, wie er kam
        ziel = ziel.with_suffix("." + art)
        fertig = roh
    os.replace(fertig, ziel)
    if l.get("logo") and not (ordner / "folder.jpg").exists():
        try:
            with urllib.request.urlopen(urllib.request.Request(l["logo"], headers={"User-Agent": UA}), timeout=20) as r:
                daten = r.read(3_000_000)
            if daten[:3] == b"\xff\xd8\xff" or daten[:8] == b"\x89PNG\r\n\x1a\n":
                (ordner / ("folder.jpg" if daten[:3] == b"\xff\xd8\xff" else "folder.png")).write_bytes(daten)
        except (OSError, ValueError):
            pass
    shutil.rmtree(arbeit, ignore_errors=True)
    with sperre:
        l["status"] = "fertig"; l["datei"] = str(ziel); l["mb"] = round(ziel.stat().st_size / 1e6)
        p = zustand["plaene"].get(l["plan"])
        if p is not None:
            p.setdefault("dateien", []).append(str(ziel))
            behalten = int(p.get("behalten") or 0)
            if behalten > 0:
                while len(p["dateien"]) > behalten:
                    alt = Path(p["dateien"].pop(0))
                    try:
                        alt.unlink()
                        log(f"alte Aufnahme gelöscht (behalten {behalten}): {alt.name}")
                    except OSError:
                        pass
        speichere()
    if melden:
        melden(ziel)
        if neu and PODCASTS_ID:
            try:
                k = (HEIM / "emby-schluessel").read_text().strip()
                urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:8096/emby/Items/{PODCASTS_ID}/Refresh", method="POST",
                                                              data=b"", headers={"X-Emby-Token": k}), timeout=20).read()
            except Exception as e:  # noqa: BLE001
                log(f"Emby-Ordner-Hinweis ging nicht: {e}")
    log(f"{lid}: fertig → {ziel}")


# ---------------------------------------------------------------- Planer
def laufende():
    return [k for k, v in zustand["laeufe"].items() if v["status"] == "läuft"]


def planer():
    while True:
        jetzt = time.time()
        with sperre:
            for p in list(zustand["plaene"].values()):
                if p.get("pausiert"):
                    continue
                dauer = int(p["dauer"]) * 60
                for t in termine(p, jetzt - 60, jetzt + VORLAUF + 1):
                    ende = t + dauer
                    if not (t - VORLAUF <= jetzt < ende - 30):
                        continue
                    lid = f"{p['id']}-{int(t)}"
                    if lid in zustand["laeufe"]:
                        continue
                    l = {"id": lid, "plan": p["id"], "sender": p["sender"], "sendung": p["sendung"], "url": p["url"],
                         "codec": p.get("codec"), "hls": p.get("hls"), "logo": p.get("logo"), "beginn": max(jetzt, t - VORLAUF),
                         "ende": ende, "termin": t, "status": "wartet"}
                    zustand["laeufe"][lid] = l
                    p["erledigt"] = int(p.get("erledigt", 0)) + 1
                    if len(laufende()) >= MAX_GLEICHZEITIG:
                        l["status"] = "abgelehnt"; l["fehler"] = f"schon {MAX_GLEICHZEITIG} Aufnahmen gleichzeitig"
                        log(f"{lid}: abgelehnt – {l['fehler']}")
                    elif frei_gb() - GB_PRO_STUNDE * dauer / 3600 < RESERVE_GB:
                        l["status"] = "abgelehnt"; l["fehler"] = f"Speicherdeckel: nur {frei_gb():.0f} GB frei"
                        log(f"{lid}: abgelehnt – {l['fehler']}")
                    else:
                        if t + 60 < jetzt:
                            log(f"{lid}: nachgeholt (Sendung lief schon seit {int((jetzt - t) / 60)} min)")
                        threading.Thread(target=aufnehmen, args=(lid,), daemon=True).start()
                    speichere()
                # einmalige / gezählte Pläne, die nichts mehr vorhaben, bleiben als „erledigt“ in der Liste
            # Aufräumen: Läufe nach 30 Tagen aus der Liste (Dateien bleiben)
            for lid, l in list(zustand["laeufe"].items()):
                if l["status"] != "läuft" and jetzt - l["ende"] > 30 * 86400:
                    del zustand["laeufe"][lid]
        weckruf.wait(15)
        weckruf.clear()


def plan_aus(d, alt=None):
    p = dict(alt or {})
    for k in ("sender", "url", "sendung", "start", "dauer", "tage", "datum", "bis", "behalten", "logo", "codec", "hls", "pausiert"):
        if k in d:
            p[k] = d[k]
    if not p.get("url") or not p.get("sender"):
        raise ValueError("sender und url nötig")
    if not re.fullmatch(r"\d{1,2}:\d{2}", str(p.get("start", ""))):
        raise ValueError("start als HH:MM")
    if not 1 <= int(p.get("dauer") or 0) <= 24 * 60:
        raise ValueError("dauer 1–1440 Minuten")
    p["tage"] = sorted({int(x) for x in (p.get("tage") or []) if 0 <= int(x) <= 6})
    if not p["tage"]:
        dt.date.fromisoformat(p.get("datum") or "")
    p["sendung"] = (p.get("sendung") or p["sender"]).strip()[:120]
    p["behalten"] = max(0, int(p.get("behalten") or 0))
    p.setdefault("bis", {"art": "nie"})
    return p


def naechster(p):
    jetzt = time.time()
    t = termine(p, jetzt, jetzt + 400 * 86400)
    return t[0] if t else None


def liste():
    with sperre:
        plaene = []
        for p in zustand["plaene"].values():
            q = dict(p); q["naechster"] = naechster(p)
            plaene.append(q)
        laeufe = sorted(zustand["laeufe"].values(), key=lambda l: l["beginn"], reverse=True)[:60]
        return {"plaene": sorted(plaene, key=lambda p: p["naechster"] or 9e12), "laeufe": laeufe, "frei_gb": round(frei_gb(), 1),
                "max": MAX_GLEICHZEITIG}


def anlegen(d):
    p = plan_aus(d)
    p.update(id=uuid.uuid4().hex[:10], angelegt=time.time(), erledigt=0)
    n = naechster(p)
    over = ueberschneidungen(n, n + int(p["dauer"]) * 60) if n else 0
    with sperre:
        zustand["plaene"][p["id"]] = p
        speichere()
    weckruf.set()
    return {"plan": p, "naechster": n, "ueberschneidungen": over}


def aendern(pid, d):
    with sperre:
        alt = zustand["plaene"].get(pid)
        if not alt:
            raise KeyError(pid)
        p = plan_aus(d, alt)
        zustand["plaene"][pid] = p
        speichere()
    weckruf.set()
    return {"plan": p, "naechster": naechster(p)}


def loeschen(pid):
    with sperre:
        if zustand["plaene"].pop(pid, None) is None:
            raise KeyError(pid)
        speichere()
    return {"id": pid}


def stoppen(lid):
    e = stopps.get(lid)
    if not e:
        raise KeyError(lid)
    e.set()
    return {"id": lid}


def start(emby_melden):
    global melden
    melden = emby_melden
    ARBEIT.mkdir(parents=True, exist_ok=True)
    with sperre:
        # Nach einem Neustart: was lief, wird vom Planer neu begonnen (neue Datei für den Rest – Nachholen);
        # das bisher Aufgenommene wird abgelegt.
        for lid, l in list(zustand["laeufe"].items()):
            if l["status"] in ("läuft", "wartet"):
                roh = ARBEIT / lid / "roh"
                # Der Teil bis zum Neustart wird unter eigenem Namen abgelegt; der Planer beginnt den Termin neu (der Rest).
                del zustand["laeufe"][lid]
                p = zustand["plaene"].get(l["plan"])
                if p:
                    p["erledigt"] = max(0, int(p.get("erledigt", 0)) - 1)
                if roh.exists() and roh.stat().st_size >= 50_000:
                    teil = f"{lid}-teil{int(time.time())}"
                    (ARBEIT / lid).rename(ARBEIT / teil)
                    l.update(id=teil, status="wird abgelegt")
                    zustand["laeufe"][teil] = l
                    threading.Thread(target=abschliessen, args=(teil, ARBEIT / teil / "roh", l.get("art") or "mp3"), daemon=True).start()
        speichere()
    threading.Thread(target=planer, daemon=True).start()
    log(f"bereit: {len(zustand['plaene'])} Pläne, Ziel {ZIEL}")
