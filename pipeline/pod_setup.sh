#!/bin/bash
# Runs ON a rented pod (sent there by runpod_render.py): installs ComfyUI and the models, then renders this pod's jobs.
# usage: pod_setup.sh <pod id> <max hours>
set -e
cd /workspace/lhr
POD="$1"; HOURS="$2"
# ssh sessions don't get the pod's variables; the pod-scoped API key lets the pod stop itself (and nothing else)
export RUNPOD_API_KEY="$(tr '\0' '\n' < /proc/1/environ | sed -n 's/^RUNPOD_API_KEY=//p')"
stop_pod() { sync; runpodctl pod stop "$POD" || runpodctl stop pod "$POD"; }
# time limit, whatever else happens; runpod_render.py can move it by replacing the file
[ -s deadline ] || awk "BEGIN{print systime()+int($HOURS*3600)}" > deadline 2>/dev/null || echo $(( $(date +%s) + 3600 )) > deadline
( while [ "$(date +%s)" -lt "$(cut -d. -f1 deadline)" ]; do sleep 30; done; echo "time limit reached"; stop_pod ) &
trap 'echo "worker ended rc=$?"; echo ended > state; sleep 60; stop_pod' EXIT
echo setup > state
export DEBIAN_FRONTEND=noninteractive
command -v rsync ffmpeg >/dev/null && command -v ffmpeg >/dev/null || { apt-get update -qq; apt-get install -y -qq rsync ffmpeg git >/dev/null; }
C=.cache/yue2/ComfyUI
mkdir -p .cache/yue2
# /workspace is a network disk: fine for the big model files, very slow for thousands of small ones, so the program
# itself lives on the pod's own disk
[ -e $C ] || { mkdir -p /root/ComfyUI; ln -sfn /root/ComfyUI $C; }
M=$PWD/.cache/yue2/models
# ComfyUI reads about 20 GB of models again for every song: from RAM that costs seconds, from the network disk ~35 s
if [ "$(df --output=avail -BG /dev/shm | tail -1 | tr -dc 0-9)" -ge 28 ] || [ -d /dev/shm/models ]; then
  [ -d $M ] && [ ! -d /dev/shm/models ] && cp -r $M /dev/shm/models
  M=/dev/shm/models
fi
echo "models in $M"
while read -r sum path url; do
  mkdir -p "$M/$(dirname "$path")"
  ( [ -f "$M/$path.ok" ] || { curl -fL -sS --retry 10 --retry-all-errors -C - -o "$M/$path" "$url" \
      && echo "$sum  $M/$path" | sha256sum -c --quiet && touch "$M/$path.ok"; } ) &
  pids="$pids $!"
done < models.txt
[ -f $C/main.py ] || git clone -q -c advice.detachedHead=false --depth 1 --branch v0.49.0 https://github.com/comfyanonymous/ComfyUI.git $C/
# own PyTorch, the version this PC uses: with the image's CUDA 12.9 build YuE2 runs about 5x slower
[ -x $C/venv/bin/python ] || uv venv -q --python 3.12 $C/venv
uv pip install -q --python $C/venv/bin/python "torch==2.16.0" torchvision -r $C/requirements.txt faster-whisper scipy
$C/venv/bin/python -c "import torch; print(torch.__version__, torch.cuda.is_available()); assert torch.cuda.is_available() and float(torch.version.cuda) >= 13"
printf 'lhr:\n  base_path: %s\n  checkpoints: checkpoints\n  audio_encoders: audio_encoders\n  diffusion_models: diffusion_models\n  text_encoders: text_encoders\n  vae: vae\n' "$M" > $C/extra_model_paths.yaml
for p in $pids; do wait "$p"; done
echo rendering > state
$C/venv/bin/python pipeline/pod_worker.py
