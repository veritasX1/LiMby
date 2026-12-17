"""Context menu entries of the guide and the channel lists (addon.xml, kodi.context.item): recordings."""
import sys

from resources.lib import aufnahme

AKTION = {
    "aufnehmen": aufnahme.aufnehmen,
    "serie": lambda: aufnahme.aufnehmen(serie=True),
    "streichen": aufnahme.streichen,
    "jetzt": aufnahme.jetzt_aufnehmen,
    "liste": aufnahme.menue,
}

if len(sys.argv) > 1 and sys.argv[1] in AKTION:
    AKTION[sys.argv[1]]()
