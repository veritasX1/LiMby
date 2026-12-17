#!/bin/bash
# Screenshot of the stick (wakes it first: JSON-RPC keys don't count as activity for Fire OS' screensaver).
# Usage: tools/bild.sh <file.png>
set -euo pipefail
D="adb -s ${STICK:?STICK=<ip>:5555 angeben}"
$D shell input keyevent KEYCODE_WAKEUP
sleep "${WARTEN:-1}"
$D exec-out screencap -p > "$1"
