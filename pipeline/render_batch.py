#!/usr/bin/env python3
"""Unattended batch render: every song (ACE loads once), then up to N re-rolls of QC-flagged songs with new seeds,
keeping whichever take scored best. Writes build/render_report.json.

usage: render_batch.py [--rerolls 2] [songs...]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "songs"
PY = sys.executable


def meta(sid):
    p = BUILD / sid / "meta.json"
    return json.loads(p.read_text()) if p.exists() else None


def score(m):
    """Higher is better: QC-clean first, then lyric score, then penalty for duration flags."""
    if not m:
        return -9
    s = (2 if m["qc"]["ok"] else 0) + (m.get("lyric_score") if m.get("lyric_score") is not None else 1.0)
    return s - 0.5 * sum("duration" in f for f in m["qc"]["flags"])


def run(args):
    print("+", " ".join(map(str, args)), flush=True)
    nv = Path(os.environ.get("FOURIER_MUSIC", Path.home() / "ai" / "FourierMusic")) / "engines/ACE-Step-1.5/.venv/lib/python3.12/site-packages/nvidia"
    env = dict(os.environ, LD_LIBRARY_PATH=":".join([str(nv / "cublas/lib"), str(nv / "cudnn/lib"),
                                                     os.environ.get("LD_LIBRARY_PATH", "")]))
    return subprocess.run([PY, str(ROOT / "pipeline" / "render_song.py"), *map(str, args)], env=env).returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("songs", nargs="*")
    ap.add_argument("--rerolls", type=int, default=2)
    a = ap.parse_args()
    paths = [Path(p) for p in a.songs] or sorted((ROOT / "content" / "songs").glob("*.fms"))
    t0 = time.time()
    run(paths)                                           # pass 1, whole batch
    ids = {p: p.stem for p in paths}
    for k in range(1, a.rerolls + 1):
        bad = [p for p in paths if (m := meta(ids[p])) is None or not m["qc"]["ok"]]
        print(f"== re-roll round {k}: {len(bad)} flagged", flush=True)
        for p in bad:
            sid = ids[p]
            d = BUILD / sid
            keep = d.with_name(sid + ".best")
            if d.exists() and score(meta(sid)) > score(meta(sid + ".best") if keep.exists() else None):
                shutil.rmtree(keep, ignore_errors=True)
                shutil.copytree(d, keep)
            m = meta(sid) or {}
            seed = (m.get("seed") or 1) + 7919 * k
            run([p, "--force", "--seed", seed])
            if keep.exists():                            # restore the better take
                kb = json.loads((keep / "meta.json").read_text())
                if score(kb) > score(meta(sid)):
                    shutil.rmtree(d)
                    shutil.copytree(keep, d)
                shutil.rmtree(keep)
    rep = {}
    for p in paths:
        m = meta(ids[p])
        rep[ids[p]] = None if m is None else {"ok": m["qc"]["ok"], "flags": m["qc"]["flags"], "s": m["ms"] / 1000,
                                              "lyric": m.get("lyric_score"), "seed": m.get("seed")}
    (ROOT / "build" / "render_report.json").write_text(json.dumps(rep, indent=1))
    ok = sum(1 for v in rep.values() if v and v["ok"])
    print(f"== done in {(time.time() - t0) / 3600:.2f} h: {ok}/{len(rep)} clean, "
          f"{sum(1 for v in rep.values() if v is None)} failed", flush=True)


if __name__ == "__main__":
    main()
