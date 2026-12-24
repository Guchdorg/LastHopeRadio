"""What counts as a suspicious song: one set of rules for the listening page and for redo_yue2.py.

Uses the results in info.json from tune_check.py ("tune"), song_scores.py ("songeval") and Whisper (lyric score).
"""
import collections
import json
import statistics
from pathlib import Path

WORST, SHARE, BELOW, LYRICS = 0.5, 0.2, 0.5, 0.4      # worst 15 s, whole song, points under the genre's median, words

INSTRUMENTAL = 4.0       # a clean instrumental take this good ends the search early (not a must: the score also likes humming)
VOICE, VOICE_ALL = 0.2, 0.08     # share of an instrumental with a clear voice; median over the song (sung songs: 0.1-0.2).
#                                  Light backing is fine: takes the user passed had 0-0.13, "full on singing" 0.28, humming 0.95
LOW_WORDS = 3.3          # lyric rating under this: the words are reviewed (rewritten, or cleared with "words_ok") before a new recording
SPOKEN = {"hiphop"}      # rap has no sung pitch to judge: the tune check flagged 43% of it, 1-20% of the other genres
LENGTH = (60, 300)       # s, instrumentals
_list = Path(__file__).resolve().parent.parent / "content/instrumentals_dropped.txt"
DROPPED = {line.split(" | ")[0] for line in _list.read_text().splitlines() if line and line[0] != "#"} if _list.exists() else set()


def instrumental(info):
    return (info.get("new") or {}).get("lyric_score") is None      # sung songs always have a number


def removed(content=Path(__file__).resolve().parent.parent / "content"):
    """Songs the user took off the station for good (the player's remove button)."""
    p = content / "removed.json"
    return {r["id"] for r in json.loads(p.read_text()) if r["kind"] == "song"} if p.exists() else set()


def on_air(info, vote, usual):
    """Is this song good enough for the station right now? (Not asked here: removed songs.)"""
    if info["id"] in DROPPED or vote == "redo" or (instrumental(info) and info.get("method") != "solo"):
        return False
    return vote == "keep" or not review(info, usual)["why"]


def norms(yue):
    """{genre: usual SongEval total}. Fixed once from the first takes, so replaced songs don't move the target."""
    path = yue / "norms.json"
    if path.exists():
        return json.loads(path.read_text())
    by = collections.defaultdict(list)
    for p in (yue / "songs").glob("*/info.json"):
        info = json.loads(p.read_text())
        if info.get("songeval"):
            by[info["genre"]].append(statistics.mean(info["songeval"].values()))
    out = {g: round(statistics.median(v), 3) for g, v in sorted(by.items()) if len(v) >= 8}
    if sum(map(len, by.values())) > 1000:             # not from a half-finished collection
        path.write_text(json.dumps(out, indent=1))
    return out


def checked(info):
    return bool(info.get("songeval")) and "tune" in info and ("voice" in info or info.get("method") != "solo")


def score(info):
    return statistics.mean(info["songeval"].values()) if info.get("songeval") else 0.0


def review_instrumental(info):
    if info.get("id") in DROPPED:
        return {"why": [], "bad": 0.0}
    if info.get("method") != "solo":
        return {"why": [{"text": "Waiting for its new version (YuE2 makes the tune, new prompt)."}], "bad": 10.0}
    why, v, s = [], info.get("voice") or {}, info["new"]["seconds"]
    if v.get("share", 0) >= VOICE or statistics.median(v.get("steps") or [0]) >= VOICE_ALL:
        why.append({"text": f"A human voice, clear in {round(v['share'] * 100)}% of the song." if v["share"] >= VOICE
                    else "Sounds like a soft voice through most of the song.", "at": v.get("at")})
    if not LENGTH[0] <= s <= LENGTH[1]:
        why.append({"text": f"Check: {s:.0f} s long."})
    if (info["new"].get("flags") or []) and any("silence" in f for f in info["new"]["flags"]):
        why.append({"text": "Check: long silence."})
    return {"why": why, "bad": float(len(why))}


def review(info, usual):
    """-> {"why": [{"text", "at"?}], "bad": number}; no reasons = nothing suspicious found"""
    why, bad = [], 0.0
    if instrumental(info):
        return review_instrumental(info)
    t, n = info.get("tune") or {}, info.get("new") or {}
    pct = lambda x: f"{round(x * 100)}%"              # noqa: E731
    for text, worst, at, share in (("Singer may be off tune ({} of the held notes in the worst 15 seconds, {} in the whole song).",
                                    "worst_off", "worst_at", "off_share"),
                                   ("Sung notes outside the song's key ({} in the worst 15 seconds, {} in the whole song).",
                                    "worst_key", "worst_key_at", "outside_key")):
        w, s = t.get(worst, 0), t.get(share, 0)
        if (w >= WORST or s >= SHARE) and info.get("genre") not in SPOKEN:
            why.append({"text": text.format(pct(w), pct(s)), "at": t.get(at)})
            bad += w + 3 * s
    norm = usual.get(info.get("genre"))
    total = score(info) or None
    if total is not None and norm:
        if norm - total >= BELOW:
            why.append({"text": f"Weak overall score: {total:.1f} of 5, {info['genre']} usually gets {norm:.1f}."})
            bad += 1.5 * (norm - total)
    rec = n.get("lyric_score")
    if rec is not None and rec < LYRICS:
        why.append({"text": f"Only {pct(rec)} of the lyrics understood. Words may be missing."})
        bad += 1 - rec
    for f in n.get("flags") or []:
        if not f.startswith("lyric"):
            why.append({"text": f"Check: {f}."})
            bad += 0.5
    return {"why": why, "bad": round(bad, 3)}
