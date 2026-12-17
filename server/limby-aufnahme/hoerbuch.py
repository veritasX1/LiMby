"""Hörbücher für Emby

Katalog aller frei zugänglichen Hörbücher/Hörspiele, ein Knopf überträgt sie in die Emby-Bibliothek „Hörbücher“:
  * ARD Sounds (früher ARD Audiothek; alle ARD-Sender + Deutschlandfunk): Kategorien Hörspiel, Hörbuch, Für Kinder,
    Retro. Mehrteiler „(1/4)“ werden zu einem Werk zusammengefasst, Lesungsreihen ganz.
    Mitwirkende aus der ARD-Hörspieldatenbank (hoerspiele.dra.de), sonst aus dem Beschreibungstext.
  * archive.org: LibriVox (gemeinfrei, Deutsch) und deutsche Audio-Einträge mit freier Lizenz (CC/Public Domain).
    Uploads ohne Lizenzangabe bleiben bewusst draußen (Rechte unklar).
  * Eigene Dateien hochladen.
Ablage: <ZIEL>/<Autor>/<Titel>/NN - <Teil>.mp3 + folder.jpg + desc.txt/reader.txt, Tags in jeder Datei.
"""
import datetime as dt
import difflib
import html
import json
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

HEIM = Path(os.environ.get("AUFNAHME_HEIM", Path.home() / "limby-aufnahme"))
ZIEL = Path(os.environ.get("HOERBUCH_ZIEL", "/srv/limby/Hörbücher"))
ARBEIT = Path(os.environ.get("HOERBUCH_ARBEIT", "/srv/limby/hoerbuch-arbeit"))
KATALOG = HEIM / "hoerbuch-katalog.json"
ZUSTAND = HEIM / "hoerbuch-zustand.json"
ARD_API = "https://api.ardaudiothek.de/graphql"
ARD_KATEGORIEN = {"42914712": "Hörspiel", "42914713": "Hörbuch", "42914714": "Für Kinder", "74928578": "Retro"}
UA = "LiMby-Hoerbuch/1 (privat)"
KATALOG_ALTER = 20 * 3600

sperre = threading.RLock()
katalog = {"stand": 0, "werke": [], "baut": False, "fehler": ""}
auftraege_wecker = threading.Event()


def emby_melden(pfad):
    """Emby gezielt über eine neue Datei/einen neuen Ordner informieren (kein Gesamtscan – siehe 24.11.)."""
    try:
        k = (HEIM / "emby-schluessel").read_text().strip()
        r = urllib.request.Request("http://127.0.0.1:8096/emby/Library/Media/Updated", method="POST",
                                   data=json.dumps({"Updates": [{"Path": str(pfad), "UpdateType": "Created"}]}).encode(),
                                   headers={"X-Emby-Token": k, "Content-Type": "application/json"})
        urllib.request.urlopen(r, timeout=20).read()
    except Exception as e:  # noqa: BLE001
        print("Emby-Meldung fehlgeschlagen:", e, flush=True)


def log(text):
    print(time.strftime("%H:%M:%S"), "Hörbuch:", text, flush=True)


def holen(url, daten=None, zeit=40, roh=False):
    kopf = {"User-Agent": UA}
    if daten is not None:
        kopf["Content-Type"] = "application/json"
        daten = json.dumps(daten).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=daten, headers=kopf), timeout=zeit) as r:
        b = r.read()
    return b if roh else json.loads(b)


def ard(query, **var):
    j = holen(ARD_API, {"query": query, "variables": var})
    if j.get("errors") and not j.get("data"):
        raise RuntimeError(j["errors"][0].get("message"))
    return j["data"]


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


WERBUNG = re.compile(r"(?im)^\s*(?:Podcast-Tipp|Hallo,? liebe|Link nicht klickbar|Mehr Informationen zu|Weitere Infos|"
                     r"Hört (?:auch|euch)|Abonnier|Folgt uns|Mehr Hörspiele|Alle Folgen|Ihr findet uns|Feedback an|"
                     r"Schreibt uns|Ihr wollt mehr)")


def text(h):
    h = re.sub(r"(?i)<br\s*/?>|</p>|</li>", "\n", h or "")
    h = html.unescape(re.sub(r"<[^>]+>", "", h)).replace("\r", "")
    m = WERBUNG.search(h)                 # Eigenwerbung/Umfragen am Ende gehören nicht ins Hörbuch
    if m and m.start() > 80:
        h = h[:m.start()]
    return re.sub(r"\n{3,}", "\n\n", h).strip()


def bild(url, breite=1000):
    return (url or "").replace("{width}", str(breite))


# ---------------------------------------------------------------- Zustand (Aufträge, schon übertragen)
def lade_zustand():
    try:
        return json.loads(ZUSTAND.read_text())
    except (OSError, ValueError):
        return {"auftraege": {}, "fertig": {}}


zustand = lade_zustand()


def speichere():
    tmp = ZUSTAND.with_suffix(".tmp")
    tmp.write_text(json.dumps(zustand, ensure_ascii=False, indent=1))
    os.replace(tmp, ZUSTAND)


# ---------------------------------------------------------------- ARD Sounds
TEIL = re.compile(r"\s*[\(\[]\s*(?:Teil\s*)?(\d{1,3})\s*/\s*(\d{1,3})\s*[\)\]]")
SET_FELDER = "id title synopsis image { url url1X1 } publicationService { title }"
ITEM_FELDER = ("id title duration publishDate endDate episodeNumber synopsis description "
               "image { url url1X1 } audios { downloadUrl url }")


def ard_werke_einer_sendung(s, kategorie):
    """Teilt eine Sendung (programSet) in Werke: Mehrteiler, ganze Lesungsreihen oder Einzelfolgen."""
    d = ard("query($id: ID!) { programSet(id: $id) { items(first: 400, orderBy: PUBLISH_DATE_DESC, "
            "filter: {isPublished: {equalTo: true}}) { nodes { " + ITEM_FELDER + " } } } }", id=s["id"])
    items = [i for i in (d["programSet"] or {}).get("items", {}).get("nodes", []) if i.get("audios")]
    if not items:
        return []
    sender = (s.get("publicationService") or {}).get("title", "")
    gruppen, einzeln = {}, []
    for i in items:
        m = TEIL.search(i["title"])
        if m:
            basis = i["title"][:m.start()].strip(" –-:")
            gruppen.setdefault((norm(basis), m.group(2)), {"basis": basis, "teile": []})["teile"].append(
                (int(m.group(1)), i))
        else:
            einzeln.append(i)
    reihe = (kategorie == "Hörbuch" and not gruppen and 1 < len(einzeln) <= 80
             and any(w in s["title"].lower() for w in ("|", "gelesen", "lesung", "roman", "hörbuch", ":", "–")))
    werke = []

    einzeln = [i for i in einzeln if (i.get("duration") or 0) >= 300 and "trailer" not in i["title"].lower()]

    def werk(wid, titel, teile, beschr, img):
        titel = re.sub(r"[„“”\"‚‘’]", "", titel).strip()
        dauer = sum(t.get("duration") or 0 for t in teile)
        bis = min((t.get("endDate") or "9999") for t in teile)
        return {"id": wid, "quelle": "ARD Sounds", "anbieter": sender, "sendung": s["title"], "kategorie": kategorie,
                "titel": titel, "beschreibung": text(beschr)[:400], "cover": bild(img, 600),
                "teile": len(teile), "dauer": dauer, "verfuegbar_bis": "" if bis.startswith("9999") else bis[:10],
                "datum": max((t.get("publishDate") or "") for t in teile)[:10]}
    if reihe:
        teile = sorted(einzeln, key=lambda i: (i.get("episodeNumber") or 0, i.get("publishDate") or ""))
        img = (s.get("image") or {}).get("url1X1") or (s.get("image") or {}).get("url")
        werke.append(werk(f"ard:set:{s['id']}", s["title"], teile, s.get("synopsis"), img))
    else:
        for i in einzeln:
            img = (i.get("image") or {}).get("url1X1") or (i.get("image") or {}).get("url")
            werke.append(werk(f"ard:item:{i['id']}", i["title"], [i], i.get("synopsis") or i.get("description"), img))
    for (k, n), g in gruppen.items():
        teile = [i for _, i in sorted(g["teile"], key=lambda t: t[0])]
        erstes = teile[0]
        img = (erstes.get("image") or {}).get("url1X1") or (erstes.get("image") or {}).get("url")
        w = werk("ard:mehr:" + ",".join(i["id"] for i in teile), g["basis"], teile,
                 erstes.get("synopsis") or erstes.get("description"), img)
        w["vollstaendig"] = len(teile) == int(n)
        w["teile_soll"] = int(n)
        werke.append(w)
    return werke


def ard_katalog():
    werke = []
    for kid, kname in ARD_KATEGORIEN.items():
        try:
            d = ard("query($id: ID!) { editorialCategory(id: $id) { programSets(first: 1000) { nodes { "
                    + SET_FELDER + " numberOfElements } } } }", id=kid)
        except Exception as e:  # noqa: BLE001
            log(f"ARD-Kategorie {kname}: {e}")
            continue
        sets = [s for s in d["editorialCategory"]["programSets"]["nodes"] if (s.get("numberOfElements") or 0) > 0]
        log(f"ARD {kname}: {len(sets)} Sendungen")
        for s in sets:
            try:
                werke += ard_werke_einer_sendung(s, kname)
            except Exception as e:  # noqa: BLE001
                log(f"ARD-Sendung {s['title']}: {e}")
            time.sleep(0.2)                       # freundlich zur ARD, Pi-Last klein
    return werke


