#!/usr/bin/env python3
"""Side-by-side listening page: the current radio songs against re-renders by the new music workflow.

    python3 pipeline/compare_web.py [--port 8101] [--host 0.0.0.0] [--root DIR]

A separate renderer writes build/yue2/songs/<id>/ (info.json last) and build/yue2/state.json; the page polls and
shows each new song as it lands. This server only writes build/yue2/control.json (pause) and votes.json.
"""
import argparse
import json
import os
import re
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import review

ID_PAT = r"s\d{4}_[a-z0-9_]+"
ID_RE = re.compile(ID_PAT)
AUDIO_RE = re.compile(r"/audio/(old|new)/(full|radio|step1|clean|cleanq3|light|classic)/(" + ID_PAT + r")")
AUDIO = {("old", "full"): ("build/songs", "render.flac"), ("old", "radio"): ("build/songs", "final.flac"),
         ("new", "full"): ("build/yue2/songs", "render.flac"), ("new", "radio"): ("build/yue2/songs", "final.flac"),
         ("new", "step1"): ("build/yue2/songs", "step1.ogg")}
AUDIO.update({(side, v): ("build/yue2/songs", f"{side}_{v}.ogg")      # radio_variants.py, no sine effect
              for side in ("old", "new") for v in ("clean", "cleanq3", "light", "classic")})
TEST_RE = re.compile(r"/audio/test/(s\d{4})_([A-Z])")
# the instrumental prompt test: version letter -> what the listener sees
TEST = {"A": "Old prompt", "E": "Catchier description", "F": "Lead instrument", "G": "Lead instrument + film soundtrack",
        "H": "Lead instrument, tune made up by YuE2"}
VOTES = ("keep", "redo", "old", "new", "same")      # the last three: the earlier old/new comparison
STALE_S = 60
OVERLAP_S = 10          # the songs cursor is handed back this far in the past; the page dedupes by id
MAX_BODY = 4096

ROOT = Path(__file__).resolve().parent.parent
_songs = {}             # id -> (stamp, info)
_songs_lock = threading.Lock()
_write_lock = threading.Lock()


def yue_dir():
    return ROOT / "build" / "yue2"


