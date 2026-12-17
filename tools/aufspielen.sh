#!/bin/bash
# Puts LiMby on a Fire TV / Android TV device with Kodi (adb) and makes it Kodi's skin.
#   STICK=<ip>:5555 tools/aufspielen.sh   – the device address is required
#
#   tools/aufspielen.sh            full install: skin, helper, sounds, keymap, settings; restarts Kodi
#   tools/aufspielen.sh --schnell  skin only, then ReloadSkin() over JSON-RPC (Kodi keeps running)
#   BREIT=169 tools/aufspielen.sh  the 16:9 copy (tools/breit169.py) for a 16:9 screen
set -euo pipefail

HIER=$(cd "$(dirname "$0")/.." && pwd)
SKIN="$HIER/skin.limby"
if [ "${BREIT:-}" = "169" ]; then
    SKIN="$HIER/build/169/skin.limby"
    # some Fire TV models hold port 9090 (Amazon turnstile) – then let Kodi listen on 9091 (advancedsettings)
    KODIPORT=${KODIPORT:-9091}
elif [ -n "${BREIT:-}" ]; then
    echo "BREIT kennt nur 169" >&2; exit 1
fi
: "${STICK:?STICK=<ip>:5555 angeben (Adresse des Geräts)}"
K=/sdcard/Android/data/org.xbmc.kodi/files/.kodi
D="adb -s $STICK"

python3 "$HIER/tools/bauen.py" >/dev/null
[ "${BREIT:-}" = "169" ] && python3 -I "$HIER/tools/breit169.py" >/dev/null
adb connect "$STICK" >/dev/null
$D get-state >/dev/null
$D forward tcp:9090 tcp:${KODIPORT:-9090} >/dev/null     # tools/kodi.py always talks to local 9090

# With /data 90 % full Fire OS had emptied Kodi's unpacked assets – Kodi then stopped at
# „audioencoder.kodi.builtin.aac not installed“. Below 500 MB free: app caches trimmed first (no data lost), still too
# little: stop here instead of leaving a Kodi that does not start.
frei() { $D shell "df -k /data | tail -1" | awk '{print int($4 / 1024)}'; }
MB=$(frei)
if [ "$MB" -lt 500 ]; then
    echo "Nur $MB MB frei auf /data – App-Caches leeren"
    $D shell pm trim-caches 2G >/dev/null 2>&1 || true
    MB=$(frei)
    if [ "$MB" -lt 500 ]; then
        echo "Immer noch nur $MB MB frei auf /data – nicht aufgespielt (Kodi startet sonst womöglich nicht mehr)" >&2
        exit 1
    fi
fi
echo "/data: $MB MB frei"

if [ "${1:-}" = "--schnell" ]; then
    $D shell rm -rf "$K/addons/skin.limby"
    $D push "$SKIN" "$K/addons/" >/dev/null
    python3 -I "$HIER/tools/kodi.py" ReloadSkin
    exit 0
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

echo "Kodi anhalten"
$D shell am force-stop org.xbmc.kodi
sleep 2

echo "Add-ons kopieren"
for a in skin.limby script.limby.helfer plugin.video.limby.sender plugin.video.limby.mediathek resource.uisounds.limby; do
    $D shell rm -rf "$K/addons/$a"
    if [ "$a" = skin.limby ]; then $D push "$SKIN" "$K/addons/" >/dev/null; else $D push "$HIER/$a" "$K/addons/" >/dev/null; fi
done
$D push "$HIER/keymaps/limby.xml" "$K/userdata/keymaps/limby.xml" >/dev/null

echo "Einstellungen umstellen"
$D pull "$K/userdata/Database/Addons33.db" "$tmp/Addons33.db" >/dev/null
$D pull "$K/userdata/guisettings.xml" "$tmp/guisettings.xml" >/dev/null
$D pull "$K/userdata/addon_data/pvr.iptvsimple/instance-settings-1.xml" "$tmp/pvr.xml" >/dev/null 2>&1 || true
$D pull "$K/userdata/Database/TV46.db" "$tmp/TV46.db" >/dev/null 2>&1 || true
python3 -I - "$tmp" <<'EOF'
import re, sqlite3, sys
from pathlib import Path
tmp = Path(sys.argv[1])
db = sqlite3.connect(tmp / "Addons33.db")
for addon in ("skin.limby", "script.limby.helfer", "plugin.video.limby.sender", "plugin.video.limby.mediathek",
              "resource.uisounds.limby"):
    db.execute("insert or replace into installed(addonID,enabled,installDate,origin,disabledReason) "
               "values(?,1,datetime('now','localtime'),'',0)", (addon,))
db.commit()

gui = (tmp / "guisettings.xml").read_text(encoding="utf-8")
def setze(text, key, value):
    neu = f'<setting id="{key}">{value}</setting>'
    text, n = re.subn(rf'<setting id="{re.escape(key)}"[^>]*?(?:/>|>[^<]*</setting>)', neu, text)
    if n == 0:
        text = text.replace("</settings>", f"    {neu}\n</settings>")
    return text
