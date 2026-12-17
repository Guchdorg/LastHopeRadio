#!/usr/bin/env python3
"""Turn web-player flags (build/flags.json) into fresh takes. Run by build/gpu_runner.sh between GPU jobs.

  dj clip -> content/voice/retakes.json[id] += 1   (render_dj.py renders it with seed + 1000*n on its next pass)
  song    -> seed in content/songs/<id>.fms += 1000, its build meta.json is removed so the runner re-renders it
  jingle  -> seed in content/jingles/<id>.fms += 1000, and build/.jingles_dirty is touched; gpu_runner.sh then runs
             render_song.py --jingles (which skips unchanged ones)

A flag with action "remove" instead adds the item to content/removed.json (kept out of the web player and the
mod build; nothing is deleted, so it can be restored by editing that file) and becomes status "removed".

Each re-take flag goes pending -> queued (with the time). The web server reports a queued flag as done once the item's
meta.json is newer than the time it was queued.
"""
import fcntl
import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLAGS = ROOT / "build" / "flags.json"
RETAKES = ROOT / "content" / "voice" / "retakes.json"
REMOVED = ROOT / "content" / "removed.json"
LOCK = ROOT / "build" / "flags.lock"


def add_flag(kind, fid, note="", action="retake"):
    """Called by the web server: record a flag and apply it right away (file edits only, no GPU)."""
    with open(LOCK, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        flags = json.loads(FLAGS.read_text()) if FLAGS.exists() else []
        if not any(f["id"] == fid and f["kind"] == kind and f.get("status") in ("pending", "queued") for f in flags):
            flags.append({"kind": kind, "id": fid, "note": note[:300], "t": time.time(), "status": "pending",
                          "action": "remove" if action == "remove" else "retake"})
            _write(flags)
        _process()


def bump_seed(fms):
    t = fms.read_text()
    m = re.search(r"^seed:\s*(\d+)", t, re.M)
    if not m:
        return False
    fms.write_text(t[:m.start(1)] + str(int(m.group(1)) + 1000) + t[m.end(1):])
    return True


def _write(flags):
    tmp = FLAGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(flags, indent=1))
    tmp.replace(FLAGS)


def main():
    with open(LOCK, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        _process()


def _process():
    if not FLAGS.exists():
        return
    flags = json.loads(FLAGS.read_text())
    pend = [f for f in flags if f.get("status") == "pending"]
    if not pend:
        return
    retakes = json.loads(RETAKES.read_text()) if RETAKES.exists() else {}
    removed = json.loads(REMOVED.read_text()) if REMOVED.exists() else []
    jingles = False
    for f in pend:
        kind, fid = f["kind"], f["id"]
        ok = True
        if f.get("action") == "remove":
            if not any(r["kind"] == kind and r["id"] == fid for r in removed):
                removed.append({"kind": kind, "id": fid, "note": f.get("note", ""), "t": time.time()})
            f["status"] = "removed"
            print(f"flag {kind} {fid}: removed")
            continue
        if kind == "dj":
            retakes[fid] = int(retakes.get(fid, 0)) + 1
        elif kind == "song":
            src = ROOT / "content" / "songs" / f"{fid}.fms"
            ok = src.exists() and bump_seed(src)
            if ok:
                (ROOT / "build" / "songs" / fid / "meta.json").unlink(missing_ok=True)
                qt = ROOT / "build" / "queue_tried.txt"
                if qt.exists():
                    qt.write_text("".join(l for l in qt.read_text().splitlines(True) if l.strip() != fid))
        elif kind == "jingle":
            src = ROOT / "content" / "jingles" / f"{fid}.fms"
            ok = src.exists() and bump_seed(src)
            jingles = jingles or ok
        else:
            ok = False
        f["status"] = "queued" if ok else "error"
        f["queued_t"] = time.time()
        print(f"flag {kind} {fid}: {f['status']}")
    if removed:
        REMOVED.write_text(json.dumps(removed, indent=1))
    if retakes:
        RETAKES.write_text(json.dumps(retakes, indent=1, sort_keys=True))
    _write(flags)
    if jingles:
        (ROOT / "build" / ".jingles_dirty").touch()


if __name__ == "__main__":
    main()
