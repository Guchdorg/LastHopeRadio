#!/usr/bin/env python3
"""Ratings of the written lyrics by the lyric-critic agent (.claude/agents/lyric-critic.md, content/LYRIC_RUBRIC.md).

    lyric_scores.py batches [--size 25] [ids...]    write build/lyrics/batch_NNN.txt for songs without a rating
    lyric_scores.py check BATCH RESULT              is a result complete and are its quotes real?
    lyric_scores.py merge RESULT...                 checked results -> content/lyric_scores.json, with the genre-weighted total
    lyric_scores.py second RESULT...                another rater's results for songs already rated: averaged, once per song
    lyric_scores.py report                          totals by genre and criterion, best and weakest songs
"""
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import review  # noqa: E402
from content import parse_yaml_list  # noqa: E402

OUT, WORK, SONGS = ROOT / "content/lyric_scores.json", ROOT / "build/lyrics", ROOT / "build/yue2/songs"
KEYS = ("title", "genre", "era", "artist", "idea", "detail", "craft", "hook")
DOUBLE = {g: (a, b) for g, a, b in re.findall(r"^- \*\*(\w+)\*\* \((\w+), (\w+)\)", (ROOT / "content/LYRIC_RUBRIC.md").read_text(), re.M)}


def header(sid):
    text = (ROOT / "content/songs" / f"{sid}.fms").read_text().split("[section")[0]
    return dict(re.findall(r"^([a-z_]+):\s*(.*)$", text, re.M))


def info(sid):
    return json.loads((SONGS / sid / "info.json").read_text())


def words(sid):
    return info(sid)["lyrics"]


def total(genre, scores):
    w = {k: 2 if k in DOUBLE[genre] else 1 for k in KEYS}
    return round(sum(scores[k] * w[k] for k in KEYS) / sum(w.values()), 2)


def rated():
    return json.loads(OUT.read_text()) if OUT.exists() else {}


def block(sid, artists):
    h = header(sid)
    a = artists[h["artist"]]
    lyric = re.sub(r"\n{3,}", "\n\n", words(sid).replace("[Instrumental]\n", "").replace("[Instrumental]", "")).strip()
    return (f"=== {sid}\ntitle: {h['title']}\ngenre: {h['genre']}\nyear: {h['year']}\nartist: {a['name']} (voice: {a.get('vocal')}; "
            f"from {a.get('hometown')}; active {a.get('active')}; {a.get('style')})\nDJ's note on the artist: {a.get('dj_note', '')}\n"
            f"song sound: {h.get('style', '')}\n\n{lyric}\n")


def batches(size, ids):
    artists = {a["id"]: a for a in parse_yaml_list((ROOT / "content/artists.yaml").read_text())}
    skip = review.DROPPED | review.removed() | set(rated())
    ids = ids or [p.parent.name for p in sorted(SONGS.glob("*/info.json")) if p.parent.name not in skip]
    ids = [i for i in ids if not review.instrumental(info(i))]
    WORK.mkdir(parents=True, exist_ok=True)
    for n in range(0, len(ids), size):
        path = WORK / f"batch_{n // size + 1:03d}.txt"
        path.write_text("\n".join(block(i, artists) for i in ids[n:n + size]))
        print(path.relative_to(ROOT), len(ids[n:n + size]))


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower().replace("’", "'").replace("'", "")).strip()


def check(batch, result):
    text = Path(batch).read_text()
    songs = {b.split("\n", 1)[0].strip(): norm(b) for b in re.split(r"^=== ", text, flags=re.M) if b.strip()}
    got, bad = json.loads(Path(result).read_text()), []
    ids = [r.get("id") for r in got]
    bad += [f"{i}: missing" for i in songs if i not in ids] + [f"{i}: not in the batch, or twice" for i in set(ids) if i not in songs or ids.count(i) > 1]
    for r in got:
        s = r.get("scores") or {}
        if set(s) != set(KEYS) or not all(type(v) is int and 1 <= v <= 5 for v in s.values()):
            bad.append(f"{r.get('id')}: needs whole scores 1-5 for {', '.join(KEYS)}")
        for k in ("best", "worst"):
            if not norm(str(r.get(k, ""))) or norm(str(r[k])) not in songs.get(r.get("id"), ""):
                bad.append(f"{r.get('id')}: the {k} line is not in the song: {r.get(k)!r}")
        if not r.get("note") or not r.get("fix"):
            bad.append(f"{r.get('id')}: note or fix missing")
    return got, bad


def main():
    cmd, args = (sys.argv + ["", ""])[1], sys.argv[2:]
    if cmd == "batches":
        size = int(args[args.index("--size") + 1]) if "--size" in args else 25
        batches(size, [a for a in args if a.startswith("s")])
    elif cmd == "check":
        got, bad = check(*args)
        print("\n".join(bad) or f"OK, {len(got)} songs")
        sys.exit(bool(bad))
    elif cmd in ("merge", "second"):
        have = rated()
        for p in args:                                  # result_X.json belongs to batch_X.txt
            got, bad = check(Path(p).with_name(Path(p).name.replace("result", "batch")).with_suffix(".txt"), p)
            if bad:
                print(f"{p} left out:", *bad, sep="\n  ")
                continue
            for r in got:
                if review.instrumental(info(r["id"])):
                    continue
                g = header(r["id"])["genre"]
                new = {"total": total(g, r["scores"]), **{k: r[k] for k in ("scores", "best", "worst", "note", "fix")}}
                old = have.get(r["id"])
                if cmd == "second" and old and "ratings" not in old:         # average of two raters, words of the stricter one
                    both = {k: (old["scores"][k] + new["scores"][k]) / 2 for k in KEYS}
                    new = {**min(old, new, key=lambda x: x["total"]), "scores": both, "total": total(g, both),
                           "ratings": [old["total"], new["total"]]}
                elif cmd == "second":
                    continue
                have[r["id"]] = new
        OUT.write_text(json.dumps(dict(sorted(have.items())), indent=1, ensure_ascii=False) + "\n")
        print(len(have), "songs rated")
    elif cmd == "report":
        have, by = rated(), {}
        for i, r in have.items():
            by.setdefault(header(i)["genre"], []).append(r)
        print(f"{'':16}{'n':>5}{'total':>7}" + "".join(f"{k:>8}" for k in KEYS))
        for g, rs in [("all", list(have.values()))] + sorted(by.items()):
            print(f"{g:16}{len(rs):5}{statistics.mean(r['total'] for r in rs):7.2f}"
                  + "".join(f"{statistics.mean(r['scores'][k] for r in rs):8.2f}" for k in KEYS))
        order = sorted(have, key=lambda i: have[i]["total"])
        for name, ids in (("weakest", order[:10]), ("best", order[::-1][:10])):
            print(f"\n{name}")
            for i in ids:
                print(f"  {have[i]['total']:.2f} {i}: {have[i]['note']}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
