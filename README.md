# LiMby

Eigene Kodi-Oberfläche für Emby, gebaut für Fire TV / Android TV mit Kodi 21. Gestaltet nach Apples tvOS-Richtlinien.
Die Oberfläche hat eine 4:3-Fläche (960 × 720) für Röhrenfernseher, eine 16:9-Fassung baut `tools/breit169.py`.

> Der Verlauf dieses Repos beginnt mit einem bereinigten Schnappschuss. Private Daten (Adressen, Namen) wurden entfernt.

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
