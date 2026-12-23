"""What counts as a suspicious song: one set of rules for the listening page and for redo_yue2.py.

Uses the results in info.json from tune_check.py ("tune"), song_scores.py ("songeval") and Whisper (lyric score).
"""
import collections
import json
import statistics

WORST, SHARE, BELOW, LYRICS = 0.5, 0.2, 0.5, 0.4      # worst 15 s, whole song, points under the genre's median, words

INSTRUMENTAL = 3.8       # with no singer to carry it, only a really good one is worth airing (their median was 3.5)


def instrumental(info):
    return (info.get("new") or {}).get("lyric_score") is None      # sung songs always have a number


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
    return bool(info.get("songeval")) and "tune" in info


def review(info, usual):
    """-> {"why": [{"text", "at"?}], "bad": number}; no reasons = nothing suspicious found"""
    why, bad = [], 0.0
    t, n = info.get("tune") or {}, info.get("new") or {}
    pct = lambda x: f"{round(x * 100)}%"              # noqa: E731
    for text, worst, at, share in (("Singer may be off tune ({} of the held notes in the worst 15 seconds, {} in the whole song).",
                                    "worst_off", "worst_at", "off_share"),
                                   ("Sung notes outside the song's key ({} in the worst 15 seconds, {} in the whole song).",
                                    "worst_key", "worst_key_at", "outside_key")):
        w, s = t.get(worst, 0), t.get(share, 0)
        if w >= WORST or s >= SHARE:
            why.append({"text": text.format(pct(w), pct(s)), "at": t.get(at)})
            bad += w + 3 * s
    norm = usual.get(info.get("genre"))
    score = statistics.mean(info["songeval"].values()) if info.get("songeval") else None
    if score is not None and instrumental(info):
        if score < INSTRUMENTAL:
            why.append({"text": f"Instrumental scored {score:.2f} of 5, the bar for instrumentals is {INSTRUMENTAL}."})
            bad += 1.5 * (INSTRUMENTAL - score)
    elif score is not None and norm:
        if norm - score >= BELOW:
            why.append({"text": f"Weak overall score: {score:.1f} of 5, {info['genre']} usually gets {norm:.1f}."})
            bad += 1.5 * (norm - score)
    rec = n.get("lyric_score")
    if rec is not None and rec < LYRICS:
        why.append({"text": f"Only {pct(rec)} of the lyrics understood. Words may be missing."})
        bad += 1 - rec
    for f in n.get("flags") or []:
        if not f.startswith("lyric"):
            why.append({"text": f"Check: {f}."})
            bad += 0.5
    return {"why": why, "bad": round(bad, 3)}
