#!/bin/bash
# usage: render_shot.sh SCRIPT SHOT FRAMES OUTNAME [samples]
cd "$(dirname "$0")"
S=$1; SHOT=$2; N=$3; NAME=$4; SAMP=${5:-64}
rm -rf out/frames_$NAME
~/apps/blender/blender -b --factory-startup -P $S -- --shot $SHOT --anim out/frames_$NAME --start 1 --end $N --samples $SAMP > out/$NAME.log 2>&1 || { echo "FAIL $NAME"; exit 1; }
ffmpeg -y -v error -framerate 30 -i out/frames_$NAME/f_%04d.png -c:v libx264 -crf 14 -pix_fmt yuv420p out/$NAME.mp4 && echo "OK $NAME"
