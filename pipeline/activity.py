#!/usr/bin/env python3
"""Tiny activity log shown on the web player ("What's happening"). Claude updates it when it starts/finishes agents.

  activity.py start <key> "<who>" "<task>"        e.g. start batchAC "Sonnet writer" "Song batch AC (s1025-s1064)"
  activity.py done  <key> "<result summary>"
  activity.py fail  <key> "<reason>"
Keeps the last 40 entries in build/activity.json.
"""
import json
import sys
import time
from pathlib import Path

F = Path(__file__).resolve().parent.parent / "build" / "activity.json"


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("start", "done", "fail"):
        sys.exit(__doc__)
    cmd, key = sys.argv[1], sys.argv[2]
    L = json.loads(F.read_text()) if F.exists() else []
    if cmd == "start":
        L = [e for e in L if e["key"] != key]
        L.append({"key": key, "who": sys.argv[3], "task": sys.argv[4], "state": "running", "start": time.time()})
    else:
        for e in L:
            if e["key"] == key:
                e.update(state="done" if cmd == "done" else "failed", end=time.time(),
                         result=sys.argv[3] if len(sys.argv) > 3 else "")
    F.write_text(json.dumps(L[-40:], indent=1))


if __name__ == "__main__":
    main()
