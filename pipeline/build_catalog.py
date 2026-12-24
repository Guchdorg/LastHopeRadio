#!/usr/bin/env python3
"""Build the in-game catalog from build/ + content tags: Catalog.lua, the sound script, and the audio files.

usage: build_catalog.py --mod <path>/42 [--content ROOT] [--build DIR] [--mod-name LastHopeRadio] [--allow-qc-flagged]
Writes into <mod>:
  media/lua/shared/<mod-name>/SRS_Catalog.lua      (Lua 5.1 / Kahlua)
  media/scripts/<mod-name>_sounds.txt              (sound definitions: volume 1.0, is3D, distanceMin 10, distanceMax 25; one per file)
  media/sound/<mod-name>/<id>.ogg                  (audio; stale .ogg files there are removed)
The writers (lua_str, lua_val, catalog_lua, sound_script) are plain functions so the real mod's build can import them.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from srs_common import DEFAULT_BUILD, DEFAULT_CONTENT, FM, SR, asciify, ffmpeg_encode  # noqa: E402
from srs_formats import SONG_CLEAN_ARGS, SONG_OGG_ARGS  # noqa: E402

NOTE = "[img=music] %s [img=music]"
VOLUME, DISTANCE_MAX = 1.0, 25   # was 0.42 (set for the louder spike clips); the rendered clips are ~-20 LUFS, peaks ~-7 dBFS
# 3D rolloff is FMOD inverse (gain = min/d beyond distanceMin; the game default distanceMin is 10). Normal sounds keep 10
# (stated explicitly now). Car-stereo variants ("<name>_car", same audio file) use a small min so the level drops off
# fast near the car; max stays the same.
# Whole numbers only: GameSoundScript parses distanceMin with parseInt.
# One sound per file. The old "_car"/"_carmid" twins (distanceMin 3/5) tripled the script to 45k sounds and added ~37 s
# to the game's script loading; car stereos now use the normal sound, quieter outside the car by volume (SRS_Player).
DISTANCE_MIN = 10
# Music-note-only subtitle lines for stretches without lyrics (all ms)
NOTE_ONLY = "[img=music]"
NOTE_FIRST_MS = 500          # opening note, unless a lyric starts before NOTE_OPEN_SKIP_MS
NOTE_OPEN_SKIP_MS = 3000
NOTE_GAP_MIN_MS = 9000       # a gap between lyric line starts longer than this gets notes
NOTE_GAP_FIRST_MS = 5000     # first note this long after the previous line start
NOTE_EVERY_MS = 6000         # then one every this long
NOTE_END_MARGIN_MS = 3000    # keep notes at least this far before the next lyric / song end
SEGMENT_MS = 30000   # songs ship as consecutive ~30 s segments (Lua cannot seek, so late tuners join at a boundary)


def add_note_lines(lyric_lines, total_ms):
    """lyric_lines: [{ms, text}] sorted. Returns the list with note-only lines inserted."""
    out = list(lyric_lines)
    notes = []
    if not out:
        t = NOTE_FIRST_MS
        while t <= total_ms - NOTE_END_MARGIN_MS:
            notes.append(t)
            t += NOTE_EVERY_MS
    else:
        if out[0]["ms"] >= NOTE_OPEN_SKIP_MS:
            notes.append(NOTE_FIRST_MS)
        for a, b in zip(out, out[1:]):
            if b["ms"] - a["ms"] > NOTE_GAP_MIN_MS:
                t = a["ms"] + NOTE_GAP_FIRST_MS
                while t <= b["ms"] - NOTE_END_MARGIN_MS:
                    notes.append(t)
                    t += NOTE_EVERY_MS
    out += [{"ms": t, "text": NOTE_ONLY} for t in notes]
    out.sort(key=lambda l: l["ms"])
    return out


# ---- Lua writers (Kahlua = Lua 5.1) ------------------------------------------------------------------------
def lua_str(s):
    """Quote a string for Lua 5.1: escape backslash, quotes, newlines, and control characters (\\ddd decimal).
    Non-ASCII bytes pass through as UTF-8; content validation warns about them."""
    out = []
    for ch in str(s):
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 32 or ord(ch) == 127:
            out.append("\\%03d" % ord(ch))
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def lua_val(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return ("%d" % v) if v == int(v) else repr(round(v, 4))
    if isinstance(v, str):
        return lua_str(v)
    if isinstance(v, (list, tuple)):
        return "{" + ", ".join(lua_val(x) for x in v) + "}"
    if isinstance(v, dict):
        return "{" + ", ".join("%s=%s" % (k if k.isidentifier() else "[%s]" % lua_str(k), lua_val(x))
                               for k, x in v.items()) + "}"
    raise TypeError(f"cannot write {type(v)} to Lua")


# Target playlist shares per genre (content/SCHEMA.md, but instrumentals halved to 2% on 2026-12-23); the scheduler's genre balance steers toward these.
GENRE_SHARE = {"country": 0.14, "classic_rock": 0.12, "soft_rock": 0.09, "folk": 0.08, "pop80s": 0.09,
               "soul_rnb": 0.07, "alt_rock": 0.07, "heartland_rock": 0.06, "blues": 0.06, "bluegrass": 0.05,
               "new_wave": 0.05, "jazz_lounge": 0.04, "instrumental": 0.02, "gospel": 0.03, "hiphop": 0.03}


def catalog_lua(clips, header="GENERATED by pipeline/build_catalog.py. Do not edit."):
    """clips: list of dicts {id, kind (song|dj|jingle), ms, sound (dj, jingle) or segments (song), tags, lines}. -> Lua source text."""
    # Clips are filled in chunks, each inside its own function: Lua limits the constants per function
    # (LuaJIT: 65536), and one giant table constructor in the main chunk passes that at a few thousand clips.
    out = [f"-- {header}", "SRS_Catalog = {}", "", "SRS_Catalog.clips = {}"]
    CHUNK = 200
    for i in range(0, len(clips), CHUNK):
        out.append("do local function fill(C)")
        for c in clips[i:i + CHUNK]:
            out.append("    C[%s] = %s" % (lua_str(c["id"]), lua_val(c)))
        out.append("end fill(SRS_Catalog.clips) end")
    out.append("")
    for kind in ("song", "dj", "jingle"):
        out.append("SRS_Catalog.%s_ids = %s" % (kind, lua_val([c["id"] for c in clips if c["kind"] == kind])))
    out.append("")
    out.append("SRS_Catalog.genreShare = %s" % lua_val(GENRE_SHARE))
    return "\n".join(out) + "\n"


def sound_script(sounds, sound_dir, volume=VOLUME, distance_max=DISTANCE_MAX, distance_min=DISTANCE_MIN):
    """sounds: list of (sound_name, filename). One sound definition per file."""
    lines = ["module Base", "{"]
    for name, fname in sounds:
        lines += [f"    sound {name}", "    {", "        category = Object,", "        is3D = true,",
                  "        clip", "        {",
                  f"            file = media/sound/{sound_dir}/{fname},",
                  f"            distanceMin = {distance_min},",
                  f"            distanceMax = {distance_max},",
                  f"            volume = {volume},",
                  "        }", "    }"]
    lines.append("}")
    return "\n".join(lines) + "\n"


def sound_name(clip_id):
    return f"SRS_{clip_id}"


def sound_file(sound):
    """sound script name -> audio filename (SRS_<x> -> <x>.ogg)."""
    return sound[len("SRS_"):] + ".ogg"


def clip_sounds(c):
    """All sound names a catalog clip needs: its segments (songs) or its single sound (DJ)."""
    return [g["sound"] for g in c["segments"]] if "segments" in c else [c["sound"]]


def segment_song(src, seg_dir, song_id, target_ms=SEGMENT_MS):
    """Cut a song into ~target_ms segments at sample-accurate boundaries (no fades) and encode each with the song OGG
    settings. src is the full-quality ACE render: made mono 22 kHz, set to -20 dB RMS and faded here ("clean" sound),
    so each segment is encoded exactly once.
    Equal-length segments, so no tiny tail.
    -> [{"sound": name, "ms": int, "path": Path}]. Cached by (source size+mtime, target, encoder args)."""
    import numpy as np
    seg_dir = Path(seg_dir)
    seg_dir.mkdir(parents=True, exist_ok=True)
    st = src.stat()
    stamp = json.dumps([st.st_size, int(st.st_mtime), target_ms, SONG_CLEAN_ARGS, SR, "clean-20,fade(1.5,4.0)"])
    meta = seg_dir / "segs.json"
    if meta.exists():
        old = json.loads(meta.read_text())
        if old["stamp"] == stamp and all((seg_dir / g["file"]).exists() for g in old["segs"]):
            return [{"sound": g["sound"], "ms": g["ms"], "path": seg_dir / g["file"]} for g in old["segs"]]
    if str(FM / "radio") not in sys.path:
        sys.path.insert(0, str(FM / "radio"))
    import broadcast as b
    x = b.fade(b.norm(b.load(src), -20), 1.5, 4.0)
    n = len(x)
    k = max(1, round(n / (SR * target_ms / 1000)))
    bounds = [round(i * n / k) for i in range(k + 1)]
    for old_f in seg_dir.glob("*.ogg"):
        old_f.unlink()
    segs = []
    for i in range(k):
        lo, hi = bounds[i], bounds[i + 1]
        name = f"{song_id}_s{i + 1:02d}"
        path = seg_dir / f"{name}.ogg"
        ffmpeg_encode(x[lo:hi], path, SONG_CLEAN_ARGS)
        segs.append({"sound": sound_name(name), "ms": round((hi - lo) * 1000 / SR), "path": path})
    meta.write_text(json.dumps({"stamp": stamp, "segs": [{"sound": g["sound"], "ms": g["ms"], "file": g["path"].name}
                                                         for g in segs]}))
    return segs


def song_source(d, m):
    """The full-quality render of a song: in its own folder, or (the three pilot songs) where meta.json says."""
    for p in (d / "render.flac", Path(m["render"])):
        if p.exists():
            return p
    raise FileNotFoundError(f"{d.name}: no full-quality render, cannot make the in-game audio")


def song_choice(build):
    """-> (folder with the recordings, {song id: why it is left out}). The YuE2 recordings, only those good enough for the
    station (review.on_air, the same rule as the web player); without them (tests) the folder build/songs."""
    yue = build / "yue2"
    if not (yue / "songs").exists():
        return build / "songs", {}
    import review as R
    votes = json.loads((yue / "votes.json").read_text()) if (yue / "votes.json").exists() else {}
    usual, off = R.norms(yue), {}
    for p in (yue / "songs").glob("*/info.json"):
        info = json.loads(p.read_text())
        if info["id"] in R.DROPPED:
            off[info["id"]] = "dropped instrumental"
        elif not R.on_air(info, votes.get(info["id"]), usual):
            off[info["id"]] = "waiting for a better recording"
    return yue / "songs", off


def _segment_job(d):
    return segment_song(song_source(d, json.loads((d / "meta.json").read_text())), d / "segs", d.name)


# ---- assembling from build/ + content ----------------------------------------------------------------------
def collect(content, build):
    """-> (clips, audio {filename: Path}, problems [str], flagged [str])"""
    clips, audio, problems, flagged = [], {}, [], []
    artists = {a["id"]: a for a in content.artists}
    rm_p = Path(content.root) / "removed.json"     # flagged "remove" in the web player
    removed = {(r["kind"], r["id"]) for r in json.loads(rm_p.read_text())} if rm_p.exists() else set()
    from concurrent.futures import ProcessPoolExecutor
    songs_dir, off = song_choice(build)
    ready = [songs_dir / s.id for s in content.songs
             if ("song", s.id) not in removed and s.id not in off and (songs_dir / s.id / "meta.json").exists()]
    with ProcessPoolExecutor(8) as ex:      # cached per song; only the changed ones are encoded again
        segs_of = {d.name: g for d, g in zip(ready, ex.map(_segment_job, ready, chunksize=8))}
    for s in content.songs:
        if ("song", s.id) in removed:
            problems.append(f"song {s.id}: removed (content/removed.json)")
            continue
        if s.id in off:
            problems.append(f"song {s.id}: {off[s.id]}, not in this build")
            continue
        d = songs_dir / s.id
        mp = d / "meta.json"
        if not mp.exists():
            problems.append(f"song {s.id}: not rendered (skipped)")
            continue
        m = json.loads(mp.read_text())
        if not m["qc"]["ok"]:
            flagged.append(f"{s.id}: " + "; ".join(m["qc"]["flags"]))
        if m.get("title", s.head["title"]) != s.head["title"]:
            problems.append(f"WARNING song {s.id}: recorded as {m['title']!r}, now called {s.head['title']!r}")
        tags = s.tags()
        tags["artist_name"] = artists.get(s.artist, {}).get("name", "")
        from content import song_features
        tags["feat"] = song_features(s.head)
        segs = segs_of[s.id]
        clips.append({"id": s.id, "kind": "song", "ms": m["ms"], "tags": tags,
                      "segments": [{"sound": g["sound"], "ms": g["ms"]} for g in segs],
                      "lines": add_note_lines(
                          [{"ms": l["ms"], "text": NOTE % asciify(l["text"])} for l in m["lines"]], m["ms"])})
        for g in segs:
            audio[g["path"].name] = g["path"]
    aired = {c["id"] for c in clips}
    from content import incomplete_chains
    avail = {c.id for c in content.clips if ("dj", c.id) not in removed and (build / "dj" / c.id / "meta.json").exists()}
    broken = incomplete_chains(content.clips, avail)
    for c in content.clips:
        about = c.tags().get("for_song")
        if ("dj", c.id) in removed or (about and about not in aired):     # an intro is left out with its song
            continue
        if c.id in broken:
            problems.append(f"dj {c.id}: part of a multi-part piece with a part missing (skipped)")
            continue
        d = build / "dj" / c.id
        mp = d / "meta.json"
        if not mp.exists():
            problems.append(f"dj {c.id}: not rendered (skipped)")
            continue
        m = json.loads(mp.read_text())
        tags = c.tags()
        # Safety rule: the station is "Hometown 100.4" until game day 3 (the rename), so a clip that says
        # "Last Hope" must not air earlier; a clip that says "Hometown" belongs to the intern days 1-2.
        if "Last Hope" in c.text and "days" not in tags:
            tags["days"] = {"min": 3}
            problems.append(f"dj {c.id}: says 'Last Hope' with no days tag; applied days min 3")
        if "Hometown" in c.text and not (tags.get("days", {}).get("max") or 99) <= 2:
            problems.append(f"WARNING dj {c.id}: says 'Hometown' but is not limited to days max <= 2")
        clips.append({"id": c.id, "kind": "dj", "ms": m["ms"], "sound": sound_name(c.id), "tags": tags,
                      "lines": [{"ms": l["ms"], "text": asciify(l["text"])} for l in m["lines"]]})
        audio[m["file"]] = d / m["file"]
    for j in content.jingles:
        if ("jingle", j.id) in removed:
            continue
        d = build / "jingles" / j.id
        mp = d / "meta.json"
        if not mp.exists():
            problems.append(f"jingle {j.id}: not rendered (skipped)")
            continue
        m = json.loads(mp.read_text())
        if not m["qc"]["ok"]:
            flagged.append(f"{j.id}: " + "; ".join(m["qc"]["flags"]))
        src, ogg = d / m["file"], d / f"{j.id}.ogg"
        if not ogg.exists() or ogg.stat().st_mtime < src.stat().st_mtime:   # whole file, encoded once (not segmented)
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), *SONG_OGG_ARGS, str(ogg)], check=True)
        clips.append({"id": j.id, "kind": "jingle", "ms": m["ms"], "sound": sound_name(j.id), "tags": j.tags(),
                      "lines": [{"ms": l["ms"], "text": NOTE % asciify(l["text"])} for l in m["lines"]]})
        audio[ogg.name] = ogg
    return clips, audio, problems, flagged


# ---- provenance tags (Vorbis comments) written into every installed .ogg -------------------------------------
ALBUM = "Last Hope Radio 100.4 FM (Project Zomboid mod)"
CONTENT_LICENSE = "CC BY-NC 4.0"
SONG_NOTE = ("100% AI-generated. Music and vocals generated with ACE-Step 1.5 (MIT License) and YuE2 by M-A-P (CC BY-NC 4.0). "
             "Lyrics written with AI (Claude, by Anthropic). Fictional artist; not a real recording.")
ACE_NOTE = ("100% AI-generated. Music and vocals generated with ACE-Step 1.5 (model released under the MIT License). "
            "Lyrics written with AI (Claude, by Anthropic). Fictional artist; not a real recording.")
BREEZE_NOTE = ("100% AI-generated speech. Voice synthesized with Breeze TTS 2 by BreezeBlue. Breeze TTS 2 is licensed under "
               "the BreezeBlue Research and Non-Commercial License Agreement (v1.1); its outputs are for research and "
               "non-commercial use only. The voice was designed from scratch and does not clone a real person. "
               "Script written with AI (Claude, by Anthropic).")
BREEZE_LICENSE = (f"Non-commercial use only. Voice: BreezeBlue Research and Non-Commercial License Agreement v1.1. "
                  f"Script: {CONTENT_LICENSE}.")


def provenance(c, part=None, parts=None):
    """-> Vorbis comment dict for one clip (or one segment of a song)."""
    t = c.get("tags") or {}
    d = {"ALBUM": ALBUM, "AI_GENERATED": "yes"}
    if c["kind"] == "song":
        d["TITLE"] = t.get("title", c["id"]) + (f" (part {part} of {parts})" if parts and parts > 1 else "")
        d["ARTIST"] = (t.get("artist_name") or "Unknown") + " (fictional artist)"
        if t.get("genre"):
            d["GENRE"] = str(t["genre"]).replace("_", " ")
        d.update(COMMENT=SONG_NOTE, LICENSE=CONTENT_LICENSE, GENERATOR="ACE-Step 1.5; YuE2")
    elif c["kind"] == "jingle":
        d["TITLE"] = "Station jingle " + c["id"]
        d["ARTIST"] = "Last Hope Radio (fictional station)"
        if "milo_cut" in c["id"]:     # a sung jingle with Milo's spoken tag spliced on
            d.update(COMMENT=ACE_NOTE.replace(" Fictional artist; not a real recording.", "") + " Spoken tag: " + BREEZE_NOTE,
                     LICENSE=BREEZE_LICENSE, GENERATOR="ACE-Step 1.5; Breeze TTS 2")
        else:
            d.update(COMMENT=ACE_NOTE.replace(" Fictional artist; not a real recording.", ""), LICENSE=CONTENT_LICENSE,
                     GENERATOR="ACE-Step 1.5")
    else:
        d["TITLE"] = c["id"]
        d["ARTIST"] = ("Hal Whitaker" if t.get("voice") == "hal" else "Milo Pratt") + " (fictional DJ)"
        d.update(COMMENT=BREEZE_NOTE, LICENSE=BREEZE_LICENSE, GENERATOR="Breeze TTS 2")
    return d


def tag_files(sdir, clips):
    """Write provenance tags into each installed .ogg whose tags differ. Only the comment header changes; the
    audio pages are untouched. -> number of files (re)tagged."""
    try:
        from mutagen.oggvorbis import OggVorbis
    except ImportError:
        print("WARNING: mutagen not installed; audio files were NOT tagged (pip install mutagen)")
        return 0
    n = 0
    for c in clips:
        names = clip_sounds(c)
        for i, name in enumerate(names, 1):
            f = Path(sdir) / sound_file(name)
            if not f.exists():
                continue
            want = provenance(c, i, len(names))
            a = OggVorbis(f)
            have = {k.upper(): v[0] for k, v in (a.tags or {}).items() if v}
            if all(have.get(k) == v for k, v in want.items()):
                continue
            a.tags.clear()
            for k, v in want.items():
                a.tags[k] = v
            a.save()
            n += 1
    return n


def install(mod, mod_name, clips, audio):
    mod = Path(mod)
    sdir = mod / "media/sound" / mod_name
    sdir.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.ogg"):
        if old.name not in audio:
            old.unlink()
    copied = 0
    for fname, src in audio.items():
        dst = sdir / fname
        if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime:
            shutil.copy2(src, dst)
            copied += 1
    script = mod / "media/scripts" / f"{mod_name}_sounds.txt"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(sound_script([(n, sound_file(n)) for c in clips for n in clip_sounds(c)], mod_name))
    lua = mod / "media/lua/shared" / mod_name / "SRS_Catalog.lua"
    lua.parent.mkdir(parents=True, exist_ok=True)
    lua.write_text(catalog_lua(clips))
    missing = [n for c in clips for n in clip_sounds(c) if not (sdir / sound_file(n)).exists()]
    tagged = tag_files(sdir, clips)
    print(f"provenance tags written to {tagged} audio file(s)")
    return copied, script, lua, missing


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mod", required=True, help="the mod's version folder, <path>/42")
    ap.add_argument("--mod-name", default="LastHopeRadio")
    ap.add_argument("--content", default=str(DEFAULT_CONTENT))
    ap.add_argument("--build", default=str(DEFAULT_BUILD))
    ap.add_argument("--allow-qc-flagged", action="store_true", help="include songs that failed QC (default: warn only)")
    a = ap.parse_args()
    import content as C
    content = C.load_content(a.content)
    if content.errors:
        print("\n".join("ERROR   " + e for e in content.errors))
        sys.exit("content has errors; run content.py validate")
    clips, audio, problems, flagged = collect(content, Path(a.build))
    for p in problems:
        print("note:", p)
    for f in flagged:
        print("QC flagged (included):", f)
    copied, script, lua, missing = install(a.mod, a.mod_name, clips, audio)
    n_song = sum(c["kind"] == "song" for c in clips)
    n_jin = sum(c["kind"] == "jingle" for c in clips)
    print(f"{n_song} songs + {n_jin} jingles + {len(clips) - n_song - n_jin} dj clips; copied {copied} audio file(s)")
    print("->", lua, "\n->", script)
    if missing:
        sys.exit(f"missing audio for: {missing}")


if __name__ == "__main__":
    main()
