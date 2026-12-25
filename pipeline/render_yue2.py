#!/usr/bin/env python3
"""Music quality test: re-render every song with ACE-Step 1.5 XL SFT -> YuE2 cover (branch yue2-music-test).

Follows https://github.com/ElmoBoz/ComfyUI-2-or-3-Step-AceStep_YuE2 (workflow 1.4, two-step default) with our own
.fms prompts, through a private headless ComfyUI in .cache/yue2. Nothing under build/songs or mod/ is changed.

usage: render_yue2.py [--limit N] [song ids...]     no ids = all songs that have a current render, genres interleaved

Output: build/yue2/songs/<id>/{render.flac, step1.ogg, final.flac, words.json, meta.json, info.json}; info.json is
written last and marks the song as finished, so a restart carries on where it left off.
Pause: build/yue2/control.json {"pause": true} (the button on compare_web.py). It takes effect between songs, and the
models are then unloaded from the GPU. SIGTERM stops; the song in progress is redone on the next start.
"""
import argparse
import collections
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from srs_common import DEFAULT_BUILD, DEFAULT_CONTENT, FM, PROJECT, ensure_main_venv, sha  # noqa: E402
sys.path.insert(0, str(FM))   # ace_render (FourierMusic)

OLD = DEFAULT_BUILD / "songs"
OUT = DEFAULT_BUILD / "yue2"
COMFY = PROJECT / ".cache/yue2/ComfyUI"
PORT = 8189
URL = f"http://127.0.0.1:{PORT}"
MIN_FREE_GB = 25              # stop before the disk fills up
JOB_TIMEOUT = 45 * 60
MAX_FAILS_IN_A_ROW = 5
# Our .fms files name no key and the workflow needs one; spread them so the station isn't all in C major.
MAJOR = ["C major", "D major", "E major", "F major", "G major", "A major", "Bb major", "Eb major"]
MINOR = ["A minor", "B minor", "C minor", "D minor", "E minor", "F# minor", "G minor"]
DARK = re.compile(r"melancholy|tense")   # moods that get a minor key

stop = threading.Event()
_state = {"state": "starting", "message": "", "current": None, "done": 0, "total": 0, "failed": 0, "avg_s": None}
_state_lock = threading.Lock()


def write_json(path, obj):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1))
    os.replace(tmp, path)


def set_state(**kw):
    with _state_lock:
        _state.update(kw)
        write_json(OUT / "state.json", dict(_state, updated=time.time()))


def heartbeat():
    while not stop.wait(10):
        set_state()


def paused():
    try:
        return bool(json.loads((OUT / "control.json").read_text()).get("pause"))
    except (OSError, ValueError):
        return False


