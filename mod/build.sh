#!/bin/bash
# Build the Last Hope Radio mod (catalog + segmented audio + sound script) and install it as a REAL COPY into
# ~/Zomboid/mods/LastHopeRadio/ (PZ can't load scripts/sounds through a symlinked mod folder).
# Only touches that one folder. Uninstall: rm -rf ~/Zomboid/mods/LastHopeRadio
# On any branch other than main it installs a DEV copy instead: ~/Zomboid/mods/LastHopeRadioDev, with its own mod id
# (LastHopeRadioDev) and the name "Last Hope Radio (DEV: <branch>)", so it can't be mixed up with the released mod or the
# Workshop staging copy (~/Zomboid/Workshop/LastHopeRadio). Enable only one of them: they share the same Lua files.
set -e
HERE="$(dirname "$(readlink -f "$0")")"
SRC="$HERE/Contents/mods/LastHopeRadio"
BRANCH="$(git -C "$HERE" branch --show-current 2>/dev/null || true)"
DEV=""
if [ -n "$BRANCH" ] && [ "$BRANCH" != "main" ]; then DEV=1; fi
if [ -n "$DEV" ]; then DST="$HOME/Zomboid/mods/LastHopeRadioDev"; else DST="$HOME/Zomboid/mods/LastHopeRadio"; fi
PY="${FOURIER_MUSIC:-$HOME/ai/FourierMusic}/.venv/bin/python"
[ -x "$PY" ] || PY=python3
"$PY" "$HERE/../pipeline/build_catalog.py" --mod "$SRC/42" "$@"
[ -L "$DST" ] && rm "$DST"
mkdir -p "$DST"
rsync -a --delete "$SRC/" "$DST/"
if [ -n "$DEV" ]; then
    sed -i -e 's/^id=LastHopeRadio$/id=LastHopeRadioDev/' -e "s#^name=Last Hope Radio\$#name=Last Hope Radio (DEV: $BRANCH)#" "$DST/42/mod.info"
    grep -q '^id=LastHopeRadioDev$' "$DST/42/mod.info" || { echo "ERROR: dev mod id not set in $DST/42/mod.info"; exit 1; }
fi
echo "installed copy -> $DST"
[ -e "$HOME/Zomboid/mods/SurvivorRadio" ] && echo "NOTE: old pre-rename install still exists at ~/Zomboid/mods/SurvivorRadio -- remove it yourself (rm -rf) so both mods do not load." || true
