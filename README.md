<p align="center">
  <img src="docs/bilder/symbol.svg" width="112" alt="">
</p>

<h1 align="center">LiMby</h1>

<p align="center">
  <b>Fernsehen wie mit Apple TV – Kodi-Oberfläche für Emby, mit Mediatheken und eigenem Aufnahme-Server.</b><br>
  Kodi 21 · Fire TV und Android TV · 4:3 und 16:9 · GPL-3.0<br>
  <a href="https://lisoftware.de/limby/">lisoftware.de/limby</a>
</p>

<p align="center">
  <a href="https://github.com/veritasX1/LiMby/releases/download/v0.1.0/LiMby-0.1.0.zip"><b>⬇ Kodi-Add-ons herunterladen</b></a> · LiMby-0.1.0.zip<br>
  <sub>SHA-256 29d2f2686367375ed4dbb870f17b55c60609a4fcbbbdaa0d4b0ab5e86215de5a</sub><br>
  <sub><a href="https://github.com/veritasX1/LiMby/releases">alle Versionen</a> · auch auf <a href="https://lisoftware.de/limby/">lisoftware.de/limby</a></sub>
</p>

<p align="center">
  <img src="docs/bilder/02-livetv.jpg" width="820" alt="Live-TV: Sender mit laufender Sendung, eigene Programme">
</p>

<p align="center">
  <img src="docs/bilder/04-programm.jpg" width="405" alt="Programmübersicht für Live-TV">
</p>

## Was LiMby kann

LiMby macht aus Kodi auf dem Fire TV Stick eine Oberfläche nach Apples tvOS-Richtlinien. Filme und Serien kommen
von deinem Emby-Server, dazu Mediatheken, Sender und Radio.

- **Wie tvOS:** große Kacheln, klarer Fokus und ruhige Bewegung.
- **Live-TV** mit laufender Sendung und eigenen Sendern aus Programmen und Playlists.
- **Mediatheken** der öffentlich-rechtlichen Sender ansehen oder auf den eigenen Server laden.
- **Aufnehmen:** TV-Aufnahmen mit Programmübersicht, Hörbücher und Podcasts aus den Radioprogrammen – alles landet als Emby-Bibliothek.
- **Fernbedienung** beim Abspielen wie in der Emby-App: Tonspur, Untertitel, Bildformat.
- **4:3 und 16:9:** läuft auch am alten Röhrenfernseher oder breit am Flachbildschirm.
- **Suche** nach Filmen, Serien und Sendern mit der Bildschirmtastatur.

## Datenschutz

LiMby spricht nur mit deinem Emby- und deinem Aufnahme-Server. Was du ansiehst und aufnimmst, bleibt auf deinem
eigenen Server. Es gibt kein Konto bei uns.

## Grundsätze

Alle Li-Apps folgen demselben Kompass:

- **Privatsphäre:** Deine Daten bleiben auf deinem Gerät oder deinem eigenen Server.
- **Kontrolle:** Jede Funktion lässt sich abschalten, nichts geschieht ungefragt.
- **Einfachheit:** Bedienung nach Apples Human Interface Guidelines.
- **Kostenlos für immer:** keine Käufe, keine Abos, keine Werbung, keine Telemetrie.

## Laden

Alle Kodi-Add-ons als ZIP unter [Releases](https://github.com/veritasX1/LiMby/releases) oder auf [lisoftware.de/limby](https://lisoftware.de/limby/).
Entpacken und die Ordner in den Add-on-Ordner von Kodi kopieren, oder mit `tools/aufspielen.sh` aufs Gerät bringen.

## Teile

| Ordner | Inhalt |
|---|---|
| `skin.limby` | die Oberfläche |
| `script.limby.helfer` | Tonspur, Untertitel, Bildformat, Suche, Senderliste, eigene Programme/Playlists, Aufnahmen |
| `plugin.video.limby.mediathek` | öffentlich-rechtliche Mediatheken: ansehen oder auf den eigenen Server laden |
| `plugin.video.limby.sender` | eigene Sender (Programme, Playlists) |
| `resource.uisounds.limby` | nur der kurze Klick |
| `keymaps/limby.xml` | Fernbedienung beim Abspielen wie in der Emby-App |
| `server/limby-aufnahme` | eigener Aufnahme-Server (Python-Standardbibliothek + ffmpeg): TV-Aufnahmen, Mediathek-Downloads, Hörbücher/Podcasts, Live-Radio – legt alles in Emby-Bibliotheken ab |
| `tools/` | Grafiken erzeugen, aufspielen, Kodi fernsteuern |

## Aufnahmen und Mediathek

Beide Knöpfe brauchen einen eigenen Server mit `server/limby-aufnahme`:

1. Ordner nach `~/limby-aufnahme/` kopieren, Zielordner per Umgebungsvariablen setzen (`AUFNAHME_ZIEL`, `MEDIATHEK_FILME`,
   `MEDIATHEK_SERIEN`, `HOERBUCH_ZIEL`, `PODCAST_ZIEL` …; Vorgabe `/srv/limby/…`) und in Emby als Bibliotheken eintragen.
2. Für Emby-Benachrichtigungen einen Emby-API-Schlüssel nach `~/limby-aufnahme/emby-schluessel` legen (Rechte 600).
3. `limby-aufnahme.service` (und für das Mediathek-Verzeichnis `limby-filmliste.service/.timer`) als systemd-Benutzerdienst
   starten. Beim ersten Start entsteht `~/limby-aufnahme/token`; `link.txt` enthält den Link für die Webseite.
4. In Kodi unter *LiMby Helfer → Einstellungen* Adresse (`http://<server>:8775`) und Schlüssel (Inhalt von `token`) eintragen.

## Werkzeuge

```
STICK=<ip>:5555 tools/aufspielen.sh            # alles aufs Gerät (adb), Kodi neu starten
STICK=<ip>:5555 tools/aufspielen.sh --schnell  # nur die Oberfläche, Kodi lädt sie neu
STICK=<ip>:5555 BREIT=169 tools/aufspielen.sh  # 16:9-Fassung
tools/kodi.py labels System.CurrentWindow      # Kodi fernsteuern (über adb-Tunnel, Port 9090)
STICK=<ip>:5555 tools/bild.sh bild.png         # Bildschirmfoto
```

## Lizenz

GPL-3.0 (siehe `LICENSE`). Schrift Inter: SIL Open Font License 1.1 (`skin.limby/fonts/OFL.txt`).
Symbole der Senderkarten (`tools/karten.py`): Font Awesome 4 by Dave Gandy, SIL OFL 1.1.

Der Verlauf dieses Repos beginnt mit einem bereinigten Schnappschuss, um private Daten zu schützen.

---

LiMby ist ein privates, nichtkommerzielles Projekt von LiSoftware und steht in keiner Verbindung zu Apple Inc. oder Google.
Genannte Namen gehören ihren Inhabern. Es werden keine Grafiken oder Schriften von Apple mitgeliefert.
Alle Bilder zeigen erfundene Beispieldaten.
