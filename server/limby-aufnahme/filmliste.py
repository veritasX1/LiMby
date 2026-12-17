#!/usr/bin/env python3
"""Verzeichnis aller Mediatheken für LiMby
Dokumentationen und Shows filtern“).

Lädt die komplette MediathekView-Filmliste (liste.mediathekview.de/Filmliste-akt.xz, ~80 MB, ~700 000 Einträge),
liest sie Stück für Stück (wenig Speicher) und schreibt eine SQLite-Datenbank:
  filme(id, sender, thema, titel, beschreibung, zeit, dauer, groesse, url, url_hd, url_klein, url_ut, seite)
  sendungen(sender, thema, rubrik, anzahl, neueste, bild_id)       – eine Zeile je Sendung (Thema) und Sender
Rubriken nach nachvollziehbaren Regeln (Sendername, Thema, Adresse der Senderseite, Titel, Dauer), keine KI.
Aufruf: filmliste.py [ziel.db] [quelle.xz]  – baut in <ziel>.neu und tauscht erst am Ende aus.
"""
import hashlib
import json
import lzma
import os
import re
import sqlite3
import sys
import time
import urllib.request
from collections import defaultdict

QUELLE = "https://liste.mediathekview.de/Filmliste-akt.xz"
UA = "LiMby-Archiv/1 (privat)"
RUBRIKEN = ["Serien", "Filme", "Dokumentationen", "Shows", "Kinder", "Sport", "Nachrichten & Magazine", "Weiteres"]

# ---- Regeln (Reihenfolge = Vorrang) ----------------------------------------------------------------------------
KINDER_SENDER = {"KiKA", "ZDF-tivi"}
W = lambda *w: re.compile(r"(?:" + "|".join(w) + r")", re.I)  # noqa: E731
KINDER = W(r"\bkinder", r"sandmann", r"sendung mit der maus", r"\blogo!", r"\bkika\b", r"wissen macht ah", r"löwenzahn",
           r"checker", r"pur\+", r"die maus", r"biene maja", r"tigerenten", r"schloss einstein", r"\bfeuerwehrmann sam")
SPORT = W(r"sport", r"fußball", r"fussball", r"bundesliga", r"biathlon", r"ski\b", r"skispringen", r"handball", r"tennis",
          r"olympi", r"wintersport", r"formel", r"radsport", r"leichtathletik", r"boxen", r"eishockey", r"basketball",
          r"\bwm\b", r"\bem\b", r"champions league", r"league", r"dfb-pokal", r"die finals", r"sportclub", r"sportschau", r"sportstudio")
NACHRICHTEN = W(r"tagesschau", r"tagesthemen", r"\bheute\b(?!-show| show)", r"heute journal", r"nachrichten", r"journal\b",
                r"morgenmagazin", r"mittagsmagazin", r"\bmagazin\b", r"aktuell", r"brisant", r"panorama", r"monitor\b",
                r"frontal", r"plusminus", r"\bmarkt\b", r"report\b", r"kontraste", r"fakt\b", r"hallo deutschland",
                r"drehscheibe", r"leute heute", r"exakt", r"umschau", r"abendschau", r"landesschau", r"lokalzeit",
                r"hessenschau", r"buten un binnen", r"sachsenspiegel", r"thüringen journal", r"nordmagazin",
                r"schleswig-holstein magazin", r"hamburg journal", r"wetter", r"presseclub", r"bericht aus",
                r"interview", r"pressekonferenz", r"phoenix vor ort", r"phoenix runde", r"im dialog", r"zib\b",
                r"tagesgespräch", r"buffet", r"kaffee oder tee", r"wir im saarland", r"service", r"marktcheck", r"parlament",
                r"der tag\b", r"natürlich!", r"live\b", r"direkt\b", r"spezial", r"xpress", r"update", r"politbarometer",
                r"zur sache", r"wirtschaft", r"zdfheute", r"volle kanne", r"mittendrin", r"retro", r"wochenspiegel", r"europamagazin", r"weltspiegel", r"auslandsjournal",
                r"kulturzeit", r"titel, thesen", r"ttt\b", r"aspekte", r"verbrauch", r"ratgeber", r"service:")
