#!/usr/bin/env python3
"""Candidate replacements for the 16-sine radio sound, all WITHOUT the sine step, for the comparison page.

  clean    no radio filter, only mono 22 kHz and the usual loudness
  cleanq3  the same sound at Vorbis quality 3 instead of 5, to save space
  light    90-7500 Hz, light compression and drive
  classic  the current radio effect (music_fx, 90-5500 Hz) without the sines

usage: radio_variants.py            add missing versions to every finished song in build/yue2/songs
Files: build/yue2/songs/<id>/{old,new}_{clean,cleanq3,light,classic}.ogg, encoded like the in-game songs (q5) except cleanq3.
"""
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from srs_common import DEFAULT_BUILD, FM, ensure_main_venv, ffmpeg_encode  # noqa: E402
from srs_formats import SONG_OGG_ARGS  # noqa: E402

NAMES = ("clean", "cleanq3", "light", "classic")
Q3_ARGS = [*SONG_OGG_ARGS[:-1], "3"]


def make(render, out_dir, side):
    """-> {name: bytes}. Does nothing when the full-quality render was not kept."""
    if not render.exists():
        return {}
    sys.path.insert(0, str(FM / "radio"))
    import broadcast as b
    import numpy as np
    x = b.load(render)
    light = b.compress(b.band(x, 90, 7500), -20, 2)
    out = {"clean": b.norm(x, -20),
           "cleanq3": b.norm(x, -20),
           "light": b.norm(np.tanh(1.1 * b.norm(light, -17)) / 1.1, -20),
           "classic": b.music_fx(x)}
    sizes = {}
    for name in NAMES:
        p = out_dir / f"{side}_{name}.ogg"
        tmp = p.with_name("tmp_" + p.name)
        ffmpeg_encode(b.fade(out[name], 1.5, 4.0), tmp, Q3_ARGS if name == "cleanq3" else SONG_OGG_ARGS)
        os.replace(tmp, p)
        sizes[name] = p.stat().st_size
    return sizes


def add_to(d, info):
    """Make both sides' versions for one song and record loudness and size in its info dict."""
    from render_yue2 import lufs
    for side, render in (("old", DEFAULT_BUILD / "songs" / d.name / "render.flac"), ("new", d / "render.flac")):
        sizes = make(render, d, side)
        info[side]["ogg_bytes"] = sizes
        info[side]["lufs"].update({n: lufs(d / f"{side}_{n}.ogg") for n in sizes})
    return info


def backfill(d):
    from render_yue2 import write_json
    info = json.loads((d / "info.json").read_text())
    write_json(d / "info.json", add_to(d, info))
    return d.name


def main():
    ensure_main_venv()
    todo = [p.parent for p in sorted((DEFAULT_BUILD / "yue2/songs").glob("*/info.json"))
            if set(NAMES) - set(json.loads(p.read_text())["new"].get("ogg_bytes", {}))]
    with ProcessPoolExecutor(4) as ex:
        for name in ex.map(backfill, todo):
            print(name, flush=True)


if __name__ == "__main__":
    main()