# ---- ComfyUI -------------------------------------------------------------------------------------------------
def api(path, body=None, timeout=30):
    req = urllib.request.Request(URL + path, None if body is None else json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def start_comfy():
    log = open(OUT / "comfyui.log", "a")
    p = subprocess.Popen([str(COMFY / "venv/bin/python"), "main.py", "--listen", "127.0.0.1", "--port", str(PORT),
                          "--disable-auto-launch", "--disable-all-custom-nodes"], cwd=COMFY, stdout=log, stderr=log)
    for _ in range(180):
        if p.poll() is not None:
            break
        try:
            api("/system_stats")
            return p
        except OSError:
            time.sleep(1)
    p.kill()
    raise RuntimeError("ComfyUI did not start, see build/yue2/comfyui.log")


def key_for(sid, mood):
    keys = MINOR if DARK.search(mood.lower()) else MAJOR
    return keys[int(sha(sid)[:8], 16) % len(keys)]


def graph(sid, caption, lyrics, bpm, secs, seed, meter, key):
    """The repo's workflow in API form: its default settings, second YuE2 pass off (as shipped)."""
    def n(cls, **inputs):
        return {"class_type": cls, "inputs": inputs}
    return {
        # step 1: ACE-Step 1.5 XL SFT
        "unet": n("UNETLoader", unet_name="acestep_v1.5_xl_sft_bf16.safetensors", weight_dtype="default"),
        "shift": n("ModelSamplingAuraFlow", model=["unet", 0], shift=3, sampling="flow"),
        "clip": n("DualCLIPLoader", clip_name1="qwen_0.6b_ace15.safetensors", clip_name2="qwen_4b_ace15.safetensors",
                  type="ace", device="default"),
        "vae": n("VAELoader", vae_name="ace_1.5_vae.safetensors"),
        "text": n("TextEncodeAceStepAudio1.5", clip=["clip", 0], tags=caption, lyrics=lyrics, seed=seed, bpm=bpm,
                  duration=secs, timesignature=meter, language="en", keyscale=key, generate_audio_codes=True,
                  cfg_scale=3.5, temperature=1.5, top_p=1.0, top_k=0, min_p=0.0),
        "neg": n("ConditioningZeroOut", conditioning=["text", 0]),
        "lat": n("EmptyAceStep1.5LatentAudio", seconds=secs, batch_size=1),
        "ks": n("KSampler", model=["shift", 0], seed=seed, steps=50, cfg=7.0, sampler_name="er_sde",
                scheduler="linear_quadratic", positive=["text", 0], negative=["neg", 0], latent_image=["lat", 0],
                denoise=1.0),
        "ace": n("VAEDecodeAudio", samples=["ks", 0], vae=["vae", 0]),
        "save_step1": n("SaveAudio", audio=["ace", 0], filename_prefix=f"lhr/{sid}_step1"),
        # step 2: YuE2 sings and plays it again from the melody SheetSage2 hears in step 1
        "yck": n("CheckpointLoaderSimple", ckpt_name="yue2_3b_int8_convrot.safetensors"),
        "enc": n("AudioEncoderLoader", audio_encoder_name="sheetsage2_bf16.safetensors"),
        "abc": n("SheetSage2AudioToABC", audio_encoder=["enc", 0], audio=["ace", 0], mode="melody"),
        "gen": n("YuE2GenerateMusic", clip=["yck", 1], style=caption, lyrics=lyrics, abc=["abc", 0], seed=seed,
                 mode="melody", max_duration=600.0, temperature=1.0, top_p=0.95, top_k=100, repetition_penalty=1.2,
                 cfg_scale=1.0),
        "yneg": n("ConditioningZeroOut", conditioning=["gen", 0]),
        "ylat": n("EmptyYuE2LatentAudio", seconds=["gen", 1], batch_size=1),
        "yks": n("KSampler", model=["yck", 0], seed=seed, steps=100, cfg=1.0, sampler_name="er_sde",
                 scheduler="linear_quadratic", positive=["gen", 0], negative=["yneg", 0], latent_image=["ylat", 0],
                 denoise=1.0),
        "yue": n("VAEDecodeAudio", samples=["yks", 0], vae=["yck", 2]),
        "save_final": n("SaveAudio", audio=["yue", 0], filename_prefix=f"lhr/{sid}_final"),
    }


def solo_graph(sid, style, lyrics, seed):
    """Instrumentals: YuE2 alone, which also makes up the tune (no melody from step 1). The user preferred this."""
    g = graph(sid, style, lyrics, 0, 0, seed, "4", "")
    for n in ("unet", "shift", "clip", "vae", "text", "neg", "lat", "ks", "ace", "save_step1", "enc", "abc"):
        del g[n]
    g["gen"]["inputs"].update(abc="", cfg_scale=1.01, max_duration=310.0)     # review.LENGTH ends at 300
    return g


def instrumental_styles():
    text = (DEFAULT_CONTENT / "instrumental_styles.txt").read_text()
    return dict(line.split(" | ", 1) for line in text.splitlines() if line and line[0] != "#")


def generate(g, comfy):
    """Queue one graph and wait. -> {node id: output file}"""
    try:
        pid = api("/prompt", {"prompt": g})["prompt_id"]
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"ComfyUI rejected the job: {e.read().decode()[:1500]}") from e
    t0 = time.time()
    while True:
        if stop.is_set():
            raise InterruptedError
        if comfy.poll() is not None:
            raise RuntimeError("ComfyUI exited")
        if time.time() - t0 > JOB_TIMEOUT:
            api("/interrupt", {})
            raise RuntimeError("timed out")
        h = api(f"/history/{pid}").get(pid)
        if h and h.get("status", {}).get("completed"):
            files = {}
            for node, o in h["outputs"].items():
                for a in o.get("audio", []):
                    files[node] = COMFY / "output" / a["subfolder"] / a["filename"]
            return files
        if h and h.get("status", {}).get("status_str") == "error":
            err = [m[1].get("exception_message") for m in h["status"]["messages"] if m[0] == "execution_error"]
            raise RuntimeError(f"ComfyUI: {err}")
        time.sleep(2)


