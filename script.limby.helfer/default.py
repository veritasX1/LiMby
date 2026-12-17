import sys

from resources.lib import aufnahme, limby, programm

ACTIONS = {
    "audio": limby.select_audio,
    "subtitle": limby.select_subtitle,
    "format": limby.select_format,
    "search": limby.search,
    "sender": lambda: limby.senderliste_aktualisieren(force=True),
    "ausgabe": limby.check_output,
    "programm": programm.programm_menue,
    "weitere": programm.weitere_sender,
    "gruppen": programm.tv_gruppen,
    "playlists": programm.playlists_menue,
    "aufnahmen": aufnahme.menue,
    "jetztaufnehmen": aufnahme.jetzt_aufnehmen,
    "installpvr": lambda: limby.xbmc.executebuiltin("InstallAddon(pvr.iptvsimple)", True),
}

if len(sys.argv) > 2 and sys.argv[1] == "folge":
    # folge <episodeid> [resume]: play it and queue the following episodes
    limby.folge_abspielen(sys.argv[2], len(sys.argv) > 3 and sys.argv[3] == "resume")
elif len(sys.argv) > 3 and sys.argv[1] == "zuprogramm":
    programm.zu_programm(sys.argv[2], sys.argv[3])
elif len(sys.argv) > 3 and sys.argv[1] == "playlist":
    programm.zu_playlist(sys.argv[2], sys.argv[3])
elif len(sys.argv) > 3 and sys.argv[1] == "hinzufuegen":
    programm.hinzufuegen(sys.argv[2], sys.argv[3])
elif len(sys.argv) > 2 and sys.argv[1] == "taste":
    programm.taste(sys.argv[2])
elif len(sys.argv) > 2 and sys.argv[1] == "sender":
    programm.sender_einschalten(sys.argv[2])
elif len(sys.argv) > 2 and sys.argv[1] == "detail":
    programm.detail_vorbereiten(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
elif len(sys.argv) > 2 and sys.argv[1] == "builtin":
    # development: tools/kodi.py runs Kodi builtins (e.g. ReloadSkin) through here
    limby.xbmc.executebuiltin(sys.argv[2])
elif len(sys.argv) > 1 and sys.argv[1] in ACTIONS:
    ACTIONS[sys.argv[1]]()
