#!/bin/bash
# Build the Last Hope Radio mod (catalog + segmented audio + sound script) and install it as a REAL COPY into
# ~/Zomboid/mods/LastHopeRadio/ (PZ can't load scripts/sounds through a symlinked mod folder).
# Only touches that one folder. Uninstall: rm -rf ~/Zomboid/mods/LastHopeRadio
set -e
HERE="$(dirname "$(readlink -f "$0")")"
SRC="$HERE/Contents/mods/LastHopeRadio"
DST="$HOME/Zomboid/mods/LastHopeRadio"
PY="${FOURIER_MUSIC:-$HOME/ai/FourierMusic}/.venv/bin/python"
[ -x "$PY" ] || PY=python3
"$PY" "$HERE/../pipeline/build_catalog.py" --mod "$SRC/42" "$@"
[ -L "$DST" ] && rm "$DST"
mkdir -p "$DST"
rsync -a --delete "$SRC/" "$DST/"
echo "installed copy -> $DST"
[ -e "$HOME/Zomboid/mods/SurvivorRadio" ] && echo "NOTE: old pre-rename install still exists at ~/Zomboid/mods/SurvivorRadio -- remove it yourself (rm -rf) so both mods do not load."