# ---------------------------------------------------------------- archive.org
IA_SUCHE = "https://archive.org/advancedsearch.php"
IA_ABFRAGEN = {
    "LibriVox (gemeinfrei)": "collection:librivoxaudio AND language:(ger OR German OR deu)",
    "Frei lizenziert": "mediatype:audio AND language:(ger OR German OR deu) AND -collection:librivoxaudio AND "
                       "(subject:(Hörbuch OR Hörspiel OR Audiobook OR Lesung OR audiobook OR Märchen) OR "
                       "collection:(audio_bookspoetry OR oldtimeradio)) AND licenseurl:(*creativecommons* OR *publicdomain*)",
}


def ia_katalog():
    werke = []
    for name, q in IA_ABFRAGEN.items():
        seite = 1
        while True:
            par = urllib.parse.urlencode([("q", q), ("rows", "500"), ("page", str(seite)), ("output", "json")] +
                                         [("fl[]", f) for f in ("identifier", "title", "creator", "description",
                                                               "date", "licenseurl", "runtime")])
            try:
                r = holen(f"{IA_SUCHE}?{par}", zeit=60)["response"]
            except Exception as e:  # noqa: BLE001
                log(f"archive.org {name}: {e}")
                break
            for d in r["docs"]:
                autor = d.get("creator")
                autor = ", ".join(autor) if isinstance(autor, list) else (autor or "")
                if re.search(r"(?i)\bAI[- ]generated|KI[- ]generiert|text-to-speech|\bTTS\b", autor + " " + str(d.get("title"))):
                    continue                     # Maschinenstimmen sind keine Hörbücher
                beschr = d.get("description")
                beschr = " ".join(beschr) if isinstance(beschr, list) else (beschr or "")
                werke.append({"id": f"ia:{d['identifier']}", "quelle": "archive.org", "anbieter": name,
                              "kategorie": "LibriVox" if "LibriVox" in name else "Frei lizenziert",
                              "titel": d.get("title") or d["identifier"], "autor": autor,
                              "beschreibung": text(beschr)[:400],
                              "cover": f"https://archive.org/services/img/{d['identifier']}",
                              "teile": 0, "dauer": 0, "lizenz": d.get("licenseurl") or "gemeinfrei (LibriVox)",
                              "datum": str(d.get("date") or "")[:10], "verfuegbar_bis": ""})
            if seite * 500 >= r["numFound"]:
                break
            seite += 1
    return werke


# ---------------------------------------------------------------- Katalog
def katalog_bauen():
    with sperre:
        if katalog["baut"]:
            return
        katalog["baut"] = True
    t = time.time()
    try:
        werke = ard_katalog() + ia_katalog()
        for w in werke:
            w["suche"] = norm(" ".join([w["titel"], w.get("autor", ""), w.get("sendung", ""), w.get("anbieter", ""),
                                        w.get("beschreibung", "")[:200]]))
        tmp = KATALOG.with_suffix(".tmp")
        tmp.write_text(json.dumps({"stand": time.time(), "werke": werke}, ensure_ascii=False))
        os.replace(tmp, KATALOG)
        with sperre:
            katalog.update(stand=time.time(), werke=werke, fehler="")
        log(f"Katalog fertig: {len(werke)} Werke in {time.time() - t:.0f} s")
    except Exception as e:  # noqa: BLE001
        katalog["fehler"] = str(e)
        log(f"Katalog-Fehler: {e}")
    finally:
        katalog["baut"] = False


def katalog_laden():
    try:
        d = json.loads(KATALOG.read_text())
        katalog.update(stand=d["stand"], werke=d["werke"])
    except (OSError, ValueError):
        pass


def katalog_waechter():
    katalog_laden()
    while True:
        if time.time() - katalog["stand"] > KATALOG_ALTER:
            katalog_bauen()
        if time.time() - radio["stand"] > KATALOG_ALTER:
            radio_katalog_bauen()
        time.sleep(600)


def katalog_suchen(q="", kat="", seite=0, nur_neu=False):
    qn = [norm(w) for w in (q or "").split() if norm(w)]
    w = [x for x in katalog["werke"] if (not kat or x["kategorie"] == kat) and all(t in x["suche"] for t in qn)]
    if nur_neu:
        w = [x for x in w if x["id"] not in zustand["fertig"]]
    w.sort(key=lambda x: x.get("datum") or "", reverse=True)
    raus = []
    for x in w[seite * 60:(seite + 1) * 60]:
        y = {k: v for k, v in x.items() if k != "suche"}
        y["status"] = "da" if x["id"] in zustand["fertig"] else next(
            (a["status"] for a in zustand["auftraege"].values() if a["werk"] == x["id"] and a["status"] != "fertig"), "")
        raus.append(y)
    kats = {}
    for x in katalog["werke"]:
        kats[x["kategorie"]] = kats.get(x["kategorie"], 0) + 1
    return {"treffer": len(w), "werke": raus, "kategorien": kats, "stand": katalog["stand"], "baut": katalog["baut"]}


# ---------------------------------------------------------------- Mitwirkende
def dra_lesen(url):
    """ARD-Hörspieldatenbank: Autor, Regie, Vorlage, Bearbeitung, Sprecher mit Rollen, Produktion."""
    try:
        h = holen(url, roh=True, zeit=30).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return {}
    m = {}

    def felder(name):
        return [html.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in
                re.findall(r'<span class="prefix">' + re.escape(name) + r':\s*</span>(.*?)(?:<br>|</p>)', h, re.S)]
    for key, name in (("autor", "Autor/Autorin"), ("regie", "Regie"), ("vorlage", "Vorlage"),
                      ("bearbeitung", "Bearbeitung (Wort)"), ("komposition", "Komposition"),
                      ("dramaturgie", "Dramaturgie"), ("uebersetzung", "Übersetzung")):
        v = [x for x in felder(name) if x]
        if v:
            m[key] = ", ".join(dict.fromkeys(re.sub(r"\s+", " ", x) for x in v))
    m["sprecher"] = [{"name": html.unescape(a).strip(), "rolle": html.unescape(b).strip()} for a, b in
                     re.findall(r"<tr><td>([^<]+)</td><td></td><td>([^<]*)</td></tr>", h)]
    prod = re.search(r"<strong>Produktions- und Sendedaten</strong></p>\s*<ul>\s*<li>([^<]+)</li>", h)
    if prod:
        m["produktion"] = html.unescape(prod.group(1)).strip()
        j = re.search(r"(\d{4})", m["produktion"])
        if j:
            m["jahr"] = j.group(1)
    es = re.search(r"Erstsendung:\s*([\d.]+)", h)
    if es:
        m["erstsendung"] = es.group(1)
    return m


def mitwirkende_aus_text(t):
    m = {}
    r = re.search(r"(?m)^\s*Regie:\s*(.+)$", t)
    if r:
        m["regie"] = r.group(1).strip()
    a = re.search(r"(?m)^\s*(?:Autor(?:in)?|Von|Text):\s*(.+)$", t) or \
        re.search(r"nach (?:dem|der|den) (?:Roman|Erzählung|Novelle|Buch|Märchen|Geschichten?) von ([A-ZÄÖÜ][\w.\- ]+?)[\.,(\n]", t)
    if a:
        m["autor"] = a.group(1).strip()
    mit = re.search(r"(?ms)^\s*Mit:\s*\n(.+?)(?:\n\s*\n|\Z)", t)
    if mit:
        m["sprecher"] = []
        for zeile in mit.group(1).splitlines():
            if " - " in zeile or " – " in zeile:
                n, rolle = re.split(r" [-–] ", zeile, 1)
                m["sprecher"].append({"name": n.strip(), "rolle": rolle.strip()})
            elif zeile.strip():
                m["sprecher"].append({"name": zeile.strip(), "rolle": ""})
    else:
        g = re.search(r"(?:Gelesen|Es liest|Sprecher(?:in)?:?)\s*(?:von)?\s*([A-ZÄÖÜ][\w.\- ]+?)(?:[\.,|\n]|$)", t)
        if g:
            m["sprecher"] = [{"name": g.group(1).strip(), "rolle": "Lesung"}]
    p = re.search(r"(?m)^\s*Produktion:\s*(.+)$", t)
    if p:
        m["produktion"] = p.group(1).strip()
        j = re.search(r"(\d{4})", m["produktion"])
        if j:
            m["jahr"] = j.group(1)
    return m


def autor_aus_titel(titel):
    """„Daniel Kehlmann – Lichtspiel“ / „Theodor Fontane: Effi Briest“ → (Autor, Titel)"""
    m = re.match(r"^([A-ZÄÖÜ][\w.\-]+(?: [A-ZÄÖÜ][\w.\-]+){1,3})\s*[–:]\s*(.+)$", titel)
    return (m.group(1), m.group(2)) if m else ("", titel)


