#!/usr/bin/env bash
# Build the synthetic catalog, run the full scheduler simulation on it, then smoke-test the real pilot catalog.
# Usage: run.sh [seed]   (exit non-zero if anything fails)
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SEED="${1:-1}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# build_catalog.py needs numpy + ffmpeg: use $SRS_PYTHON, else python3 if it has numpy, else the FourierMusic venv.
PY="${SRS_PYTHON:-}"
if [ -z "$PY" ]; then
    for cand in python3 "${FOURIER_MUSIC:-$HOME/ai/FourierMusic}/.venv/bin/python"; do
        if "$cand" -c 'import numpy' >/dev/null 2>&1; then PY="$cand"; break; fi
    done
fi
[ -n "$PY" ] || { echo "no python with numpy found (set SRS_PYTHON)"; exit 1; }

echo "### Synthetic catalog"
python3 "$HERE/make_synth_catalog.py" "$WORK/synth.lua" || exit 1
echo
echo "### Full simulation (30 game days, seed $SEED)"
luajit "$HERE/sim.lua" "$WORK/synth.lua" "$SEED" 30 full
FULL=$?

echo
echo "### True Music mix (30 fake songs, share 30)"
luajit "$HERE/tm_test.lua" "$WORK/synth.lua" test "$SEED" 30
TM=$?

echo
echo "### Pilot catalog smoke test (2 game days)"
"$PY" "$HERE/../build_catalog.py" --mod "$WORK/mod/42" > "$WORK/build.log" 2>&1 || { cat "$WORK/build.log"; exit 1; }
luajit "$HERE/sim.lua" "$WORK/mod/42/media/lua/shared/LastHopeRadio/SRS_Catalog.lua" "$SEED" 2 smoke
SMOKE=$?

echo
if [ "$FULL" -eq 0 ] && [ "$TM" -eq 0 ] && [ "$SMOKE" -eq 0 ]; then echo "RUN OK"; exit 0; fi
echo "RUN FAILED (full=$FULL truemusic=$TM smoke=$SMOKE)"; exit 1