SHOWS = W(r"show", r"quiz", r"\btalk", r"lanz", r"maischberger", r"illner", r"hart aber fair", r"anne will", r"caren miosga",
          r"extra 3", r"magazin royale", r"comedy", r"kabarett", r"satire", r"die anstalt", r"nuhr", r"ladies night",
          r"gala\b", r"wer weiß denn sowas", r"gefragt", r"bares für rares", r"fernsehgarten", r"hitparade", r"schlager",
          r"konzert", r"musik", r"festival", r"carmen nebel", r"florian silbereisen", r"klein gegen groß", r"verstehen sie spaß",
          r"wetten, dass", r"spiel\b", r"rateshow", r"kochen", r"küchen", r"lafer", r"die küchenschlacht",
          r"inas nacht", r"nachtcafé", r"riverboat", r"3 nach 9", r"kölner treff", r"tietjen", r"stratmanns", r"live after",
          r"mitternachtsspitzen", r"eurovision", r"song contest", r"rockpalast", r"kunst \+ krempel", r"klassik", r"pufpaff", r"jetzt erst recht", r"dings vom dach", r"quizduell", r"strassen stars",
          r"zdf-fernsehgarten", r"sing", r"karneval", r"fastnacht", r"fasching", r"party")
DOKU = W(r"doku", r"dokumentation", r"reportage", r"terra x", r"zdfinfo", r"planet e", r"37°", r"geschichte", r"natur",
         r"universum", r"erlebnis erde", r"expedition", r"wissen", r"\bwelt\b", r"reise", r"von oben", r"länder", r"tiere?\b",
         r"wildes", r"abenteuer", r"geo\b", r"360°", r"xenius", r"quarks", r"planet wissen", r"w wie wissen", r"nano\b",
         r"scobel", r"leschs kosmos", r"die story", r"die reportage", r"exclusiv im ersten", r"die spur", r"history", r"zeitreise",
         r"mdr zeitreise", r"spuren", r"biograf", r"porträt", r"der vorfall", r"true crime", r"im einsatz", r"hautnah",
         r"\bdie bahn", r"eisenbahn", r"mythen", r"großstadt", r"stadt, land", r"gesundheit", r"medizin", r"\bdoc\b", r"mensch\b",
         r"menschen", r"lebens", r"alltag", r"heimat", r"landfrauen", r"unser land", r"arte entdeckung", r"re:", r"arte re",
         r"plötzlich", r"ich bin", r"wir sind", r"die nordreportage", r"7 tage", r"feature", r"betrifft", r"die großen")
FILM_THEMA = W(r"\bfilm", r"kino", r"spielfilm", r"fernsehfilm", r"herzkino", r"sonntagskrimi", r"samstagskrimi", r"komödie",
               r"filmmittwoch", r"filme im ersten", r"montagskino", r"kinofilm", r"thriller", r"liebesfilm", r"märchen",
               r"der fernsehfilm", r"debüt", r"kleines fernsehspiel", r"shooting stars", r"lola")
SERIE_THEMA = W(r"serie", r"krimi", r"tatort", r"polizeiruf", r"soko", r"rosenheim", r"in aller freundschaft", r"rote rosen",
                r"sturm der liebe", r"lindenstraße", r"um himmels willen", r"der bergdoktor", r"die bergretter", r"der alte",
                r"letzte spur", r"wapo", r"großstadtrevier", r"notruf hafenkante", r"hubert", r"watzmann", r"heiter bis tödlich",
                r"morden im norden", r"die kanzlei", r"der kriminalist", r"der staatsanwalt", r"ein fall für zwei",
                r"jenseits der spree", r"bettys diagnose", r"die rettungsflieger", r"marie fängt feuer", r"dahoam",
                r"sitcom", r"staffel", r"mini-serie", r"miniserie", r"drama", r"soap", r"telenovela")
SEITE = [(re.compile(r"/(?:kinder|kika|tivi|kindernetz)/"), "Kinder"), (re.compile(r"/sport"), "Sport"),
         (re.compile(r"/(?:serien|serie)/"), "Serien"), (re.compile(r"/(?:filme|film|kino|fernsehfilm)/"), "Filme"),
         (re.compile(r"/(?:dokumentation|doku|reportage|wissen|geschichte|natur|reise)/"), "Dokumentationen"),
         (re.compile(r"/(?:show|comedy|unterhaltung|kabarett|satire|musik|quiz)/"), "Shows"),
         (re.compile(r"/(?:nachrichten|politik|magazin|verbraucher|ratgeber|kultur)/"), "Nachrichten & Magazine")]
