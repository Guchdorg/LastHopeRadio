#!/usr/bin/env python3
"""Render flagged songs again with new seeds until they pass the checks in review.py (runs on this PC's GPU).

usage: redo_yue2.py [--max-tries 6] [--instrumental-tries 12] [--batch 8] [--list]      --list only prints what would be rendered

Which songs: everything marked Regenerate on the page (first), and everything flagged that is not marked Keep.
Every waiting song gets one try before any song gets its next (instrumentals: finished in groups instead). A take that passes replaces the song and clears its
Regenerate mark. Instrumentals come first and work differently: YuE2 makes up the tune from content/instrumental_styles.txt, and the best of
4 clean takes (no voice up front) is chosen. After --max-tries failed takes the least suspicious one stays, and the page says so. The loop then keeps
waiting for new Regenerate marks. Pause works as in render_yue2.py. It waits for lhr-yue2-render to finish first.

build/yue2/redo.json             per song: last take number, tries since the last request, gave_up, seeds tried
build/yue2/takes/{new,best}/     takes waiting for their checks / best failed take so far
build/yue2/replaced/<id>/        the first take of every replaced song (later ones are deleted)
"""
import argparse
import json
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import render_yue2 as Y  # noqa: E402
import review as R  # noqa: E402
from srs_common import ensure_main_venv, sha  # noqa: E402

SONGS, NEW, BEST, OLD = Y.OUT / "songs", Y.OUT / "takes/new", Y.OUT / "takes/best", Y.OUT / "replaced"
LEDGER = Y.OUT / "redo.json"
HOLD = Y.OUT / "hold_instrumentals"         # while this file exists instrumentals wait (their prompts are being reworked)
CLEAN = 4                                   # clean takes of an instrumental to choose from
PAGE = "http://127.0.0.1:8101/api/vote"


