#!/usr/bin/env python3
"""Runs ON a rented pod: render every job in jobs.json (made by runpod_render.py). See pod_setup.sh.

Output: out/<song id>/{render.flac, step1.ogg, words.json, job.json}, moved into place only when complete.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import render_song  # noqa: E402
import render_yue2 as Y  # noqa: E402

DONE = ROOT / "out"


def finish(job, files, gen_s):
    if render_song._whisper is None:
        from faster_whisper import WhisperModel
        render_song._whisper = WhisperModel(render_song.WHISPER_MODEL, device="cpu", compute_type="int8",
                                            cpu_threads=min(8, max(2, (os.cpu_count() or 4) - 2)))
    tmp = ROOT / "tmp" / job["id"]
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    shutil.move(files["save_final"], tmp / "render.flac")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(files["save_step1"]), "-c:a", "libvorbis", "-q:a", "6",
                    str(tmp / "step1.ogg")], check=True)
    files["save_step1"].unlink()
    sung = any(ln.strip() and not ln.startswith("[") for ln in job["lyrics"].splitlines())
    (tmp / "words.json").write_text(json.dumps(render_song.transcribe(tmp / "render.flac") if sung else []))
    (tmp / "job.json").write_text(json.dumps({"id": job["id"], "seed": job["seed"], "gen_s": gen_s}))
    DONE.mkdir(exist_ok=True)
    shutil.rmtree(DONE / job["id"], ignore_errors=True)
    tmp.rename(DONE / job["id"])
    print(f"{job['id']}: {gen_s:.0f}s", flush=True)


def main():
    (Y.OUT / "songs").mkdir(parents=True, exist_ok=True)
    comfy, in_a_row, futures, tried = None, 0, [], set()
    with ThreadPoolExecutor(1) as post:
        while True:
            # read again for every song: runpod_render.py replaces jobs.json when pods are added
            job = next((j for j in json.loads((ROOT / "jobs.json").read_text())
                        if j["id"] not in tried and not (DONE / j["id"] / "job.json").exists()), None)
            if job is None:
                break
            tried.add(job["id"])
            if in_a_row >= Y.MAX_FAILS_IN_A_ROW:
                print("too many failures in a row, giving up", flush=True)
                break
            try:
                if comfy is None or comfy.poll() is not None:
                    comfy = Y.start_comfy()
                t0 = time.time()
                files = Y.generate(Y.graph(job["id"], job["caption"], job["lyrics"], job["bpm"], job["secs"], job["seed"],
                                           job["meter"], job["key"]), comfy)
                futures.append((job["id"], post.submit(finish, job, files, time.time() - t0)))
                in_a_row = 0
            except Exception:  # noqa: BLE001
                in_a_row += 1
                print(f"{job['id']}: FAILED", flush=True)
                traceback.print_exc()
    for sid, f in futures:
        if f.exception():
            print(f"{sid}: FAILED {f.exception()!r}", flush=True)
    if comfy:
        comfy.terminate()


if __name__ == "__main__":
    main()