# ---- after the GPU: same radio processing and QC as the current songs --------------------------------------------
def lufs(path):
    if not path.exists():
        return None
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "ebur128", "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
    return float(m[-1]) if m else None


def finish(song, files, gen_s, d=None):
    """Process a render into folder d (default: the song's own); d must be named after the song."""
    import radio_variants
    import render_song
    if render_song._whisper is None:      # on the CPU: next to the renderer it runs out of GPU memory
        from faster_whisper import WhisperModel
        render_song._whisper = WhisperModel(render_song.WHISPER_MODEL, device="cpu", compute_type="int8", cpu_threads=8)
    sid, d = song["id"], d or OUT / "songs" / song["id"]
    d.mkdir(parents=True, exist_ok=True)
    shutil.move(files["save_final"], d / "render.flac")
    if "save_step1" not in files:                    # solo_graph has no step 1
        (d / "step1.ogg").unlink(missing_ok=True)
    elif files["save_step1"].suffix == ".ogg":        # from a rented pod, already encoded
        shutil.move(files["save_step1"], d / "step1.ogg")
    else:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(files["save_step1"]), "-c:a", "libvorbis", "-q:a", "6",
                        str(d / "step1.ogg")], check=True)
        files["save_step1"].unlink()
    meta = render_song.process(song["path"], d, d / "render.flac", {"seed": song["seed"]}, True)
    write_json(d / "meta.json", meta)
    old = json.loads((OLD / sid / "meta.json").read_text())

    def side(m, **paths):
        return {"seconds": m["ms"] / 1000, "lyric_score": m.get("lyric_score"), "flags": m["qc"]["flags"],
                "lufs": {k: lufs(p) for k, p in paths.items()}}
    info = {
        "id": sid, "title": song["title"], "artist": song["artist"], "genre": song["genre"], "style": song["caption"],
        "bpm": song["bpm"], "key": song["key"], "seed": song["seed"], "lyrics": song["lyrics"],
        "done_at": time.time(), "render_s": round(gen_s, 1),
        "old": side(old, full=OLD / sid / "render.flac", radio=OLD / sid / "final.flac"),
        "new": side(meta, full=d / "render.flac", radio=d / "final.flac", step1=d / "step1.ogg")}
    if song.get("method"):
        info["method"] = song["method"]
    write_json(d / "info.json", radio_variants.add_to(d, info))
    print(f"{sid}: {gen_s:.0f}s to render, {meta['ms'] / 1000:.0f}s long (was {old['ms'] / 1000:.0f}s), "
          f"lyrics {meta['lyric_score']} (was {old.get('lyric_score')}) {meta['qc']['flags']}", flush=True)


# ---- the queue -----------------------------------------------------------------------------------------------
def load_songs(ids):
    import ace_render
    import content as C
    artists = {a["id"]: a["name"] for a in C.parse_yaml_list((DEFAULT_CONTENT / "artists.yaml").read_text())}
    by_genre = collections.defaultdict(list)
    for p in sorted((DEFAULT_CONTENT / "songs").glob("*.fms")):
        sid = p.stem
        if (ids and sid not in ids) or not (OLD / sid / "final.flac").exists() or not (OLD / sid / "meta.json").exists():
            continue
        text = p.read_text()
        head, _ = ace_render.parse(text)
        caption, lyrics, bpm, secs, _ = ace_render.song_prompt(text)
        seed = json.loads((OLD / sid / "meta.json").read_text()).get("seed") or int(head.get("seed", 1))
        by_genre[head.get("genre", "?")].append({
            "id": sid, "path": p, "title": head.get("title", sid), "genre": head.get("genre", "?"),
            "artist": artists.get(head.get("artist"), head.get("artist", "")), "caption": caption, "lyrics": lyrics,
            "bpm": round(bpm), "secs": float(max(10, round(secs))), "seed": seed, "meter": head.get("meter", "4"),
            "key": head.get("key") or key_for(sid, head.get("mood", ""))})
    # one of each genre in turn, so the first hour already covers the whole station
    out = []
    while any(by_genre.values()):
        out += [by_genre[g].pop(0) for g in sorted(by_genre) if by_genre[g]]
    return out