def read_json(path):
    """The parsed file, or None when it is missing or unreadable."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def songs_since(since):
    """Finished songs whose info.json changed at or after `since`, and the cursor to ask with next time."""
    cursor = time.time() - OVERLAP_S
    out, usual = [], review.norms(yue_dir())
    try:
        entries = list(os.scandir(yue_dir() / "songs"))
    except OSError:
        entries = []
    with _songs_lock:
        for e in entries:
            if not ID_RE.fullmatch(e.name):
                continue
            path = os.path.join(e.path, "info.json")
            try:
                st = os.stat(path)
            except OSError:
                continue
            stamp = max(st.st_mtime, st.st_ctime)          # ctime also moves on the renderer's rename
            hit = _songs.get(e.name)
            if not hit or hit[0] != (stamp, st.st_size):
                info = read_json(Path(path))
                if not isinstance(info, dict):
                    cursor = min(cursor, stamp)            # unreadable for now: ask for it again
                    continue
                info["id"] = e.name
                info["review"] = review.review(info, usual)
                info["old_full"] = (ROOT / "build" / "songs" / e.name / "render.flac").is_file()
                hit = _songs[e.name] = ((stamp, st.st_size), info)
            if stamp >= since:
                out.append(hit[1])
    return {"now": cursor, "songs": out}


def status():
    now = time.time()
    state = read_json(yue_dir() / "state.json")
    if not isinstance(state, dict):
        state = None
    stale = False
    if state and state.get("state") not in ("finished", "stopped"):
        updated = state.get("updated")
        stale = not isinstance(updated, (int, float)) or now - updated > STALE_S
    control = read_json(yue_dir() / "control.json")
    votes = read_json(yue_dir() / "votes.json")
    return {"now": now, "state": state, "stale": stale,
            "pause": bool(isinstance(control, dict) and control.get("pause") is True),
            "votes": votes if isinstance(votes, dict) else {}}


def test_songs():
    """The songs of the prompt test, with the versions rendered so far."""
    names = {p.name[:5]: p for p in (yue_dir() / "songs").iterdir()}
    have = {}
    for p in sorted((yue_dir() / "prompt_test").glob("s*_?.flac")):
        if p.stem[-1] in TEST:
            have.setdefault(p.stem[:5], []).append(p.stem[-1])
    out = []
    for k, versions in have.items():
        info = read_json(names[k] / "info.json") or {}
        out.append({"id": k, "title": info.get("title", k), "genre": info.get("genre", ""), "versions": versions})
    return {"names": TEST, "songs": out, "picks": read_json(yue_dir() / "test_picks.json") or {}}


def set_vote(sid, vote):
    path = yue_dir() / "votes.json"
    with _write_lock:
        votes = read_json(path)
        if not isinstance(votes, dict):
            if path.exists():
                raise OSError("votes.json is unreadable; not overwriting it")
            votes = {}
        if vote is None:
            votes.pop(sid, None)
        else:
            votes[sid] = vote
        write_json(path, votes)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, code=200):
        self._send(code, json.dumps(data).encode(), "application/json")

    def _error(self, code, message):
        self._json({"ok": False, "error": message}, code)

    def _audio(self, side, version, sid):
        if (side, version) not in AUDIO:
            return self._error(404, "not found")
        folder, name = AUDIO[(side, version)]
        return self._file(ROOT / folder / sid / name)

    def _file(self, path):
        name = path.name
        try:
            fh = open(path, "rb")
        except OSError:
            return self._error(404, "not found")
        with fh:
            size = os.fstat(fh.fileno()).st_size
            start, end, code = 0, size - 1, 200
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                else:
                    start = max(0, size - int(m.group(2)))
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                code = 206
            self.send_response(code)
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Type", "audio/ogg" if name.endswith(".ogg") else "audio/flac")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if self.command == "HEAD":
                return
            fh.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = fh.read(min(65536, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path in ("/", "/index.html"):
            return self._send(200, PAGE.encode(), "text/html; charset=utf-8")
        if url.path == "/api/status":
            return self._json(status())
        if url.path == "/api/songs":
            try:
                since = float(parse_qs(url.query).get("since", ["0"])[0])
            except ValueError:
                return self._error(400, "bad since")
            return self._json(songs_since(since))
        if url.path == "/instrumentals":
            return self._send(200, TEST_PAGE.encode(), "text/html; charset=utf-8")
        if url.path == "/api/test":
            return self._json(test_songs())
        m = TEST_RE.fullmatch(url.path)
        if m:
            return self._file(yue_dir() / "prompt_test" / f"{m[1]}_{m[2]}.flac")
        m = AUDIO_RE.fullmatch(url.path)
        if m:
            return self._audio(*m.groups())
        return self._error(404, "not found")

    do_HEAD = do_GET

    def do_POST(self):
        self.connection.settimeout(10)
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._error(411, "Content-Length required")
        if length < 0:
            return self._error(400, "bad Content-Length")
        # drain before answering, so a refusal reaches the client instead of a connection reset
        raw = self.rfile.read(min(length, 65536))
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            return self._error(415, "send application/json")
        if length > MAX_BODY:
            return self._error(413, "too large")
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            return self._error(400, "bad JSON")
        if not isinstance(body, dict):
            return self._error(400, "expected an object")
        path = urlsplit(self.path).path
        try:
            if path == "/api/pause":
                if set(body) != {"pause"} or not isinstance(body["pause"], bool):
                    return self._error(400, 'expected {"pause": true|false}')
                with _write_lock:
                    write_json(yue_dir() / "control.json", {"pause": body["pause"]})
                return self._json({"ok": True})
            if path == "/api/pick":            # {"id": "s0181", "version": "F", "pick": "good"|"bad"|null}
                key, pick = f"{body.get('id')}_{body.get('version')}", body.get("pick")
                if not TEST_RE.fullmatch("/audio/test/" + key) or pick not in ("good", "bad", None):
                    return self._error(400, "bad pick")
                with _write_lock:
                    p = yue_dir() / "test_picks.json"
                    picks = read_json(p) or {}
                    picks.pop(key, None)
                    if pick:
                        picks[key] = pick
                    write_json(p, picks)
                return self._json({"ok": True})
            if path == "/api/vote":
                sid, vote = body.get("id"), body.get("vote")
                if set(body) != {"id", "vote"} or not isinstance(sid, str) or not ID_RE.fullmatch(sid) \
                        or not (vote is None or vote in VOTES):
                    return self._error(400, 'expected {"id": song, "vote": "keep"|"redo"|null}')
                if vote is not None and not (yue_dir() / "songs" / sid / "info.json").is_file():
                    return self._error(404, "no such song")
                set_vote(sid, vote)
                return self._json({"ok": True})
        except OSError as e:
            return self._error(500, str(e))
        return self._error(404, "not found")


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><link rel="icon" href="data:,">
<title>Last Hope Radio: music test</title>
<style>
:root{--bg:#f4efe4;--panel:#fffdf8;--card:#f7f2e8;--ink:#2a241b;--dim:#6b604e;--amber:#8a5200;--accent:#a96500;--on:#fff;--line:#ddd2bd}
@media (prefers-color-scheme:dark){:root{--bg:#14120f;--panel:#1f1b16;--card:#27221b;--ink:#e9e1d2;--dim:#a89d89;--amber:#e8a33d;--accent:#e8a33d;--on:#1a140b;--line:#3d362b}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 Georgia,serif;overflow-anchor:none}
.wrap{max-width:860px;margin:0 auto;padding:20px 14px 80px}
h1{font-size:23px;margin:0 0 10px;color:var(--amber);font-weight:700}
h2{font-size:19px;margin:0;overflow-wrap:anywhere}
.box{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:12px}
.dim,.meta,.style,.note,.flags,.time{color:var(--dim);font-size:14px}
button,select,input[type=search]{font:14px/1.2 system-ui,sans-serif;color:var(--ink);background:var(--card);border:1px solid var(--line);border-radius:6px;padding:9px 13px;max-width:100%}
button{cursor:pointer}button:hover:not(:disabled){border-color:var(--accent)}button:disabled{opacity:.45;cursor:default}
button[aria-pressed=true],button.primary{background:var(--accent);border-color:var(--accent);color:var(--on);font-weight:600}
:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
input[type=range],input[type=checkbox]{accent-color:var(--accent)}
.bar{height:8px;background:var(--line);border-radius:4px;overflow:hidden;margin:8px 0}.bar i{display:block;height:100%;width:0;background:var(--accent)}
.line{display:flex;gap:8px 16px;align-items:center;flex-wrap:wrap}
.spread{justify-content:space-between}
.tally b{color:var(--amber)}
.controls label{display:flex;gap:6px;align-items:center;font:14px system-ui,sans-serif;min-height:36px}
.seg{display:flex;flex-wrap:wrap;gap:6px}
input[type=search]{flex:1 1 180px}
ul{list-style:none;margin:0;padding:0}
.style{margin:4px 0 10px;overflow-wrap:anywhere}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:10px}
@media (max-width:620px){.pair{grid-template-columns:1fr}}
.card{background:var(--card);border:2px solid var(--line);border-radius:8px;padding:10px 12px;min-width:0}
.card.active{border-color:var(--accent)}
.card h3{font-size:15px;margin:0 0 8px}
.player{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.player button{min-width:72px}.player input{flex:1 1 110px;min-width:0}
.time{font-variant-numeric:tabular-nums;font-family:system-ui,sans-serif;font-size:13px}
.card p{margin:6px 0 0;font-size:14px}
.card button.small{margin-top:10px;font-size:12px;padding:6px 10px}
.box.playing{border-color:var(--accent);box-shadow:0 0 0 2px var(--accent)}
#nowbar{position:fixed;left:0;right:0;bottom:0;background:var(--panel);border-top:2px solid var(--accent);padding:10px 16px;z-index:5}
#nowbar[hidden]{display:none}#nowbar>div{max-width:830px;margin:0 auto;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
#nowbar .what{flex:1 1 100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#nowbar input{flex:1 1 160px;min-width:100px}
body.playerbar{padding-bottom:130px}
.why{margin:8px 0;padding:0;list-style:none}.why li{margin:4px 0;color:var(--amber)}.why button{margin-left:8px}
.take{font-weight:700;margin:6px 0}
.votes{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}.votes button{flex:1 1 110px}
details{margin-top:10px}summary{cursor:pointer;color:var(--dim);font-size:14px}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:15px/1.5 Georgia,serif;margin:8px 0 0}
#keys{font-size:13px}
#more{display:block;margin:6px auto}
[hidden]{display:none!important}
</style></head><body><div class="wrap">
<header class="box">
  <h1>Last Hope Radio: music test</h1>
  <div class="line spread"><div id="now" role="status">Connecting.</div><button id="pause" type="button" disabled>Pause</button></div>
  <div class="bar" id="bar" role="progressbar" aria-label="Songs rendered" aria-valuemin="0"><i></i></div>
  <div class="dim" id="numbers"></div>
  <div class="tally" id="tally"></div>
  <div class="note" id="problem" role="alert"></div>
</header>
<section class="box controls" aria-label="Listening controls">
  <div class="line">
    <div class="seg" role="group" aria-label="Sound version">
      <button type="button" id="v-full" aria-pressed="true">Full quality</button>
      <button type="button" id="v-radio" aria-pressed="false">In game today (sine)</button>
      <button type="button" id="v-clean" aria-pressed="false">Clean</button>
      <button type="button" id="v-cleanq3" aria-pressed="false">Clean, quality 3</button>
      <button type="button" id="v-light" aria-pressed="false">Light radio</button>
      <button type="button" id="v-classic" aria-pressed="false">Classic radio</button>
    </div>
  </div>
  <div class="dim" id="about" style="margin:8px 0"></div>
  <div class="line">
    <label><input type="checkbox" id="match" checked> Match loudness</label>
    <label><input type="checkbox" id="unjudged"> Not judged yet</label>
  </div>
  <div class="line" style="margin-top:10px">
    <label>Show <select id="show"><option value="review">Needs review, worst first</option><option value="takes">New takes, to sample</option><option value="instr">Instrumentals, highest score first</option><option value="redo">Marked Regenerate</option><option value="all">All songs, newest first</option></select></label>
    <label>Genre <select id="genre"><option value="">All genres</option></select></label>
    <input type="search" id="search" placeholder="Search title, artist, style, lyrics" aria-label="Search">
  </div>
  <div class="dim" id="keys" style="margin-top:8px">Keys: space play or pause, A Current, B New (same position), left and right arrows seek 5 seconds, 1 to 6 switch the sound version.</div>
</section>
<div style="margin:0 2px 8px"><span class="dim" id="count"></span> <button type="button" class="small" id="fresh" hidden></button></div>
<ul id="list"></ul>
<button type="button" id="more" hidden>Show more</button>
</div>
<div id="nowbar" role="region" aria-label="Now playing" hidden><div>
  <div class="what"><b id="b-title"></b> <span class="dim" id="b-about"></span></div>
  <button type="button" id="b-play">Play</button>
  <input type="range" id="b-seek" min="0" max="1" step="0.1" value="0" aria-label="Position">
  <span class="time" id="b-time"></span>
  <button type="button" id="b-keep">Keep</button><button type="button" id="b-redo">Regenerate</button>
  <button type="button" id="b-find">Show in list</button>
</div></div>
<script>
"use strict";
const PAGE_SIZE = 60;
const songs = new Map();      // id -> info
const rows = new Map();       // id -> row (built only once shown)
const sticky = new Set();     // judged while "not judged yet" was on: stay until the filters change
const audio = new Audio();
audio.preload = "auto";
let listed = [];              // the songs in the list: only changes when asked, never while someone listens
let order = [], votes = {}, limit = PAGE_SIZE, cursor = 0;
let version = "full", cur = null, pending = null, dragging = null, audioError = "";
let status = null, skew = 0, voteBusy = 0, voteSeq = 0, pauseBusy = false;

const $ = id => document.getElementById(id);
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}
function button(text, cls, onclick) {
  const b = el("button", cls, text);
  b.type = "button";
  b.addEventListener("click", onclick);
  return b;
}
function setText(node, text) { if (node.textContent !== text) node.textContent = text; }
const num = v => typeof v === "number" && isFinite(v);
function clock(s) {
  s = Math.max(0, Math.floor(num(s) ? s : 0));
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, ss = String(s % 60).padStart(2, "0");
  return h ? h + ":" + String(m).padStart(2, "0") + ":" + ss : m + ":" + ss;
}

const VERSIONS = {
  full: "The original stereo render, before any radio processing.",
  radio: "What the mod plays now: 16 sine waves, nothing above 3.5 kHz.",
  clean: "No sine effect and no radio filter. Mono, as the game would play it. OGG quality 5, about 2.1 GB for all songs.",
  cleanq3: "The same as Clean, compressed more. OGG quality 3, about 1.7 GB for all songs.",
  light: "No sine effect. Gentle radio filter that keeps highs up to about 7.5 kHz.",
  classic: "Today's radio effect without the sine step. Highs up to about 5.5 kHz."
};
/* ---- sound ---------------------------------------------------------------------------------------------- */
const cardOf = side => side === "old" ? "old" : "new";
const available = (s, side) => !(side === "old" && version !== "radio" && s.old_full === false);
const url = (id, side) => "/audio/" + (side === "step1" ? "new/step1" : side + "/" + version) + "/" + id;
function infoSeconds(s, side) {          // step 1 has no length of its own in info.json: same song as New
  const v = ((side === "old" ? s.old : s.new) || {}).seconds;
  return num(v) && v > 0 ? v : 0;
}
function duration() {
  if (!cur) return 0;
  if (pending === null && isFinite(audio.duration) && audio.duration > 0) return audio.duration;
  return infoSeconds(songs.get(cur.id), cur.side);
}
const position = () => pending !== null ? pending : audio.currentTime;

function setVolume() {
  let v = 1;
  if (cur && $("match").checked) {
    const s = songs.get(cur.id);
    const a = ((s.old || {}).lufs || {})[version], b = ((s.new || {}).lufs || {})[version];
    const mine = cur.side === "step1" ? ((s.new || {}).lufs || {}).step1 : cur.side === "old" ? a : b;
    if (num(a) && num(b) && num(mine)) v = Math.min(1, Math.pow(10, (Math.min(a, b) - mine) / 20));
  }
  audio.volume = v;
}
function start() {
  const p = audio.play();
  if (p) p.catch(e => { if (e.name === "NotAllowedError") { audioError = "Press Play to start."; paint(); } });   // other failures raise "error"
}
function load(id, side, at, play) {
  const old = cur;
  audio.pause();
  cur = {id: id, side: side};
  pending = Math.max(0, at || 0);
  audioError = "";
  audio.src = url(id, side);
  setVolume();
  if (play) start();
  if (old && old.id !== id) paintRow(old.id);
  paint();
}
function unload() {
  const old = cur;
  audio.pause();
  cur = null; pending = null; audioError = "";
  audio.removeAttribute("src");
  audio.load();
  if (old) paintRow(old.id);
  paintBar();
}
/* Play on one side: toggles if it is already the loaded one, otherwise same song keeps the relative position. */
function choose(id, side, toggle) {
  const s = songs.get(id);
  if (!s || !available(s, side)) return;
  if (cur && cur.id === id && cur.side === side && !audioError) {
    if (!toggle) { if (audio.paused) start(); }
    else if (audio.paused) start(); else audio.pause();
    return;
  }
  let at = 0;
  if (cur && cur.id === id) {
    const d = duration(), t = infoSeconds(s, side);
    if (d > 0) at = Math.min(1, position() / d) * t;
  }
  load(id, side, at, true);
}
function seekTo(t) {
  if (!cur) return;
  const d = duration();
  t = Math.max(0, d > 0 ? Math.min(t, d - 0.05) : t);
  if (pending !== null) pending = t; else audio.currentTime = t;
  paint();
}
audio.addEventListener("loadedmetadata", () => {
  if (pending === null) return;
  const t = isFinite(audio.duration) ? Math.min(pending, Math.max(0, audio.duration - 0.05)) : pending;
  pending = null;
  if (t > 0) audio.currentTime = t;
  paint();
});
audio.addEventListener("ended", () => { audio.currentTime = 0; paint(); });
audio.addEventListener("error", () => { if (cur) { audioError = "Could not play this file."; paint(); } });
for (const e of ["play", "pause", "timeupdate", "seeked", "durationchange"]) audio.addEventListener(e, () => paint());

function setVersion(v) {
  if (v === version) return;
  const at = cur ? position() : 0, playing = cur && !audio.paused;
  version = v;
  for (const k in VERSIONS) $("v-" + k).setAttribute("aria-pressed", k === v);
  setText($("about"), VERSIONS[v]);
  if (cur) {
    if (!available(songs.get(cur.id), cur.side)) unload();
    else if (cur.side !== "step1") load(cur.id, cur.side, at, playing);
    else setVolume();
  }
  for (const id of rows.keys()) paintRow(id);
}

/* ---- rows ------------------------------------------------------------------------------------------------ */
function sideCard(id, side, label) {
  const c = {node: el("div", "card")};
  c.node.appendChild(el("h3", "", label));
  const p = el("div", "player");
  c.play = button("Play", "", () => choose(id, side, true));
  c.seek = el("input");
  c.seek.type = "range"; c.seek.min = 0; c.seek.step = 0.1; c.seek.value = 0;
  c.seek.setAttribute("aria-label", label + " position");
  c.seek.addEventListener("pointerdown", () => { dragging = c.seek; });
  c.seek.addEventListener("input", () => {
    const t = Number(c.seek.value);
    if (cur && cur.id === id && cardOf(cur.side) === side) seekTo(t);
    else load(id, side, t, cur !== null && !audio.paused);
  });
  c.time = el("span", "time");
  p.append(c.play, c.seek, c.time);
  c.lyric = el("p"); c.flags = el("p", "flags"); c.note = el("p", "note");
  c.node.append(p, c.lyric, c.flags, c.note);
  return c;
}
function makeRow(id) {
  const s = songs.get(id);
  const r = {node: el("li", "box"), id: id};
  r.node.appendChild(el("h2", "", s.title || id));
  const bits = [s.artist, s.genre, num(s.bpm) ? Math.round(s.bpm * 10) / 10 + " bpm" : "", s.key].filter(Boolean);
  r.node.appendChild(el("div", "meta", bits.join(" \u00b7 ")));
  r.node.appendChild(el("div", "style", s.style || ""));
  if (instrumental(s) && s.songeval) r.node.appendChild(el("div", "take", "Instrumental score: " + score5(s).toFixed(2) + " of 5"));
  if (s.take) r.node.appendChild(el("div", "take", s.take.passed && s.review.why.length ? "New take, but below the current bar."
    : s.take.passed ? "New take. It passes every check (try " + s.take.tries + ")."
    : s.take.kept_first ? "No better take in " + s.take.tries + " tries. This is still the first one."
    : "Best of " + s.take.tries + " new takes, but still flagged."));
  r.why = el("ul", "why");
  r.node.appendChild(r.why);
  const pair = el("div", "pair");
  r.old = sideCard(id, "old", "Current");
  r.new = sideCard(id, "new", "New");
  r.step1 = button("", "small", () => choose(id, "step1", true));
  r.new.node.appendChild(r.step1);
  pair.append(r.old.node, r.new.node);
  r.node.appendChild(pair);
  const v = el("div", "votes");
  v.setAttribute("role", "group");
  v.setAttribute("aria-label", "Keep or regenerate");
  r.votes = {};
  for (const [key, text] of [["keep", "Keep"], ["redo", "Regenerate"]]) {
    r.votes[key] = button(text, "", () => vote(id, votes[id] === key ? null : key));
    v.appendChild(r.votes[key]);
  }
  r.node.appendChild(v);
  r.details = el("details");
  r.details.append(el("summary", "", "Lyrics"), el("pre", "", s.lyrics || "No lyrics recorded."));
  r.node.appendChild(r.details);
  return r;
}
function paintWhy(id, r) {
  const list = (reviews.get(id) || {why: []}).why, key = JSON.stringify(list);
  if (r.whyKey === key) return;
  r.whyKey = key;
  r.why.replaceChildren(...list.map(w => {
    const li = el("li", "", w.text);
    if (num(w.at)) li.appendChild(button("Listen at " + clock(w.at), "small", () => load(id, "new", Math.max(0, w.at - 1), true)));
    return li;
  }));
}
function paintRow(id) {
  const r = rows.get(id);
  if (!r) { paintBar(); return; }
  r.node.classList.toggle("playing", !!cur && cur.id === id);
  paintWhy(id, r);
  const s = songs.get(id);
  for (const side of ["old", "new"]) {
    const c = r[side], data = s[side] || {};
    const active = !!cur && cur.id === id && cardOf(cur.side) === side;
    const playSide = active && cur.side === side;
    const ok = available(s, side);
    const total = active ? duration() : infoSeconds(s, side);
    const at = active ? position() : 0;
    c.node.classList.toggle("active", active);
    c.play.disabled = c.seek.disabled = !ok;
    setText(c.play, playSide && !audio.paused ? "Pause" : "Play");
    c.play.setAttribute("aria-label", c.play.textContent + " " + (side === "old" ? "Current" : "New") + ": " + (s.title || id));
    c.seek.max = total || 1;
    if (dragging !== c.seek) c.seek.value = at;
    setText(c.time, clock(at) + " / " + clock(total));
    setText(c.lyric, num(data.lyric_score) ? "Lyrics understood " + Math.round(data.lyric_score * 100) + "%" : "Lyrics understood: not measured");
    const flags = Array.isArray(data.flags) ? data.flags : [];
    setText(c.flags, flags.length ? "QC flags: " + flags.join(", ") : "No QC flags");
    let note = !ok ? "original render not kept" : "";
    if (active && cur.side === "step1") note = "Playing step 1, before YuE2. The sound version does not apply to it.";
    if (active && audioError) note = audioError;
    setText(c.note, note);
  }
  const s1 = !!cur && cur.id === id && cur.side === "step1" && !audio.paused;
  setText(r.step1, s1 ? "Pause step 1" : "Hear step 1 only (before YuE2)");
  for (const key in r.votes) r.votes[key].setAttribute("aria-pressed", votes[id] === key);
  paintBar();
}
function paint() { if (cur) paintRow(cur.id); }
function paintBar() {
  $("nowbar").hidden = !cur;
  document.body.classList.toggle("playerbar", !!cur);
  if (!cur) return;
  const s = songs.get(cur.id) || {}, total = duration(), at = position(), play = audio.paused ? "Play" : "Pause";
  setText($("b-title"), s.title || cur.id);
  setText($("b-about"), [{old: "Current", new: "New", step1: "Step 1"}[cur.side], s.artist, s.genre, audioError].filter(Boolean).join(" \u00b7 "));
  setText($("b-play"), play);
  $("b-seek").max = total || 1;
  if (dragging !== $("b-seek")) $("b-seek").value = at;
  setText($("b-time"), clock(at) + " / " + clock(total));
  for (const k of ["keep", "redo"]) $("b-" + k).setAttribute("aria-pressed", votes[cur.id] === k);
  $("b-find").hidden = !listed.includes(cur.id);
}

/* ---- review ------------------------------------------------------------------------------------------------
   Reasons to listen to a song again. */
const reviews = new Map();    // id -> {why: [{text, at}], bad: number}, from review.py
function computeReviews() {
  reviews.clear();
  for (const s of songs.values()) if (s.review && s.review.why.length) reviews.set(s.id, s.review);
}
const instrumental = s => !num((s.new || {}).lyric_score);
const score5 = s => s.songeval ? Object.values(s.songeval).reduce((a, b) => a + b, 0) / 5 : 0;
const judged = id => votes[id] === "keep" || votes[id] === "redo";
function sortSongs() {
  const newest = (a, b) => (songs.get(b).done_at || 0) - (songs.get(a).done_at || 0) || b.localeCompare(a);
  const bad = id => (reviews.get(id) || {bad: 0}).bad;
  const best = (a, b) => score5(songs.get(b)) - score5(songs.get(a)) || newest(a, b);
  order = Array.from(songs.keys()).sort({review: (a, b) => bad(b) - bad(a) || newest(a, b), instr: best}[$("show").value] || newest);
}

/* ---- list ------------------------------------------------------------------------------------------------ */
function matches(s) {
  const g = $("genre").value, q = $("search").value.trim().toLowerCase();
  if (g && s.genre !== g) return false;
  const show = $("show").value;
  if (show === "review" && !reviews.has(s.id)) return false;
  if (show === "instr" && !instrumental(s)) return false;
  if (show === "takes" && !s.take) return false;
  if (show === "redo" && votes[s.id] !== "redo" && !sticky.has(s.id)) return false;
  if ($("unjudged").checked && judged(s.id) && !sticky.has(s.id)) return false;
  if (q && ![s.title, s.artist, s.style, s.genre, s.id, s.lyrics].join("\n").toLowerCase().includes(q)) return false;
  return true;
}
/* Change the page without moving what the reader is looking at. */
function keepPlace(change) {
  const list = $("list");
  let anchor = null, top = 0;
  if (list.getBoundingClientRect().top < 0) {
    for (const node of list.children) {
      const b = node.getBoundingClientRect();
      if (b.bottom > 0) { anchor = node.dataset.id; top = b.top; break; }
    }
  }
  change();
  const r = anchor && rows.get(anchor);
  if (r && r.node.isConnected) {
    const d = r.node.getBoundingClientRect().top - top;
    if (d) scrollBy(0, d);
  }
}
function relist() { sortSongs(); listed = order.filter(id => matches(songs.get(id))); }
function render() { keepPlace(rebuild); }
function rebuild() {
  const list = $("list");
  if (!listed.length) relist();
  const filtered = listed;
  let lastSeen = null;
  for (const node of list.children) {
    const b = node.getBoundingClientRect();
    if (b.top > innerHeight) break;
    if (b.bottom > 0) lastSeen = node.dataset.id;
  }
  let n = limit;          // rows on screen, playing, or with lyrics open are never pushed out by new arrivals
  filtered.forEach((id, i) => {
    const r = rows.get(id);
    if (i >= n && (id === lastSeen || (cur && cur.id === id) || (r && r.node.isConnected && r.details.open))) n = i + 1;
  });
  const shown = filtered.slice(0, n);
  const keep = new Set(shown);
  for (const node of Array.from(list.children)) if (!keep.has(node.dataset.id)) node.remove();
  shown.forEach((id, i) => {
    let r = rows.get(id);
    if (!r) { r = makeRow(id); r.node.dataset.id = id; rows.set(id, r); }
    if (list.children[i] !== r.node) list.insertBefore(r.node, list.children[i] || null);
    paintRow(id);
  });
  const have = new Set(listed), extra = order.filter(id => !have.has(id) && matches(songs.get(id))).length;
  $("fresh").hidden = !extra;
  setText($("fresh"), "Update list (" + extra + " new)");
  $("more").hidden = filtered.length <= shown.length;
  setText($("count"), !order.length ? "No songs finished yet. Each one appears here as soon as it is done."
    : filtered.length ? "Showing " + shown.length + " of " + filtered.length + " songs"
    : $("show").value === "review" ? "No songs need review with these filters." : "No songs match these filters.");
}
function addSongs(list) {
  keepPlace(() => updateSongs(list));      // one anchor around the row swaps and the re-ordering
}
function updateSongs(list) {
  let changed = false;
  for (const s of list) {
    const had = songs.get(s.id);
    if (had && JSON.stringify(had) === JSON.stringify(s)) continue;
    songs.set(s.id, s);
    changed = true;
    const r = rows.get(s.id);
    if (r) {                                   // rendered again: rebuild the row in place
      const fresh = makeRow(s.id);
      fresh.node.dataset.id = s.id;
      fresh.details.open = r.details.open;
      r.node.replaceWith(fresh.node);
      rows.set(s.id, fresh);
      paintRow(s.id);                          // full height at once
      if (cur && cur.id === s.id && had && had.done_at !== s.done_at) {      // new audio, not just new scores
        load(s.id, cur.side, 0, false);
        audioError = "This song was just replaced by a new take. Press Play to hear it.";
        paint();
      }
    }
  }
  if (!changed) return;
  computeReviews();
  sortSongs();                 // the list on screen stays as it is, see relist()
  const sel = $("genre"), have = new Set(Array.from(sel.options, o => o.value));
  for (const g of Array.from(new Set(Array.from(songs.values(), s => s.genre).filter(Boolean))).sort()) {
    if (have.has(g)) continue;
    const o = el("option", "", g);
    o.value = g;
    sel.insertBefore(o, Array.from(sel.options).slice(1).find(x => x.value > g) || null);
  }
  rebuild();
}

/* ---- header ----------------------------------------------------------------------------------------------- */
function header() { keepPlace(drawHeader); }
function drawHeader() {
  const tally = {keep: 0, redo: 0};
  let checked = 0, open = 0;
  for (const s of songs.values()) if (s.tune && s.songeval) checked++;
  for (const id of reviews.keys()) if (!judged(id)) open++;
  for (const id in votes) if (votes[id] in tally) tally[votes[id]]++;
  let takes = 0, passed = 0, liked = 0;
  for (const s of songs.values()) if (s.take) { takes++; passed += s.take.passed && !reviews.has(s.id); liked += votes[s.id] === "keep"; }
  const t = $("tally");
  const text = checked + " of " + songs.size + " songs checked \u00b7 " + open + " to review \u00b7 Keep " + tally.keep + " \u00b7 Regenerate " + tally.redo
    + (takes ? " \u00b7 New takes: " + takes + ", " + passed + " pass the checks, you kept " + liked : "");
  if (t.textContent !== text) t.textContent = text;
  if (!status) return;
  const st = status.state, pause = status.pause, c = st && st.current;
  let line;
  if (!st) line = "Waiting for the renderer to start.";
  else if (status.stale) line = "Renderer not running.";
  else if (st.state === "rendering" && c) {
    line = "Rendering: " + (c.title || c.id) + (c.genre ? " (" + c.genre + ")" : "") + (c.stage ? ", " + c.stage : "")
      + (num(c.started) ? ", " + clock(Date.now() / 1000 + skew - c.started) : "");
  } else {
    const words = {starting: "Starting.", rendering: "Rendering.", paused: "Paused.", finished: st.mode === "redo" ? "Finished." : "Finished: every song is done.",
                   stopped: "Renderer stopped.", error: "Renderer error."};
    line = words[st.state] || String(st.state);
    if (st.message) line += " " + st.message;
  }
  const running = st && !status.stale && st.state !== "finished" && st.state !== "stopped";
  if (pause && running && st.state === "rendering") line = "Pausing after this song. " + line;
  else if (pause && !(running && st.state === "paused")) line += " Pause is on.";
  setText($("now"), line);
  const b = $("pause");
  b.disabled = pauseBusy;
  setText(b, pause ? "Resume" : "Pause");
  const done = st && num(st.done) ? st.done : 0, total = st && num(st.total) ? st.total : 0, failed = st && num(st.failed) ? st.failed : 0;
  const pct = total ? Math.min(100, 100 * done / total) : 0;
  $("bar").firstElementChild.style.width = pct + "%";
  $("bar").setAttribute("aria-valuemax", total);
  $("bar").setAttribute("aria-valuenow", done);
  const redo = st && st.mode === "redo";
  let n = redo ? done + " of " + total + " flagged songs settled" : st ? done + " of " + total + " songs done" : songs.size + " songs done";
  if (failed) n += ", " + failed + " failed";
  if (st && num(st.avg_s) && st.avg_s > 0) {
    n += " \u00b7 " + (st.avg_s / 60).toFixed(1) + " minutes per song";
    let left = Math.round(Math.max(0, total - done - failed) * st.avg_s / 60);
    if (left > 0) {
      const d = Math.floor(left / 1440), h = Math.floor(left / 60) % 24, m = left % 60;
      n += " \u00b7 about " + (d ? d + " d " + h + " h" : h ? h + " h " + m + " min" : m + " min") + " left" + (redo ? ", more when songs need several tries" : "");
    }
  }
  setText($("numbers"), n);
}

/* ---- server ----------------------------------------------------------------------------------------------- */
async function getJSON(path) {
  const r = await fetch(path, {cache: "no-store", signal: AbortSignal.timeout ? AbortSignal.timeout(30000) : undefined});
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.json();
}
async function post(path, body) {
  const r = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  if (!r.ok) throw new Error("HTTP " + r.status);
}
async function pollStatus() {
  const seq = voteSeq;
  const s = await getJSON("/api/status");
  status = s;
  skew = s.now - Date.now() / 1000;
  if (!voteBusy && seq === voteSeq && JSON.stringify(s.votes) !== JSON.stringify(votes)) {
    votes = s.votes;
    render();
  }
  header();
}
async function pollSongs() {
  const d = await getJSON("/api/songs?since=" + cursor);
  addSongs(d.songs);
  cursor = d.now;
}
async function poll() {
  const res = await Promise.allSettled([pollStatus(), pollSongs()]);
  const bad = res.find(r => r.status === "rejected");
  if (bad) console.error(bad.reason);
  setText($("problem"), bad ? "Cannot reach the page server. Trying again." : "");
  setTimeout(poll, 3000);
}
async function vote(id, v) {
  const before = votes[id];
  const apply = x => { if (x) votes[id] = x; else delete votes[id]; };
  if ($("unjudged").checked || $("show").value === "redo") sticky.add(id);
  apply(v); voteSeq++; voteBusy++;
  paintRow(id); header();
  try { await post("/api/vote", {id: id, vote: v}); }
  catch (e) { apply(before); setText($("problem"), "That vote was not saved."); paintRow(id); header(); }
  finally { voteBusy--; voteSeq++; }
}

/* ---- wiring ----------------------------------------------------------------------------------------------- */
$("pause").addEventListener("click", async () => {
  if (!status) return;
  const want = !status.pause;
  pauseBusy = true; header();
  try { await post("/api/pause", {pause: want}); status.pause = want; }
  catch (e) { setText($("problem"), "Could not change pause."); }
  pauseBusy = false; header();
});
for (const k in VERSIONS) $("v-" + k).addEventListener("click", () => setVersion(k));
setText($("about"), VERSIONS[version]);
$("match").addEventListener("change", setVolume);
function refilter() { sticky.clear(); limit = PAGE_SIZE; relist(); render(); }
$("genre").addEventListener("change", refilter);
$("show").addEventListener("change", refilter);
$("unjudged").addEventListener("change", refilter);
$("search").addEventListener("input", refilter);
$("fresh").addEventListener("click", refilter);
$("b-play").addEventListener("click", () => { if (cur) choose(cur.id, cur.side, true); });
$("b-seek").addEventListener("pointerdown", () => { dragging = $("b-seek"); });
$("b-seek").addEventListener("input", () => seekTo(Number($("b-seek").value)));
for (const k of ["keep", "redo"]) $("b-" + k).addEventListener("click", () => { if (cur) vote(cur.id, votes[cur.id] === k ? null : k); });
$("b-find").addEventListener("click", () => {
  if (!cur) return;
  limit = Math.max(limit, listed.indexOf(cur.id) + 1);
  rebuild();
  rows.get(cur.id).node.scrollIntoView({block: "center"});
});
$("more").addEventListener("click", () => { limit = $("list").children.length + PAGE_SIZE; render(); });
for (const e of ["pointerup", "pointercancel"]) addEventListener(e, () => { dragging = null; });

document.addEventListener("keydown", e => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target, tag = t.tagName;
  if (tag === "TEXTAREA" || tag === "SELECT" || t.isContentEditable
      || (tag === "INPUT" && t.type !== "range" && t.type !== "checkbox")) return;
  const key = e.key.toLowerCase();
  const first = $("list").firstElementChild;
  const id = cur ? cur.id : first ? first.dataset.id : null;
  if (key === " ") {
    // a button reached with the keyboard keeps its normal space behaviour
    if ((tag === "BUTTON" || tag === "SUMMARY" || t.type === "checkbox") && t.matches(":focus-visible")) return;
    e.preventDefault();
    if (e.repeat || !id) return;
    if (cur) choose(cur.id, cur.side, true);
    else choose(id, available(songs.get(id), "old") ? "old" : "new", true);
  } else if (key === "a" || key === "b") {
    if (id) choose(id, key === "a" ? "old" : "new", false);
  } else if (key >= "1" && key <= "6") {
    setVersion(Object.keys(VERSIONS)[key - 1]);
  } else if ((key === "arrowleft" || key === "arrowright") && cur) {
    e.preventDefault();
    seekTo(position() + (key === "arrowleft" ? -5 : 5));
  }
});
document.addEventListener("keyup", e => {      // stop a mouse-focused button also "clicking" on space release
  const t = e.target;
  if (e.key === " " && (t.tagName === "BUTTON" || t.tagName === "SUMMARY") && !t.matches(":focus-visible")) e.preventDefault();
});

setInterval(header, 1000);
poll();
</script></body></html>
"""


