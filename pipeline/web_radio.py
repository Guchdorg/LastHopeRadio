#!/usr/bin/env python3
"""Last Hope Radio LAN preview: an endless shuffled stream of rendered songs + DJ clips in a browser.

    python3 pipeline/web_radio.py [--port 8100]     then open http://<this-pc-ip>:8100/ on any LAN machine

Songs are the YuE2 versions (build/yue2/songs) in the in-game sound; those still flagged by review.py stay out until they
pass. New ones join when the clock is set, or after 6 hours, so the show is not restarted while someone listens. Only
finished files under build/yue2/songs, build/dj and build/jingles are served (read-only, with Range support for seeking).
"""
import argparse
import collections
import json
import re
import statistics
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
sys.path.insert(0, str(ROOT / "pipeline"))
import review  # noqa: E402
from content import parse_yaml_list, load_content, incomplete_chains, song_features  # noqa: E402

HEAD_RE = re.compile(r"^([a-z_]+):\s*(.*)$")
_cache = {"t": 0, "data": None}
YUE = BUILD / "yue2"
SONGS, SONG_FILE = YUE / "songs", "new_cleanq3.ogg"        # the sound the mod ships
VOTE_URL = "http://127.0.0.1:8101/api/vote"                # compare_web.py is the only writer of votes.json

# ---- the real in-game scheduler (SRS_Scheduler.lua via pipeline/web_sched.lua) ----------------------------------
import threading  # noqa: E402
_sched = {"obj": None, "ids": None, "data": None, "t": 0}
_sched_lock = threading.Lock()
_WX = {"clear", "rain", "storm", "fog", "snow", "hot", "cold"}
_EV = {"power_off", "water_off", "storm_over", "first_snow", "helicopter", "day3", "day7", "day30", "day100"}


def _clean_ctx(c):
    """Only known keys and values reach the Lua process."""
    c = c if isinstance(c, dict) else {}
    wx = {k: True for k in (c.get("weather") or {}) if k in _WX} or {"clear": True}
    cal = int(c.get("cal", 1))
    return {"cal": cal, "day": cal, "hour": float(c.get("hour", 9.0)) % 24.0, "weather": wx,
            "season": c.get("season") if c.get("season") in ("spring", "summer", "fall", "winter") else "summer",
            "power": "off" if c.get("power") == "off" else "on", "water": "off" if c.get("water") == "off" else "on",
            "events": [e for e in (c.get("events") or []) if e in _EV][:8],
            "holiday": "christmas" if time.strftime("%m-%d") == "12-25" else None,     # real date, as in the game
            "talk": min(1.5, max(0.6, float(c.get("talk", 1.0)))),
            "sleepMode": c.get("sleepMode") if c.get("sleepMode") in ("automation", "deadair", "mix") else "automation"}


PLAY_LOG = BUILD / "web_plays.log"


def _play_log(ctx, r):
    """One line per unit handed to the web player (newest last), so a session can be reviewed afterwards."""
    import datetime
    d = datetime.date(1993, 7, 9) + datetime.timedelta(days=ctx["cal"])
    h = ctx["hour"]
    line = (f"{time.strftime('%Y-%m-%d %H:%M:%S')}  game {d:%b %d} {int(h):02d}:{int(h % 1 * 60):02d}  "
            f"{r.get('kind', '?'):7} {r.get('id') or '-':32} {r.get('reason') or ''}  "
            f"[{r.get('mode')}/{r.get('story')}{' ev=' + ','.join(ctx['events']) if ctx['events'] else ''}]\n")
    with open(PLAY_LOG, "a") as f:
        f.write(line)


def sched_call(req):
    """{cmd: reset, seed} or {cmd: next, ctx}. The catalog is rebuilt (and the scheduler restarted, fresh=true)
    when something in it is gone; additions wait for a reset or 6 hours."""
    import web_sched as ws
    with _sched_lock:
        data = build_manifest()
        ids, old = {x["id"] for k in ("songs", "clips", "jingles") for x in data[k]}, _sched["ids"]
        fresh = False
        if _sched["obj"] is None or old - ids or (ids - old and (req.get("cmd") == "reset" or time.time() - _sched["t"] > 6 * 3600)):
            ws.write_catalog(data, load_content(ROOT / "content"))
            _sched["obj"] = _sched["obj"] or ws.Sched()
            _sched["obj"].start()
            _sched.update(ids=ids, t=time.time(), data={x["id"]: x for k in ("songs", "clips", "jingles") for x in data[k]})
            fresh = True
        S = _sched["obj"]
        if req.get("cmd") == "reset":
            with open(PLAY_LOG, "a") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  ---- scheduler reset (clock set) ----\n")
            r = S.reset(int(req.get("seed", 1)) % 2147483647)
        else:
            ctx = _clean_ctx(req.get("ctx"))
            known = {x["genre"] for x in _sched["data"].values() if "genre" in x}
            want = req.get("genres")
            r = S.next(ctx, sorted({g for g in want if isinstance(g, str)} & known) if isinstance(want, list) else [])
            _play_log(ctx, r)
            r["item"] = _sched["data"].get(r.get("id"))       # the page may have loaded before this song joined
        r["fresh"] = fresh
        return r


def song_header(path):
    head = {}
    for line in path.read_text().splitlines():
        if line.startswith("[section"):
            break
        m = HEAD_RE.match(line)
        if m:
            head[m.group(1)] = m.group(2).strip()
    return head


def norm_tags(t):
    """meta.json tags hold lists/dicts/bools; the page wants plain strings ('a,b', 'min-max')."""
    out = {}
    for k, v in t.items():
        if isinstance(v, list):
            v = ",".join(map(str, v))
        elif isinstance(v, dict) and k == "days":
            v = f"{v.get('min', '') if v.get('min') is not None else ''}-{v.get('max', '') if v.get('max') is not None else ''}"
        elif isinstance(v, bool):
            v = "yes" if v else ""
        out[k] = str(v)
    return out


def votes():
    p = YUE / "votes.json"
    return json.loads(p.read_text()) if p.exists() else {}


def flag_states():
    """Flags with a computed state: pending/queued -> 'waiting', or 'replaced' once a newer take exists."""
    f = BUILD / "flags.json"
    out = [{"kind": "song", "id": s, "state": "waiting"} for s, v in votes().items() if v == "redo"]
    if not f.exists():
        return out
    for fl in json.loads(f.read_text()):
        if fl["kind"] == "song" and fl.get("status") != "removed":     # re-takes of the old songs
            continue
        sub = {"song": "songs", "dj": "dj", "jingle": "jingles"}.get(fl["kind"], "dj")
        meta = BUILD / sub / fl["id"] / "meta.json"
        st = fl.get("status")
        if st == "queued" and meta.exists() and meta.stat().st_mtime > fl.get("queued_t", 0):
            st = "replaced"
        out.append({**fl, "state": st if st in ("replaced", "error", "removed") else "waiting"})
    return out


def _pg(pat):
    return subprocess.run(["pgrep", "-f", pat], capture_output=True).returncode == 0


