#!/usr/bin/env bash
# Start the music test's background jobs again after a logout or reboot (they are transient user services).
# Jobs that already run are left alone. "start_yue2.sh web sync" leaves this PC's own renderer off.
cd "$(dirname "$0")/.." || exit 1
R=$PWD
for u in ${@:-web sync render}; do
  case $u in
    web) cmd=(pipeline/compare_web.py) ;;
    radio) cmd=(pipeline/web_radio.py --port 8100) ;;      # the station player
    sync) cmd=(pipeline/runpod_render.py sync) ;;
    render) cmd=(pipeline/render_yue2.py) ;;
    redo) cmd=(pipeline/redo_yue2.py) ;;                  # flagged songs again, does its own checks
    scores) cmd=(pipeline/song_scores.py --follow) ;;     # these three not next to render: too little GPU memory
    tune0) cmd=(pipeline/tune_check.py --follow --part 0/2) ;;
    tune1) cmd=(pipeline/tune_check.py --follow --part 1/2) ;;
    *) echo "unknown job: $u"; exit 1 ;;
  esac
  if systemctl --user is-active -q lhr-yue2-$u; then echo "$u: already running"; continue; fi
  systemctl --user reset-failed lhr-yue2-$u 2>/dev/null
  systemd-run -q --user --unit=lhr-yue2-$u --working-directory="$R" -p StandardOutput=append:"$R/build/yue2/$u.log" \
    -p StandardError=append:"$R/build/yue2/$u.log" -p TimeoutStopSec=60 -p Nice=10 \
    --setenv=PATH="$PATH" --setenv=PYTHONUNBUFFERED=1 /usr/bin/python3 "${cmd[@]}" && echo "$u: started"
done