TEST_PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><link rel="icon" href="data:,"><title>Instrumental test</title>
<style>
:root{--bg:#f4efe4;--panel:#fffdf8;--ink:#2a241b;--dim:#6b604e;--accent:#8a5200;--on:#fff;--line:#ddd2bd}
@media (prefers-color-scheme:dark){:root{--bg:#14120f;--panel:#1f1b16;--ink:#e9e1d2;--dim:#a89d89;--accent:#e8a33d;--on:#1a140b;--line:#3d362b}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 Georgia,serif}
.wrap{max-width:860px;margin:0 auto;padding:20px 14px 60px}h1{font-size:23px;margin:0 0 6px;color:var(--accent)}h2{font-size:19px;margin:0 0 8px}
.dim{color:var(--dim);font-size:14px}.box{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:12px 0}
.v{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:8px 0;border-top:1px solid var(--line)}
.v.on b{color:var(--accent)}.v b{flex:1 1 220px;font-weight:400}audio{flex:2 1 260px;height:36px;min-width:0}
button{font:14px system-ui,sans-serif;color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:9px 13px;cursor:pointer}
button[aria-pressed=true]{background:var(--accent);border-color:var(--accent);color:var(--on)}:focus-visible{outline:3px solid var(--accent)}
</style></head><body><div class="wrap"><h1>Instrumental test</h1>
<div class="dim">Which ones would you play on the radio as they are, with no singer? Mark any that work, and any that sound like a background track. <a href="/" style="color:var(--accent)">Back to all songs</a></div>
<div id="tally" class="box"></div><div id="list"></div></div>
<script>
"use strict";
let picks = {}, seen = "";
const el = (t, x) => { const n = document.createElement(t); if (x) n.textContent = x; return n; };
function tally(d) {
  $t.replaceChildren(...Object.entries(d.names).map(([v, name]) => {
    const c = p => Object.entries(picks).filter(([k, x]) => k.endsWith("_" + v) && x === p).length;
    return el("div", name + ": " + c("good") + " radio, " + c("bad") + " background");
  }));
}
const $t = document.getElementById("tally"), $l = document.getElementById("list");
function row(d, s, v) {
  const r = el("div"), a = el("audio"), key = s.id + "_" + v; r.className = "v"; r.dataset.key = key;
  a.controls = true; a.preload = "none"; a.src = "/audio/test/" + key; a.setAttribute("aria-label", s.title + ", " + d.names[v]);
  a.onplay = () => { for (const o of document.querySelectorAll("audio")) if (o !== a) o.pause(); for (const o of document.querySelectorAll(".v")) o.classList.toggle("on", o === r); };
  r.append(el("b", d.names[v]), a);
  for (const [p, text] of [["good", "Radio"], ["bad", "Background"]]) {
    const b = el("button", text); b.type = "button"; b.setAttribute("aria-pressed", picks[key] === p);
    b.onclick = async () => {
      const pick = picks[key] === p ? null : p;
      const q = await fetch("/api/pick", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({id: s.id, version: v, pick: pick})});
      if (!q.ok) return alert("That mark was not saved.");
      if (pick) picks[key] = pick; else delete picks[key];
      r.querySelectorAll("button").forEach((x, i) => x.setAttribute("aria-pressed", picks[key] === ["good", "bad"][i])); tally(d);
    };
    r.append(b);
  }
  return r;
}
async function poll() {
  try {
    const d = await (await fetch("/api/test")).json(); if (!seen) picks = d.picks;
    for (const s of d.songs) {                       // only adds, so nothing moves or stops while listening
      let box = document.getElementById(s.id);
      if (!box) { box = el("section"); box.id = s.id; box.className = "box"; box.append(el("h2", s.title)); $l.append(box); }
      for (const v of s.versions) if (!box.querySelector("[data-key=" + s.id + "_" + v + "]")) box.append(row(d, s, v));
    }
    seen = "yes"; tally(d);
  } catch (e) { console.error(e); }
  setTimeout(poll, 10000);
}
poll();
</script></body></html>
"""


def main():
    global ROOT
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--port", type=int, default=8101)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--root", type=Path, default=ROOT, help="project root (default: parent of pipeline/)")
    args = ap.parse_args()
    ROOT = args.root.resolve()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"music comparison on http://{args.host}:{args.port}/  (root {ROOT})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