def build_activity():
    """What's happening: the GPU job right now with its progress, writers at work, and the last 3 things finished."""
    from datetime import datetime
    def lines(p):
        try:
            return (BUILD / p).read_text(errors="replace").splitlines()
        except OSError:
            return []
    def ts(l):    # "2026-12-15 18:54:58 ..." -> epoch
        try:
            return datetime.strptime(l[:19], "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            return None
    def eta(done, total, since):
        if done < 2 or not since:
            return ""
        left = (time.time() - since) / done * (total - done)
        return f"about {round(left / 60)} min left" if left < 5400 else f"about {left / 3600:.1f} h left"
    glog = lines("gpu_runner.log")
    # finished GPU jobs, from the runner log: "dj: N clips to render" ... "dj: done", "songs: chunk N" ... "chunk done"
    events, pend = [], None
    for l in glog:
        t = ts(l)
        m = re.search(r"dj: (\d+) clips to render", l)
        if m: pend = ("dj", int(m[1]), t); continue
        m = re.search(r"songs: chunk (\d+) from", l)
        if m: pend = ("songs", int(m[1]), t); continue
        if pend and (("dj: done" in l and pend[0] == "dj") or ("songs: chunk done" in l and pend[0] == "songs")):
            what = f"Recorded {pend[1]} Milo clip{'s' if pend[1] != 1 else ''}" if pend[0] == "dj" \
                else f"Rendered a batch of {pend[1]} songs"
            events.append({"what": what, "who": "GPU", "end": t, "start": pend[2]}); pend = None
    now_items = []
    if _pg(r"pipeline/render_batch\.py") and pend and pend[0] == "songs":
        n, since = pend[1], pend[2]
        done = sum(1 for mp in BUILD.glob("songs/*/meta.json") if mp.stat().st_mtime >= since)
        now_items.append({"what": "Rendering songs", "done": min(done, n), "total": n, "eta": eta(done, n, since)})
    elif _pg(r"pipeline/(render_dj\.py|_breeze_worker\.py)") and pend and pend[0] == "dj":
        n, since = pend[1], pend[2]
        dl = lines("render_dj_breeze.log")
        k = max((i for i, l in enumerate(dl) if re.match(r"\d+ to render", l)), default=0)
        done = sum(1 for l in dl[k:] if re.match(r"\S+: [\d.]+s, \d+ lines", l))
        now_items.append({"what": "Recording Milo clips", "done": min(done, n), "total": n, "eta": eta(done, n, since)})
    elif _pg(r"pipeline/render_song\.py"):
        now_items.append({"what": "Rendering jingles"})
    agents = json.loads((BUILD / "activity.json").read_text()) if (BUILD / "activity.json").exists() else []
    for e in agents:
        if e.get("state") == "running":
            now_items.append({"what": e.get("task", ""), "who": e.get("who", ""), "since": e.get("start")})
        elif e.get("end"):
            events.append({"what": e.get("task", ""), "who": e.get("who", ""), "end": e["end"],
                           "result": e.get("result", ""), "failed": e.get("state") == "failed"})
    runner = _pg("build/gpu_runner.sh")
    gpu_state = "busy" if any("done" in i or i["what"] == "Rendering jingles" for i in now_items) else \
        ("idle" if runner else "stopped")
    events.sort(key=lambda e: e["end"] or 0)
    return {"now": now_items, "gpu": gpu_state, "recent": events[-3:][::-1], "t": time.time()}


EVAL = (("coherence", "Holds together"), ("musicality", "Musicality"), ("memorability", "Memorable"),
        ("clarity", "Clear structure"), ("naturalness", "Natural phrasing"))       # SongEval's five scores
_usual = {}                    # {genre: {metric: median over all new songs}}, refreshed with the manifest


LYRIC = (("title", "Earns its title"), ("genre", "Fits the genre"), ("era", "Fits the year"), ("artist", "Fits the artist"),
         ("idea", "Idea that goes somewhere"), ("detail", "Specific images"), ("craft", "Rhyme and flow"), ("hook", "Chorus sticks"))
_lyric = {"t": 0, "data": {}, "usual": {}}


def lyric_ratings():
    """content/lyric_scores.json (lyric-critic agent), read again when it changes; usual = {genre: {criterion: average}}"""
    f = ROOT / "content/lyric_scores.json"
    if f.exists() and f.stat().st_mtime != _lyric["t"]:
        t, data, by = f.stat().st_mtime, json.loads(f.read_text()), collections.defaultdict(list)
        for sid, r in data.items():
            if (ROOT / "content/songs" / f"{sid}.fms").exists():
                by[song_header(ROOT / "content/songs" / f"{sid}.fms").get("genre")].append({"total": r["total"], **r["scores"]})
        _lyric.update(t=t, data=data, usual={g: {k: statistics.mean(x[k] for x in v) for k in v[0]} for g, v in by.items()})
    return _lyric


def flat_scores(info):
    new = info.get("new") or {}
    return {**(info.get("songeval") or {}), **(info.get("tune") or {}), "lyric_score": new.get("lyric_score"),
            "seconds": new.get("seconds"), "lufs": (new.get("lufs") or {}).get("cleanq3"),
            "voice_share": (info.get("voice") or {}).get("share")}


def set_usual(infos):
    by = collections.defaultdict(lambda: collections.defaultdict(list))
    for i in infos:
        for k, v in flat_scores(i).items():
            if v is not None:
                by[i["genre"]][k].append(v)
    _usual.clear()
    _usual.update({g: {k: statistics.median(v) for k, v in m.items()} for g, m in by.items()})


def song_scores(sid):
    """Everything measured on a song's current take, as rows for the player: [{name, rows: [{label, value, usual, bar, note, bad, at}]}]"""
    info = json.loads((SONGS / sid / "info.json").read_text())
    norm, vote = review.norms(YUE), votes().get(sid)
    v, usual, instr, R = flat_scores(info), _usual.get(info["genre"], {}), review.instrumental(info), review
    pct = lambda x: f"{x * 100:.0f}%"                                     # noqa: E731
    clock = lambda x: f"{int(x) // 60}:{int(x) % 60:02d}"                 # noqa: E731
    out = []

    def row(key, label, fmt, bar=None, note="", bad=False, at=None, value=None, use=None):
        x, u = v.get(key) if value is None else value, usual.get(key) if use is None else use
        if x is not None:
            out[-1]["rows"].append({"label": label, "value": fmt(x), "usual": "" if u is None else fmt(u),
                                    "bar": None if bar is None else round(min(1, max(0, bar(x))), 3), "note": note, "bad": bool(bad), "at": at})

    def section(name):
        out.append({"name": name, "rows": []})
    section("Song quality, 1 to 5")
    five, bar5 = (lambda x: f"{x:.2f}"), (lambda x: (x - 1) / 4)
    if info.get("songeval"):
        total, n = R.score(info), norm.get(info["genre"])
        row("", "Overall", five, bar5, "" if instr or n is None else f"flagged at {n - R.BELOW:.2f} or lower",
            not instr and n is not None and n - total >= R.BELOW, value=total, use=n)
    for k, label in EVAL:
        row(k, label, five, bar5)
    ly = lyric_ratings()
    words, wu = ly["data"].get(sid), ly["usual"].get(info["genre"], {})
    if words:
        section("The words, 1 to 5 (rated by AI)")
        row("", "Overall", five, bar5, value=words["total"], use=wu.get("total"))
        for k, label in LYRIC:
            out[-1]["rows"].append({"label": label, "value": f"{words['scores'][k]:g}", "usual": f"{wu[k]:.1f}",
                                    "bar": bar5(words["scores"][k]), "note": "", "bad": False, "at": None})
        out[-1]["text"] = [f"{a}: {words[k]}" for a, k in (("Verdict", "note"), ("Best line", "best"), ("Weakest line", "worst"))]
    t = info.get("tune") or {}
    if not instr:
        section("Singing")
        sung = info["genre"] not in R.SPOKEN
        at = lambda x: f"flagged at {pct(x)}" if sung else "not judged for rap"     # noqa: E731
        same = lambda x: x                                                # noqa: E731
        if t.get("notes"):
            row("off_share", "Off tune, whole song", pct, same, at(R.SHARE), sung and t["off_share"] >= R.SHARE)
            row("worst_off", "Off tune, worst 15 s", pct, same, at(R.WORST), sung and t["worst_off"] >= R.WORST,
                t["worst_at"] if t["worst_off"] else None)
            row("outside_key", "Outside the key, whole song", pct, same, at(R.SHARE), sung and t["outside_key"] >= R.SHARE)
            row("worst_key", "Outside the key, worst 15 s", pct, same, at(R.WORST), sung and t["worst_key"] >= R.WORST,
                t["worst_key_at"] if t["worst_key"] else None)
            row("off_cents", "Average miss", lambda x: f"{x:.1f} cents", None, "100 cents = one semitone; lower is better")
            row("bias", "Leans sharp or flat", lambda x: f"{x:+.1f} cents", None, "+ is sharp, - is flat")
            row("band_fit", "Notes fit the band", pct, same, "higher is better")
            row("notes", "Held notes measured", lambda x: f"{x:.0f}")
        rec = v["lyric_score"]
        row("lyric_score", "Lyrics understood", pct, same, f"flagged below {pct(R.LYRICS)}", rec < R.LYRICS)
    if info.get("voice"):
        section("Human voice")
        vo = info["voice"]
        soft = statistics.median(vo.get("steps") or [0])
        row("voice_share", "Clear voice", pct, lambda x: x, f"flagged at {pct(R.VOICE)} of the song", vo["share"] >= R.VOICE)
        row("", "Soft voice throughout", pct, lambda x: x, f"flagged at {pct(R.VOICE_ALL)}", soft >= R.VOICE_ALL, value=soft)
        row("", "Strongest moment", pct, lambda x: x, "", at=vo["at"] if vo["max"] else None, value=vo["max"])
    section("Recording")
    row("seconds", "Length", clock, None, f"flagged outside {clock(R.LENGTH[0])} to {clock(R.LENGTH[1])}" if instr else "",
        instr and not R.LENGTH[0] <= v["seconds"] <= R.LENGTH[1])
    row("lufs", "Loudness", lambda x: f"{x:.1f} LUFS")
    why = [w["text"] for w in R.review(info, norm)["why"]]
    take = info.get("take")
    return {"id": sid, "genre": info["genre"].replace("_", " "), "sections": [x for x in out if x["rows"]], "why": why,
            "vote": vote, "tries": take.get("tries") if take else None,
            "unmeasured": "" if instr or t.get("notes") else "Tuning not measured: too few held notes, usual for rap."
            if "tune" in info else "Tuning not measured yet."}


def build_manifest():
    if _cache["data"] and time.time() - _cache["t"] < 30:
        return _cache["data"]
    artists = {a["id"]: a for a in parse_yaml_list((ROOT / "content/artists.yaml").read_text())}
    held = {(f["kind"], f["id"]) for f in flag_states() if f["state"] in ("waiting", "removed")}   # out of rotation
    songs = []
    vote, usual, infos = votes(), review.norms(YUE), []
    for info_p in sorted(SONGS.glob("*/info.json")):
        meta_p, sid = info_p.with_name("meta.json"), info_p.parent.name
        src = ROOT / "content/songs" / f"{sid}.fms"
        if not src.exists():
            continue
        try:
            m, info = json.loads(meta_p.read_text()), json.loads(info_p.read_text())
        except FileNotFoundError:        # being replaced right now
            continue
        infos.append(info)
        if ("song", sid) in held or not review.on_air(info, vote.get(sid), usual) or not (meta_p.parent / SONG_FILE).exists():
            continue
        h = song_header(src)
        a = artists.get(h.get("artist", ""), {})
        songs.append({
            "id": sid, "title": m.get("title") or h.get("title", sid), "artist": a.get("name", h.get("artist", "")),
            "artist_id": h.get("artist", ""), "genre": h.get("genre", ""), "year": h.get("year", ""),
            "energy": int(h.get("energy", "3") or 3), "tod": h.get("tod", "any"), "feat": song_features(h),
            "ms": m["duration_ms"], "url": f"/a/songs/{sid}/{SONG_FILE}", "lines": m.get("lines", []),
        })
    set_usual(infos)
    clips = []
    try:     # tags come from the live content files, so a tag edit (e.g. lead=yes) needs no re-record
        _cc = load_content(ROOT / "content").clips
        live_tags = {d.id: d.tags() for d in _cc}
    except Exception:
        _cc, live_tags = [], {}
    for meta_p in sorted(BUILD.glob("dj/*/meta.json")):
        m = json.loads(meta_p.read_text())
        if not (meta_p.parent / m["file"]).exists() or m.get("engine") != "breeze" or ("dj", m["id"]) in held:
            continue   # new voice only, and not while flagged for a re-take
        clips.append({"id": m["id"], "tags": norm_tags(live_tags.get(m["id"], m.get("tags", {}))), "ms": m["ms"],
                      "url": f"/a/dj/{meta_p.parent.name}/{m['file']}", "lines": m.get("lines", [])})
    broken = incomplete_chains(_cc, {c["id"] for c in clips})       # multi-part pieces: all parts or none
    clips = [c for c in clips if c["id"] not in broken]
    # Hal Whitaker and the handoff story stay in: the real scheduler (POST /sched) airs them on their dates.
    jingles = []
    for meta_p in sorted(BUILD.glob("jingles/*/meta.json")):
        m = json.loads(meta_p.read_text())
        src = ROOT / "content/jingles" / f"{meta_p.parent.name}.fms"
        if not src.exists():     # retired jingle (content/jingles_retired)
            continue
        hd = song_header(src)
        phase = hd.get("phase", "any")
        if (meta_p.parent / m["file"]).exists() and ("jingle", meta_p.parent.name) not in held:
            jingles.append({"id": m["id"], "title": m.get("title", ""), "ms": m["duration_ms"],
                            "era": hd.get("era", ""), "phase": phase,
                            "url": f"/a/jingles/{meta_p.parent.name}/{m['file']}", "lines": m.get("lines", [])})
    data = {"songs": songs, "clips": clips, "jingles": jingles}
    _cache.update(t=time.time(), data=data)
    return data


SAFE = re.compile(r"^/a/(songs|dj|jingles)/([A-Za-z0-9_\-]+)/([A-Za-z0-9_\-]+\.(flac|ogg|mp3))$")
TYPES = {"flac": "audio/flac", "ogg": "audio/ogg", "mp3": "audio/mpeg"}
CACHE = BUILD / "web_cache"


_pcache = {"t": 0, "data": None}
PLAN_SONGS, PLAN_HOURS = 1760, 88          # 88 h music + 12 h talk = 100 h on air
PLAN_CLIPS, PLAN_TALK_H, PLAN_JINGLES = 1500, 12, 12


def build_progress():
    """Written vs rendered vs planned, overall and per genre (plan shares come from content/SCHEMA.md)."""
    if _pcache["data"] and time.time() - _pcache["t"] < 60:
        return _pcache["data"]
    shares = {g: int(p) for g, p in re.findall(r"`([a-z0-9_]+)` \| (\d+)%", (ROOT / "content/SCHEMA.md").read_text())}
    gen = {g: {"genre": g, "plan": round(PLAN_SONGS * p / 100), "written": 0, "done": 0, "secs": 0.0} for g, p in shares.items()}
    w_secs = r_secs = 0.0
    written = done = 0
    finished = []
    rm_p = ROOT / "content/removed.json"
    removed_songs = {r["id"] for r in json.loads(rm_p.read_text()) if r["kind"] == "song"} if rm_p.exists() else set()
    for f in sorted((ROOT / "content/songs").glob("s*.fms")):
        if f.stem in removed_songs:
            continue
        h = song_header(f)
        est = re.search(r"est (\d+):(\d+)", f.read_text())
        est_s = int(est[1]) * 60 + int(est[2]) if est else 180
        g = gen.setdefault(h.get("genre", "?"), {"genre": h.get("genre", "?"), "plan": 0, "written": 0, "done": 0, "secs": 0.0})
        g["written"] += 1
        written += 1
        w_secs += est_s
        m = SONGS / (h.get("id") or f.stem) / "meta.json"
        if m.exists():
            try:
                ms = json.loads(m.read_text())["ms"]
            except Exception:
                continue
            finished.append(m.stat().st_mtime)
            g["done"] += 1
            g["secs"] += ms / 1000
            done += 1
            r_secs += ms / 1000
    clip_ids = set()
    for f in (ROOT / "content/dj").glob("*.txt"):
        clip_ids.update(re.findall(r"^@([A-Za-z0-9_]+)", f.read_text(), re.M))
    clips_done, talk_s, breeze = 0, 0.0, 0
    for cid in clip_ids:
        m = BUILD / "dj" / cid / "meta.json"
        if m.exists():
            try:
                mj = json.loads(m.read_text())
                if mj.get("engine") != "breeze":      # old Kokoro takes don't count: Milo is being re-voiced
                    continue
                talk_s += mj["ms"] / 1000
                clips_done += 1
                breeze += 1
            except Exception:
                pass
    jw = [f.stem for f in (ROOT / "content/jingles").glob("*.fms")]
    jd, j_s = 0, 0.0
    for j in jw:
        jm = BUILD / "jingles" / j / "meta.json"
        if (BUILD / "jingles" / j / "final.flac").exists() and jm.exists():
            jd += 1
            j_s += json.loads(jm.read_text()).get("ms", 0) / 1000
    def du(pattern):
        return sum(f.stat().st_size for f in BUILD.glob(pattern) if f.is_file())
    ship = {"songs": du("yue2/songs/*/" + SONG_FILE), "dj": du("dj/*/*.ogg"), "jingles": du("jingles/*/*.ogg")}
    work = du("yue2/songs/**/*") + du("dj/**/*") + du("jingles/**/*")
    ship_total = sum(ship.values())
    music_h = r_secs / 3600 or 1
    proj = ship["songs"] / music_h * PLAN_HOURS + (ship["dj"] + ship["jingles"]) / max(talk_s / 3600, 0.1) * PLAN_TALK_H
    # rate from the queue log: chunks of N songs render together (ACE first, then all finish in a burst),
    # so time whole chunks (start -> done) instead of individual finishes.
    import datetime as _dt
    now = time.time()
    chunks, cur = [], None
    try:
        today = _dt.date.today()
        for ln in (BUILD / "queue.log").read_text().splitlines()[-200:]:
            mt = re.match(r"(\d\d):(\d\d):(\d\d) chunk (\d+|done)", ln)
            if not mt:
                continue
            t = _dt.datetime.combine(today, _dt.time(int(mt[1]), int(mt[2]), int(mt[3]))).timestamp()
            if t > now + 60:
                t -= 86400
            if mt[4] == "done":
                if cur:
                    chunks.append((cur[0], t, cur[1]))
                cur = None
            else:
                cur = (t, int(mt[4]))
    except OSError:
        pass
    per = [(e - st) / n for st, e, n in chunks[-3:] if n and e > st]
    per_song = sum(per) / len(per) if per else 0
    rate = round(3600 / per_song, 1) if per_song else 0
    active = subprocess.run(["pgrep", "-f", "python.* pipeline/(render_(batch|song|dj)|_breeze_worker)\\.py"], capture_output=True).returncode == 0
    backlog = written - done
    eta_s = None
    if per_song:
        if cur and active:
            fin = sum(1 for t in finished if t >= cur[0])
            in_chunk = max(0, min(backlog, cur[1] - fin))
            eta_s = max(0, cur[0] + cur[1] * per_song - now) + (backlog - in_chunk) * per_song
        else:
            eta_s = backlog * per_song
    data = {"milo": {"done": clips_done, "written": len(clip_ids), "breeze": breeze,
                     "plan": max(len(clip_ids), round(PLAN_TALK_H * 3600 / (talk_s / clips_done))) if clips_done else PLAN_CLIPS, "h": round(talk_s / 3600, 1), "plan_h": PLAN_TALK_H},
            "jingles": {"done": jd, "written": len(jw), "plan": PLAN_JINGLES, "secs": j_s,
                        "plan_secs": j_s / jd * PLAN_JINGLES if jd else 0},
            "avg_song_s": r_secs / done if done else 180,
            "size": {"ship": ship_total, "ship_songs": ship["songs"], "ship_dj": ship["dj"] + ship["jingles"],
                     "work": work, "proj": proj},
            "rate": rate, "active": active, "backlog": backlog,
            "eta_backlog_h": round(eta_s / 3600, 2) if eta_s is not None else None,
            "eta_plan_h": round((PLAN_SONGS - done) * per_song / 3600, 1) if per_song else None,
            "plan_songs": PLAN_SONGS, "plan_hours": PLAN_HOURS, "written": written, "written_h": round(w_secs / 3600, 1),
            "done": done, "done_h": round(r_secs / 3600, 1),
            "genres": sorted(gen.values(), key=lambda x: (-x["plan"], -x["written"]))}
    _pcache.update(t=time.time(), data=data)
    return data


def media_dir(kind):
    return SONGS if kind == "songs" else BUILD / kind


def mp3_for(kind, folder, name):
    """Browsers without Vorbis/FLAC (Safari, iOS) get an MP3 made on first request and cached."""
    stem = name[:-4]
    src = next((p for p in (media_dir(kind) / folder / f"{stem}.{e}" for e in ("ogg", "flac")) if p.is_file()), None)
    if not src:
        return None
    dst = CACHE / kind / folder / f"{stem}.mp3"
    if not dst.is_file() or dst.stat().st_mtime < src.stat().st_mtime:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(".tmp.mp3")
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(src), "-ac", "1", "-b:a", "96k",
                        str(tmp)], check=False)
        if tmp.is_file():
            tmp.replace(dst)
    return dst if dst.is_file() else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, f, ctype):
        """Static file with HTTP Range support (needed for seeking in <video>)."""
        size = f.stat().st_size
        rng = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", "") or "")
        start, end = 0, size - 1
        if rng and (rng.group(1) or rng.group(2)):
            if rng.group(1):
                start = int(rng.group(1))
                end = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
            else:
                start = max(0, size - int(rng.group(2)))
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with open(f, "rb") as fh:
            fh.seek(start)
            left = end - start + 1
            while left > 0:
                b = fh.read(min(1 << 20, left))
                if not b:
                    break
                try:
                    self.wfile.write(b)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(b)

    def do_POST(self):
        if self.path.split("?", 1)[0] == "/sched":
            try:
                n = min(int(self.headers.get("Content-Length", 0)), 8192)
                j = json.loads(self.rfile.read(n) or b"{}")
                return self._send(200, json.dumps(sched_call(j)).encode(), "application/json")
            except Exception as e:  # noqa: BLE001
                return self._send(500, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
        if self.path.split("?", 1)[0] != "/flag":
            return self._send(404, b"not found", "text/plain")
        try:
            n = min(int(self.headers.get("Content-Length", 0)), 4096)
            j = json.loads(self.rfile.read(n) or b"{}")
            kind, fid, note = j.get("kind"), str(j.get("id", "")), str(j.get("note", ""))
            action = "remove" if j.get("action") == "remove" else "retake"
            if kind not in ("song", "dj", "jingle") or not re.fullmatch(r"[A-Za-z0-9_\-]+", fid):
                return self._send(400, b"bad flag", "text/plain")
            if kind == "song" and action == "retake":        # same as Regenerate on the review page
                import urllib.request
                urllib.request.urlopen(urllib.request.Request(VOTE_URL, json.dumps({"id": fid, "vote": "redo"}).encode(),
                                                              {"Content-Type": "application/json"}), timeout=10).close()
                _cache["t"] = 0
                return self._send(200, b'{"ok":true}', "application/json")
            import process_flags
            process_flags.add_flag(kind, fid, note, action)
            _cache["t"] = 0          # rebuild the manifest so the flagged item leaves rotation now
            return self._send(200, b'{"ok":true}', "application/json")
        except Exception as e:  # noqa: BLE001
            return self._send(500, str(e).encode(), "text/plain")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            return self._send(200, PAGE.encode(), "text/html; charset=utf-8")
        if path == "/trailer":
            return self._send(200, TRAILER_PAGE.encode(), "text/html; charset=utf-8")
        mt = re.match(r"^/trailer/([A-Za-z0-9_\-]+\.(mp4|jpg))$", path)
        if mt:
            f = ROOT / "promo/trailer/out" / mt.group(1)
            if not f.exists():
                return self._send(404, b"not found", "text/plain")
            return self._send_file(f, "video/mp4" if mt.group(2) == "mp4" else "image/jpeg")
        if path == "/manifest.json":
            return self._send(200, json.dumps(build_manifest()).encode(), "application/json")
        ms = re.match(r"^/scores/([A-Za-z0-9_\-]+)$", path)
        if ms:
            try:
                return self._send(200, json.dumps(song_scores(ms.group(1))).encode(), "application/json")
            except FileNotFoundError:
                return self._send(404, b"not found", "text/plain")
        if path == "/activity.json":
            return self._send(200, json.dumps(build_activity()).encode(), "application/json")
        if path == "/flags.json":
            return self._send(200, json.dumps(flag_states()).encode(), "application/json")
        if path in ("/voices", "/voices/"):
            return self._send(200, VOICES_PAGE.encode(), "text/html; charset=utf-8")
        if path == "/voices/manifest.json":
            mf = BUILD / "voice_test" / "manifest.json"
            return self._send(200, mf.read_bytes() if mf.exists() else b"[]", "application/json")
        mv = re.match(r"^/vt/((?:[A-Za-z0-9_\-]+/)*[A-Za-z0-9_\-]+\.(wav|ogg))$", path)
        if mv:
            f = (BUILD / "voice_test" / mv.group(1)).resolve()
            if not str(f).startswith(str((BUILD / "voice_test").resolve())) or not f.is_file():
                return self._send(404, b"not found", "text/plain")
            return self._send(200, f.read_bytes(), "audio/wav" if mv.group(2) == "wav" else "audio/ogg")
        if path == "/progress.json":
            return self._send(200, json.dumps(build_progress()).encode(), "application/json")
        m = SAFE.match(path)
        if not m:
            return self._send(404, b"not found", "text/plain")
        f = media_dir(m.group(1)) / m.group(2) / m.group(3)
        if m.group(4) == "mp3":
            f = mp3_for(m.group(1), m.group(2), m.group(3)) or f
        if not f.is_file():
            return self._send(404, b"not found", "text/plain")
        size = f.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng and (r := re.match(r"bytes=(\d*)-(\d*)", rng)):
            if r.group(1):
                start = int(r.group(1))
                if r.group(2):
                    end = min(int(r.group(2)), size - 1)
            elif r.group(2):
                start = max(0, size - int(r.group(2)))
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", TYPES[m.group(4)])
        self.send_header("Cache-Control", "no-cache")          # a song's file changes when it gets a new take
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            with f.open("rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = fh.read(min(65536, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Last Hope Radio 100.4</title>
<style>
:root{--bg:#14120f;--panel:#1f1b16;--ink:#e9e1d2;--dim:#9a8f7c;--amber:#e8a33d;--line:#3a3329}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 Georgia,serif}
.wrap{max-width:760px;margin:0 auto;padding:24px 18px 60px}
h1{font:700 15px/1 ui-monospace,monospace;letter-spacing:.2em;color:var(--amber);margin:0 0 4px}
.sub{color:var(--dim);font-size:13px;margin-bottom:20px}
.dial{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:20px}
.freq{font:700 44px/1 ui-monospace,monospace;color:var(--amber);text-shadow:0 0 14px #e8a33d55}
.kind{font:12px ui-monospace,monospace;color:var(--dim);text-transform:uppercase;letter-spacing:.12em;margin-top:14px}
.title{font-size:24px;margin:4px 0 0}.artist{color:var(--dim)}
.lyric{min-height:3.2em;margin-top:16px;font-style:italic;font-size:18px;color:#f3e6c8}
.bar{height:4px;background:var(--line);border-radius:2px;margin-top:16px;overflow:hidden}.bar i{display:block;height:100%;background:var(--amber);width:0}
.ctl{display:flex;gap:10px;align-items:center;margin-top:18px;flex-wrap:wrap}
button{background:#2b251d;color:var(--ink);border:1px solid var(--line);border-radius:6px;padding:9px 16px;font:14px ui-monospace,monospace;cursor:pointer}
button:hover{border-color:var(--amber)}button.big{background:var(--amber);color:#1a140b;border-color:var(--amber);font-weight:700}
input[type=range]{accent-color:var(--amber)}label{color:var(--dim);font-size:13px}
h2{font:700 12px ui-monospace,monospace;letter-spacing:.15em;color:var(--dim);margin:26px 0 8px}
ol{margin:0;padding-left:22px;color:var(--dim);font-size:14px}ol li{margin:3px 0}ol li b{color:var(--ink);font-weight:normal}
button.flag{padding:2px 8px;font-size:11px;margin-left:6px;opacity:.75}button.flag.on{border-color:var(--amber);color:var(--amber);opacity:1}
.ctl button.flag{padding:9px 14px;font-size:13px;margin-left:0}
.stat{color:var(--dim);font-size:13px;margin-top:10px}
.prog{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px 18px}
.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:14px}
.cards div{background:#2b251d;border-radius:8px;padding:10px 12px}.cards b{display:block;font:700 22px ui-monospace,monospace;color:var(--amber)}
.cards span{color:var(--dim);font-size:12px}
.pb{position:relative;height:10px;background:var(--line);border-radius:5px;overflow:hidden;margin:4px 0 10px}
.pb i{position:absolute;left:0;top:0;bottom:0;border-radius:5px}.pb .w{background:#7a5a2a}.pb .r{background:var(--amber)}
.legend{color:var(--dim);font-size:12px;margin-bottom:10px}.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 4px 0 10px;vertical-align:middle}
table.g{width:100%;border-collapse:collapse;font-size:13px}table.g td{padding:3px 4px;border-bottom:1px solid var(--line)}
table.g td.n{text-align:right;font-family:ui-monospace,monospace;white-space:nowrap;color:var(--dim)}table.g .pb{margin:0}
.clk{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 16px;margin-top:14px}
.clk .live{font:700 15px ui-monospace,monospace;color:var(--amber)}.clk .ctl{margin-top:10px;gap:14px}
.clk input[type=number],.clk input[type=time],.clk select{background:#2b251d;color:var(--ink);border:1px solid var(--line);border-radius:6px;padding:5px 7px;font:13px ui-monospace,monospace}
.clk input[type=number]{width:70px}
#genres button{padding:6px 11px;font-size:13px}#genres button[aria-pressed=true]{background:var(--amber);color:#1a140b;border-color:var(--amber);font-weight:700}#genres button span{opacity:.65;font-size:11px}
@media(max-width:560px){.cards{grid-template-columns:1fr 1fr}}
#scores{margin-top:16px;border-top:1px solid var(--line);padding-top:12px}#scores summary{cursor:pointer;font-size:14px}
#scores table{width:100%;border-collapse:collapse;font-size:13px;margin-top:8px}#scores td,#scores th{padding:3px 6px 3px 0;text-align:left;vertical-align:middle}
#scores th{font-weight:normal;color:var(--dim)}#scores tr.sec th{padding-top:12px}#scores tr.sec th:first-child{color:var(--amber)}
#scores td.v{font-family:ui-monospace,monospace;white-space:nowrap}#scores td.u,#scores td.o{color:var(--dim)}#scores td.u{white-space:nowrap}
#scores .pb{width:90px;height:6px;margin:0}#scores tr.bad td,#scores .badt{color:#ff9d7a}#scores tr.bad .pb i{background:#ff9d7a}
#scores button{padding:1px 7px;font-size:12px}#scores p{margin:8px 0 0;font-size:13px}
@media(max-width:560px){#scores .b{display:none}#scores td.v,#scores td.u{white-space:normal}}
#hist .ht{font-style:normal;opacity:.6;font-size:.85em;font-variant-numeric:tabular-nums}
#hist em.hb,#hist em.hs{font-style:normal;font-size:.7em;font-weight:700;letter-spacing:.05em;padding:1px 5px;border-radius:3px;background:#444;color:#ddd}
#hist .h-song em.hb{background:#2d5a8a}#hist .h-dj em.hb{background:#7a5a1e}#hist .h-jingle em.hb{background:#6a2d7a}#hist .h-silence em.hb{background:#555}
#hist em.hs{background:#8a2d2d;color:#fff}
#hist li.h-skip{opacity:.5}#hist li.h-skip b{text-decoration:line-through}
#hist li.h-break{list-style:none;border:1px solid #555;border-left:3px solid #c9a227;border-radius:4px;padding:4px 8px;margin:6px 0}
#hist .hbt{font-size:.75em;font-weight:700;letter-spacing:.06em;opacity:.8;margin-bottom:2px}
#hist ol.hbl{margin:0;padding-left:1.4em}
</style></head><body><div class="wrap">
<h1>LAST HOPE RADIO</h1><div class="sub">Preview stream · Milo Pratt, Irvington · shuffled from what's rendered so far</div>
<div class="dial">
  <div class="freq">100.4 FM</div>
  <div class="kind" id="kind">press play</div>
  <div class="title" id="title">&nbsp;</div><div class="artist" id="artist">&nbsp;</div>
  <div class="lyric" id="lyric"></div>
  <div class="bar"><i id="prog"></i></div>
  <div class="ctl">
    <button id="prev" title="Replay what aired before (the game clock pauses; press again to go further back)">⏮ Prev</button><button class="big" id="play">▶ Play</button><button id="skip">Skip ⏭</button><button id="flagnow" class="flag">⚑ flag</button>
    <label>Vol <input type="range" id="vol" min="0" max="1" step="0.01" value="0.8"></label>
    <label title="Sandbox option Talk amount">Talk <select id="talkamt"><option value="0.6">Less</option><option value="1.0" selected>Normal</option><option value="1.5">More</option></select></label> <label title="Sandbox option Overnight: what airs while Milo sleeps">Overnight <select id="sleepmode"><option value="automation">Automation</option><option value="deadair">Dead air</option><option value="mix">Mix</option></select></label>
  </div>
  <div class="stat" id="stat"></div>
  <details id="scores" open hidden><summary id="scsum">Scores</summary><div id="scbody"></div></details>
</div>
<div class="clk"><div class="live" id="gclock">&nbsp;</div>
  <div class="ctl">
    <label title="The page now runs the real in-game scheduler. The story follows the calendar: before July 9 Hal Whitaker as a normal pro DJ; July 9 (default start) Hal's last day; July 10 the lot, then Milo; July 12 the rename; July 16 the Milo Minute.">Date <input type="date" id="cday" min="1993-07-01" max="1994-12-31" value="1993-07-17"></label>
    <label>Time <input type="time" id="ctime" value="09:00"></label>
    <label>Speed <select id="cspeed"><option value="16">Game speed (1 day = 1.5 h)</option><option value="1">Real time (1x)</option></select></label>
  </div>
  <div class="ctl">
    <label>Weather <select id="cwx"><option value="clear">Clear</option><option value="rain">Rain</option><option value="storm">Storm</option><option value="fog">Fog</option><option value="snow">Snow</option><option value="hot">Hot</option><option value="cold">Cold</option></select></label>
    <label><input type="checkbox" id="cpower" checked> Power on</label>
    <label><input type="checkbox" id="cwater" checked> Water on</label>
    <label><input type="checkbox" id="cdrift" checked> Weather changes over time</label>
  </div>
  <div class="ctl">
    <label>Event <select id="cev"><option value="">None</option><option value="power_off">Power goes out</option><option value="water_off">Water shut off</option><option value="storm_over">Storm passes</option><option value="first_snow">First snow</option><option value="helicopter">Helicopter</option><option value="day3">Day 3 milestone</option><option value="day7">Day 7 milestone</option><option value="day30">Day 30 milestone</option><option value="day100">Day 100 milestone</option></select></label>
    <button id="cfire">Fire</button><span class="stat" id="cpend" style="margin:0"></span>
  </div>
  <div class="ctl">
    <label><input type="checkbox" id="skmilo"> Skip Milo</label>
    <label><input type="checkbox" id="skmusic"> Skip music</label>
    <label><input type="checkbox" id="skjing"> Skip jingles</label>
  </div></div>
<div class="clk"><div id="gsum" role="status">Music: every genre</div>
  <div class="ctl" id="genres" role="group" aria-label="Genres to play" style="gap:8px"></div></div>
<h2>RECENTLY PLAYED · ⚑ flag anything: ↻ re-take for a fresh recording, ✕ remove to drop it for good</h2><ol id="hist"></ol>
<h2>WHAT'S HAPPENING</h2><div class="prog" id="activity">loading…</div>
<h2>PROGRESS TOWARD THE FULL STATION</h2><div class="prog" id="progress">loading…</div>
</div>
<script>
let M=null, audio=new Audio(), queue=[], planning=false, played=[], RP={on:false,idx:-1,resume:null}, cur=null, playing=false, lastProg=Date.now(), lastT=-1;
const canOgg=!!audio.canPlayType('audio/ogg; codecs="vorbis"'), canFlac=!!audio.canPlayType('audio/flac');
function fmtUrl(u){return (u.endsWith('.ogg')&&!canOgg)||(u.endsWith('.flac')&&!canFlac)?u.replace(/\.(ogg|flac)$/,'.mp3'):u}
async function safeNext(){try{await next()}catch(e){console.error(e);queue=[];planning=false;try{await next()}catch(e2){console.error(e2)}}}
setInterval(()=>{if(!playing||!cur)return;
  if(audio.currentTime!==lastT){lastT=audio.currentTime;lastProg=Date.now();return}
  if(!audio.paused&&Date.now()-lastProg>12000){console.warn('stalled, skipping',cur.id);lastProg=Date.now();safeNext()}
  else if(audio.paused&&cur.kind!=='silence'&&Date.now()-lastProg>12000){lastProg=Date.now();audio.play().catch(()=>safeNext())}},2000);
const st={recentSongs:[],recentArtists:[],recentClips:[],sinceBreak:0,arcs:{},songCount:0};
const $=id=>document.getElementById(id);
const rnd=a=>a[Math.floor(Math.random()*a.length)];
// ---- game clock. The UI shows GAME days (day 1 = Fri July 9 1993, the default start). Internally gameDay() is
// Milo's count (July 10 = 1), which is what the content `days` tags use: gameDay() = game day - 1.
const GC={base:0,t0:Date.now(),running:false,speed:16};
function gameNow(){return GC.base+(GC.running?(Date.now()-GC.t0)/60000*GC.speed:0)}
function gameDay(){return Math.floor(gameNow()/1440)+1}
function gameHour(){return Math.floor((((gameNow()%1440)+1440)%1440)/60)}
function gameDate(){return new Date(Date.UTC(1993,6,10+gameDay()-1))}
function phaseNow(){const d=gameDay();return d<=7?'early':d<=40?'weeks':'months'}
function todNow(){const h=gameHour();return h>=5&&h<11?'morning':h<17?'day':h<21?'evening':'night'}
function seasonNow(){const m=gameDate().getUTCMonth();return [11,0,1].includes(m)?'winter':m<5?'spring':m<8?'summer':'fall'}
function wxNow(){const w=$('cwx').value;return w==='storm'?['storm','rain']:[w]}   // a storm also sets rain, like the game
function wxOk(v){return !v||v==='any'||wxNow().some(w=>listHas(v,w))}
function sw(id){return $(id).checked?'on':'off'}
function clockSet(running){GC.base=gameNow();GC.t0=Date.now();GC.running=running;if(running&&st.nextWx==null)resetDrift()}
function saveClock(){localStorage.setItem('lhrClock3',JSON.stringify({day:$('cday').value,time:$('ctime').value,speed:$('cspeed').value,wx:$('cwx').value,power:$('cpower').checked,water:$('cwater').checked,drift:$('cdrift').checked}))}
function readClock(){let v=$('cday').value||'1993-07-17';if(v<'1993-07-01')v='1993-07-01';
  const day=Math.round((Date.parse(v+'T00:00:00Z')-Date.UTC(1993,6,9))/86400000),tm=($('ctime').value||'09:00').split(':');
  schedReset();$('cday').value=v;GC.speed=+$('cspeed').value||16;GC.base=(day-1)*1440+(+tm[0]||0)*60+(+tm[1]||0);GC.t0=Date.now();saveClock()}
function paintClock(){const g=gameNow(),d=gameDate(),m=Math.floor(((g%1440)+1440)%1440),h=Math.floor(m/60),mm=m%60;
  $('gclock').textContent=`${storyLabel()} · ${d.toLocaleDateString('en-US',{weekday:'short',month:'short',day:'numeric',year:'numeric',timeZone:'UTC'}).replace(/,/g,'')} · ${h%12||12}:${String(mm).padStart(2,'0')} ${h<12?'AM':'PM'} · ${todNow()} · ${$('cwx').value} · power ${sw('cpower')} · water ${sw('cwater')}${GC.running?'':' (stopped)'}`}
try{const c=JSON.parse(localStorage.getItem('lhrClock3')||'null');if(c){$('cday').value=c.day;$('ctime').value=c.time;$('cspeed').value=c.speed;
  if(c.wx)$('cwx').value=c.wx;$('cpower').checked=c.power!==false;$('cwater').checked=c.water!==false;$('cdrift').checked=c.drift!==false}}catch(e){}
readClock();setInterval(paintClock,500);paintClock();
// day/time edits re-set the clock (keeps running if playing); speed change rebases from the current game time; weather/power/water only feed the planner
['cday','ctime'].forEach(i=>$(i).onchange=()=>{const was=GC.running;readClock();GC.running=was;st.nextWx=null;paintClock()});
$('cspeed').onchange=()=>{const was=GC.running;GC.base=gameNow();GC.t0=Date.now();GC.speed=+$('cspeed').value||16;GC.running=was;saveClock();paintClock()};
['cpower','cwater','cdrift'].forEach(i=>$(i).onchange=()=>{saveClock();paintClock()});
// ---- weather drift + events
let lastWx=$('cwx').value;
const WXW={summer:{clear:45,hot:20,rain:15,storm:8,fog:12},fall:{clear:45,rain:25,fog:20,storm:5,cold:5},winter:{clear:35,cold:30,snow:20,fog:10,rain:5},spring:{clear:45,rain:30,fog:15,storm:10}};
function resetDrift(){st.nextWx=gameNow()+(4+Math.random()*6)*60}
function addNote(txt){const li=document.createElement('li');li.innerHTML='<b></b>';li.firstChild.textContent=txt;$('hist').prepend(li);while($('hist').children.length>40)$('hist').lastChild.remove()}
function queueEvent(n){st.pendingEv=st.pendingEv||[];if(!st.pendingEv.includes(n))st.pendingEv.push(n);paintPend()}
function paintPend(){$('cpend').textContent=(st.pendingEv||[]).length?'pending: '+st.pendingEv.join(', '):''}
function setWx(w,note){const old=lastWx;$('cwx').value=w;lastWx=w;resetDrift();saveClock();
  if(note&&w!==old)addNote('☁ weather: '+w);
  if(old==='storm'&&w!=='storm')queueEvent('storm_over');
  if(w==='snow'&&!st.snowSeen){st.snowSeen=true;queueEvent('first_snow')}
  paintClock()}
function driftTick(){if(!GC.running||!$('cdrift').checked)return;
  if(st.nextWx==null)resetDrift();
  if(gameNow()<st.nextWx)return;
  const t=WXW[seasonNow()],k=Object.keys(t);let r=Math.random()*k.reduce((a,x)=>a+t[x],0),w=k[0];
  for(const x of k){r-=t[x];if(r<=0){w=x;break}}
  setWx(w,true)}
$('cwx').onchange=()=>setWx($('cwx').value,false);
function fireEvent(n){if(!n)return;
  if(n==='power_off'){$('cpower').checked=false;saveClock();$('cev').value='';paintClock();return}   // the switch change fires it, as in the game
  else if(n==='water_off'){$('cwater').checked=false;saveClock();$('cev').value='';paintClock();return}
  else if(n==='first_snow'){st.snowSeen=true;if(lastWx!=='snow')setWx('snow',true)}
  else if(n==='storm_over'&&lastWx==='storm')setWx('clear',true);
  queueEvent(n);$('cev').value='';paintClock()}
$('cfire').onclick=()=>fireEvent($('cev').value);
setInterval(driftTick,1000);
const SK={milo:'skmilo',music:'skmusic',jing:'skjing'};
try{const k=JSON.parse(localStorage.getItem('lhrSkip')||'{}');for(const n in SK)$(SK[n]).checked=!!k[n]}catch(e){}
Object.values(SK).forEach(i=>$(i).onchange=()=>{const k={};for(const n in SK)k[n]=$(SK[n]).checked;localStorage.setItem('lhrSkip',JSON.stringify(k));
  if(allSkipped()&&playing)stopAll()});
function allSkipped(){return Object.values(SK).every(i=>$(i).checked)}
function isSkipped(it){return $(it.kind==='dj'?'skmilo':it.kind==='song'||it.kind==='silence'?'skmusic':'skjing').checked}
// ---- genre filter: the server's scheduler then picks only from these genres (none chosen = all)
const GN={pop80s:'80s pop',new_wave:'New wave',hiphop:'Hip hop',soul_rnb:'Soul and R&B',jazz_lounge:'Jazz lounge',alt_rock:'Alt rock'};
let GF=new Set();try{GF=new Set(JSON.parse(localStorage.getItem('lhrGenres')||'[]'))}catch(e){}
function genreName(g){return GN[g]||(g[0].toUpperCase()+g.slice(1)).replace(/_/g,' ')}
function genreOk(it){return !GF.size||it.kind!=='song'||GF.has(it.genre)}
function paintGenres(){
  if(!M)return;const n={};M.songs.forEach(s=>n[s.genre]=(n[s.genre]||0)+1);
  for(const g of [...GF])if(!n[g])GF.delete(g);
  const box=$('genres'),had=document.activeElement&&box.contains(document.activeElement)?document.activeElement.dataset.g:null;box.textContent='';
  for(const g of ['',...Object.keys(n).sort((a,b)=>genreName(a).localeCompare(genreName(b)))]){
    const b=document.createElement('button'),c=document.createElement('span');b.type='button';b.dataset.g=g;
    b.textContent=(g?genreName(g):'All')+' ';c.textContent=g?n[g]:M.songs.length;b.append(c);
    b.setAttribute('aria-pressed',g?GF.has(g):!GF.size);b.onclick=()=>pickGenre(g);box.append(b);if(g===had)b.focus()}
  $('gsum').textContent=GF.size?`Music: ${[...GF].map(genreName).join(', ')} · ${[...GF].reduce((a,g)=>a+n[g],0)} songs`:'Music: every genre'}
function pickGenre(g){
  if(!g)GF.clear();else if(!GF.delete(g))GF.add(g);
  localStorage.setItem('lhrGenres',JSON.stringify([...GF]));paintGenres();
  queue=queue.filter(q=>q.resumed||genreOk(q));
  if(playing&&!RP.on&&!planning&&cur&&!genreOk(cur))safeNext()}      // the song playing now is not wanted any more
function stopAll(){playing=false;clockSet(false);$('play').textContent='▶ Play';audio.pause();$('kind').textContent='Everything is skipped';$('title').innerHTML='&nbsp;';$('artist').innerHTML='&nbsp;';$('lyric').textContent='Uncheck at least one of Skip Milo / music / jingles.'}
function listHas(v,x){return !v||v==='any'||v.split(',').map(s=>s.trim()).includes(x)}
function fits(c,song){const m=c.tags.match;return !m||(!!song&&m.split(',').every(k=>(song.feat||[]).includes(k)))}
function clipOk(c,ev){const t=c.tags;
  if(!listHas(t.tod,todNow())||!listHas(t.season,seasonNow()))return false;
  if(!wxOk(t.weather))return false;
  if(t.power&&!listHas(t.power,sw('cpower')))return false;
  if(t.water&&!listHas(t.water,sw('cwater')))return false;
  if(t.event&&!(ev&&t.event===ev))return false; if(t.days){const [a,b]=String(t.days).split('-');const D=gameDay();if(+a>D||(b!==''&&b!==undefined&&+b<D))return false}
  if(t.phase&&!listHas(t.phase,phaseNow()))return false;
  return true}
function pickSong(){
  const n=M.songs.length, win=Math.floor(n*0.6), tod=todNow();
  const all=M.songs.filter(s=>!GF.size||GF.has(s.genre));
  let pool=all.filter(s=>!st.recentSongs.includes(s.id)&&!st.recentArtists.slice(-8).includes(s.artist_id));
  if(!pool.length)pool=all.filter(s=>!st.recentSongs.slice(-5).includes(s.id));
  if(!pool.length)pool=all;
  const w=pool.map(s=>(listHas(s.tod,tod)?(s.tod==='any'?1:2):0.25)*(tod==='night'?(s.energy<=3?1.5:0.6):tod==='day'?(s.energy>=3?1.3:0.9):1));
  let r=Math.random()*w.reduce((a,b)=>a+b,0),i=0;for(;i<pool.length-1;i++){r-=w[i];if(r<=0)break}
  const s=pool[i];st.recentSongs.push(s.id);st.recentSongs=st.recentSongs.slice(-win);
  st.recentArtists.push(s.artist_id);st.recentArtists=st.recentArtists.slice(-20);st.lastSong=st.curSong;st.curSong=s;return s}
function pickClip(cats,extra,ev){
  let all=M.clips.filter(c=>c.tags.voice!=='hal'&&c.tags.category!=='handoff'&&cats.includes(c.tags.category)&&!c.tags.after&&clipOk(c,ev)&&(extra?extra(c):!c.tags.for_song));
  // arcs (story/ham) play in step order once each
  all=all.filter(c=>{if(!c.tags.arc)return true;const a=c.tags.arc,step=+c.tags.step||1;return step===(st.arcs[a]||0)+1});
  if(!all.length)return null;
  let pool=all.filter(c=>!st.recentClips.includes(c.id));
  // every clip of these categories heard recently: replay the one heard longest ago (don't go silent)
  if(!pool.length&&!all.some(c=>c.tags.once))pool=[all.reduce((a,b)=>st.recentClips.lastIndexOf(a.id)<=st.recentClips.lastIndexOf(b.id)?a:b)];
  if(!pool.length)return null;const c=rnd(pool);st.recentClips=st.recentClips.filter(x=>x!==c.id);
  if(c.tags.arc)st.arcs[c.tags.arc]=(st.arcs[c.tags.arc]||0)+1;
  st.recentClips.push(c.id);st.recentClips=st.recentClips.slice(-Math.floor(M.clips.length*0.5));return c}
function chain(out,c){out.push(item('dj',c));const f=M.clips.filter(x=>x.tags.after===c.id);return f.length?chain(out,rnd(f)):c}
function item(kind,x){return{kind,voice:(x.tags&&x.tags.voice)||'',era:x.era||'',ms:x.ms||0,title:x.title||'',artist:x.artist||'',genre:x.genre||'',sub:x.genre?`${x.genre.replace('_',' ')} · ${x.year}`:'',url:x.url,lines:x.lines||[],id:x.id}}
// ---- the REAL in-game scheduler (server runs SRS_Scheduler.lua): one unit per call, like the station does
const MILESTONES=[3,7,30,100];
function schedReset(){st.sched={seed:Math.floor(Math.random()*1e9),needReset:true,fired:{},lastPower:null,lastWater:null};queue=[]}
async function schedCall(body){const r=await fetch('sched',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});return r.json()}
function findItem(id){if(!M._idx){M._idx={};for(const k of ['songs','clips','jingles'])for(const x of M[k])M._idx[x.id]=x}return M._idx[id]}
function storyLabel(){const S=st.sched||{},d=gameDay();
  if(S.story==='hal'||(!S.story&&d<=0))return "Hal's era";
  if(S.story==='dead')return 'The lot (dead air)';
  return (d<=2?'Intern days':d<=6?'Rookie days':'Week '+(Math.floor((d-1)/7)+1))+(S.mode==='asleep'?' · Milo asleep':S.mode==='break'?' · Milo on a break':'')}
async function planReal(){
  if(!st.sched)schedReset();const S=st.sched;
  if(S.needReset){const r=await schedCall({cmd:'reset',seed:S.seed});if(r.ok)S.needReset=false}
  const cal=gameDay();
  for(const d of MILESTONES)if(cal>=d&&!S.fired[d]){S.fired[d]=true;if(cal-d<=1)queueEvent('day'+d)}   // as SRS_Context.poll
  const p=sw('cpower'),w=sw('cwater');
  if(S.lastPower==='on'&&p==='off')queueEvent('power_off');
  if(S.lastWater==='on'&&w==='off')queueEvent('water_off');
  S.lastPower=p;S.lastWater=w;
  const ev=(st.pendingEv||[]).splice(0);paintPend();
  const g=gameNow(),wx={};wxNow().forEach(x=>wx[x]=true);
  const ctx={cal,hour:(((g%1440)+1440)%1440)/60,weather:wx,season:seasonNow(),power:p,water:w,events:ev,talk:+$('talkamt').value,sleepMode:$('sleepmode').value};
  let u;try{u=await schedCall({cmd:'next',ctx,genres:[...GF]})}catch(e){u={ok:false,error:String(e)}}
  if(!u.ok){addNote('real scheduler failed ('+(u.error||'?')+'): simple planner for now');st.pendingEv=ev.concat(st.pendingEv||[]);return planNext()}
  if(u.fresh&&!S.needReset)addNote('catalog changed: scheduler restarted');
  S.mode=u.mode;S.story=u.story;
  if(u.kind==='silence')return [{kind:'silence',ms:u.ms||0,id:'dead_air',lines:[],reason:u.reason||''}];
  const x=findItem(u.id)||u.item;
  if(!x){addNote('not in the web manifest: '+u.id);return [{kind:'silence',ms:1000,id:'dead_air',lines:[],reason:'missing '+u.id}]}
  const it=item(u.kind,x);it.reason=u.reason||'';return [it]}
// ---- the old simple planner: only a fallback now
function planNext(){
  const s=pickSong(), out=[];st.songCount++;
  const talk=true;   // fallback planner only
  if((st.pendingEv||[]).length){   // a fired event forces a break: Milo reports it before the next song
    const n=st.pendingEv.shift();paintPend();
    const c=pickClip(['event'],c=>c.tags.event===n,n);
    if(c){chain(out,c);st.sinceBreak=0;out.push(item('song',s));return out}
    addNote('no clip for '+n)}
  const today=gameDay(), hr=gameHour();
  if(talk&&hr>=19&&hr<21&&st.mmDay!==today){
    const body=pickClip(['milo_minute']);
    if(body){st.mmDay=today;st.sinceBreak=0;
      const o=pickClip(['mm_open']),c=pickClip(['mm_close']);
      if(o)out.push(item('dj',o));out.push(item('dj',body));if(c)out.push(item('dj',c));
      out.push(item('song',s));return out}}
  if(talk&&st.songCount===1){const g=pickClip(['greeting','station_id']);if(g)out.push(item('dj',g))}
  else if(talk&&st.sinceBreak>=Math.floor(Math.random()*2)){   // talk after every 1-2 songs (user: Milo should be chattier)
    st.sinceBreak=0;
    // at most one station mention ("Last Hope Radio", IDs, jingles) per break
    const byId=id=>M.clips.find(c=>c.id===id);
    const branded=()=>out.some(x=>x.kind==='jingle'||(x.kind==='dj'&&(byId(x.id)||{tags:{}}).tags.brand));
    const nb=c=>!(c.tags.brand&&branded());
    if(Math.random()<0.45){const b=pickClip(['backsell'],c=>!c.tags.for_song&&fits(c,st.lastSong)&&nb(c));if(b)out.push(item('dj',b))}
    // main segment: personality first (banter/stories/humor ~half), station business after
    const r=Math.random();let main=null;
    if(r<0.12&&M.jingles.some(j=>!j.era)&&!branded())out.push(item('jingle',rnd(M.jingles.filter(j=>!j.era))));
    else{const cats=r<0.20?(branded()?['banter']:['station_id']):r<0.45?['banter']:r<0.53?['humor']:r<0.61?['story','ham']:r<0.69?['lore','roof_report','dedication']:r<0.77?['tip']:r<0.83?['trading_post']:r<0.89?['kitchen']:r<0.94?(hr>=8&&hr<19&&st.mmDay!==today?['mm_promo']:['donation']):['donation','weather'];
      // long-form piece (1-2 min, several parts) at most every ~25 min, from about a third of breaks
      const longOk=(gameNow()-(st.lastLong||-1e9))/GC.speed>25&&Math.random()<0.35;
      const lf=longOk?pickClip(['longform'],c=>!c.tags.for_song&&nb(c)):null;
      if(lf){st.lastLong=gameNow();main=chain(out,lf)}
      else{main=pickClip(cats,c=>!c.tags.for_song&&nb(c))||pickClip(['banter'],c=>!c.tags.for_song&&nb(c));if(main)main=chain(out,main)}}
    // chat: a second, personal bit so Milo isn't only announcing
    // a lead clip ("here's a song for you") hands off to the song: nothing may follow it
    const lead=!!(main&&main.tags.lead);
    if(!lead&&Math.random()<0.5){const ch=pickClip(Math.random()<0.75?['banter']:['humor'],c=>!c.tags.for_song&&!c.tags.lead&&nb(c)&&(!main||c.id!==main.id));if(ch)out.push(item('dj',ch))}
    if(lead){out.push(item('song',s));return out}
    const own=M.clips.filter(c=>c.tags.category==='intro'&&c.tags.for_song===s.id&&!st.recentClips.includes(c.id)&&nb(c));
    const gen=()=>pickClip(['intro'],c=>!c.tags.for_song&&fits(c,s)&&nb(c));
    let intro=null;
    if(Math.random()<0.85){intro=own.length?(Math.random()<0.15?(gen()||rnd(own)):rnd(own)):(Math.random()<0.4?gen():null)}
    if(intro){out.push(item('dj',intro));if(!st.recentClips.includes(intro.id))st.recentClips.push(intro.id)}
  }else st.sinceBreak++;
  out.push(item('song',s));return out}
// ---- scores of the song that is playing (measured on its current take)
let scFor=null;
try{$('scores').open=localStorage.getItem('lhrScores')!=='closed'}catch(e){}
$('scores').ontoggle=()=>{try{localStorage.setItem('lhrScores',$('scores').open?'open':'closed')}catch(e){}};
function scEl(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e}
async function showScores(){
  const me=cur;if(me===scFor)return;scFor=me;
  if(!me||me.kind!=='song'){$('scores').hidden=true;return}
  let d;try{const r=await fetch('scores/'+me.id);if(!r.ok)throw new Error(r.status);d=await r.json()}
  catch(e){if(cur===me){$('scsum').textContent='Scores could not be loaded';$('scbody').replaceChildren();$('scores').hidden=false}return}
  if(cur!==me)return;
  $('scsum').textContent='Scores: '+(d.why.length?(d.vote==='keep'?'flagged, but you kept it':'flagged'):'passes every check')+(d.tries?` (new take, try ${d.tries})`:'');
  const t=scEl('table');
  d.sections.forEach((s,n)=>{const h=scEl('tr','sec');h.append(scEl('th','',s.name),scEl('th','b'),scEl('th'),scEl('th','',n?'':'Usual '+d.genre),scEl('th'));t.append(h);
    for(const r of s.rows){const tr=scEl('tr',r.bad?'bad':''),b=scEl('td','b'),o=scEl('td','o',r.note);
      if(r.bar!=null){const p=scEl('div','pb'),i=scEl('i','r');i.style.width=100*r.bar+'%';p.append(i);b.append(p)}
      if(r.at!=null){const g=scEl('button','',`▶ ${Math.floor(r.at/60)}:${String(r.at%60).padStart(2,'0')}`);g.title='Jump to this moment';
        g.onclick=()=>{if(cur===me)audio.currentTime=Math.max(0,r.at-1)};if(r.note)o.append(' ');o.append(g)}
      tr.append(scEl('td','',r.label),b,scEl('td','v',r.value),scEl('td','v u',r.usual),o);t.append(tr)}
    for(const x of s.text||[]){const tr=scEl('tr'),c=scEl('td','o',x);c.colSpan=5;tr.append(c);t.append(tr)}});
  $('scbody').replaceChildren(...d.why.map(w=>scEl('p','badt',w)),t,...(d.unmeasured?[scEl('p','',d.unmeasured)]:[]));
  $('scores').hidden=false}
setInterval(showScores,300);
let FL={};   // "kind:id" -> state
async function loadFlags(){try{const L=await (await fetch('flags.json')).json();FL={};L.forEach(f=>FL[f.kind+':'+f.id]=f.state);
  document.querySelectorAll('[data-fk]').forEach(b=>paintFlag(b))}catch(e){}}
function paintFlag(b){const s=FL[b.dataset.fk];b.textContent=s==='replaced'?'✓ replaced':s==='waiting'?'⚑ re-take queued':s==='removed'?'✕ removed':s==='error'?'⚑ error':'⚑ flag';
  b.disabled=s==='waiting'||s==='removed';b.className='flag'+(s?' on':'')}
function flagItem(it,b){if(b.nextSibling&&b.nextSibling.className==='fmenu'){b.nextSibling.remove();return}
  const m=document.createElement('span');m.className='fmenu';
  m.innerHTML=`<button class="flag">↻ re-take</button><button class="flag">✕ remove</button><button class="flag">cancel</button>`;
  const [r,x,c]=m.querySelectorAll('button');r.onclick=()=>{m.remove();sendFlag(it,'retake')};x.onclick=()=>{m.remove();sendFlag(it,'remove')};c.onclick=()=>m.remove();
  b.after(m)}
async function sendFlag(it,action){const what=it.kind==='song'?`"${it.title}"`:it.kind==='jingle'?'this jingle':'this Milo clip';
  const q=action==='remove'?`Remove ${what} from the station for good?\n(Kept on disk; restorable from content/removed.json.)\nOptional note:`:`Re-take ${what} (new recording/render)?\nOptional note (what was wrong):`;
  const note=prompt(q,'');if(note===null)return;
  if(action==='remove'&&cur&&cur.kind===it.kind&&cur.id===it.id)safeNext();
  try{const r=await fetch('flag',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind:it.kind,id:it.id,note,action})});
    if(!r.ok)throw new Error(await r.text());FL[it.kind+':'+it.id]=action==='remove'?'removed':'waiting';document.querySelectorAll(`[data-fk="${it.kind}:${it.id}"]`).forEach(paintFlag)}
  catch(e){alert('Flag failed: '+e.message)}}
function label(it){if(it.kind==='song')return [`♪ ${it.title}`,it.artist];
  if(it.kind==='silence')return ['… dead air',Math.round((it.ms||0)/1000)+' s'];
  const t=(it.lines&&it.lines[0]&&it.lines[0].text)||'';
  if(it.kind==='jingle')return [it.era==='hometown'?'★ Hometown jingle':'★ Jingle',(it.title&&it.title!=='Last Hope Radio'?it.title+' · ':'')+it.id];
  return [`🎙 ${it.voice==='hal'?'Hal':'Milo'}: “${t.length>70?t.slice(0,70)+'…':t}”`,it.id]}
// History: newest group on top. A song is its own row; everything aired between two songs (backsell, talk, ID,
// jingle, intro...) is boxed as one BREAK, listed in play order, so you can see how the audio is grouped.
let histBreak=null;
function histTime(g){const d=new Date(Date.UTC(1993,6,9)+Math.floor(g/1440)*86400000),m=Math.floor(((g%1440)+1440)%1440),h=Math.floor(m/60);
  return `${d.toLocaleDateString('en-US',{month:'short',day:'numeric',timeZone:'UTC'})} ${h%12||12}:${String(m%60).padStart(2,'0')} ${h<12?'AM':'PM'}`}
function addHist(it,skipped){const li=document.createElement('li'),[a,b]=label(it);
  const badge=it.kind==='song'?'SONG':it.kind==='jingle'?'JINGLE':it.kind==='silence'?'DEAD AIR':it.voice==='hal'?'HAL':'MILO';
  li.className='h-'+it.kind+(skipped?' h-skip':'');
  li.innerHTML=`<i class="ht"></i> <em class="hb"></em>${skipped?' <em class="hs">SKIPPED</em>':''} <b></b> <span></span> <button class="rp" title="replay this (game clock pauses)">▶</button> <button data-fk="${it.kind}:${it.id}"></button>`;
  const rb=li.querySelector('.rp');if(it.kind==='silence')rb.style.display='none';
  rb.onclick=()=>{const i=played.lastIndexOf(it);if(i<0)return;if(!RP.on&&it===cur){addNote('that is playing now');return}replayAt(i)};
  li.querySelector('.ht').textContent=histTime(it.t!=null?it.t:gameNow());li.querySelector('.hb').textContent=badge;
  li.querySelector('b').textContent=a;li.querySelector('span').textContent='— '+b+(it.reason?' · '+it.reason:'');
  const btn=li.querySelector('button');if(it.kind==='silence')btn.style.display='none';paintFlag(btn);btn.onclick=()=>flagItem(it,btn);
  if(it.kind==='song'){histBreak=null;$('hist').prepend(li)}
  else{if(!histBreak){histBreak=document.createElement('li');histBreak.className='h-break';
      histBreak.innerHTML='<div class="hbt">BREAK</div><ol class="hbl"></ol>';$('hist').prepend(histBreak)}
    histBreak.querySelector('.hbl').append(li);
    const n=histBreak.querySelectorAll('.hbl>li').length,sk=histBreak.querySelectorAll('.hbl>li.h-skip').length;
    histBreak.querySelector('.hbt').textContent=`BREAK · ${n} item${n>1?'s':''}${sk?` · ${sk} skipped`:''}`}
  while($('hist').children.length>40)$('hist').lastChild.remove();
  const nb=$('flagnow');nb.dataset.fk=it.kind+':'+it.id;paintFlag(nb);nb.onclick=()=>flagItem(it,nb)}
loadFlags();setInterval(loadFlags,2*60*1000);
async function loadActivity(){try{const A=await (await fetch('activity.json')).json();
  const esc=x=>String(x||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
  const ago=t=>{const m=Math.round((A.t-t)/60);return m<1?'just now':m<60?m+' min ago':(m/60).toFixed(1)+' h ago'};
  const now=A.now.map(i=>{
    if(i.total){const p=Math.round(100*i.done/i.total);
      return `<div style="margin:6px 0"><b>● ${esc(i.what)}</b> <span class="n">${i.done} of ${i.total} (${p}%)${i.eta?' · '+esc(i.eta):''}</span>
        <div class="bar" style="margin-top:4px"><i style="width:${p}%"></i></div></div>`}
    return `<div style="margin:6px 0"><b>● ${esc(i.what)}</b> <span class="n">${i.who?esc(i.who)+' · ':''}${i.since?'started '+ago(i.since):''}</span></div>`}).join('')
    ||`<div class="n">${A.gpu==='stopped'?'○ Nothing running (the GPU runner is stopped)':'◌ Nothing running right now. The GPU checks for new work every minute.'}</div>`;
  const rec=A.recent.map(e=>`<div style="margin:4px 0">${e.failed?'✕':'✓'} ${esc(e.what)} <span class="n">· ${ago(e.end)}</span>${e.result?`<div class="n" style="padding-left:18px">${esc(e.result)}</div>`:''}</div>`).join('')||'<div class="n">nothing yet</div>';
  $('activity').innerHTML=`<h2 style="margin-top:0">NOW</h2>${now}<h2 style="margin-top:12px">RECENTLY FINISHED</h2>${rec}`}
 catch(e){console.error(e)}}
loadActivity();setInterval(loadActivity,30*1000);
let prevItem=null,skipRun=0;
async function next(){
  if(planning||RP.on)return;
  if(allSkipped()){stopAll();return}
  if(!queue.length){planning=true;try{for(let i=0;i<4;i++){queue=await planReal();if(queue.every(genreOk))break}}finally{planning=false}}
  if(RP.on)return;   // a replay started while the scheduler was asked: the planned item waits in the queue
  const prev=prevItem;cur=queue.shift();prevItem=cur;if(cur)cur.t=gameNow();
  const fresh=!!cur&&!cur.resumed;if(cur){cur.resumed=false;if(fresh&&cur.kind!=='silence'){played.push(cur);if(played.length>300)played.shift()}}
  if(isSkipped(cur)){   // planned as normal, but not played: log it, advance the game clock by its length, move on
    const it=cur;cur=null;it.skipped=true;audio.pause();lastProg=Date.now();
    GC.base+=(it.ms||0)/60000*GC.speed;if(fresh)addHist(it,true);driftTick();paintClock();
    $('kind').textContent='skipping…';$('title').textContent=label(it)[0];$('artist').textContent='';$('lyric').textContent='';
    if(++skipRun>5000){skipRun=0;return}
    setTimeout(()=>{if(playing)safeNext()},1000);return}   // 1 s per skipped item, so the history can be followed
  skipRun=0;
  if(cur.kind==='silence'){   // dead air: the game plays only the carrier hiss for this long (real time)
    audio.pause();lastProg=Date.now();const me=cur;
    $('kind').textContent='dead air';$('title').textContent='(carrier hiss)';$('artist').textContent=cur.reason||'';$('lyric').textContent='';
    if(fresh)addHist(cur);setTimeout(()=>{if(cur===me&&playing)safeNext()},cur.ms||1000);return}
  audio.src=fmtUrl(cur.url);lastProg=Date.now();audio.volume=+$('vol').value;
  const gap=prev&&!prev.skipped&&prev.kind==='dj'&&cur.kind==='dj'?750:0;   // 0.75 s pause between two Milo clips
  const me=cur;setTimeout(()=>{if(cur===me&&playing)audio.play().catch(()=>{})},gap);
  $('kind').textContent=cur.kind==='song'?'now playing':/^(milo_minute|mm_open|mm_close)/.test(cur.id)?'★ the milo minute':cur.kind==='jingle'?'station jingle':cur.voice==='hal'?'Hal on the mic':'Milo on the mic';
  $('title').textContent=cur.kind==='song'?cur.title:cur.kind==='jingle'?(cur.era==='hometown'?'Hometown 100.4':'Last Hope Radio'):cur.voice==='hal'?'Hal Whitaker':'Milo Pratt';
  $('artist').textContent=cur.kind==='song'?`${cur.artist} · ${cur.sub}`:'100.4 FM, Irvington';
  $('lyric').textContent=cur.kind==='song'?'♪':'';
  if(fresh)addHist(cur);
  document.title=(cur.kind==='song'?cur.title+' — ':'')+'Last Hope Radio 100.4';
}
audio.addEventListener('ended',()=>{if(RP.on)replayStep(1);else safeNext()});
audio.addEventListener('error',()=>setTimeout(()=>{if(RP.on)replayStep(1);else safeNext()},500));
audio.addEventListener('timeupdate',()=>{
  if(!cur)return;const ms=audio.currentTime*1000;let txt=cur.kind==='song'?'♪':'';
  for(const l of cur.lines){if(l.ms<=ms)txt=l.text;else break}
  if(cur.kind==='song'&&cur.lines.length){const last=cur.lines.filter(l=>l.ms<=ms).pop();if(last&&ms-last.ms>7000)txt='♪'}
  $('lyric').textContent=txt;
  if(audio.duration)$('prog').style.width=(100*audio.currentTime/audio.duration)+'%'});
$('play').onclick=async()=>{
  if(!M){M=await (await fetch('manifest.json')).json();paintGenres();
    $('stat').textContent=`${M.songs.length} songs · ${M.clips.length} DJ clips · ${M.jingles.length} jingles in rotation`}
  if(RP.on){if(audio.paused){audio.play();$('play').textContent='❚❚ Pause'}else{audio.pause();$('play').textContent='▶ Play'}return}
  if(!playing){if(allSkipped()){stopAll();return}playing=true;clockSet(true);$('play').textContent='❚❚ Pause';if(!cur)safeNext();else audio.play()}
  else{playing=false;clockSet(false);$('play').textContent='▶ Play';audio.pause()}};
$('skip').onclick=()=>{if(RP.on){replayStep(1);return}if(M){if(allSkipped()){stopAll();return}if(!playing){playing=true;clockSet(true)}$('play').textContent='❚❚ Pause';safeNext()}};
// ---- Prev / replay: re-hear what aired, without touching the game: clock paused, scheduler not asked, nothing logged.
// Skip (or the end of a replayed item) moves forward through the replay; past the newest it returns to live, and
// the item that was interrupted starts again from the top.
function replayAt(i){
  while(i>=0&&i<played.length&&played[i]===RP.resume)i--;
  if(i<0){addNote('nothing older to replay');i=0;if(!played.length||played[0]===RP.resume)return}
  if(!RP.on){RP.on=true;RP.resume=cur;clockSet(false);paintClock()}
  RP.idx=i;const it=played[i];cur=it;lastProg=Date.now();
  audio.src=fmtUrl(it.url);audio.volume=+$('vol').value;audio.play().catch(()=>{});
  const [a,b]=label(it);$('kind').textContent=`⏮ replay ${played.length-i} back · game clock paused · Skip ⏭ = forward`;
  $('title').textContent=a;$('artist').textContent=b;$('lyric').textContent='';$('play').textContent='❚❚ Pause'}
function replayStep(d){let j=RP.idx+d;
  while(j<played.length&&played[j]===RP.resume)j++;   // the interrupted item is resumed live, not replayed
  if(j>=played.length){replayEnd();return}
  replayAt(Math.max(0,j))}
function replayEnd(){RP.on=false;const r=RP.resume;RP.resume=null;audio.pause();cur=null;
  if(r){r.resumed=true;queue.unshift(r);if(r.t!=null)GC.base=r.t}
  addNote('back to live');
  if(playing){clockSet(true);$('play').textContent='❚❚ Pause';safeNext()}else{$('play').textContent='▶ Play';paintClock()}}
$('prev').onclick=()=>{if(!played.length)return;
  if(RP.on)replayAt(RP.idx-1);else{const last=played[played.length-1];replayAt(played.length-1-(last===cur?1:0))}};
$('vol').oninput=e=>audio.volume=+e.target.value;
function fmtB(b){return b>=1e9?(b/1e9).toFixed(2)+' GB':Math.round(b/1e6)+' MB'}
function fmtH(h){if(h==null)return '–';if(h<1)return Math.round(h*60)+' min';return h<48?h.toFixed(1)+' h':(h/24).toFixed(1)+' days'}
async function loadProgress(){try{const p=await (await fetch('progress.json')).json();
  const pct=(a,b)=>b?Math.min(100,100*a/b):0, bar=(w,r,t)=>`<div class="pb"><i class="w" style="width:${pct(w,t)}%"></i><i class="r" style="width:${pct(r,t)}%"></i></div>`;
  const h=x=>x>=10?x.toFixed(0):x.toFixed(1), of=(a,b,u='h')=>`${h(a)} of ${h(b)} ${u}`;
  const row=(name,counts,wH,rH,planH,u='h')=>`<tr><td>${name}</td><td class="n">${counts}</td><td style="width:38%">${bar(wH,rH,Math.max(planH,wH))}</td><td class="n">${of(rH,planH,u)}</td><td class="n">${Math.round(pct(rH,planH))}%</td></tr>`;
  const A=p.avg_song_s/3600;
  const rows=p.genres.map(g=>row(g.genre.replace(/_/g,' '),`${g.done} / ${g.written} / ${g.plan}`,g.written*A,g.secs/3600,g.plan*A)).join('');
  const J=p.jingles;
  $('progress').innerHTML=`<div class="cards" style="grid-template-columns:repeat(2,1fr)">
   <div><b>${of(p.done_h+p.milo.h,p.plan_hours+p.milo.plan_h)}</b><span>total on air · music + Milo · ${Math.round(pct(p.done_h+p.milo.h,p.plan_hours+p.milo.plan_h))}%</span></div>
   <div><b>${of(p.done_h,p.plan_hours)}</b><span>music rendered · ${p.done} of ${p.plan_songs.toLocaleString()} songs</span></div>
   <div><b>${of(p.written_h,p.plan_hours)}</b><span>music written · ${p.written} of ${p.plan_songs.toLocaleString()} songs</span></div>
   <div><b>${of(p.milo.h,p.milo.plan_h)}</b><span>Milo's talk recorded (new voice) · ${p.milo.done.toLocaleString()} clips</span></div></div>
   <div class="legend" style="font-size:13px;color:var(--ink)">${p.active?'● rendering now':'○ renderer idle'} · <b>${p.rate}</b> songs/hour
    · ${p.backlog?`${p.backlog} waiting, done in ~${fmtH(p.eta_backlog_h)}`:'nothing waiting to render'}
    · full ${p.plan_songs.toLocaleString()} songs in ~${fmtH(p.eta_plan_h)} of rendering${p.backlog<p.plan_songs-p.done?' (once written)':''}</div>
   <div class="legend">Music:<i style="background:var(--amber)"></i>rendered<i style="background:#7a5a2a"></i>written, waiting to render</div>
   ${bar(p.written_h,p.done_h,p.plan_hours)}<div class="legend" style="margin-top:-4px">${of(p.done_h,p.plan_hours)} rendered · ${Math.round(pct(p.done_h,p.plan_hours))}%</div>
   <h2 style="margin-top:14px">LIBRARY SIZE</h2><table class="g">
   <tr><td>In-game download (OGG)</td><td class="n"><b style="color:var(--ink)">${fmtB(p.size.ship)}</b></td><td class="n">songs ${fmtB(p.size.ship_songs)} · Milo &amp; jingles ${fmtB(p.size.ship_dj)}</td></tr>
   <tr><td>Projected at the full 88 h music + 12 h talk</td><td class="n">~${fmtB(p.size.proj)}</td><td class="n">at the current bitrate</td></tr>
   <tr><td>Working files on this PC</td><td class="n">${fmtB(p.size.work)}</td><td class="n">lossless renders, not shipped</td></tr></table>
   <h2 style="margin-top:14px">MILO &amp; JINGLES · rendered / written / planned</h2><table class="g">
   ${row("Milo's clips",`${p.milo.done} / ${p.milo.written} / ~${p.milo.plan.toLocaleString()}`,p.milo.h,p.milo.h,p.milo.plan_h)}
   ${row('Jingles',`${J.done} / ${J.written} / ${J.plan}`,J.secs/60,J.secs/60,J.plan_secs/60,'min')}</table>
   <h2 style="margin-top:14px">BY GENRE · songs rendered / written / planned</h2><table class="g">${rows}</table>`}catch(e){console.error(e)}}
loadProgress();setInterval(loadProgress,5*60*1000);
fetch('manifest.json').then(r=>r.json()).then(m=>{if(!M){M=m;paintGenres()}}).catch(()=>{$('gsum').textContent='The genre list loads when you press Play.'});
setInterval(async()=>{if(M){const m=await (await fetch('manifest.json')).json();M=m;paintGenres();$('stat').textContent=`${M.songs.length} songs · ${M.clips.length} DJ clips · ${M.jingles.length} jingles in rotation`}},15*60*1000);
</script></body></html>"""


TRAILER_PAGE = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Last Hope Radio - trailer preview</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{background:#0d1018;color:#e8e2d4;font-family:system-ui,sans-serif;margin:0}.wrap{max-width:1100px;margin:0 auto;padding:20px}
video{width:100%;background:#000;border-radius:6px}h1{font-size:22px}h2{font-size:15px;letter-spacing:.06em;opacity:.8;margin-top:26px}
.g{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}.g img{width:100%;border-radius:4px}.g div{font-size:12px;opacity:.7}
p{opacity:.8;line-height:1.5}a{color:#f5b446}</style></head><body><div class="wrap">
<h1>Last Hope Radio · trailer preview</h1>
<p>Placeholder frames mark where your gameplay clips go. Drop clips into <code>promo/footage/</code> as shot1 … shot6 and the next render cuts them in.
<a href="/">radio</a> · <a href="/voices">voices</a></p>
<video id="tv" controls preload="metadata"></video><script>document.getElementById("tv").src="/trailer/trailer_final.mp4?"+Date.now()</script>
<h2>STILLS</h2><div class="g" id="g"></div></div>
<script>const n=['static3d','horde','car3d','studio3d','dial','shot1','shot2','shot3','shot4','shot5','shot6','end'];
document.getElementById('g').innerHTML=n.map(x=>`<a href="/trailer/still_${x}.jpg"><img src="/trailer/still_${x}.jpg?${Date.now()}"></a><div>${x}</div>`).join('')</script>
</body></html>"""


VOICES_PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Voice auditions</title><style>
:root{--bg:#14120f;--panel:#1f1b16;--ink:#e9e1d2;--dim:#9a8f7c;--amber:#e8a33d;--line:#3a3329}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 Georgia,serif}.wrap{max-width:980px;margin:0 auto;padding:24px 18px 60px}
h1{font:700 15px ui-monospace,monospace;letter-spacing:.2em;color:var(--amber)}h2{font:700 12px ui-monospace,monospace;letter-spacing:.15em;color:var(--dim);margin:28px 0 8px}
.sub{color:var(--dim);font-size:13px}.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:10px 0}
.txt{font-style:italic;color:#f3e6c8;margin:4px 0 8px}.ins{color:var(--dim);font-size:13px}
table{width:100%;border-collapse:collapse}td{padding:5px 6px;border-bottom:1px solid var(--line);vertical-align:middle}td.v{font:13px ui-monospace,monospace;white-space:nowrap}
button{background:#2b251d;color:var(--ink);border:1px solid var(--line);border-radius:6px;padding:5px 10px;font:12px ui-monospace,monospace;cursor:pointer;margin-right:4px}
button:hover,button.on{border-color:var(--amber);color:var(--amber)}label{color:var(--dim);font-size:13px}
</style></head><body><div class="wrap">
<h1>MILO VOICE AUDITION</h1><div class="sub">Breeze TTS 2 candidates vs. the current Kokoro voice. <label><input type="checkbox" id="radio" checked> play the on-air (radio-processed) version</label> · <a href="/" style="color:var(--amber)">back to the station</a></div>
<div id="out">loading…</div></div>
<script>
const a=new Audio();let cur=null;
function play(btn,raw,radio){const u='/vt/'+((document.getElementById('radio').checked&&radio)?radio:raw);
 if(cur===btn&&!a.paused){a.pause();btn.classList.remove('on');return}
 document.querySelectorAll('button.on').forEach(b=>b.classList.remove('on'));a.src=u;a.play();cur=btn;btn.classList.add('on')}
a.onended=()=>document.querySelectorAll('button.on').forEach(b=>b.classList.remove('on'));
const esc=s=>String(s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
fetch('/voices/manifest.json').then(r=>r.json()).then(m=>{const L=Array.isArray(m)?m:(m.entries||[]);
 if(!L.length){document.getElementById('out').innerHTML='<p class="sub">No auditions rendered yet. Check back soon.</p>';return}
 const btn=e=>`<button onclick='play(this,${JSON.stringify(e.wav||e.radio)},${JSON.stringify(e.radio||"")})'>▶ ${e.secs?Number(e.secs).toFixed(1)+'s':'play'}</button>`;
 let h='';
 const card=(title,d)=>{if(!d.length)return;h+=title+`<div class="card"><div class="txt">${esc(d[0].text)}</div><table>`;
  const by={};d.forEach(e=>(by[e.voice]=by[e.voice]||[]).push(e));
  for(const v in by)h+=`<tr><td class="v">${esc(v.replace(/^hal_/,''))}</td><td>${by[v].map(btn).join('')}</td><td class="ins">${esc(by[v][0].instruction)}</td></tr>`;h+='</table></div>'};
 card('<h2>HAL WHITAKER · WHICH VOICE? (same line, five designs × two takes)</h2>',L.filter(e=>e.group==='design'&&e.voice.startsWith('hal_')));
 h+='<h2>MILO (chosen: d4_kentucky_hint_s42)</h2>';
 const d=L.filter(e=>e.group==='design'&&!e.voice.startsWith('hal_'));if(d.length){h+=`<div class="card"><div class="txt">${esc(d[0].text)}</div><table>`;
  const by={};d.forEach(e=>(by[e.voice]=by[e.voice]||[]).push(e));
  for(const v in by)h+=`<tr><td class="v">${esc(v)}</td><td>${by[v].map(btn).join('')}</td><td class="ins">${esc(by[v][0].instruction)}</td></tr>`;h+='</table></div>'}
 h+='<h2>JINGLES &amp; STORY (newest first)</h2>';
 const r=L.filter(e=>e.group!=='design'),ids=[...new Set(r.map(e=>e.id))];
 for(const id of ids){const g=r.filter(e=>e.id===id),t=g.find(e=>e.text)||g[0],ins=g.find(e=>e.instruction);
  h+=`<div class="card"><b>${esc(id)}</b><div class="ins">${esc(ins?ins.instruction:'')}</div><div class="txt">${esc(t.text)}</div><table>`+
   g.sort((x,y)=>(x.voice==='kokoro_current')-(y.voice==='kokoro_current')).map(e=>`<tr><td class="v">${esc(e.voice)}</td><td>${btn(e)}</td></tr>`).join('')+'</table></div>'}
 document.getElementById('out').innerHTML=h});
</script></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8100)
    ap.add_argument("--host", default="0.0.0.0")
    a = ap.parse_args()
    d = build_manifest()
    print(f"{len(d['songs'])} songs, {len(d['clips'])} clips, {len(d['jingles'])} jingles; "
          f"serving on http://{a.host}:{a.port}/", flush=True)
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