def main():
    ensure_main_venv()
    ap = argparse.ArgumentParser()
    ap.add_argument("songs", nargs="*")
    ap.add_argument("--limit", type=int, help="stop after this many new songs")
    a = ap.parse_args()
    (OUT / "songs").mkdir(parents=True, exist_ok=True)
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.set())
    songs = load_songs(set(a.songs))
    is_done = lambda s: (OUT / "songs" / s["id"] / "info.json").exists()   # noqa: E731
    todo = [s for s in songs if not is_done(s)][:a.limit]
    set_state(total=len(songs), done=len(songs) - sum(not is_done(s) for s in songs))
    threading.Thread(target=heartbeat, daemon=True).start()
    comfy, post, pending = None, ThreadPoolExecutor(1), None
    times, failed, in_a_row, end = collections.deque(maxlen=20), 0, 0, ("finished", "All songs are done")

    def collect():
        """Wait for the previous song's processing and count it."""
        nonlocal pending, failed, in_a_row
        if pending is None:
            return
        song, fut = pending
        pending = None
        try:
            fut.result()
            in_a_row = 0
        except Exception:  # noqa: BLE001  one bad song must not end a run of days
            traceback.print_exc()
            failed, in_a_row = failed + 1, in_a_row + 1
        set_state(done=sum(map(is_done, songs)), failed=failed)

    try:
        for song in todo:
            if paused() and not stop.is_set():
                collect()
                if comfy:
                    api("/free", {"unload_models": True, "free_memory": True})
                set_state(state="paused", current=None, message="Paused")
                while paused() and not stop.wait(2):
                    pass
            if stop.is_set():
                break
            if is_done(song):            # a rented pod was faster
                continue
            if shutil.disk_usage(OUT).free < MIN_FREE_GB * 1e9:
                end = ("error", f"Stopped: less than {MIN_FREE_GB} GB of disk space left")
                break
            if in_a_row >= MAX_FAILS_IN_A_ROW:
                end = ("error", f"Stopped: {in_a_row} songs in a row failed, see build/yue2/render.log")
                break
            t0 = time.time()
            set_state(state="rendering", message="", current={"id": song["id"], "title": song["title"],
                                                              "genre": song["genre"], "stage": "rendering", "started": t0})
            try:
                if comfy is None or comfy.poll() is not None:
                    comfy = start_comfy()
                    t0 = time.time()
                g = graph(song["id"], song["caption"], song["lyrics"], song["bpm"], song["secs"], song["seed"],
                          song["meter"], song["key"])
                files = generate(g, comfy)
            except InterruptedError:
                break
            except Exception:  # noqa: BLE001
                print(f"{song['id']}: FAILED", flush=True)
                traceback.print_exc()
                failed, in_a_row = failed + 1, in_a_row + 1
                set_state(failed=failed)
                continue
            gen_s = time.time() - t0
            times.append(gen_s)
            set_state(avg_s=round(sum(times) / len(times), 1))
            collect()
            pending = (song, post.submit(finish, song, files, gen_s))   # runs while the GPU does the next song
        collect()
    finally:
        if stop.is_set():
            end = ("stopped", "Stopped")
        elif end[0] == "finished" and a.limit:
            end = ("stopped", f"Stopped after {a.limit} songs")
        elif end[0] == "finished" and failed:
            end = ("finished", f"Finished, {failed} failed")
        stop.set()
        set_state(state=end[0], message=end[1], current=None)
        if comfy and comfy.poll() is None:
            comfy.terminate()
            try:
                comfy.wait(20)
            except subprocess.TimeoutExpired:
                comfy.kill()


if __name__ == "__main__":
    main()