# ---------------------------------------------------------------- Werk im Detail (für die Übertragung)
def werk_details(wid):
    if wid.startswith("ard:"):
        art, ids = wid.split(":", 2)[1:]
        if art == "set":
            d = ard("query($id: ID!) { programSet(id: $id) { " + SET_FELDER + " items(first: 400, orderBy: "
                    "PUBLISH_DATE_DESC, filter: {isPublished: {equalTo: true}}) { nodes { " + ITEM_FELDER + " } } } }",
                    id=ids)["programSet"]
            items = sorted(d["items"]["nodes"], key=lambda i: (i.get("episodeNumber") or 0, i.get("publishDate") or ""))
            titel, beschr = d["title"], d.get("synopsis") or ""
            img = (d.get("image") or {}).get("url1X1") or (d.get("image") or {}).get("url")
            sender = (d.get("publicationService") or {}).get("title", "")
        else:
            d = ard("query($ids: [String]!) { itemsByIdsList(ids: $ids) { " + ITEM_FELDER +
                    " programSet { " + SET_FELDER + " } } }", ids=ids.split(","))
            items = d["itemsByIdsList"]
            if len(items) > 1:
                items.sort(key=lambda i: int((TEIL.search(i["title"]) or [0, 0])[1]))
            m = TEIL.search(items[0]["title"])
            titel = items[0]["title"][:m.start()].strip(" –-:") if m else items[0]["title"]
            titel = re.sub(r"[„“”\"‚‘’]", "", titel).strip()
            beschr = items[0].get("description") or items[0].get("synopsis") or ""
            img = (items[0].get("image") or {}).get("url1X1") or (items[0].get("image") or {}).get("url")
            sender = ((items[0].get("programSet") or {}).get("publicationService") or {}).get("title", "")
        voll = text(beschr)
        meta = {}
        dra = re.search(r"https?://hoerspiele\.dra\.de/(?:vollinfo\.php\?dukey=\d+[^\s\"<]*|detailansicht/\d+)",
                        " ".join((i.get("description") or "") for i in items))
        if dra:
            meta = dra_lesen(dra.group(0))
            meta["dra"] = dra.group(0)
        tm = mitwirkende_aus_text(voll)
        for k, v in tm.items():
            meta.setdefault(k, v)
        a, rest = autor_aus_titel(titel)
        if not meta.get("autor") and a:
            meta["autor"] = a
            titel = rest
        teile = [{"titel": TEIL.sub("", i["title"]).strip(" –-:") or i["title"], "url": i["audios"][0].get("downloadUrl")
                  or i["audios"][0].get("url"), "dauer": i.get("duration") or 0,
                  "beschreibung": text(i.get("description") or i.get("synopsis"))} for i in items if i.get("audios")]
        return {"titel": titel, "beschreibung": voll, "cover": bild(img, 1400), "sender": sender,
                "quelle": "ARD Sounds", "teile": teile, **meta}
    if wid.startswith("ia:"):
        ident = wid[3:]
        d = holen(f"https://archive.org/metadata/{urllib.parse.quote(ident)}", zeit=60)
        md = d.get("metadata", {})
        dateien = d.get("files", [])
        mp3 = [f for f in dateien if f.get("name", "").lower().endswith(".mp3")]
        # je Titel die beste Fassung: Original vor 128 kbit vor 64 kbit
        rang = {"original": 0}
        beste = {}
        for f in mp3:
            stamm = re.sub(r"_(64|128|32)kb$", "", f["name"][:-4])
            r = 0 if f.get("source") == "original" else (1 if "128" in f.get("format", "") or "VBR" in f.get("format", "") else 2)
            if stamm not in beste or r < beste[stamm][0]:
                beste[stamm] = (r, f)
        teile = []
        for stamm, (_, f) in beste.items():
            teile.append({"titel": f.get("title") or stamm.replace("_", " "), "track": f.get("track") or "",
                          "url": f"https://archive.org/download/{urllib.parse.quote(ident)}/{urllib.parse.quote(f['name'])}",
                          "dauer": float(f.get("length") or 0) if str(f.get("length", "")).replace(".", "").isdigit() else 0})
        teile.sort(key=lambda t: (int(re.match(r"\d+", str(t["track"])).group(0)) if re.match(r"\d+", str(t["track"]))
                                  else 9999, t["url"]))
        bilder = [f["name"] for f in dateien if f.get("name", "").lower().endswith((".jpg", ".png"))
                  and "thumb" not in f["name"].lower() and f.get("source") == "original"]
        cover = (f"https://archive.org/download/{urllib.parse.quote(ident)}/{urllib.parse.quote(bilder[0])}"
                 if bilder else f"https://archive.org/services/img/{ident}")
        autor = md.get("creator")
        autor = ", ".join(autor) if isinstance(autor, list) else (autor or "")
        beschr = md.get("description")
        beschr = "\n".join(beschr) if isinstance(beschr, list) else (beschr or "")
        voll = text(beschr)
        meta = mitwirkende_aus_text(voll)
        lesende = re.search(r"(?i)(?:gelesen von|read by|sprecher(?:in)?:)\s*([^\n.<]+)", voll)
        if lesende and not meta.get("sprecher"):
            meta["sprecher"] = [{"name": x.strip(), "rolle": "Lesung"} for x in re.split(r",| und | and ", lesende.group(1))
                                if x.strip()][:20]
        return {"titel": md.get("title") or ident, "autor": autor, "beschreibung": voll, "cover": cover,
                "sender": "LibriVox" if "librivox" in str(md.get("collection", "")).lower() else "archive.org",
                "quelle": "archive.org", "lizenz": md.get("licenseurl") or "gemeinfrei", "jahr": str(md.get("date") or "")[:4],
                "teile": teile, **{k: v for k, v in meta.items() if k != "autor" or not autor}}
    raise ValueError("unbekanntes Werk")


# ---------------------------------------------------------------- Übertragen
def sauber(s, n=120):
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", s or "").strip().strip(".")
    return re.sub(r"\s+", " ", s)[:n].strip() or "Unbekannt"


def herunterladen(url, ziel):
    tmp = ziel.with_suffix(ziel.suffix + ".part")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=120) as r, \
            open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    os.replace(tmp, ziel)


