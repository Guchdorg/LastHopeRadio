#!/bin/bash
# Install the spike mod as a real copy (PZ can't load scripts/sounds through a symlinked mod folder).
set -e
SRC="$(dirname "$(readlink -f "$0")")/Contents/mods/SurvivorRadioSpike/"
DST="$HOME/Zomboid/mods/SurvivorRadioSpike/"
[ -L "${DST%/}" ] && rm "${DST%/}"
mkdir -p "$DST"
rsync -a --delete "$SRC" "$DST"
echo "installed copy -> $DST"
