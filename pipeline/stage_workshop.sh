#!/bin/bash
# Stage the built mod as a Steam Workshop item for Project Zomboid's in-game uploader:
#   ~/Zomboid/Workshop/LastHopeRadio/{workshop.txt, preview.png, Contents/mods/LastHopeRadio/}
# Run `bash mod/build.sh` first. Upload from the game: main menu -> Workshop -> LastHopeRadio.
# NOTE: while both this folder and ~/Zomboid/mods/LastHopeRadio exist, the game can list the mod twice.
#       Pass --move to remove the ~/Zomboid/mods copy after staging (re-run mod/build.sh to get it back).
set -e
HERE="$(dirname "$(readlink -f "$0")")/.."
WS="$HOME/Zomboid/Workshop/LastHopeRadio"
mkdir -p "$WS/Contents/mods"
rsync -a --delete "$HERE/mod/Contents/mods/LastHopeRadio/" "$WS/Contents/mods/LastHopeRadio/"
cp "$HERE/promo/workshop.txt" "$WS/workshop.txt"
cp "$HERE/promo/art/preview.png" "$WS/preview.png"
echo "staged -> $WS ($(du -sh "$WS" | cut -f1))"
if [ "$1" = "--move" ] && [ -d "$HOME/Zomboid/mods/LastHopeRadio" ]; then
    rm -rf "$HOME/Zomboid/mods/LastHopeRadio"
    echo "removed the ~/Zomboid/mods copy (avoids a duplicate entry in the mod list)"
fi