NUMMER = re.compile(r"\(S\d{1,2}/E\d{1,4}\)|\bS\d{1,2}E\d{1,3}\b|\(\d{1,3}/\d{1,3}\)|\bfolge\s*\d+", re.I)   # S2026/E117 = Jahr, keine Serie
DOKU_TEXT = re.compile(r"\bdoku|dokumentation|reportage|dokumentarfilm", re.I)


# Sammelthemen, unter denen ein Sender viele Serien zusammenfasst → Serie aus dem Titel holen, Rubrik fest
SAMMEL = {("ARTE.DE", "Fernsehfilme und Serien - Serien"): "Serien", ("ARTE.DE", "Fernsehfilme und Serien - Kurz und witzig"): "Serien"}
SERIENNAME = re.compile(r"\s+-\s+Staffel\s+\d+|\s*\(\d+/\d+\)|\s+-\s+|\s*\((?:Originalversion|mit Untertitel|Audiodeskription)")
FEST = {}


def sammel_thema(sender, thema, titel):
    if (sender, thema) in SAMMEL:
        neu = SERIENNAME.split(titel, 1)[0].strip() or thema
        FEST[(sender, neu)] = SAMMEL[(sender, thema)]
        return neu
    return thema


def rubrik(sender, thema, eintraege, anzahl=0):
    """eintraege: Liste (titel, dauer, seite, beschreibung) einer Sendung. Liefert eine Rubrik aus RUBRIKEN."""
    titel = " ".join(e[0] for e in eintraege[:30])
    dauern = sorted(e[1] for e in eintraege)
    median = dauern[len(dauern) // 2] if dauern else 0
    nummern = sum(1 for e in eintraege if NUMMER.search(e[0]))
    if (sender, thema) in FEST:
        return FEST[(sender, thema)]
    if sender in KINDER_SENDER or KINDER.search(thema):
        return "Kinder"
    if SPORT.search(thema):
        return "Sport"
    # Senderseite verrät die Rubrik oft (ZDF, 3sat, arte, KiKA …)
    stimmen = defaultdict(int)
    for e in eintraege[:40]:
        for muster, r in SEITE:
            if muster.search(e[2] or ""):
                stimmen[r] += 1
                break
    if stimmen:
        r, n = max(stimmen.items(), key=lambda x: x[1])
        if n >= max(2, len(eintraege[:40]) // 3):
            return r
    if FILM_THEMA.search(thema) and median >= 55 * 60:
        return "Filme"
    if NACHRICHTEN.search(thema):
        return "Nachrichten & Magazine"
    if SHOWS.search(thema):
        return "Shows"
    if SERIE_THEMA.search(thema) or (nummern >= max(2, len(eintraege) // 3) and median >= 18 * 60 and not DOKU.search(thema)):
        return "Serien"
    if DOKU.search(thema):
        return "Dokumentationen"
    if anzahl >= 150:                                                    # tägliche Sendung → Magazin
        return "Nachrichten & Magazine"
    if sum(1 for e in eintraege if DOKU_TEXT.search(e[3] or "")) >= max(1, len(eintraege) * 0.3):
        return "Dokumentationen"
    if len(eintraege) == 1 and median >= 70 * 60:
        return "Filme"
    if median <= 8 * 60:
        return "Weiteres"
    return "Weiteres"


def _url(basis, rel):
    if not rel:
        return ""
    if "|" in rel:
        n, rest = rel.split("|", 1)
        try:
            return basis[:int(n)] + rest
        except ValueError:
            return ""
    return rel


def _dauer(s):
    try:
        h, m, sek = (int(x) for x in s.split(":"))
        return h * 3600 + m * 60 + sek
    except ValueError:
        return 0


def eintraege(strom):
    """Liest die Filmliste stückweise und liefert die "X"-Zeilen als Listen."""
    dec = json.JSONDecoder()
    puffer = ""
    while True:
        teil = strom.read(1 << 20)
        if teil:
            puffer += teil.decode("utf-8", "replace")
        while True:
            i = puffer.find('"X":')
            if i < 0:
                break
            try:
                wert, ende = dec.raw_decode(puffer, i + 4)
            except ValueError:
                break                                                   # Zeile noch nicht komplett
            yield wert
            puffer = puffer[ende:]
        if not teil:
            return
        if len(puffer) > 50_000_000:
            raise RuntimeError("Filmliste unlesbar")


def bauen(ziel, quelle=None):
    t0 = time.time()
    neu = ziel + ".neu"
    if os.path.exists(neu):
        os.remove(neu)
    if quelle:
        roh = open(quelle, "rb")
    else:
        roh = urllib.request.urlopen(urllib.request.Request(QUELLE, headers={"User-Agent": UA}), timeout=120)
    db = sqlite3.connect(neu)
    db.execute("pragma journal_mode=off")
    db.execute("pragma synchronous=off")
    db.execute("""create table filme(id text primary key, sender text, thema text, titel text, beschreibung text, zeit integer,
                  dauer integer, groesse integer, url text, url_hd text, url_klein text, url_ut text, seite text)""")
    sender = thema = ""
    zeilen, n = [], 0
    gruppen = defaultdict(list)
    zaehler = defaultdict(int)
    for x in eintraege(lzma.open(roh)):
        if len(x) < 17:
            continue
        sender = x[0] or sender
        thema = x[1] or thema
        titel, url = x[2], x[8]
        if not url or not titel:
            continue
        thema_neu = sammel_thema(sender, thema, titel)
        dauer = _dauer(x[5])
        i = hashlib.sha1(f"{sender}|{thema}|{titel}|{dauer}".encode()).hexdigest()[:14]   # = mediathek.eid() (Originalthema)
        try:
            zeit = int(x[16] or 0)
        except ValueError:
            zeit = 0
        try:
            mb = int(x[6] or 0)
        except ValueError:
            mb = 0
        zeilen.append((i, sender, thema_neu, titel, x[7][:1500], zeit, dauer, mb * 1_000_000, url, _url(url, x[14]),
                       _url(url, x[12]), x[10], x[9]))
        g = gruppen[(sender, thema_neu)]
        if len(g) < 60:
            g.append((titel, dauer, x[9], x[7][:300]))
        zaehler[(sender, thema_neu)] += 1
        n += 1
        if len(zeilen) >= 5000:
            db.executemany("insert or ignore into filme values(?,?,?,?,?,?,?,?,?,?,?,?,?)", zeilen)
            zeilen = []
    db.executemany("insert or ignore into filme values(?,?,?,?,?,?,?,?,?,?,?,?,?)", zeilen)
    db.execute("create index f_st on filme(sender, thema, zeit)")
    db.execute("create index f_zeit on filme(zeit)")
    db.execute("create table sendungen(sender text, thema text, rubrik text, anzahl integer, neueste integer, bild_id text, "
               "primary key(sender, thema))")
    for (s, t), g in gruppen.items():
        db.execute("insert into sendungen(sender, thema, rubrik) values(?,?,?)", (s, t, rubrik(s, t, g, zaehler[(s, t)])))
    bis = int(time.time()) + 60 * 86400                                   # Tippfehler der Sender (Jahr 2204) nicht als „neu“ werten
    db.execute("""update sendungen set anzahl = (select count(*) from filme f where f.sender = sendungen.sender and f.thema = sendungen.thema),
                  neueste = (select max(zeit) from filme f where f.sender = sendungen.sender and f.thema = sendungen.thema and f.zeit <= ?)""",
               (bis,))
    db.execute("""update sendungen set bild_id = (select id from filme f where f.sender = sendungen.sender and f.thema = sendungen.thema
                  and f.zeit <= ? order by zeit desc limit 1)""", (bis,))
    db.execute("""update sendungen set bild_id = (select id from filme f where f.sender = sendungen.sender and f.thema = sendungen.thema
                  limit 1) where bild_id is null""")
    db.execute("create index s_r on sendungen(sender, rubrik, neueste)")
    db.execute("create table stand(wert integer)")
    db.execute("insert into stand values(?)", (int(time.time()),))
    db.commit()
    db.close()
    os.replace(neu, ziel)
    return n, round(time.time() - t0)


if __name__ == "__main__":
    ziel = sys.argv[1] if len(sys.argv) > 1 else "/srv/limby/limby-mediathek/filmliste.db"
    os.makedirs(os.path.dirname(ziel), exist_ok=True)
    n, s = bauen(ziel, sys.argv[2] if len(sys.argv) > 2 else None)
    print(f"{n} Einträge in {s} s → {ziel}", flush=True)