for key, value in {
    "lookandfeel.skin": "skin.limby",
    "lookandfeel.soundskin": "resource.uisounds.limby",
    "lookandfeel.skinzoom": "0",
    "lookandfeel.font": "Default",
    "myvideos.selectaction": "3",        # OK on a film opens its detail page
    "videolibrary.flattentvshows": "1",  # single-season shows go straight to the episodes
    "videolibrary.showallitems": "false",
    "filelists.showparentdiritems": "false",
}.items():
    gui = setze(gui, key, value)
(tmp / "guisettings.xml").write_text(gui, encoding="utf-8")

pvr = tmp / "pvr.xml"
if pvr.exists():
    # second IPTV Simple instance "Mein Programm": Abendprogramm + playlists as channels, written by the
    # helper (eigene.m3u / eigene.xml). Only created once, so Kodi keeps its own changes to it.
    eigene = pvr.read_text(encoding="utf-8")
    def wert(text, key, value):
        return re.sub(rf'<setting id="{re.escape(key)}"[^>]*?(?:/>|>[^<]*</setting>)',
                      f'<setting id="{key}">{value}</setting>', text)
    ordner = "special://profile/addon_data/script.limby.helfer/"
    for key, value in {
        "kodi_addon_instance_name": "Mein Programm",
        "m3uPathType": "0", "m3uPath": ordner + "eigene.m3u", "m3uCache": "false",
        "m3uRefreshMode": "1", "m3uRefreshIntervalMins": "1",
        "startNum": "1", "numberByOrder": "false",
        "epgPathType": "0", "epgPath": ordner + "eigene.xml", "epgUrl": "", "epgCache": "false",
        "logoPathType": "0", "logoPath": "", "logoBaseUrl": "",
    }.items():
        eigene = wert(eigene, key, value)
    (tmp / "pvr2.xml").write_text(eigene, encoding="utf-8")
    # third instance "Rakuten" (fast.m3u / fast.xml, written by the helper every 4 h)
    fast = pvr.read_text(encoding="utf-8")
    for key, value in {
        "kodi_addon_instance_name": "Rakuten & Samsung",
        "m3uPathType": "0", "m3uPath": ordner + "fast.m3u", "m3uCache": "false",
        "m3uRefreshMode": "1", "m3uRefreshIntervalMins": "60",
        "startNum": "1", "numberByOrder": "false",
        "epgPathType": "0", "epgPath": ordner + "fast.xml", "epgUrl": "", "epgCache": "false",
        "logoPathType": "1", "logoPath": "", "logoBaseUrl": "",
    }.items():
        fast = wert(fast, key, value)
    (tmp / "pvr3.xml").write_text(fast, encoding="utf-8")

# channel order across the instances: own channels, Free TV, then Pluto/Rakuten (Kodi sorts by
# client priority while "backend channel order" is on; manual reordering is kept by Kodi)
tv = tmp / "TV46.db"
if tv.exists():
    t = sqlite3.connect(tv)
    for instanz, rang in ((2, 20), (1, 10), (3, 5)):
        t.execute("update clients set iPriority=? where sAddonID='pvr.iptvsimple' and iInstanceID=?", (rang, instanz))
    # group order for Kodi's own group lists (Kodi sorts by iPosition once one is > 0): all channels, own,
    # Free TV, its categories, then Pluto/Rakuten/Samsung.
    gruppen = t.execute("select idGroup, sName, iGroupType from channelgroups where bIsRadio=0").fetchall()
    if gruppen:
        vorn = ["Mein Programm", "Fernsehen"]
        quelle = {"Pluto": 0, "Rakuten": 1, "Samsung": 2}
        def rang(g):
            kennung, name, art = g
            if art == 1:
                return (0, 0, "")
            if name in vorn:
                return (1, vorn.index(name), "")
            return (2, quelle.get(name.split(":")[0], 3), name.lower())
        for position, (kennung, _, _) in enumerate(sorted(gruppen, key=rang), 1):
            t.execute("update channelgroups set iPosition=? where idGroup=?", (position, kennung))
    t.commit()
EOF
$D push "$tmp/Addons33.db" "$K/userdata/Database/Addons33.db" >/dev/null
$D push "$tmp/guisettings.xml" "$K/userdata/guisettings.xml" >/dev/null
[ -f "$tmp/pvr.xml" ] && $D push "$tmp/pvr.xml" "$K/userdata/addon_data/pvr.iptvsimple/instance-settings-1.xml" >/dev/null
for n in 2 3; do
    if [ -f "$tmp/pvr$n.xml" ] && ! $D shell "[ -e $K/userdata/addon_data/pvr.iptvsimple/instance-settings-$n.xml ]"; then
        $D push "$tmp/pvr$n.xml" "$K/userdata/addon_data/pvr.iptvsimple/instance-settings-$n.xml" >/dev/null
    fi
done
[ -f "$tmp/TV46.db" ] && $D push "$tmp/TV46.db" "$K/userdata/Database/TV46.db" >/dev/null

echo "Kodi starten"
$D shell monkey -p org.xbmc.kodi -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
