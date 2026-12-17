#!/usr/bin/env python3
"""Rebuild the SurvivorRadioSpike mod audio, sound script and Lua catalog.

Usage: python3 build_spike.py
Reads ../spike_audio (never modified). Writes into
Contents/mods/SurvivorRadioSpike/42/media/{sound/SurvivorRadioSpike,scripts,lua/shared/SurvivorRadioSpike}.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "pipeline"))
from srs_formats import FALLBACK, SINE_FORMATS, SONG_FORMATS  # noqa: E402
SRC = HERE.parent / "spike_audio"
MOD = HERE / "Contents/mods/SurvivorRadioSpike/42"
SOUND_DIR = MOD / "media/sound/SurvivorRadioSpike"
SCRIPT_FILE = MOD / "media/scripts/SurvivorRadioSpike_sounds.txt"
CATALOG_FILE = MOD / "media/lua/shared/SurvivorRadioSpike/SRS_Catalog.lua"

FM = Path(os.environ.get("FOURIER_MUSIC", Path.home() / "ai" / "FourierMusic"))
DJ_SCRIPT = FM / "radio/dj/demo_script.txt"
SONG_DIR = FM / "songs/genres"
DJ_SEGMENTS = ["signon", "intro_iron_road", "tip_helicopter", "signoff_night"]
SONGS = ["satellite_summer", "iron_road", "brick_by_brick"]
MAX_LINE = 60
NOTE = "[img=music] %s [img=music]"

SEG_SECONDS = 20
STRESS_COUNT = 20
PLAYLIST = [
    "dj_signon", "song_satellite_summer", "dj_intro_iron_road", "song_iron_road",
    "dj_tip_helicopter", "song_brick_by_brick", "dj_signoff_night",
]
SEGMENTED = {"song_iron_road"}

# fmt -> file suffix
SUFFIX = {"ogg": ".ogg", "mp3": ".lo.mp3", "opus": ".opus.ogg"}
ENC = {
    "ogg": ["-c:a", "libvorbis", "-q:a", "4"],
    "mp3": ["-ar", "11025", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "16k"],
    "opus": ["-c:a", "libopus", "-b:a", "48k"],
}


def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def encode_song_fmt(wav, out_base, fmt):
    """Song-only formats (mp3lo + the 16-sine ones), see pipeline/srs_formats.py."""
    suf, args = SONG_FORMATS[fmt]
    ff("-i", str(wav), *args, str(SOUND_DIR / (out_base + suf)))


def song_fmt_source(song_wav, sine_wav, fmt):
    return sine_wav if fmt in SINE_FORMATS else song_wav


def encode(wav, out_base, fmt, extra=()):
    ff("-i", str(wav), *extra, *ENC[fmt], str(SOUND_DIR / (out_base + SUFFIX[fmt])))


def wrap(text, width=MAX_LINE):
    """Split text into pieces <= width chars, preferring comma/word boundaries."""
    out = []
    text = text.strip()
    while len(text) > width:
        cut = text.rfind(", ", 0, width)
        if cut < width // 2:
            cut = text.rfind(" ", 0, width + 1)
        else:
            cut += 1
        out.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        out.append(text)
    return out


def dj_lines(text, dur_ms):
    sentences = [x for x in re.split(r"(?<=[.!?])\s+", text.strip()) if x]
    pieces = []
    for sen in sentences:
        pieces.extend(wrap(sen))
    merged = []
    for pc in pieces:
        if merged and len(merged[-1]) + 1 + len(pc) <= MAX_LINE:
            merged[-1] += " " + pc
        else:
            merged.append(pc)
    total = sum(len(m) for m in merged)
    res, acc = [], 0
    for m in merged:
        res.append({"ms": round(acc * dur_ms / total), "text": m})
        acc += len(m)
    return res


def load_dj():
    segs, name = {}, None
    for raw in DJ_SCRIPT.read_text().splitlines():
        if raw.startswith("@"):
            name = raw[1:].strip()
            segs[name] = ""
        elif name and raw.strip() and not raw.startswith("#"):
            segs[name] += raw.strip() + " "
    return segs


def song_lines(song, dur_ms):
    title, sections, form = None, {}, []
    cur = None
    for raw in (SONG_DIR / (song + ".fms")).read_text().splitlines():
        raw = raw.strip()
        if raw.startswith("title:"):
            title = raw.split(":", 1)[1].strip()
        elif raw.startswith("form:"):
            form = raw.split(":", 1)[1].split()
        elif raw.startswith("[section"):
            cur = raw[8:].strip(" ]").split("<")[0].strip()
            sections[cur] = []
        elif raw.startswith("lyrics:") and cur:
            sections[cur].append(raw.split(":", 1)[1].strip())
    lyric = []
    for sec in form:
        for ln in sections.get(sec, []):
            lyric.extend(wrap(ln))
    res = [{"ms": 500, "text": title}]
    n = len(lyric)
    for i, ln in enumerate(lyric):
        res.append({"ms": round(dur_ms * (0.08 + 0.77 * i / n)), "text": ln})
    return res


def lua_lines(lines):
    def esc(t):
        return t.replace("\\", "\\\\").replace('"', '\\"')
    return "{" + ", ".join('{ms=%d, text="%s"}' % (l["ms"], esc(l["text"])) for l in lines) + "}"


def build_subtitles(cat_clips, seg_ids):
    """Return clip id -> lines (display text, tags included). Raw lines are checked <= MAX_LINE."""
    sub = {}
    dj = load_dj()
    for name in DJ_SEGMENTS:
        cid = "dj_" + name
        raw = dj_lines(dj[name], cat_clips[cid][1])
        assert all(len(l["text"]) <= MAX_LINE for l in raw), cid
        sub[cid] = raw
    for song in SONGS:
        cid = "song_" + song
        raw = song_lines(song, cat_clips[cid][1])
        assert all(len(l["text"]) <= MAX_LINE for l in raw), cid
        full = [{"ms": l["ms"], "text": NOTE % l["text"]} for l in raw]
        sub[cid] = full
        if cid == "song_iron_road":
            seg_start = 0
            for sid in seg_ids:
                dur = cat_clips[sid][1]
                sub[sid] = [{"ms": l["ms"] - seg_start, "text": l["text"]}
                            for l in full if seg_start <= l["ms"] < seg_start + dur]
                seg_start += dur
    return sub


def main():
    manifest = json.loads((SRC / "manifest.json").read_text())
    clips = {c["name"]: c for c in manifest["clips"]}
    if SOUND_DIR.exists():
        shutil.rmtree(SOUND_DIR)
    SOUND_DIR.mkdir(parents=True)
    SCRIPT_FILE.parent.mkdir(parents=True, exist_ok=True)
    CATALOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    sounds = []   # (clip_id, fmt, filename, loop)
    cat_clips = {}  # id -> (kind, ms)
    items = {}      # item id -> (kind, ms, [segment ids])

    # 1. straight copies of all non-bed clips (all three formats)
    for name, c in clips.items():
        if name == "bed_static":
            continue
        for fmt, suf in SUFFIX.items():
            shutil.copy(SRC / (name + suf), SOUND_DIR / (name + suf))
            if not (name in SEGMENTED):
                sounds.append((name, fmt, name + suf, False))
        cat_clips[name] = (c["kind"], c["duration_ms"])
        items[name] = (c["kind"], c["duration_ms"], [])

    # 1b. song-only formats from the full-length songs (the segmented song is cut in step 3)
    for song in SONGS:
        cid = "song_" + song
        if cid in SEGMENTED:
            continue
        for fmt, (suf, _) in SONG_FORMATS.items():
            encode_song_fmt(song_fmt_source(SRC / (cid + ".wav"), SRC / "sines" / (cid + ".wav"), fmt), cid, fmt)
            sounds.append((cid, fmt, cid + suf, False))

    # 2. loud static bed, +20 dB, from the wav, all three formats
    bed = clips["bed_static"]
    for fmt in SUFFIX:
        encode(SRC / "bed_static.wav", "bed_static", fmt, ["-af", "volume=20dB"])
        sounds.append(("bed_static", fmt, "bed_static" + SUFFIX[fmt], True))
    cat_clips["bed_static"] = ("bed", bed["duration_ms"])

    # 3. sample-accurate 20 s segments of song_iron_road: normal wav for ogg/mp3/opus/mp3lo, sine wav for s16*
    def read_wav(path):
        with wave.open(str(path)) as w:
            return w.getparams(), w.readframes(w.getnframes())

    params, frames = read_wav(SRC / "song_iron_road.wav")
    sparams, sframes = read_wav(SRC / "sines/song_iron_road.wav")
    assert (params.nframes, params.framerate) == (sparams.nframes, sparams.framerate), "sine/normal length mismatch"
    rate = params.framerate
    fsize = params.nchannels * params.sampwidth
    seg_frames = SEG_SECONDS * rate
    seg_ids = []
    tmp = Path(tempfile.mkdtemp(prefix="srs_seg_"))
    total_ms = 0
    for i, start in enumerate(range(0, params.nframes, seg_frames)):
        n = min(seg_frames, params.nframes - start)
        sid = "song_iron_road_s%02d" % i
        paths = {}
        for tag, prm, data in (("n", params, frames), ("s", sparams, sframes)):
            paths[tag] = tmp / ("%s_%s.wav" % (sid, tag))
            with wave.open(str(paths[tag]), "wb") as o:
                o.setparams(prm)
                o.writeframes(data[start * fsize:(start + n) * fsize])
        ms = round(n * 1000 / rate)
        total_ms += ms
        for fmt in SUFFIX:
            encode(paths["n"], sid, fmt)
            sounds.append((sid, fmt, sid + SUFFIX[fmt], False))
        for fmt, (suf, _) in SONG_FORMATS.items():
            encode_song_fmt(paths["s" if fmt in SINE_FORMATS else "n"], sid, fmt)
            sounds.append((sid, fmt, sid + suf, False))
        cat_clips[sid] = ("song_seg", ms)
        seg_ids.append(sid)
    shutil.rmtree(tmp)
    k, ms, _ = items["song_iron_road"]
    items["song_iron_road"] = (k, ms, seg_ids)
    print("segments: %d, total %d ms (manifest %d ms)" % (len(seg_ids), total_ms, ms))

    # 4. memory stress set
    stress_ids = []
    for i in range(STRESS_COUNT):
        sid = "stress_%02d" % i
        shutil.copy(SRC / "song_satellite_summer.ogg", SOUND_DIR / (sid + ".ogg"))
        sounds.append((sid, "ogg", sid + ".ogg", False))
        stress_ids.append(sid)

    # 5. sound script
    lines = ["module Base", "{"]
    for clip, fmt, fname, loop in sounds:
        lines += [
            "    sound SRS_%s_%s" % (clip, fmt),
            "    {",
            "        category = Object,",
            "        is3D = true,",
        ]
        if loop:
            lines.append("        loop = true,")
        lines += [
            "        clip",
            "        {",
            "            file = media/sound/SurvivorRadioSpike/%s," % fname,
            "            distanceMax = 25,",
            "            volume = 0.35,",
            "        }",
            "    }",
        ]
    lines.append("}")
    SCRIPT_FILE.write_text("\n".join(lines) + "\n")

    # 5b. timed subtitle lines
    subs = build_subtitles(cat_clips, seg_ids)

    # 6. Lua catalog
    out = ["-- GENERATED by spike/build_spike.py. Do not edit.", "SRS_Catalog = {}", ""]
    out.append("SRS_Catalog.clips = {")
    for cid, (kind, ms) in cat_clips.items():
        extra = (", lines=" + lua_lines(subs[cid])) if cid in subs else ""
        out.append('    ["%s"] = {kind="%s", ms=%d%s},' % (cid, kind, ms, extra))
    out.append("}\n")
    out.append("SRS_Catalog.items = {")
    for iid, (kind, ms, segs) in items.items():
        segl = ", ".join('"%s"' % s for s in segs)
        out.append('    ["%s"] = {kind="%s", ms=%d, segments={%s}},' % (iid, kind, ms, segl))
    out.append("}\n")
    out.append("SRS_Catalog.playlist = {%s}\n" % ", ".join('"%s"' % p for p in PLAYLIST))
    out.append("SRS_Catalog.stress = {%s}\n" % ", ".join('"%s"' % s for s in stress_ids))
    # song-only formats: clips that are not songs (DJ, bed) play this format instead
    out.append("SRS_Catalog.songKinds = {song=true, song_seg=true}")
    out.append("SRS_Catalog.fallback = {%s}\n" % ", ".join('%s="%s"' % kv for kv in FALLBACK.items()))
    out.append('SRS_Catalog.bed = "bed_static"')
    CATALOG_FILE.write_text("\n".join(out) + "\n")

    # 7. verify
    missing = []
    for line in SCRIPT_FILE.read_text().splitlines():
        line = line.strip()
        if line.startswith("file ="):
            rel = line.split("=", 1)[1].strip().rstrip(",")
            if not (MOD / rel).exists():
                missing.append(rel)
    print("sounds defined: %d, missing files: %d" % (len(sounds), len(missing)))
    for m in missing:
        print("MISSING", m)
    sys.exit(1 if missing else 0)


if __name__ == "__main__":
    main()