def read(path, default=None):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def clear_vote(sid):
    """Through the page server, the only writer of votes.json."""
    for i in range(12):
        try:
            req = urllib.request.Request(PAGE, json.dumps({"id": sid, "vote": None}).encode(), {"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10).close()
            return
        except OSError:
            time.sleep(5)
    raise RuntimeError("the page server does not answer, cannot clear a Regenerate mark")


def low_words():
    """Songs whose words must be reviewed before they are sung again. A review ends in new words (rated anew) or "words_ok": true."""
    rated = read(Path(__file__).resolve().parents[1] / "content/lyric_scores.json", {})
    return {i for i, r in rated.items() if r["total"] < R.LOW_WORDS and not r.get("words_ok")}


def waiting(ledger, usual):
    """-> song ids to render, in order"""
    plan = read(Y.OUT / "queue.json", {})     # by hand: "first" = before all others, "hold" = not now (words being rewritten)
    place = {s: n for n, s in enumerate(plan.get("first", []))}      # "first" is rendered in its own order
    votes, out, off = read(Y.OUT / "votes.json", {}), [], R.DROPPED | R.removed() | set(plan.get("hold", [])) | low_words()
    for p in SONGS.glob("*/info.json"):
        sid, info = p.parent.name, read(p)
        if sid in off or R.instrumental(info) and HOLD.exists():
            continue
        e, vote = ledger.get(sid, {}), votes.get(sid)
        r, solo = R.review(info, usual), R.instrumental(info)
        if solo and info.get("method") != "solo":
            vote = None                      # all instrumentals are made anew, the kept ones too
        if vote == "redo" or (r["why"] and vote != "keep" and not e.get("gave_up")):
            tries = 0 if e.get("gave_up") else e.get("tries", 0)
            out.append((sid not in place, not solo, -tries if solo else tries, vote != "redo", place.get(sid, 0), -r["bad"], sid))
    return [x[-1] for x in sorted(out)]


def score():
    """Both checks, for new takes and for songs that have no result yet."""
    subprocess.run([sys.executable, str(Path(__file__).with_name("song_scores.py")), "--dirs", str(NEW), str(SONGS)],
                   check=not Y.stop.is_set())


def install(sid, src, take):
    """Put a take in the song's place, keeping the very first one."""
    d = SONGS / sid
    info, meta = read(src / "info.json"), read(src / "meta.json")
    Y.write_json(src / "meta.json", {**meta, "render": str(d / "render.flac")})
    Y.write_json(src / "info.json", {**info, "take": take, "done_at": time.time()})
    if d.exists():
        if (OLD / sid).exists():
            shutil.rmtree(d)
        else:
            OLD.mkdir(exist_ok=True)
            d.rename(OLD / sid)
    src.rename(d)


def judge(ledger, usual, max_tries, instrumental_tries=12):
    for d in sorted(NEW.iterdir()):
        sid, info = d.name, read(d / "info.json")
        if info is None:                    # stopped halfway
            shutil.rmtree(d)
            continue
        e = ledger.setdefault(sid, {})
        vote = read(Y.OUT / "votes.json", {}).get(sid)
        instr, now = R.instrumental(info), read(SONGS / sid / "info.json")
        anew = instr and now.get("method") != "solo"
        if vote == "keep" and not anew:     # the user kept the song meanwhile
            shutil.rmtree(d)
            continue
        if e.get("gave_up"):
            e.update(gave_up=False, tries=0, clean=0)
        e["tries"] = e.get("tries", 0) + 1

        def cost(i):
            c = R.review(i, usual)["bad"] + (0 if R.checked(i) else 5)
            return c * 5 + 5 - R.score(i) + 2 * (i.get("voice") or {}).get("share", 0) if instr else c     # clean ones: best score, least voice
        r = R.review(info, usual)
        passed = R.checked(info) and not r["why"]
        e.setdefault("log", []).append({"seed": info["seed"], "bad": cost(info), "why": [w["text"] for w in r["why"]]})
        print(f"{sid}: take {e['n']}, try {e['tries']}: {'PASSED' if passed else 'failed: ' + ' '.join(w['text'] for w in r['why'])}",
              flush=True)
        best = BEST / sid
        if best.exists() and cost(read(best / "info.json")) <= cost(info):
            shutil.rmtree(d)
        else:
            shutil.rmtree(best, ignore_errors=True)
            d.rename(best)
        if instr:                           # choose from several clean takes, unless one is excellent
            e["clean"] = e.get("clean", 0) + passed
            enough = (passed and R.score(info) >= R.INSTRUMENTAL) or e["clean"] >= CLEAN
            passed = e["clean"] > 0
        else:
            enough = passed
        if enough or e["tries"] >= (instrumental_tries if instr else max_tries):
            src = best
            take = {"n": e["n"], "tries": e["tries"], "passed": passed}
            # a song the user sent back is always replaced; otherwise only by something better
            if passed or anew or vote == "redo" or cost(read(src / "info.json")) < cost(now):
                install(sid, src, take)
            else:
                Y.write_json(SONGS / sid / "info.json", {**read(SONGS / sid / "info.json"), "take": {**take, "kept_first": True}})
            shutil.rmtree(best, ignore_errors=True)
            if vote == "redo" or (anew and vote):
                clear_vote(sid)
            e.update(tries=0, clean=0, gave_up=not passed)
        Y.write_json(LEDGER, ledger)


def render(batch, songs, ledger, comfy):
    """-> (ComfyUI process, number of failures)"""
    styles = Y.instrumental_styles()
    failed, jobs = 0, []
    with ThreadPoolExecutor(1) as post:
        for sid in batch:
            if Y.stop.is_set() or Y.paused():
                break
            e = ledger.setdefault(sid, {})
            n = e.get("n", 1) + 1
            s = {**songs[sid], "seed": int(sha(f"{sid} take {n}")[:8], 16) & 0x7FFFFFFF}
            solo = "vocal: none" in s["path"].read_text().splitlines()
            if solo:
                s.update(caption=styles[sid[:5]], method="solo")
                g = Y.solo_graph(sid, s["caption"], s["lyrics"], s["seed"])
            else:
                g = Y.graph(sid, s["caption"], s["lyrics"], s["bpm"], s["secs"], s["seed"], s["meter"], s["key"])
            t0 = time.time()
            Y.set_state(state="rendering", message="", current={"id": sid, "title": s["title"], "genre": s["genre"],
                                                                "stage": f"take {n}", "started": t0})
            try:
                if comfy is None or comfy.poll() is not None:
                    comfy = Y.start_comfy()
                files = Y.generate(g, comfy)
            except InterruptedError:
                break
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                failed += 1
                continue
            e["n"] = n
            Y.write_json(LEDGER, ledger)
            Y.set_state(avg_s=round(time.time() - t0, 1))
            jobs.append(post.submit(Y.finish, s, files, time.time() - t0, NEW / sid))
        Y.set_state(state="rendering", current={"id": "", "title": "checking the new takes", "genre": "", "stage": "", "started": time.time()})
        for j in jobs:
            try:
                j.result()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                failed += 1
    return comfy, failed


def main():
    ensure_main_venv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-tries", type=int, default=6)
    ap.add_argument("--instrumental-tries", type=int, default=12, help="their bar is higher")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    usual, ledger = R.norms(Y.OUT), read(LEDGER, {})
    if a.list:
        ids = waiting(ledger, usual)
        print("\n".join(ids), len(ids), sep="\n")
        return
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: Y.stop.set())
    while subprocess.run(["systemctl", "--user", "is-active", "-q", "lhr-yue2-render"]).returncode == 0:
        if Y.stop.wait(10):
            return
    for d in (NEW, BEST):
        d.mkdir(parents=True, exist_ok=True)
    songs = {s["id"]: s for s in Y.load_songs(set())}
    comfy, bad_rounds, end = None, 0, ("stopped", "Stopped")

    def count():
        left = len(waiting(ledger, usual))
        again = set(waiting(ledger, usual))
        done = [i for p in SONGS.glob("*/info.json") if (i := read(p)).get("take") and i["id"] not in again]
        ok = sum(i["take"]["passed"] and not R.review(i, usual)["why"] for i in done)
        Y.set_state(mode="redo", total=left + len(done), done=len(done), passed=ok)
        return left
    count()
    threading.Thread(target=Y.heartbeat, daemon=True).start()
    try:
        first = True
        while not Y.stop.is_set():
            if Y.paused():
                if comfy:
                    Y.api("/free", {"unload_models": True, "free_memory": True})
                Y.set_state(state="paused", current=None, message="Paused")
                while Y.paused() and not Y.stop.wait(2):
                    pass
                continue
            if shutil.disk_usage(Y.OUT).free < Y.MIN_FREE_GB * 1e9:
                end = ("error", f"Stopped: less than {Y.MIN_FREE_GB} GB of disk space left")
                break
            batch = [] if first else [s for s in waiting(ledger, usual) if s in songs][:a.batch]
            if not batch and not first:
                if comfy:
                    comfy.terminate()
                    comfy.wait(30)
                    comfy = None
                Y.set_state(state="finished", current=None, message="Waiting for songs you mark Regenerate.")
                Y.stop.wait(10)
                continue
            comfy, failed = render(batch, songs, ledger, comfy)
            if Y.stop.is_set():
                break
            if comfy and comfy.poll() is None:            # the checks need up to 13 GB
                Y.api("/free", {"unload_models": True, "free_memory": True})
                time.sleep(3)
            score()
            if Y.stop.is_set():
                break
            judge(ledger, usual, a.max_tries, a.instrumental_tries)
            count()
            first = False
            bad_rounds = bad_rounds + 1 if batch and failed >= len(batch) else 0
            if bad_rounds >= 2:
                end = ("error", "Stopped: every render failed, see build/yue2/redo.log")
                break
    except Exception:
        end = ("error", "Stopped by an error, see build/yue2/redo.log")
        raise
    finally:
        Y.stop.set()
        Y.set_state(state=end[0], message=end[1], current=None)
        if comfy and comfy.poll() is None:
            comfy.terminate()
            try:
                comfy.wait(20)
            except subprocess.TimeoutExpired:
                comfy.kill()


if __name__ == "__main__":
    main()