def ablegen(aid, m, quelldateien, cover):
    """Getaggte MP3s + Cover + Beschreibung in die Emby-Bibliothek."""
    a = zustand["auftraege"][aid]
    autor = m.get("autor") or (m.get("sprecher") or [{}])[0].get("name") or m.get("sender") or "Unbekannt"
    ordner = ZIEL / sauber(autor.split(",")[0], 80) / sauber(m["titel"])
    ordner.mkdir(parents=True, exist_ok=True)
    sprecher = ", ".join(s["name"] for s in (m.get("sprecher") or [])[:12])
    genre = {"ARD Sounds": "Hörspiel"}.get(m.get("quelle"), "Hörbuch")
    if m.get("kategorie") in ("Hörbuch", "LibriVox"):
        genre = "Hörbuch"
    if m.get("genre"):
        genre = f"{genre}; {m['genre']}"
    elif m.get("kategorie") == "Für Kinder":
        genre = "Kinderhörspiel"
    n = len(quelldateien)
    breite = max(2, len(str(n)))
    titel_gleich = n > 1 and len({norm(t["titel"]) for t, _ in quelldateien}) < n
    if titel_gleich:
        quelldateien = [(dict(t, titel=f"Teil {i}"), d) for i, (t, d) in enumerate(quelldateien, 1)]
    for i, (teil, datei) in enumerate(quelldateien, 1):
        teil = dict(teil, titel=re.sub(r"^\d{1,3}\s*[-.:)]\s*", "", teil["titel"]).strip() or teil["titel"])
        name = f"{i:0{breite}d} - {sauber(teil['titel'], 90)}.mp3" if n > 1 else f"{sauber(m['titel'], 90)}.mp3"
        ziel = ordner / name
        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-i", str(datei)]
        if cover:
            cmd += ["-i", str(cover), "-map", "0:a", "-map", "1:0", "-disposition:v", "attached_pic",
                    "-metadata:s:v", "title=Cover", "-metadata:s:v", "comment=Cover (front)"]
        else:
            cmd += ["-map", "0:a"]
        tags = {"title": teil["titel"] if n > 1 else m["titel"], "album": m["titel"], "album_artist": autor,
                "artist": sprecher or autor, "composer": m.get("komposition", ""), "genre": genre,
                "date": m.get("jahr", ""), "track": f"{i}/{n}",
                "comment": (m.get("beschreibung") or "")[:1500], "publisher": m.get("sender", ""),
                "copyright": m.get("lizenz", "") or (m.get("produktion", "")),
                "description": (teil.get("beschreibung") or m.get("beschreibung") or "")[:3000]}
        for k, v in tags.items():
            if v:
                cmd += ["-metadata", f"{k}={v}"]
        tmp = ARBEIT / f"{aid}-{i}.tmp.mp3"            # Zwischendatei nie im Bibliotheksordner (Emby liest sonst mit)
        cmd += ["-c", "copy", "-id3v2_version", "3", str(tmp)]
        r = subprocess.run(cmd, capture_output=True, timeout=600)
        if r.returncode != 0:                      # Notfalls ohne Cover/Tags-Umbau einfach kopieren
            shutil.copyfile(datei, tmp)
        shutil.move(str(tmp), ziel)
        with sperre:
            a["fortschritt"] = f"Ablegen {i} von {n}"
    if cover:
        shutil.copyfile(cover, ordner / ("folder" + cover.suffix))
    (ordner / "desc.txt").write_text(m.get("beschreibung") or "", encoding="utf-8")
    if sprecher:
        (ordner / "reader.txt").write_text(sprecher, encoding="utf-8")
    info = {k: v for k, v in m.items() if k != "teile"}
    info["teile"] = [{k: v for k, v in t.items() if k != "beschreibung"} for t in m.get("teile", [])]
    info["uebertragen"] = dt.datetime.now().isoformat(timespec="seconds")
    (ordner / "limby-hoerbuch.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    return ordner


def uebertragen(aid):
    a = zustand["auftraege"][aid]
    arbeit = ARBEIT / aid
    arbeit.mkdir(parents=True, exist_ok=True)
    try:
        if a.get("hochgeladen"):
            m = a["meta"]
            dateien = sorted(p for p in (arbeit / "dateien").iterdir() if p.suffix.lower() in (".mp3", ".m4a", ".m4b", ".ogg", ".opus", ".flac"))
            quelldateien = [({"titel": re.sub(r"^\d+[\s._-]*", "", p.stem) or p.stem}, p) for p in dateien]
            cover = next((p for p in (arbeit / "dateien").iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png")), None)
            if any(p.suffix.lower() != ".mp3" for _, p in quelldateien):   # andere Formate unverändert ablegen
                ordner = ZIEL / sauber(m.get("autor") or "Unbekannt", 80) / sauber(m["titel"])
                ordner.mkdir(parents=True, exist_ok=True)
                for _, p in quelldateien:
                    shutil.move(str(p), ordner / p.name)
                if cover:
                    shutil.copyfile(cover, ordner / ("folder" + cover.suffix))
            else:
                ordner = ablegen(aid, m, quelldateien, cover)
        else:
            with sperre:
                a["status"], a["fortschritt"] = "läuft", "Angaben holen"
                speichere()
            if a["werk"].startswith(("radio:", "pc:")):
                m = radio_details(a["werk"]) if a["werk"].startswith("radio:") else pc_details(a["werk"])
                endung = ".m4a" if m["teile"][0]["url"].lower().split("?")[0].endswith(".m4a") else ".mp3"
                arbeit_datei = arbeit / ("folge" + endung)
                with sperre:
                    a["fortschritt"] = "Laden"
                herunterladen(m["teile"][0]["url"], arbeit_datei)
                cover = None
                if m.get("cover"):
                    try:
                        cover = arbeit / "cover.jpg"
                        herunterladen(m["cover"], cover)
                    except Exception:  # noqa: BLE001
                        cover = None
                datei = radio_ablegen(aid, m, arbeit_datei, cover)
                ordner = datei.parent
                emby_melden(datei)
                with sperre:
                    a["titel"], a["autor"] = f"{m['titel']}: {m['folge']}", m["sender"]
                    a["status"], a["fortschritt"], a["ordner"], a["datei"] = "fertig", "", str(ordner), str(datei)
                    zustand["fertig"][a["werk"]] = str(ordner)
                    speichere()
                log(f"{aid}: Radiofolge fertig → {ordner}")
                return
            m = werk_details(a["werk"])
            m["kategorie"] = a.get("kategorie", "")
            if not m["teile"]:
                raise RuntimeError("keine Audiodateien gefunden")
            cover = None
            if m.get("cover"):
                try:
                    cover = arbeit / "cover.jpg"
                    herunterladen(m["cover"], cover)
                    if cover.read_bytes()[:8].startswith(b"\x89PNG"):
                        cover = cover.rename(arbeit / "cover.png")
                except Exception:  # noqa: BLE001
                    cover = None
            quelldateien = []
            for i, t in enumerate(m["teile"], 1):
                with sperre:
                    a["fortschritt"] = f"Kapitel {i} von {len(m['teile'])} laden" if len(m["teile"]) > 1 else "Laden"
                p = arbeit / f"{i:04d}.mp3"
                if not p.exists():
                    herunterladen(t["url"], p)
                quelldateien.append((t, p))
            ordner = ablegen(aid, m, quelldateien, cover)
            a["titel"], a["autor"] = m["titel"], m.get("autor", "")
        emby_melden(ordner)
        with sperre:
            a["status"], a["fortschritt"], a["ordner"] = "fertig", "", str(ordner)
            zustand["fertig"][a["werk"]] = str(ordner)
            speichere()
        log(f"{aid}: fertig → {ordner}")
    except Exception as e:  # noqa: BLE001
        with sperre:
            a["status"], a["fehler"] = "fehlgeschlagen", str(e)[:300]
            speichere()
        log(f"{aid}: fehlgeschlagen: {e}")
    finally:
        shutil.rmtree(arbeit, ignore_errors=True)


def arbeiter():
    """Eins nach dem anderen – schont Netz und Pi (Emby/LiDio haben Vorrang)."""
    with sperre:
        for a in zustand["auftraege"].values():
            if a["status"] == "läuft":
                a["status"] = "wartet"
        speichere()
    while True:
        offen = [k for k, a in zustand["auftraege"].items() if a["status"] == "wartet"]
        if offen:
            aid = sorted(offen, key=lambda k: zustand["auftraege"][k]["angelegt"])[0]
            if zustand["auftraege"][aid].get("lokal"):
                try:
                    lokal_uebertragen(aid)
                except Exception as e:  # noqa: BLE001
                    with sperre:
                        zustand["auftraege"][aid].update(status="fehlgeschlagen", fehler=str(e)[:300])
                        speichere()
                    log(f"{aid}: Import fehlgeschlagen: {e}")
            else:
                uebertragen(aid)
            continue
        auftraege_wecker.wait(30)
        auftraege_wecker.clear()


def neuer_auftrag(werk_id):
    w = next((x for x in katalog["werke"] if x["id"] == werk_id), None)
    if w is None and werk_id.startswith("pc:"):
        f = zustand["feeds"].get(werk_id.split(":")[1], {})
        w = {"titel": f.get("titel", "Podcast"), "autor": f.get("sender", ""), "cover": f.get("cover", ""),
             "kategorie": "Podcast", "anbieter": f.get("sender", "")}
    if w is None and werk_id.startswith("radio:"):
        s = next((x for x in radio["sendungen"] if x["id"] == werk_id.split(":")[1]), {})
        w = {"titel": s.get("titel", "Radiofolge"), "autor": s.get("sender", ""), "cover": s.get("cover", ""),
             "kategorie": "Radiosendung", "anbieter": s.get("sender", "")}
    if werk_id in zustand["fertig"]:
        return None
    for k, a in zustand["auftraege"].items():
        if a["werk"] == werk_id and a["status"] in ("wartet", "läuft"):
            return k
    aid = uuid.uuid4().hex[:10]
    with sperre:
        zustand["auftraege"][aid] = {"id": aid, "werk": werk_id, "status": "wartet", "angelegt": time.time(),
                                     "titel": (w or {}).get("titel", werk_id), "autor": (w or {}).get("autor", ""),
                                     "cover": (w or {}).get("cover", ""), "kategorie": (w or {}).get("kategorie", ""),
                                     "quelle": (w or {}).get("anbieter", "")}
        speichere()
    auftraege_wecker.set()
    return aid


def hochladen_anfangen(meta):
    aid = uuid.uuid4().hex[:10]
    (ARBEIT / aid / "dateien").mkdir(parents=True, exist_ok=True)
    with sperre:
        zustand["auftraege"][aid] = {"id": aid, "werk": f"eigen:{aid}", "status": "lädt hoch", "angelegt": time.time(),
                                     "titel": meta.get("titel") or "Hörbuch", "autor": meta.get("autor", ""),
                                     "hochgeladen": True, "quelle": "Eigene Dateien",
                                     "meta": {"titel": meta.get("titel") or "Hörbuch", "autor": meta.get("autor", ""),
                                              "beschreibung": meta.get("beschreibung", ""),
                                              "sprecher": [{"name": n.strip(), "rolle": ""} for n in
                                                           (meta.get("sprecher") or "").split(",") if n.strip()],
                                              "jahr": meta.get("jahr", ""), "quelle": "Eigene Dateien",
                                              "kategorie": meta.get("art") or "Hörbuch", "teile": []}}
        speichere()
    return aid


def hochladen_datei(aid, name, rfile, laenge):
    a = zustand["auftraege"].get(aid)
    if not a or a["status"] != "lädt hoch":
        raise ValueError("kein offener Upload")
    teile = [sauber(t, 150) for t in name.replace("\\", "/").split("/") if t not in ("", ".", "..")]
    ziel = (ARBEIT / aid / "dateien").joinpath(*teile)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    name = "/".join(teile)
    rest = laenge
    with open(ziel, "wb") as f:
        while rest > 0:
            b = rfile.read(min(rest, 1 << 20))
            if not b:
                break
            f.write(b)
            rest -= len(b)
    return name


def hochladen_fertig(aid):
    """Hochgeladenes wie einen Ordner einsortieren: nummerierte Teile = ein Buch, sonst je Datei eins."""
    with sperre:
        a = zustand["auftraege"].pop(aid)
        speichere()
    ids = import_ordner(ARBEIT / aid / "dateien", "Eigene Dateien")
    vorgabe = {k: v for k, v in (a.get("meta") or {}).items() if k in ("titel", "autor", "sprecher", "jahr") and v and v != "Hörbuch"}
    if vorgabe and len(ids) == 1:          # Formularangaben gelten nur, wenn es genau ein Buch ist
        with sperre:
            zustand["auftraege"][ids[0]]["vorgabe"] = vorgabe
            speichere()
    return ids


def start():
    HEIM.mkdir(parents=True, exist_ok=True)
    ZIEL.mkdir(parents=True, exist_ok=True)
    ARBEIT.mkdir(parents=True, exist_ok=True)
    try:
        Path(os.environ.get("PODCAST_ZIEL", "/srv/limby/Podcasts")).mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    threading.Thread(target=katalog_waechter, daemon=True).start()
    threading.Thread(target=arbeiter, daemon=True).start()
    radio_start()
    pc_start()


# ================================================================ Radiosendungen (Olaf 24.11.)
# Alle übrigen ARD-Sounds-Kategorien; Folgen landen in der Emby-Bibliothek „Podcasts“ (Typ Hörbücher) unter
# <RADIO_ZIEL>/<Sendung>/<JJJJ-MM-TT> - <Folge>.mp3 (je Sendung ein „Buch“, Folgen nach Datum).
RADIO_KATEGORIEN = {"42914710": "Doku & Reportage", "51850530": "Politik & Hintergrund", "63764892": "True Crime",
                    "42914742": "Wissen", "42914743": "Geschichte", "9912345": "Kriege & Konflikte",
                    "42914724": "Musik", "63927336": "Leben & Liebe", "42914694": "Comedy & Satire",
                    "42914734": "Sport", "42914736": "Kultur", "42914720": "Gesellschaft",
                    "42914740": "Wirtschaft", "42914732": "Religion & Philosophie"}
RADIO_ZIEL = Path(os.environ.get("PODCAST_ZIEL", "/srv/limby/Podcasts"))
radio = {"stand": 0, "sendungen": [], "baut": False}
zustand.setdefault("abos", {})


def radio_katalog_bauen():
    if radio["baut"]:
        return
    radio["baut"] = True
    try:
        sendungen = {}
        for kid, kname in RADIO_KATEGORIEN.items():
            try:
                d = ard("query($id: ID!) { editorialCategory(id: $id) { programSets(first: 1000) { nodes { "
                        + SET_FELDER + " numberOfElements lastItemAdded } } } }", id=kid)
            except Exception as e:  # noqa: BLE001
                log(f"Radio-Kategorie {kname}: {e}")
                continue
            for s in d["editorialCategory"]["programSets"]["nodes"]:
                if (s.get("numberOfElements") or 0) <= 0:
                    continue
                if s["id"] in sendungen:
                    continue
                img = (s.get("image") or {}).get("url1X1") or (s.get("image") or {}).get("url")
                sendungen[s["id"]] = {"id": s["id"], "titel": s["title"], "sender": (s.get("publicationService") or {}).get("title", ""),
                                      "kategorie": kname, "folgen": s["numberOfElements"], "cover": bild(img, 600),
                                      "beschreibung": text(s.get("synopsis"))[:300], "neu": (s.get("lastItemAdded") or "")[:10]}
            time.sleep(0.2)
        heute = dt.date.today().isoformat()
        # Live-Übertragungen (Sportschau „Alle Spiele live“) haben keine ladbaren Folgen
        liste = [x for x in sendungen.values() if not re.search(r"(?i)\blive (hören|spiele)|alle spiele live", x["titel"] + " " + x["beschreibung"])]
        liste.sort(key=lambda x: x["neu"] if x["neu"] <= heute else "", reverse=True)
        for s in liste:
            s["suche"] = norm(" ".join([s["titel"], s["sender"], s["kategorie"], s["beschreibung"][:150]]))
        radio.update(stand=time.time(), sendungen=liste)
        (HEIM / "radio-katalog.json").write_text(json.dumps({"stand": radio["stand"], "sendungen": liste}, ensure_ascii=False))
        log(f"Radio-Katalog: {len(liste)} Sendungen")
    finally:
        radio["baut"] = False


def radio_suchen(q="", kat="", seite=0):
    qn = [norm(w) for w in (q or "").split() if norm(w)]
    w = [s for s in radio["sendungen"] if (not kat or s["kategorie"] == kat) and all(t in s["suche"] for t in qn)]
    if qn and len(w) < 5:                                    # Sendungen außerhalb der Kategorien: ARD-Suche
        try:
            d = ard("query($q: String!) { search(query: $q, limit: 12) { programSets { nodes { " + SET_FELDER +
                    " numberOfElements lastItemAdded } } } }", q=q)
            bekannt = {s["id"] for s in w}
            for s in d["search"]["programSets"]["nodes"]:
                if s["id"] not in bekannt and (s.get("numberOfElements") or 0) > 0:
                    img = (s.get("image") or {}).get("url1X1") or (s.get("image") or {}).get("url")
                    w.append({"id": s["id"], "titel": s["title"], "sender": (s.get("publicationService") or {}).get("title", ""),
                              "kategorie": "Suche", "folgen": s["numberOfElements"], "cover": bild(img, 600),
                              "beschreibung": text(s.get("synopsis"))[:300], "neu": (s.get("lastItemAdded") or "")[:10]})
        except Exception:  # noqa: BLE001
            pass
    kats = {}
    for s in radio["sendungen"]:
        kats[s["kategorie"]] = kats.get(s["kategorie"], 0) + 1
    raus = [{k: v for k, v in s.items() if k != "suche"} | {"abo": s["id"] in zustand["abos"]}
            for s in w[seite * 60:(seite + 1) * 60]]
    return {"treffer": len(w), "sendungen": raus, "kategorien": kats, "stand": radio["stand"], "baut": radio["baut"]}


def radio_folgen(sid, seite=0):
    d = ard("query($id: ID!, $o: Int!) { programSet(id: $id) { " + SET_FELDER + " numberOfElements items(first: 50, "
            "offset: $o, orderBy: PUBLISH_DATE_DESC, filter: {isPublished: {equalTo: true}}) { totalCount nodes { "
            + ITEM_FELDER + " } } } }", id=sid, o=seite * 50)["programSet"]
    folgen = []
    for i in d["items"]["nodes"]:
        if not i.get("audios"):
            continue
        wid = f"radio:{sid}:{i['id']}"
        st = "da" if wid in zustand["fertig"] else next(
            (a["status"] for a in zustand["auftraege"].values() if a["werk"] == wid and a["status"] != "fertig"), "")
        folgen.append({"id": wid, "titel": i["title"], "datum": (i.get("publishDate") or "")[:10], "dauer": i.get("duration") or 0,
                       "audio": i["audios"][0].get("downloadUrl") or i["audios"][0].get("url"),
                       "beschreibung": text(i.get("synopsis") or i.get("description"))[:300], "status": st,
                       "verfuegbar_bis": (i.get("endDate") or "")[:10],
                       "cover": bild((i.get("image") or {}).get("url1X1") or (i.get("image") or {}).get("url"), 300)})
    img = (d.get("image") or {}).get("url1X1") or (d.get("image") or {}).get("url")
    return {"id": sid, "titel": d["title"], "sender": (d.get("publicationService") or {}).get("title", ""),
            "beschreibung": text(d.get("synopsis")), "cover": bild(img, 600), "gesamt": d["items"]["totalCount"],
            "abo": sid in zustand["abos"], "folgen": folgen}


def radio_details(wid):
    _, sid, iid = wid.split(":", 2)
    d = ard("query($ids: [String]!) { itemsByIdsList(ids: $ids) { " + ITEM_FELDER + " programSet { " + SET_FELDER +
            " } } }", ids=[iid])["itemsByIdsList"]
    if not d or not d[0].get("audios"):
        raise RuntimeError("Folge nicht mehr verfügbar")
    i = d[0]
    s = i.get("programSet") or {}
    simg = (s.get("image") or {}).get("url1X1") or (s.get("image") or {}).get("url")
    iimg = (i.get("image") or {}).get("url1X1") or (i.get("image") or {}).get("url")
    beschr = text(i.get("description") or i.get("synopsis"))
    meta = mitwirkende_aus_text(beschr)
    return {"radio": True, "titel": s.get("title") or "Radiosendung", "folge": i["title"],
            "sender": (s.get("publicationService") or {}).get("title", ""), "datum": (i.get("publishDate") or "")[:10],
            "beschreibung": beschr, "sendung_beschreibung": text(s.get("synopsis")), "cover": bild(iimg or simg, 1400),
            "sendung_cover": bild(simg, 1400), "quelle": "ARD Sounds", "kategorie": "Radiosendung",
            "jahr": (i.get("publishDate") or "")[:4],
            "teile": [{"titel": i["title"], "url": i["audios"][0].get("downloadUrl") or i["audios"][0].get("url"),
                       "dauer": i.get("duration") or 0, "beschreibung": beschr}], **meta}


def radio_ablegen(aid, m, datei, cover):
    ordner = RADIO_ZIEL / sauber(m["titel"])
    ordner.mkdir(parents=True, exist_ok=True)
    name = f"{m['datum']} - {sauber(m['folge'], 100)}{datei.suffix or '.mp3'}"
    ziel = ordner / name
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-i", str(datei)]
    cmd += ["-i", str(cover), "-map", "0:a", "-map", "1:0", "-disposition:v", "attached_pic"] if cover else ["-map", "0:a"]
    sprecher = ", ".join(s["name"] for s in (m.get("sprecher") or [])[:8])
    for k, v in {"title": m["folge"], "album": m["titel"], "album_artist": m["sender"] or m["titel"],
                 "artist": sprecher or m["sender"], "genre": m.get("genre_tag", "Radiosendung"), "date": m["datum"],
                 "comment": m["beschreibung"][:1500], "description": m["beschreibung"][:3000],
                 "publisher": m["sender"], "track": m["datum"].replace("-", "")}.items():   # Spur = Datum → Emby sortiert richtig
        if v:
            cmd += ["-metadata", f"{k}={v}"]
    tmp = str(ARBEIT / f"{aid}.tmp{ziel.suffix}")             # Zwischendatei nie im Bibliotheksordner
    cmd += ["-c", "copy"] + (["-id3v2_version", "3"] if ziel.suffix == ".mp3" else []) + [tmp]
    if subprocess.run(cmd, capture_output=True, timeout=600).returncode != 0:
        shutil.copyfile(datei, tmp)
    shutil.move(tmp, ziel)
    if not any(ordner.glob("folder.*")) and m.get("sendung_cover"):
        try:
            herunterladen(m["sendung_cover"], ordner / "folder.jpg")
        except Exception:  # noqa: BLE001
            pass
    if not (ordner / "desc.txt").exists():
        (ordner / "desc.txt").write_text(m.get("sendung_beschreibung") or "", encoding="utf-8")
    return ziel


def radio_aufnehmen(ids):
    neu = 0
    for wid in ids:
        if wid.startswith(("radio:", "pc:")) and neuer_auftrag(wid):
            neu += 1
    return neu


def abo_waechter():
    """Abonnierte Sendungen alle 3 Stunden auf neue Folgen prüfen."""
    while True:
        for sid, abo in list(zustand["abos"].items()):
            try:
                f = pc_folgen(sid) if abo.get("art") == "pc" else radio_folgen(sid)
                ids = [x["id"] for x in f["folgen"] if x["datum"] >= abo["seit"][:10] and not x["status"]]
                if ids:
                    log(f"Abo {f['titel']}: {len(ids)} neue Folge(n)")
                    radio_aufnehmen(ids)
            except Exception as e:  # noqa: BLE001
                log(f"Abo {sid}: {e}")
            time.sleep(2)
        if time.time() - radio["stand"] > KATALOG_ALTER:
            radio_katalog_bauen()
        time.sleep(3 * 3600)


def abo_setzen(sid, an, titel="", sender="", art="radio"):
    with sperre:
        if an:
            zustand["abos"][sid] = {"id": sid, "titel": titel, "sender": sender, "art": art,
                                    "seit": dt.date.today().isoformat()}
        else:
            zustand["abos"].pop(sid, None)
        speichere()


def radio_start():
    try:
        d = json.loads((HEIM / "radio-katalog.json").read_text())
        radio.update(stand=d["stand"], sendungen=d["sendungen"])
    except (OSError, ValueError):
        pass
    threading.Thread(target=abo_waechter, daemon=True).start()


# ================================================================ Ordner-Import (Olaf 24.11.: eigene Sammlungen)
AUDIO_ENDUNGEN = (".mp3", ".m4a", ".m4b", ".ogg", ".opus", ".flac", ".aac")
TEIL_MUSTER = re.compile(r"(?i)(?:^|\b)(?:folge|teil|kapitel|part|chapter|cd|track)\s*(\d{1,3})\b|^\s*(\d{1,3})\s*[/._\- ]|"
                         r"\b(\d{1,3})\s*/\s*\d{1,3}\b")


def tags_lesen(datei):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags:stream=codec_type",
                            "-of", "json", str(datei)], capture_output=True, text=True, timeout=60)
        j = json.loads(r.stdout or "{}")
    except (subprocess.SubprocessError, ValueError):
        return {}
    t = {k.lower(): v for k, v in (j.get("format", {}).get("tags") or {}).items()}
    t["_dauer"] = float(j.get("format", {}).get("duration") or 0)
    t["_bild"] = any(s.get("codec_type") == "video" for s in j.get("streams", []))
    return t


def teilnummer(name, tags):
    for quelle in (tags.get("track", ""), tags.get("title", ""), name):
        m = re.match(r"\s*(\d{1,3})(?:\s*/\s*\d+)?\s*$", str(quelle)) if quelle is tags.get("track", "") else TEIL_MUSTER.search(str(quelle))
        if m:
            n = next((g for g in m.groups() if g), None)
            if n:
                return int(n)
    return None


def titel_saeubern(t, reihe=""):
    t = re.sub(r"\s*\((\d{2}\.\d{2}\.\d{4})\)\s*$", "", t or "")                  # „(18.06.2022)“
    t = re.sub(r"\s+-\s+\d{2}\.\d{2}\.\d{4}\s*$", "", t)                          # „- 18.12.2020“
    if reihe:
        t = re.sub(r"\s*[-|–]\s*" + re.escape(reihe) + r".*$", "", t, flags=re.I)   # „… - Alles Geschichte - …“
        t = re.sub(r"^" + re.escape(reihe) + r"\s*[|:–-]\s*", "", t, flags=re.I)  # „Zurückgespult | …“
    t = re.sub(r"^\s*\d{1,3}\s*/\s*\d{1,3}\s*", "", t)                            # „1/8 …“
    return t.strip(" -|–")


def ard_anreichern(titel):
    """Passende Folge in ARD Sounds suchen (für Beschreibung, Cover, Sender, Mitwirkende)."""
    try:
        d = ard("query($q: String!) { search(query: $q, limit: 5) { items { nodes { " + ITEM_FELDER +
                " programSet { title publicationService { title } } } } } }", q=titel[:80])
    except Exception:  # noqa: BLE001
        return {}
    tn = norm(titel)
    for i in d["search"]["items"]["nodes"]:
        it = norm(TEIL.sub("", i["title"]))
        if tn and (tn in it or it in tn) and min(len(tn), len(it)) >= 8:
            beschr = text(i.get("description") or i.get("synopsis"))
            m = {"beschreibung_ard": beschr, "cover_ard": bild((i.get("image") or {}).get("url1X1") or (i.get("image") or {}).get("url"), 1400),
                 "sender_ard": ((i.get("programSet") or {}).get("publicationService") or {}).get("title", ""),
                 "reihe_ard": (i.get("programSet") or {}).get("title", ""), "datum_ard": (i.get("publishDate") or "")[:10]}
            dra = re.search(r"https?://hoerspiele\.dra\.de/(?:vollinfo\.php\?dukey=\d+[^\s\"<]*|detailansicht/\d+)", i.get("description") or "")
            m.update(dra_lesen(dra.group(0)) if dra else mitwirkende_aus_text(beschr))
            return m
    return {}


def buecher_finden(wurzel):
    """Ordner → Liste von Büchern [(thema, [dateien])]. Ordner mit nummerierten Teilen = ein Buch, sonst je Datei eins."""
    wurzel = Path(wurzel)
    buecher = []
    for ordner, _, namen in os.walk(wurzel):
        ordner = Path(ordner)
        dateien = sorted((ordner / n for n in namen if n.lower().endswith(AUDIO_ENDUNGEN) and not n.startswith(".")),
                         key=lambda p: [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", p.name)])
        if not dateien:
            continue
        rel = ordner.relative_to(wurzel).parts
        thema = rel[0] if rel else ""
        nummern = [teilnummer(p.stem, tags_lesen(p) if len(dateien) <= 60 else {}) for p in dateien]
        zusammen = len(dateien) > 1 and (len(rel) >= 2 or sum(n is not None for n in nummern) >= len(dateien) * 0.8)
        if zusammen:
            buecher.append((thema, dateien))
        else:
            buecher += [(thema, [p]) for p in dateien]
    return buecher


SENDER_KUERZEL = r"(WDR\s?\d?|NDR\s?\w*|SWR\s?\d?|BR\s?\d?|Bayern\s?\d|HR\s?\d?|MDR\s?\w*|RBB\s?\w*|SR\s?\d?|Radio Bremen|DLF|Deutschlandfunk(?: Kultur| Nova)?|Dlf\s?\w*|Bremen Zwei|1LIVE|COSMO|radioeins|Fritz)"


def dateiname_lesen(stamm):
    """„2015-01-27 Auschwitz - Topographie … - WDR5“ → („Auschwitz - Topographie …“, „WDR5“)"""
    n = re.sub(r"^\s*\d{4}-\d{2}-\d{2}\s*", "", stamm)
    n = re.sub(r"^\s*\d{1,3}\s*[-._)]\s*", "", n)
    sender = ""
    m = re.search(r"\s+[-–]\s+" + SENDER_KUERZEL + r"\s*$", n, re.I)
    if m:
        sender, n = m.group(1), n[:m.start()]
    return n.strip(" -–_"), sender


def buch_meta(thema, dateien):
    """Metadaten aus den Dateien (haben Vorrang) + ARD Sounds für Fehlendes."""
    tags = [tags_lesen(p) for p in dateien]
    t0 = tags[0] if tags else {}
    reihe = t0.get("album", "") if len(dateien) == 1 else ""
    if len(dateien) > 1:
        alben = {t.get("album", "") for t in tags}
        titel = (alben.pop() if len(alben) == 1 and list(alben)[0] else dateien[0].parent.name)
        titel = re.sub(r"\s*[–-]\s*(Hörspiel-)?Podcast\s*$", "", titel)
    else:
        titel = titel_saeubern(t0.get("title") or dateien[0].stem, reihe)
        if t0.get("tit3") and norm(t0["tit3"]) not in norm(titel):
            titel = f"{titel} – {t0['tit3']}"
        if not titel or norm(titel) == norm(reihe):
            titel = dateien[0].stem
        # Dateiname des Nutzers gegen eingebetteten Titel abwägen: nur der Hauptname vor dem Gedankenstrich zählt
        name, sender_name = dateiname_lesen(dateien[0].stem)
        if name and not re.search(r"\d{6}_\d{4}_", dateien[0].stem):
            haupt_n = re.split(r"\s+[-–]\s+", name)[0]
            teile_t = re.split(r"\s+[-–]\s+", titel, maxsplit=1)
            aehnlich = difflib.SequenceMatcher(None, norm(haupt_n), norm(teile_t[0])).ratio()
            beschr = norm(t0.get("comment", "") + t0.get("description", ""))
            if aehnlich < 0.6 and len(norm(haupt_n)) >= 5:
                titel = name                               # Datei ist im Tag falsch beschriftet
            elif aehnlich < 1 and norm(haupt_n) in beschr and norm(teile_t[0]) not in beschr:
                titel = " – ".join([haupt_n] + teile_t[1:])  # Tippfehler im Tag, Beschreibung bestätigt den Dateinamen
        if sender_name and not (t0.get("trsn") or t0.get("publisher") or t0.get("trso")):
            t0["publisher"] = sender_name
    autor = t0.get("text") or t0.get("composer") or t0.get("album_artist") or t0.get("artist") or ""
    if autor.lower() in ("argon.lab", "bayern", "various", "unknown", "unbekannt"):
        autor = ""
    jahr = re.search(r"(19|20)\d{2}", t0.get("date", "") + " " + t0.get("copyright", ""))
    m = {"titel": titel, "autor": autor, "beschreibung": text(t0.get("comment") or t0.get("description") or ""),
         "sender": t0.get("trsn") or t0.get("publisher") or t0.get("trso") or "", "jahr": jahr.group(0) if jahr else "",
         "reihe": reihe, "thema": thema, "lizenz": t0.get("copyright", ""), "quelle": "Eigene Dateien"}
    if "argon" in (t0.get("artist", "") + t0.get("copyright", "")).lower():
        m["sender"] = m["sender"] or "Argon Verlag"
    a = ard_anreichern(titel)
    if a:
        m["beschreibung"] = m["beschreibung"] if len(m["beschreibung"]) > len(a.get("beschreibung_ard", "")) else a["beschreibung_ard"]
        m["sender"] = m["sender"] or a.get("sender_ard", "")
        m["cover_url"] = a.get("cover_ard", "")
        for k in ("regie", "sprecher", "vorlage", "bearbeitung", "produktion", "komposition", "dramaturgie", "dra"):
            if a.get(k) and not m.get(k):
                m[k] = a[k]
        if not m["autor"] and a.get("autor"):
            m["autor"] = a["autor"]
        if not m["jahr"] and a.get("jahr"):
            m["jahr"] = a["jahr"]
    if not m["autor"]:
        m["autor"] = m["sender"] or m["reihe"] or thema or "Unbekannt"
    teile = []
    for p, t in zip(dateien, tags):
        tt = titel_saeubern(t.get("title") or p.stem, t.get("album", ""))
        tt = re.sub(r"^(?:Folge|Teil|Kapitel)\s*\d+\s*[-:–]\s*", "", tt, flags=re.I) or tt
        teile.append({"titel": tt if len(dateien) > 1 else titel, "datei": str(p), "dauer": t.get("_dauer", 0),
                      "beschreibung": text(t.get("comment") or ""), "bild": t.get("_bild", False)})
    m["teile"] = teile
    m["kategorie"] = "Hörbuch"
    m["genre"] = thema
    return m


def import_ordner(wurzel, quelle="Eigene Dateien"):
    """Legt für jedes gefundene Buch einen Auftrag an (Dateien bleiben bis zur Ablage im Arbeitsordner)."""
    ids = []
    for thema, dateien in buecher_finden(wurzel):
        aid = uuid.uuid4().hex[:10]
        with sperre:
            zustand["auftraege"][aid] = {"id": aid, "werk": f"lokal:{aid}", "status": "wartet", "angelegt": time.time(),
                                         "titel": dateien[0].parent.name if len(dateien) > 1 else dateien[0].stem,
                                         "autor": "", "quelle": quelle, "lokal": [str(p) for p in dateien],
                                         "thema": thema, "wurzel": str(wurzel)}
            speichere()
        ids.append(aid)
    auftraege_wecker.set()
    return ids


def lokal_uebertragen(aid):
    a = zustand["auftraege"][aid]
    dateien = [Path(p) for p in a["lokal"]]
    with sperre:
        a["status"], a["fortschritt"] = "läuft", "Angaben sammeln"
    m = buch_meta(a.get("thema", ""), dateien)
    m.update(a.get("vorgabe") or {})
    arbeit = ARBEIT / aid
    arbeit.mkdir(parents=True, exist_ok=True)
    cover = None
    if m.get("cover_url"):
        try:
            cover = arbeit / "cover.jpg"
            herunterladen(m["cover_url"], cover)
        except Exception:  # noqa: BLE001
            cover = None
    if cover is None:
        bild_teil = next((Path(t["datei"]) for t in m["teile"] if t.get("bild")), None)
        if bild_teil:
            c = arbeit / "cover.jpg"
            if subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-i", str(bild_teil),
                               "-an", "-frames:v", "1", str(c)], capture_output=True, timeout=60).returncode == 0:
                cover = c
    if cover is None:
        neben = [p for p in dateien[0].parent.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png")]
        cover = neben[0] if neben else None
    mp3 = all(p.suffix.lower() == ".mp3" for p in dateien)
    if mp3:
        ordner = ablegen(aid, m, [(t, Path(t["datei"])) for t in m["teile"]], cover)
    else:                                   # andere Formate unverändert, nur sauber benannt
        ordner = ZIEL / sauber(m["autor"].split(",")[0], 80) / sauber(m["titel"])
        ordner.mkdir(parents=True, exist_ok=True)
        for i, t in enumerate(m["teile"], 1):
            shutil.copyfile(t["datei"], ordner / f"{i:02d} - {sauber(t['titel'], 90)}{Path(t['datei']).suffix}")
        if cover:
            shutil.copyfile(cover, ordner / ("folder" + cover.suffix))
    shutil.rmtree(arbeit, ignore_errors=True)
    emby_melden(ordner)
    with sperre:
        a.update(status="fertig", fortschritt="", ordner=str(ordner), titel=m["titel"], autor=m["autor"])
        zustand["fertig"][a["werk"]] = str(ordner)
        speichere()
    log(f"{aid}: importiert → {ordner}")
    wurzel = Path(a.get("wurzel", ""))
    if str(wurzel).startswith(str(ARBEIT)) and not any(
            x.get("wurzel") == a.get("wurzel") and x["status"] in ("wartet", "läuft") for x in zustand["auftraege"].values()):
        shutil.rmtree(wurzel.parent if wurzel.name == "dateien" else wurzel, ignore_errors=True)


# ================================================================ Podcasts aus Verzeichnissen (Olaf 24.11.)
# Stöbern: Apple-Podcasts-Charts Deutschland je Genre (ohne Konto); Suche: fyyd.de (deutsches freies Verzeichnis)
# + Apple-Suche. Folgen kommen direkt aus dem öffentlichen RSS-Feed des Podcasts. Ablage wie Radiosendungen
# in der Emby-Bibliothek „Podcasts“.
import hashlib  # noqa: E402
import xml.etree.ElementTree as ET  # noqa: E402

PC_GENRES = {"1488": "True Crime", "1303": "Comedy", "1324": "Gesellschaft & Kultur", "1489": "Nachrichten",
             "1487": "Geschichte", "1533": "Wissenschaft", "1304": "Bildung", "1321": "Wirtschaft",
             "1512": "Gesundheit & Fitness", "1545": "Sport", "1309": "Film & Fernsehen", "1310": "Musik",
             "1318": "Technik", "1483": "Fiktion & Hörspiel", "1305": "Kinder & Familie", "1502": "Freizeit",
             "1301": "Kunst", "1314": "Religion & Spiritualität", "1511": "Politik"}
podcasts = {"stand": 0, "liste": [], "baut": False}
zustand.setdefault("feeds", {})
ITUNES = "http://www.itunes.com/dtds/podcast-1.0.dtd"


def feed_id(url):
    return hashlib.sha1(url.strip().encode()).hexdigest()[:12]


def pc_eintrag(titel, autor, feed, cover, genre, beschreibung="", folgen=0, quelle=""):
    fid = feed_id(feed)
    return {"id": fid, "titel": titel or "", "sender": autor or "", "kategorie": genre, "folgen": folgen or 0,
            "cover": cover or "", "beschreibung": text(beschreibung)[:300], "feed": feed, "verzeichnis": quelle, "neu": ""}


def pc_katalog_bauen():
    if podcasts["baut"]:
        return
    podcasts["baut"] = True
    try:
        liste, gesehen = [], set()
        for gid, gname in PC_GENRES.items():
            try:
                e = holen(f"https://itunes.apple.com/de/rss/toppodcasts/limit=100/genre={gid}/json")["feed"].get("entry", [])
                ids = [x["id"]["attributes"]["im:id"] for x in e]
                if not ids:
                    continue
                d = holen("https://itunes.apple.com/lookup?country=DE&entity=podcast&id=" + ",".join(ids))
                for p in d.get("results", []):
                    if not p.get("feedUrl") or p["feedUrl"] in gesehen:
                        continue
                    gesehen.add(p["feedUrl"])
                    liste.append(pc_eintrag(p.get("collectionName"), p.get("artistName"), p["feedUrl"],
                                            p.get("artworkUrl600"), gname, folgen=p.get("trackCount"), quelle="Apple-Charts"))
                    liste[-1]["rang"] = ids.index(str(p.get("collectionId"))) if str(p.get("collectionId")) in ids else 99
            except Exception as e:  # noqa: BLE001
                log(f"Podcast-Charts {gname}: {e}")
            time.sleep(0.5)
        liste.sort(key=lambda x: x.get("rang", 99))
        for x in liste:
            x["suche"] = norm(" ".join([x["titel"], x["sender"], x["kategorie"]]))
        podcasts.update(stand=time.time(), liste=liste)
        (HEIM / "podcast-katalog.json").write_text(json.dumps({"stand": podcasts["stand"], "liste": liste}, ensure_ascii=False))
        log(f"Podcast-Katalog: {len(liste)} Podcasts")
    finally:
        podcasts["baut"] = False


def pc_suchen(q="", kat="", seite=0):
    w = [x for x in podcasts["liste"] if not kat or x["kategorie"] == kat]
    qn = [norm(t) for t in (q or "").split() if norm(t)]
    if qn:
        w = [x for x in w if all(t in x["suche"] for t in qn)]
        bekannt = {x["feed"] for x in w}
        extra = []
        try:                                                     # fyyd.de: deutsches, freies Verzeichnis
            for p in holen("https://api.fyyd.de/0.2/search/podcast?" + urllib.parse.urlencode({"term": q, "count": 30}),
                           zeit=20).get("data", []):
                if p.get("xmlURL") and p["xmlURL"] not in bekannt:
                    bekannt.add(p["xmlURL"])
                    extra.append(pc_eintrag(p.get("title"), p.get("author"), p["xmlURL"], p.get("imgURL"), "Suche",
                                            p.get("description"), p.get("episode_count"), "fyyd"))
        except Exception as e:  # noqa: BLE001
            log(f"fyyd: {e}")
        try:                                                     # Apple-Podcasts-Suche
            for p in holen("https://itunes.apple.com/search?" + urllib.parse.urlencode(
                    {"media": "podcast", "country": "DE", "limit": 30, "term": q}), zeit=20).get("results", []):
                if p.get("feedUrl") and p["feedUrl"] not in bekannt:
                    bekannt.add(p["feedUrl"])
                    extra.append(pc_eintrag(p.get("collectionName"), p.get("artistName"), p["feedUrl"],
                                            p.get("artworkUrl600"), "Suche", folgen=p.get("trackCount"), quelle="Apple"))
        except Exception as e:  # noqa: BLE001
            log(f"Apple-Suche: {e}")
        w = w + extra
    for x in w:                                                  # Feed-Adresse merken (für Folgen/Abo)
        if x["id"] not in zustand["feeds"]:
            zustand["feeds"][x["id"]] = {k: x[k] for k in ("feed", "titel", "sender", "cover")}
    kats = {}
    for x in podcasts["liste"]:
        kats[x["kategorie"]] = kats.get(x["kategorie"], 0) + 1
    raus = [{k: v for k, v in x.items() if k != "suche"} | {"abo": x["id"] in zustand["abos"]} for x in w[seite * 60:(seite + 1) * 60]]
    return {"treffer": len(w), "sendungen": raus, "kategorien": kats, "stand": podcasts["stand"], "baut": podcasts["baut"]}


def feed_lesen(fid):
    f = zustand["feeds"].get(fid)
    if not f:
        raise ValueError("Podcast unbekannt – bitte neu suchen")
    roh = holen(f["feed"], roh=True, zeit=40)
    wurzel = ET.fromstring(roh)
    ch = wurzel.find("channel")
    if ch is None:
        raise ValueError("kein RSS-Feed")
    it = lambda el, tag: (el.findtext(f"{{{ITUNES}}}{tag}") or "").strip()  # noqa: E731
    bild_el = ch.find(f"{{{ITUNES}}}image")
    cover = (bild_el.get("href") if bild_el is not None else "") or ch.findtext("image/url") or f.get("cover", "")
    folgen = []
    for i in ch.findall("item"):
        enc = i.find("enclosure")
        if enc is None or not enc.get("url") or not (enc.get("type", "audio").startswith("audio") or enc.get("url", "").lower().split("?")[0].endswith((".mp3", ".m4a"))):
            continue
        guid = (i.findtext("guid") or enc.get("url")).strip()
        try:
            datum = dt.datetime.strptime(re.sub(r"\s+", " ", (i.findtext("pubDate") or "").strip())[:25].strip(), "%a, %d %b %Y %H:%M:%S").date().isoformat()
        except ValueError:
            datum = ""
        dauer = it(i, "duration")
        sek = 0
        if dauer:
            try:
                teile = [int(float(x)) for x in dauer.split(":")]
                sek = sum(v * 60 ** k for k, v in enumerate(reversed(teile)))
            except ValueError:
                pass
        ib = i.find(f"{{{ITUNES}}}image")
        folgen.append({"guid": guid, "titel": (i.findtext("title") or "").strip(), "datum": datum, "dauer": sek,
                       "url": enc.get("url"), "beschreibung": text(i.findtext("description") or it(i, "summary")),
                       "cover": ib.get("href") if ib is not None else "", "staffel": it(i, "season"), "folge": it(i, "episode")})
    return {"titel": (ch.findtext("title") or f.get("titel", "")).strip(), "autor": it(ch, "author") or f.get("sender", ""),
            "beschreibung": text(ch.findtext("description") or it(ch, "summary")), "cover": cover, "folgen": folgen}


_feed_cache = {}


def pc_folgen(fid, seite=0):
    c = _feed_cache.get(fid)
    if not c or time.time() - c[0] > 600:
        c = (time.time(), feed_lesen(fid))
        _feed_cache[fid] = c
    f = c[1]
    raus = []
    for x in f["folgen"][seite * 50:(seite + 1) * 50]:
        wid = f"pc:{fid}:{hashlib.sha1(x['guid'].encode()).hexdigest()[:12]}"
        st = "da" if wid in zustand["fertig"] else next(
            (a["status"] for a in zustand["auftraege"].values() if a["werk"] == wid and a["status"] != "fertig"), "")
        raus.append({"id": wid, "titel": x["titel"], "datum": x["datum"], "dauer": x["dauer"], "status": st, "audio": x["url"],
                     "beschreibung": x["beschreibung"][:300], "verfuegbar_bis": "", "cover": x["cover"] or f["cover"]})
    return {"id": fid, "titel": f["titel"], "sender": f["autor"], "beschreibung": f["beschreibung"], "cover": f["cover"],
            "gesamt": len(f["folgen"]), "abo": fid in zustand["abos"], "folgen": raus}


def pc_details(wid):
    _, fid, gh = wid.split(":", 2)
    f = feed_lesen(fid)
    x = next((x for x in f["folgen"] if hashlib.sha1(x["guid"].encode()).hexdigest()[:12] == gh), None)
    if not x:
        raise RuntimeError("Folge nicht mehr im Feed")
    return {"radio": True, "titel": f["titel"], "folge": x["titel"], "sender": f["autor"], "datum": x["datum"] or dt.date.today().isoformat(),
            "beschreibung": x["beschreibung"], "sendung_beschreibung": f["beschreibung"], "cover": x["cover"] or f["cover"],
            "sendung_cover": f["cover"], "quelle": "Podcast", "kategorie": "Podcast", "genre_tag": "Podcast",
            "jahr": (x["datum"] or "")[:4], "teile": [{"titel": x["titel"], "url": x["url"], "dauer": x["dauer"]}]}


def pc_start():
    try:
        d = json.loads((HEIM / "podcast-katalog.json").read_text())
        podcasts.update(stand=d["stand"], liste=d["liste"])
    except (OSError, ValueError):
        pass

    def waechter():
        while True:
            if time.time() - podcasts["stand"] > KATALOG_ALTER:
                pc_katalog_bauen()
            time.sleep(1800)
    threading.Thread(target=waechter, daemon=True).start()


def lokale_datei(werk):
    """Pfad einer schon übertragenen Folge (für den Player der Webseite)."""
    for a in zustand["auftraege"].values():
        if a["werk"] != werk:
            continue
        if a.get("datei") and Path(a["datei"]).exists():
            return Path(a["datei"])
        if a.get("ordner") and ":" in a.get("titel", ""):      # ältere Übertragungen: Datei über den Folgentitel finden
            folge = norm(a["titel"].split(":", 1)[1])[:30]
            for d in Path(a["ordner"]).glob("*.*"):
                if d.suffix.lower() in (".mp3", ".m4a") and folge and folge in norm(d.stem):
                    return d
    return None
