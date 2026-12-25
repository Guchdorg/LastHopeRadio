#!/usr/bin/env python3
"""Load and validate Last Hope Radio content (songs, DJ clips, artists) against content/SCHEMA.md.

usage: python pipeline/content.py validate [--content ROOT] [--build BUILD_DIR] [--quiet]
Exits non-zero when there are errors. Importable: load_content(root) -> Content (with .errors / .warnings).
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from srs_common import DEFAULT_BUILD, DEFAULT_CONTENT, FM, MAX_LINE  # noqa: E402

sys.path.insert(0, str(FM))
import ace_render  # noqa: E402  (FourierMusic: parse / song_prompt; pure python)

# ---- vocabularies (SCHEMA.md) ------------------------------------------------------------------------------
GENRES = {"country": 14, "classic_rock": 12, "soft_rock": 8, "folk": 8, "pop80s": 8, "soul_rnb": 7, "alt_rock": 7,
          "heartland_rock": 6, "blues": 6, "bluegrass": 5, "new_wave": 5, "jazz_lounge": 4, "instrumental": 4,
          "gospel": 3, "hiphop": 3}
MOODS = {"hopeful", "melancholy", "upbeat", "tense", "tender", "wry", "defiant", "peaceful"}
TOD = {"morning", "day", "evening", "night"}
WEATHER = {"clear", "rain", "storm", "fog", "snow", "hot", "cold"}
SEASON = {"spring", "summer", "fall", "winter"}
PHASE = {"early", "weeks", "months"}
THEMES = {"home", "road", "love", "loss", "hope", "faith", "work", "friends", "family", "nature", "night", "humor",
          "memory", "rain", "freedom", "rebuilding", "small_town", "river"}
VOCAL = {"m", "f", "duet", "group", "none"}
SOURCE = {"library", "tape"}
CATEGORIES = ["station_id", "greeting", "signon", "signoff_sleep", "break_out", "break_back", "weather", "tip", "intro",
              "backsell", "banter", "roof_report", "ham", "lore", "story", "event", "humor", "dedication", "automation_id", "trading_post", "kitchen", "donation", "milo_minute", "mm_open", "mm_close", "mm_promo", "longform", "bulletin", "handoff"]
EVENTS = {"power_off", "water_off", "first_snow", "storm_over", "day3", "day7", "day30", "day100", "helicopter",
          "christmas"}    # christmas = December 25 in real life (ctx.holiday), not in the game
ONOFF = {"on", "off", "any"}
DJ_KEYS = {"category", "tod", "weather", "season", "phase", "power", "water", "days", "event", "weight", "once",
           "arc", "step", "for_song", "after", "lead", "match", "voice"}
SONG_ID_RE = re.compile(r"^s\d{4}_[a-z0-9]+(_[a-z0-9]+)*$")
ARTIST_ID_RE = re.compile(r"^a\d{3}_[a-z0-9]+(_[a-z0-9]+)*$")
DJ_ID_RE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")
JINGLE_ID_RE = re.compile(r"^j\d{3}_[a-z0-9]+(_[a-z0-9]+)*$")
JINGLE_REQUIRED = ("id", "title", "genre", "style", "bpm", "seed", "form", "phase")
SONG_LEN_OK = (150, 220)       # seconds; warn outside
JINGLE_LEN = (5, 12)           # seconds; error outside
YEAR_MIN, YEAR_MAX = 1955, 1993
STRONG_PROFANITY = {"fuck", "fucking", "shit", "bitch", "bastard", "asshole", "cunt", "motherfucker", "nigger"}
APOC_WORDS = {"zombie", "zombies", "apocalypse", "outbreak", "infected", "undead", "quarantine"}
SONG_LIST_TAGS = ("mood", "tod", "weather", "season", "phase", "themes")
DJ_LIST_KEYS = ("tod", "weather", "season", "phase", "match")
# `match`: a backsell/generic intro that describes the song (its singer, tempo, instruments) airs only next to a
# song that has ALL the listed features. Features come from the song header (song_features).
MATCH = ["vocal", "male", "female", "slow", "fast", "fiddle", "guitar"]
FIDDLE_GENRES = {"country", "bluegrass", "folk"}
GUITAR_GENRES = {"country", "classic_rock", "soft_rock", "folk", "alt_rock", "heartland_rock", "blues", "bluegrass"}


BRAND_RE = re.compile(r"last hope radio|hundred point four|100\.4|hometown one hundred|hometown 100", re.I)


def is_brand(text, category=""):
    """A clip that names the station: at most one of these per break (no "Last Hope Radio" twice in a row)."""
    return category in ("station_id", "automation_id") or bool(BRAND_RE.search(text or ""))


def song_features(head):
    """Song header dict -> sorted list of MATCH features it has."""
    v, g = str(head.get("vocal", "")).strip(), str(head.get("genre", "")).strip()
    try:
        e = int(str(head.get("energy", "3")).strip() or 3)
    except ValueError:
        e = 3
    f = set()
    if v and v != "none": f.add("vocal")
    if v == "m": f.add("male")
    if v == "f": f.add("female")
    if e <= 2: f.add("slow")
    if e >= 4: f.add("fast")
    if g in FIDDLE_GENRES: f.add("fiddle")
    if g in GUITAR_GENRES: f.add("guitar")
    return sorted(f)
SONG_TAGS_REQUIRED = ("id", "title", "artist", "genre", "mood", "energy", "tod", "weather", "season", "phase", "themes",
                      "vocal", "bpm", "style", "form")


# ---- data ----------------------------------------------------------------------------------------------------
class Song:
    def __init__(self, path, head, sections):
        self.path, self.head, self.sections = Path(path), head, sections
        self.id = head.get("id", "")
        self.title = head.get("title", "")
        self.artist = head.get("artist", "")
        self.form = []
        for tok in head.get("form", "").split():
            name, _, rep = tok.partition("*")
            self.form += [name] * (int(rep) if rep.isdigit() else 1)

    def est_seconds(self):
        """Length from the form: sum(bars of every section, repeats counted) x meter x 60 / bpm (ace_render.song_prompt)."""
        return ace_render.song_prompt(self.path.read_text())[3]

    def tag_list(self, key):
        return [t.strip() for t in self.head.get(key, "").split(",") if t.strip()]

    def lyric_lines(self):
        """Lyric lines in singing order (form order, repeats expanded)."""
        out = []
        for name in self.form:
            body = self.sections.get(name, {}).get("lyrics", "")
            out += [ln.strip() for ln in body.split("\n") if ln.strip()]
        return out

    def lyric_sections(self):
        """For every line of lyric_lines(): the position in the form of the section it belongs to."""
        return [i for i, name in enumerate(self.form)
                for ln in self.sections.get(name, {}).get("lyrics", "").split("\n") if ln.strip()]

    def tags(self):
        h = self.head
        t = {"title": self.title, "artist": self.artist, "genre": h.get("genre", ""),
             "energy": _int(h.get("energy")), "vocal": h.get("vocal", ""), "source": h.get("source", "library")}
        if _int(h.get("year")) is not None:
            t["year"] = _int(h.get("year"))
        for k in SONG_LIST_TAGS:
            t[k] = self.tag_list(k)
        return t


class Jingle(Song):
    """A short sung station ID (content/jingles/<id>.fms). Same file format as a song; only a few header keys."""

    def tags(self):
        t = {"title": self.title, "genre": self.head.get("genre", ""), "phase": self.tag_list("phase")}
        if self.head.get("era"):
            t["era"] = self.head["era"]
        return t

    def subtitle(self):
        return self.head.get("subtitle") or "Last Hope Radio, 100.4"


class DJClip:
    def __init__(self, id, path, line, tags, text):
        self.id, self.path, self.line, self.raw_tags, self.text = id, Path(path), line, tags, text

    @property
    def category(self):
        return self.raw_tags.get("category", "")

    def tags(self):
        """Normalized tags for the catalog (lists for condition keys, numbers parsed, absent = any)."""
        r, t = self.raw_tags, {"category": self.category}
        for k in DJ_LIST_KEYS:
            if k in r:
                t[k] = [v for v in r[k].split(",") if v]
        for k in ("power", "water", "event", "arc", "for_song", "after", "voice"):
            if k in r:
                t[k] = r[k]
        if "days" in r:
            lo, _, hi = r["days"].partition("-")
            t["days"] = {"min": int(lo)}
            if hi:
                t["days"]["max"] = int(hi)
        if "weight" in r:
            t["weight"] = float(r["weight"]) if re.match(r"^\d+(\.\d+)?$", r["weight"]) else 1
        if "step" in r and r["step"].isdigit():
            t["step"] = int(r["step"])
        if r.get("once") == "yes":
            t["once"] = True
        if r.get("lead") == "yes":
            t["lead"] = True
        if is_brand(self.text, self.category):
            t["brand"] = True     # derived from the text, not written by hand      # the clip hands off to the song ("here's a song"): must be the last talk before it
        return t


class Content:
    def __init__(self, root):
        self.root = Path(root)
        self.songs, self.clips, self.artists, self.jingles = [], [], [], []
        self.errors, self.warnings = [], []

    def err(self, where, msg):
        self.errors.append(f"{where}: {msg}")

    def warn(self, where, msg):
        self.warnings.append(f"{where}: {msg}")

    def song(self, sid):
        return next((s for s in self.songs if s.id == sid), None)

    def clip(self, cid):
        return next((c for c in self.clips if c.id == cid), None)


def _int(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


# ---- parsers -------------------------------------------------------------------------------------------------
def parse_yaml_list(text):
    """Tiny parser for a list of flat maps ('- key: value' then '  key: value'). Uses PyYAML if present."""
    try:
        import yaml
        data = yaml.safe_load(text) or []
        return [{str(k): ("" if v is None else str(v)) for k, v in d.items()} for d in data]
    except ImportError:
        pass
    items, cur = [], None
    for n, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"(^|\s)#.*$", "", raw).rstrip()
        if not line.strip():
            continue
        s = line.strip()
        if s.startswith("- "):
            cur = {}
            items.append(cur)
            s = s[2:].strip()
        if cur is None or ":" not in s:
            raise ValueError(f"line {n}: cannot parse {raw!r}")
        k, v = s.split(":", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        cur[k.strip()] = v
    return items


def parse_dj_file(path):
    """-> (clips, errors). Blocks start with '@id'; '#:' lines carry key=value tags; other '#' lines are comments."""
    clips, errors, cur = [], [], None
    for n, raw in enumerate(Path(path).read_text().splitlines(), 1):
        line = raw.strip()
        if line.startswith("@"):
            cur = DJClip(line[1:].strip(), path, n, {}, "")
            clips.append(cur)
        elif line.startswith("#:"):
            if cur is None:
                errors.append(f"{path}:{n}: tag line before any @id")
                continue
            for tok in line[2:].split():
                if "=" not in tok:
                    errors.append(f"{path}:{n}: bad tag token {tok!r} (expected key=value)")
                    continue
                k, v = tok.split("=", 1)
                if k in cur.raw_tags:
                    errors.append(f"{path}:{n}: duplicate tag {k!r} in {cur.id}")
                cur.raw_tags[k] = v
        elif line.startswith("#") or not line:
            continue
        elif cur is None:
            errors.append(f"{path}:{n}: text before any @id")
        else:
            cur.text = (cur.text + " " + line).strip()
    return clips, errors


# ---- loading + validation ------------------------------------------------------------------------------------
def incomplete_chains(clips, available):
    """Multi-part clips are chained with `after`. Return the ids of every clip in a chain that has any part
    missing from `available` (not rendered, removed, held), so a piece never stops mid-story."""
    by_id = {c.id: c for c in clips}
    def root(c):
        seen = set()
        while c.raw_tags.get("after") in by_id and c.id not in seen:
            seen.add(c.id); c = by_id[c.raw_tags["after"]]
        return c.id
    groups = {}
    for c in clips:
        groups.setdefault(root(c), []).append(c.id)
    bad = set()
    for members in groups.values():
        if len(members) > 1 and any(m not in available for m in members):
            bad.update(members)
    return bad


def load_content(root=DEFAULT_CONTENT):
    c = Content(root)
    ap = c.root / "artists.yaml"
    if ap.exists():
        try:
            c.artists = parse_yaml_list(ap.read_text())
        except Exception as e:  # noqa: BLE001
            c.err(ap.name, f"cannot parse: {e}")
    else:
        c.err("artists.yaml", "missing")
    for p in sorted((c.root / "songs").glob("*.fms")):
        try:
            head, sections = ace_render.parse(p.read_text())
        except Exception as e:  # noqa: BLE001
            c.err(p.name, f"cannot parse .fms: {e}")
            continue
        c.songs.append(Song(p, head, sections))
    _titles = {}
    for s_ in c.songs:
        t_ = str(s_.head.get("title", "")).strip().lower()
        if t_ and t_ in _titles:
            c.err(s_.path.name, f"duplicate title '{s_.head.get('title')}' (also {_titles[t_]})")
        _titles.setdefault(t_, s_.path.name)
    for p in sorted((c.root / "jingles").glob("*.fms")):
        try:
            head, sections = ace_render.parse(p.read_text())
        except Exception as e:  # noqa: BLE001
            c.err(p.name, f"cannot parse .fms: {e}")
            continue
        c.jingles.append(Jingle(p, head, sections))
    for p in sorted((c.root / "dj").glob("*.txt")):
        clips, errs = parse_dj_file(p)
        c.clips += clips
        for e in errs:
            c.errors.append(e)
    _validate(c)
    return c


def _check_list(c, where, key, vals, vocab, lo=1, hi=None, allow_any=True):
    if not vals:
        c.err(where, f"{key}: missing")
        return
    if "any" in vals:
        if not allow_any or len(vals) > 1:
            c.err(where, f"{key}: 'any' must stand alone")
        return
    bad = [v for v in vals if v not in vocab]
    if bad:
        c.err(where, f"{key}: unknown value(s) {bad} (allowed: {sorted(vocab)})")
    if len(set(vals)) != len(vals):
        c.err(where, f"{key}: duplicate values")
    if hi and not (lo <= len(vals) <= hi):
        c.err(where, f"{key}: needs {lo}-{hi} values, got {len(vals)}")


def _validate(c):
    # artists
    artists = {}
    for i, a in enumerate(c.artists):
        w = f"artists.yaml[{a.get('id') or i}]"
        aid = a.get("id", "")
        if not ARTIST_ID_RE.match(aid):
            c.err(w, f"bad artist id {aid!r} (a + 3 digits + _slug)")
        if aid in artists:
            c.err(w, "duplicate artist id")
        for k in ("name", "genre", "vocal", "hometown", "active", "style"):
            if not a.get(k):
                c.err(w, f"missing {k}")
        if not a.get("dj_note"):
            c.warn(w, "no dj_note")
        if a.get("genre") and a["genre"] not in GENRES:
            c.err(w, f"genre {a['genre']!r} not in vocabulary")
        if a.get("vocal") and a["vocal"] not in VOCAL:
            c.err(w, f"vocal {a['vocal']!r} not in vocabulary")
        m = re.match(r"^(\d{4})-(\d{4})$", a.get("active", ""))
        if a.get("active") and not m:
            c.err(w, f"active {a['active']!r} must look like 1979-1991")
        elif m:
            lo, hi = int(m[1]), int(m[2])
            if lo > hi or hi > YEAR_MAX or lo < 1940:
                c.err(w, f"active range {lo}-{hi} is implausible (1940..{YEAR_MAX}, start <= end)")
            a["_range"] = (lo, hi)
        artists[aid] = a
    names = Counter(a.get("name", "").lower() for a in c.artists)
    for n, k in names.items():
        if n and k > 1:
            c.err("artists.yaml", f"duplicate artist name {n!r}")

    # songs
    seen = {}
    for s in c.songs:
        h, w = s.head, s.path.name
        if s.id in seen:
            c.err(w, f"duplicate song id {s.id!r} (also {seen[s.id]})")
        seen[s.id] = w
        for k in SONG_TAGS_REQUIRED:
            if not h.get(k):
                c.err(w, f"missing header key {k!r}")
        if s.id and not SONG_ID_RE.match(s.id):
            c.err(w, f"bad song id {s.id!r} (s + 4 digits + _ + slug)")
        if s.id and s.path.stem != s.id:
            c.err(w, f"file name must match id ({s.id}.fms)")
        art = artists.get(s.artist)
        if s.artist and art is None:
            c.err(w, f"artist {s.artist!r} not in artists.yaml")
        src = h.get("source", "library")
        if src not in SOURCE:
            c.err(w, f"source {src!r} not in {sorted(SOURCE)}")
        if h.get("genre") and h["genre"] not in GENRES:
            c.err(w, f"genre {h['genre']!r} not in vocabulary")
        _check_list(c, w, "mood", s.tag_list("mood"), MOODS, 1, 2, allow_any=False)
        _check_list(c, w, "tod", s.tag_list("tod"), TOD)
        _check_list(c, w, "weather", s.tag_list("weather"), WEATHER)
        _check_list(c, w, "season", s.tag_list("season"), SEASON)
        _check_list(c, w, "phase", s.tag_list("phase"), PHASE)
        _check_list(c, w, "themes", s.tag_list("themes"), THEMES, 1, 3, allow_any=False)
        if h.get("vocal") and h["vocal"] not in VOCAL:
            c.err(w, f"vocal {h['vocal']!r} not in {sorted(VOCAL)}")
        e = _int(h.get("energy"))
        if h.get("energy") and (e is None or not 1 <= e <= 5):
            c.err(w, f"energy {h['energy']!r} must be an integer 1-5")
        for k in ("bpm", "seed"):
            if h.get(k) and not re.match(r"^\d+(\.\d+)?$", h[k]):
                c.err(w, f"{k} {h[k]!r} must be a number")
        # year
        y = _int(h.get("year"))
        if src == "tape":
            if s.tag_list("phase") != ["months"]:
                c.err(w, "source: tape requires phase: months")
            if h.get("year") and y is None:
                c.err(w, f"year {h['year']!r} is not an integer")
        else:
            if y is None:
                c.err(w, f"year missing or not an integer ({h.get('year')!r})")
            else:
                if not YEAR_MIN <= y <= YEAR_MAX:
                    c.err(w, f"year {y} outside {YEAR_MIN}-{YEAR_MAX}")
                if art and "_range" in art and not art["_range"][0] <= y <= art["_range"][1]:
                    c.err(w, f"year {y} outside artist {s.artist} active years {art['active']}")
        # style
        st = h.get("style", "")
        if re.search(r"style of|sounds? like|\bin the vein\b", st, re.I):
            c.warn(w, "style line seems to reference other artists; never name real artists")
        # form / sections / lyrics
        if s.form:
            miss = sorted({n for n in s.form if n not in s.sections})
            if miss:
                c.err(w, f"form references undefined section(s) {miss}")
        all_lyrics = []
        for name, sec in s.sections.items():
            for ln in sec.get("lyrics", "").split("\n"):
                ln = ln.strip()
                if not ln:
                    continue
                all_lyrics.append(ln)
                if len(ln) > MAX_LINE:
                    c.err(w, f"[{name}] lyric line is {len(ln)} chars (max {MAX_LINE}): {ln!r}")
        if h.get("vocal") == "none" and all_lyrics:
            c.err(w, "vocal: none but the song has lyrics")
        if h.get("vocal") not in (None, "", "none") and not all_lyrics:
            c.err(w, f"vocal: {h['vocal']} but the song has no lyrics")
        words = set(re.findall(r"[a-z']+", " ".join(all_lyrics).lower()))
        if words & STRONG_PROFANITY:
            c.err(w, f"profanity stronger than 'hell'/'damn': {sorted(words & STRONG_PROFANITY)}")
        if src != "tape" and words & APOC_WORDS:
            c.warn(w, f"library lyrics mention {sorted(words & APOC_WORDS)}")
        if any(ord(ch) > 127 for ch in " ".join(all_lyrics) + s.title):
            c.warn(w, "non-ASCII characters in title/lyrics (the subtitle font may not render them)")

    # song length (form-based estimate)
    for s in c.songs:
        if s.form and not {n for n in s.form if n not in s.sections}:
            try:
                secs = s.est_seconds()
            except Exception:  # noqa: BLE001  (bad bpm etc. is reported elsewhere)
                continue
            if not SONG_LEN_OK[0] <= secs <= SONG_LEN_OK[1]:
                c.warn(s.path.name, f"estimated length {secs:.0f} s is outside {SONG_LEN_OK[0]}-{SONG_LEN_OK[1]} s "
                                    f"(sum of form bars x meter x 60 / bpm)")

    # jingles
    jseen = {}
    for j in c.jingles:
        h, w = j.head, "jingles/" + j.path.name
        if j.id in jseen:
            c.err(w, f"duplicate jingle id {j.id!r} (also {jseen[j.id]})")
        jseen[j.id] = w
        if j.id in seen:
            c.err(w, "jingle id collides with a song id")
        for k in JINGLE_REQUIRED:
            if not h.get(k):
                c.err(w, f"missing header key {k!r}")
        if j.id and not JINGLE_ID_RE.match(j.id):
            c.err(w, f"bad jingle id {j.id!r} (j + 3 digits + _ + slug)")
        if j.id and j.path.stem != j.id:
            c.err(w, f"file name must match id ({j.id}.fms)")
        if h.get("genre") and h["genre"] not in GENRES:
            c.err(w, f"genre {h['genre']!r} not in vocabulary")
        _check_list(c, w, "phase", j.tag_list("phase"), PHASE)
        if h.get("era") and h["era"] != "hometown":
            c.err(w, f"era {h['era']!r} must be 'hometown' (or absent)")
        for k in ("bpm", "seed"):
            if h.get(k) and not re.match(r"^\d+(\.\d+)?$", h[k]):
                c.err(w, f"{k} {h[k]!r} must be a number")
        if re.search(r"style of|sounds? like|\bin the vein\b", h.get("style", ""), re.I):
            c.warn(w, "style line seems to reference other artists; never name real artists")
        miss = sorted({n for n in j.form if n not in j.sections})
        if miss:
            c.err(w, f"form references undefined section(s) {miss}")
        lines = j.lyric_lines()
        if not lines:
            c.err(w, "a jingle needs lyrics")
        for ln in lines:
            if len(ln) > MAX_LINE:
                c.err(w, f"lyric line is {len(ln)} chars (max {MAX_LINE}): {ln!r}")
        words = set(re.findall(r"[a-z']+", " ".join(lines).lower()))
        if words & STRONG_PROFANITY:
            c.err(w, f"profanity: {sorted(words & STRONG_PROFANITY)}")
        if any(ord(ch) > 127 for ch in " ".join(lines) + j.title):
            c.warn(w, "non-ASCII characters in title/lyrics")
        if h.get("form") and h.get("bpm") and not miss:
            try:
                secs = j.est_seconds()
            except Exception as e:  # noqa: BLE001
                c.err(w, f"cannot estimate length: {e}")
            else:
                if not JINGLE_LEN[0] <= secs <= JINGLE_LEN[1]:
                    c.err(w, f"length {secs:.1f} s outside {JINGLE_LEN[0]}-{JINGLE_LEN[1]} s")

    # DJ clips
    ids = {}
    for d in c.clips:
        w = f"{d.path.name}:{d.line} @{d.id}"
        if not DJ_ID_RE.match(d.id):
            c.err(w, "bad clip id (lowercase letters, digits, underscores)")
        if d.id in ids:
            c.err(w, f"duplicate clip id (also {ids[d.id]})")
        if d.id in seen or d.id in jseen:
            c.err(w, "clip id collides with a song or jingle id")
        ids.setdefault(d.id, f"{d.path.name}:{d.line}")
        r = d.raw_tags
        for k in r:
            if k not in DJ_KEYS:
                c.err(w, f"unknown tag key {k!r}")
        cat = r.get("category")
        if not cat:
            c.err(w, "category is required")
        elif cat not in CATEGORIES:
            c.err(w, f"category {cat!r} not in vocabulary")
        for k, vocab in (("tod", TOD), ("weather", WEATHER), ("season", SEASON), ("phase", PHASE)):
            if k in r:
                _check_list(c, w, k, [v for v in r[k].split(",") if v], vocab)
        if r.get("voice") not in (None, "hal"):
            c.err(w, f"voice {r['voice']!r} must be 'hal' (absent = Milo)")
        if r.get("voice") == "hal" and re.search(r"last hope", d.text, re.I):
            c.err(w, "Hal never says 'Last Hope Radio' (the station is Hometown 100.4 in his time)")
        if r.get("voice") == "hal" and "days" in r:
            c.err(w, "Hal clips take no days= tag (his era is set by the calendar)")
        if cat == "handoff" and not (r.get("arc") in ("hal1", "hal2", "milo0") and r.get("step")):
            c.err(w, "handoff clips need arc=hal1|hal2|milo0 and a step")
        if r.get("arc") in ("hal1", "hal2") and r.get("voice") != "hal":
            c.err(w, "arc hal1/hal2 clips need voice=hal")
        if "match" in r:
            _check_list(c, w, "match", [v for v in r["match"].split(",") if v], MATCH, allow_any=False)
            if cat not in ("backsell", "intro") or "for_song" in r:
                c.err(w, "match is only for generic backsell/intro clips")
        for k in ("power", "water"):
            if k in r and r[k] not in ONOFF:
                c.err(w, f"{k} {r[k]!r} must be on/off/any")
        if "days" in r:
            m = re.match(r"^(\d+)-(\d*)$", r["days"])
            if not m or (m[2] and int(m[1]) > int(m[2])):
                c.err(w, f"days {r['days']!r} must be N-M or N-")
        _dm = re.match(r"^(\d+)-(\d*)$", r.get("days", ""))
        if "Last Hope" in d.text and not _dm:
            c.warn(w, "says 'Last Hope' but has no days tag (build applies days min 3)")
        if re.search(r"Hometown (100|one hundred|one-oh-oh)", d.text) and not (_dm and _dm[2] and int(_dm[2]) <= 2) \
                and r.get("voice") != "hal" and r.get("arc") != "milo0":
            c.warn(w, "says 'Hometown' but days max is not <= 2")
        if "event" in r and r["event"] not in EVENTS:
            c.err(w, f"event {r['event']!r} not in {sorted(EVENTS)}")
        if "weight" in r and not re.match(r"^\d+(\.\d+)?$", r["weight"]):
            c.err(w, f"weight {r['weight']!r} must be a number")
        if "lead" in r and r["lead"] != "yes":
            c.err(w, "lead must be 'yes'")
        if "after" in r and (c.clip(r["after"]) is not None) and c.clip(r["after"]).raw_tags.get("lead") == "yes":
            c.err(w, f"follows {r['after']!r}, which is a lead-in (lead=yes) and must be the last talk before a song")
        if "once" in r and r["once"] != "yes":
            c.err(w, "once must be 'yes'")
        if "step" in r and not r["step"].isdigit():
            c.err(w, f"step {r['step']!r} must be an integer")
        if ("arc" in r) != ("step" in r):
            c.err(w, "arc and step must be given together")
        if cat == "story" and "arc" not in r:
            c.err(w, "category story needs arc and step")
        if "for_song" in r:
            if c.song(r["for_song"]) is None:
                c.err(w, f"for_song {r['for_song']!r} is not a known song id")
            if cat not in ("intro", "backsell"):
                c.err(w, "for_song is only valid on intro/backsell clips")
            _song = c.song(r["for_song"])
            if _song is not None:     # an intro must not name a different artist than its song's
                _own = next((a.get("name", "") for a in c.artists if a.get("id") == _song.artist), "")
                for _a in c.artists:
                    _n = _a.get("name", "")
                    if len(_n) > 4 and _n != _own and _n not in _own and re.search(r"\b" + re.escape(_n) + r"\b", d.text or ""):
                        c.warn(w, f"names artist {_n!r} but {r['for_song']} is by {_own!r}")
        if not d.text:
            c.err(w, "clip has no text")
        else:
            if re.search(r"[0-9%&*#@/\\<>=+_\[\]{}~^|]", d.text):
                c.warn(w, "text contains digits/symbols (spell numbers out, no symbols)")
            _t = re.sub(r"\((laugh|sigh|clears throat|cough)\)", "", d.text)   # Breeze TTS vocal events are allowed
            if re.search(r"\([^)]*\)|\*[^*]+\*", _t):
                c.warn(w, "text looks like it contains stage directions")
            if any(ord(ch) > 127 for ch in d.text):
                c.warn(w, "non-ASCII characters in text")
    for d in c.clips:
        w = f"{d.path.name}:{d.line} @{d.id}"
        a = d.raw_tags.get("after")
        if a:
            if a not in ids:
                c.err(w, f"after {a!r} is not a known clip id")
            elif a == d.id:
                c.err(w, "after points at itself")
    # after-cycles
    after = {d.id: d.raw_tags.get("after") for d in c.clips}
    for start in after:
        cur, hops = start, 0
        while after.get(cur) and hops <= len(after):
            cur, hops = after[cur], hops + 1
        if hops > len(after):
            c.err(start, "'after' chain forms a cycle")
    steps = {}
    for d in c.clips:
        if "arc" in d.raw_tags and "step" in d.raw_tags:
            k = (d.raw_tags["arc"], d.raw_tags["step"])
            if k in steps:
                c.err(d.id, f"arc {k[0]} step {k[1]} also used by {steps[k]}")
            steps[k] = d.id


# ---- reporting -----------------------------------------------------------------------------------------------
def est_seconds_song(s, build):
    m = build / "songs" / s.id / "meta.json"
    if m.exists():
        return json.loads(m.read_text())["duration_ms"] / 1000, True
    return 180.0, False


def est_seconds_dj(d, build):
    m = build / "dj" / d.id / "meta.json"
    if m.exists():
        return json.loads(m.read_text())["ms"] / 1000, True
    return max(1.0, len(d.text.split()) / 2.5), False   # about 150 words/min at speed 0.92


def summary(c, build):
    out = [f"songs: {len(c.songs)}   dj clips: {len(c.clips)}   jingles: {len(c.jingles)}   artists: {len(c.artists)}"]
    gc = Counter(s.head.get("genre", "?") for s in c.songs)
    n = max(1, len(c.songs))
    out.append("\ngenre            songs  share  target")
    for g, tgt in sorted(GENRES.items(), key=lambda kv: -kv[1]):
        out.append(f"  {g:<15}{gc.get(g, 0):>5}  {100 * gc.get(g, 0) / n:>4.0f}%  {tgt:>4}%")
    for g in gc:
        if g not in GENRES:
            out.append(f"  {g:<15}{gc[g]:>5}  (not in vocabulary)")
    cc = Counter(d.category for d in c.clips)
    out.append("\ndj category      clips")
    for cat in CATEGORIES:
        out.append(f"  {cat:<16}{cc.get(cat, 0):>4}")
    sec_s, real_s = 0.0, 0
    for s in c.songs:
        t, real = est_seconds_song(s, build)
        sec_s += t
        real_s += real
    sec_d, real_d = 0.0, 0
    for d in c.clips:
        t, real = est_seconds_dj(d, build)
        sec_d += t
        real_d += real
    out.append(f"\nestimated hours: songs {sec_s / 3600:.2f} ({real_s}/{len(c.songs)} measured, rest 180 s each), "
               f"dj {sec_d / 3600:.2f} ({real_d}/{len(c.clips)} measured, rest ~2.5 words/s), "
               f"total {(sec_s + sec_d) / 3600:.2f} h  (target 100)")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["validate"])
    ap.add_argument("--content", default=str(DEFAULT_CONTENT))
    ap.add_argument("--build", default=str(DEFAULT_BUILD))
    ap.add_argument("--quiet", action="store_true", help="errors only, no summary")
    a = ap.parse_args()
    c = load_content(a.content)
    for e in c.errors:
        print("ERROR  ", e)
    for w in c.warnings:
        print("warning", w)
    if not a.quiet:
        print()
        print(summary(c, Path(a.build)))
    print(f"\n{len(c.errors)} error(s), {len(c.warnings)} warning(s)")
    sys.exit(1 if c.errors else 0)


if __name__ == "__main__":
    main()
