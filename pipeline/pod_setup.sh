#!/bin/bash
# Runs ON a rented pod (sent there by runpod_render.py): installs ComfyUI and the models, then renders this pod's jobs.
# usage: pod_setup.sh <pod id> <max hours>
set -e
cd /workspace/lhr
POD="$1"; HOURS="$2"
# ssh sessions don't get the pod's variables; the pod-scoped API key lets the pod stop itself (and nothing else)
export RUNPOD_API_KEY="$(tr '\0' '\n' < /proc/1/environ | sed -n 's/^RUNPOD_API_KEY=//p')"
stop_pod() { sync; runpodctl pod stop "$POD" || runpodctl stop pod "$POD"; }
( sleep "$(awk "BEGIN{print int($HOURS*3600)}")"; echo "time limit reached"; stop_pod ) &   # whatever else happens
trap 'echo "worker ended rc=$?"; echo ended > state; sleep 60; stop_pod' EXIT
echo setup > state
export DEBIAN_FRONTEND=noninteractive
command -v rsync ffmpeg >/dev/null && command -v ffmpeg >/dev/null || { apt-get update -qq; apt-get install -y -qq rsync ffmpeg git >/dev/null; }
C=.cache/yue2/ComfyUI
[ -d $C ] || git clone -q --depth 1 --branch v0.49.0 https://github.com/comfyanonymous/ComfyUI.git $C
[ -x $C/venv/bin/python ] || python3 -m venv --system-site-packages $C/venv     # reuses the image's PyTorch
$C/venv/bin/pip install -q -r $C/requirements.txt faster-whisper scipy
M=$PWD/.cache/yue2/models
printf 'lhr:\n  base_path: %s\n  checkpoints: checkpoints\n  audio_encoders: audio_encoders\n  diffusion_models: diffusion_models\n  text_encoders: text_encoders\n  vae: vae\n' "$M" > $C/extra_model_paths.yaml
while read -r sum path url; do
  mkdir -p "$M/$(dirname "$path")"
  ( [ -f "$M/$path.ok" ] || { curl -fL -sS --retry 10 --retry-all-errors -C - -o "$M/$path" "$url" \
      && echo "$sum  $M/$path" | sha256sum -c --quiet && touch "$M/$path.ok"; } ) &
  pids="$pids $!"
done < models.txt
for p in $pids; do wait "$p"; done
echo rendering > state
$C/venv/bin/python pipeline/pod_worker.py
