#!/usr/bin/env python3
"""Render songs: ACE-Step -> 16-sine "B" (sines.py -k 16 --lowpass 3500) -> radio fx -> OGG q5 22050 mono,
plus Whisper lyric timing (transcribed from the ORIGINAL ACE render) and QC flags.

usage: render_song.py song.fms [song2.fms ...] [--content ROOT] [--build DIR] [--force] [--seed N]
                      [--from-render file.flac]   (one song only: skip ACE, use this lossless render)
Jingles (content/jingles/j###_slug.fms) are rendered the same way (ACE -> 16-sine -> fx -> final.flac) into
build/jingles/<id>/ but with no lyric alignment and no duration QC: ACE renders at least 10 s, so the result is trimmed
to the form length with a short fade-out, and the subtitle is one line at 300 ms. `--jingles` renders every jingle.
With no files, renders every content/songs/*.fms under --content. Output: build/songs/<id>/{<id>.ogg, render.flac,
words.json, meta.json}. Songs whose .fms + settings are unchanged are skipped (ACE is only re-run when the ACE prompt,
seed or --force changes).
"""
import argparse
import difflib
import json
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from srs_common import (ACE_PY, DEFAULT_BUILD, DEFAULT_CONTENT, FM, FM_PY, PIPELINE, SR, duration_ms,  # noqa: E402
                        ensure_main_venv, ffmpeg_encode, sha)
from srs_formats import SONG_OGG_ARGS  # noqa: E402
sys.path.insert(0, str(FM))   # ace_render (FourierMusic)

SINE_K, SINE_LOWPASS = 16, 3500
WHISPER_MODEL = "medium.en"
LINE_THRESHOLD = 0.5            # below this word-match fraction a lyric line's time is estimated, not taken from Whisper
LINE_MIN_MS = 1100              # less room than this per missing line: it was not sung
QC_LYRIC_MIN, QC_DUR = 0.75, (120, 240)
QC_SILENCE_S, QC_SILENCE_DB = 6.0, -50.0
SETTINGS = {"k": SINE_K, "lowpass": SINE_LOWPASS, "enc": SONG_OGG_ARGS, "fx": "music_fx+fade(1.5,4.0)",
            "whisper": WHISPER_MODEL, "line_threshold": LINE_THRESHOLD, "v": 1}
JINGLE_FX = "trim+fade(0.03,0.6)"
JINGLE_SUBTITLE_MS = 300
ACE_MODEL, ACE_LM = "acestep-v15-turbo", "acestep-5Hz-lm-1.7B"


# ---- lyric alignment ---------------------------------------------------------------------------------------
def tok(s):
    """Same word rule as FourierMusic tools/lyric_score.py (plus hyphens become spaces)."""
    return re.findall(r"[a-z']+", s.lower().replace("-", " "))


def lyric_recovery(ref, hyp):
    """Fraction of lyric words Whisper recovered, in order. Identical metric to tools/lyric_score.py
    (that file is a script, so the few lines are repeated here)."""
    sm = difflib.SequenceMatcher(None, ref, hyp, autojunk=False)
    return sum(b.size for b in sm.get_matching_blocks()) / max(1, len(ref))


def _same(a, b, cache={}):
    if a == b:
        return True
    if len(a) < 4 or len(b) < 4:
        return False
    k = (a, b)
    if k not in cache:
        cache[k] = difflib.SequenceMatcher(None, a, b).ratio() >= 0.8
    return cache[k]


def lcs_pairs(ref, hyp):
    """Fuzzy longest-common-subsequence alignment -> list of (ref_idx, hyp_idx)."""
    n, m = len(ref), len(hyp)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            dp[i][j] = dp[i + 1][j + 1] + 1 if _same(ref[i], hyp[j]) else max(dp[i + 1][j], dp[i][j + 1])
    pairs, i, j = [], 0, 0
    while i < n and j < m:
        if _same(ref[i], hyp[j]) and dp[i][j] == dp[i + 1][j + 1] + 1:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            i += 1
        else:
            j += 1
    return pairs


def estimate_lines(n, known, sections, total_ms):
    """known {line index: ms}: times of the lines Whisper heard. -> {index: ms} for the others, from their neighbours.
    A line is left out only where there is no time to sing it (the singer skipped it). Measured on 347 songs by hiding
    known lines: one missing line lands within 2 s 95 % of the time, four in a row 75 %."""
    if not known:
        return {}
    ks, out = sorted(known), {}
    near = [known[b] - known[a] for a, b in zip(ks, ks[1:]) if b == a + 1 and sections[a] == sections[b]]
    step = min(8000, max(1500, statistics.median(near))) if near else 4000
    for i in range(ks[0]):
        out[i] = known[ks[0]] - step * (ks[0] - i)
    for i in range(ks[-1] + 1, n):
        out[i] = known[ks[-1]] + step * (i - ks[-1])
    for a, b in zip(ks, ks[1:]):
        even = (known[b] - known[a]) / (b - a)
        if b == a + 1 or even < LINE_MIN_MS:
            continue
        for i in range(a + 1, b):
            if even <= 1.35 * step or sections[a] == sections[b]:
                out[i] = known[a] + even * (i - a)
            elif sections[i] == sections[a]:     # an instrumental break sits at a section change, not inside a verse
                out[i] = known[a] + step * (i - a)
            else:
                out[i] = known[b] - step * (b - i)
    return {i: round(ms) for i, ms in out.items() if 0 <= ms <= total_ms - 1500}


def align_lines(lines, words, threshold=LINE_THRESHOLD, sections=None, total_ms=None):
    """lines: lyric lines in singing order. words: Whisper [{word,start,end}].
    -> (kept [{ms,text,score}], dropped [{text,score}]). With sections and total_ms, lines Whisper missed are kept at an
    estimated time ("est": True) instead of being dropped."""
    ref, spans = [], []
    for ln in lines:
        t = tok(ln)
        spans.append((len(ref), len(ref) + len(t)))
        ref += t
    hyp = [w for w in (tok(x["word"]) for x in words)]
    hyp_words = [(h[0] if h else "", x) for h, x in zip(hyp, words)]   # one token per Whisper word (first)
    by_ref = dict(lcs_pairs(ref, [h for h, _ in hyp_words]))
    known, scores, prev = {}, [], -1
    for n, (a, b) in enumerate(spans):
        hits = [(i, by_ref[i]) for i in range(a, b) if i in by_ref]
        scores.append(round(len(hits) / max(1, b - a), 2))
        if not hits or len(hits) / max(1, b - a) < threshold:
            continue
        i0, j0 = hits[0]
        start = hyp_words[j0][1]["start"] - min(1.5, (i0 - a) * 0.3)
        known[n] = prev = max(0, round(start * 1000), prev + 10)
    est = estimate_lines(len(lines), known, sections, total_ms) if sections is not None else {}
    kept, dropped = [], []
    for n, ln in enumerate(lines):
        if n in known:
            kept.append({"ms": known[n], "text": ln, "score": scores[n]})
        elif n in est:
            kept.append({"ms": est[n], "text": ln, "score": scores[n], "est": True})
        else:
            dropped.append({"text": ln, "score": scores[n]})
    return kept, dropped


# ---- audio helpers -----------------------------------------------------------------------------------------
_whisper = None


def transcribe(path, model=WHISPER_MODEL):
    global _whisper
    import numpy as np
    from faster_whisper import WhisperModel
    if _whisper is None:
        try:   # GPU is ~10x faster; needs cuBLAS/cuDNN on LD_LIBRARY_PATH (render_batch.py sets it from the ACE venv)
            _whisper = WhisperModel(model, device="cuda", compute_type="float16")
            np.zeros(1)   # noqa
            _whisper.transcribe(np.zeros(16000, np.float32))  # force CUDA libs to load now, not mid-song
        except Exception as e:
            print(f"whisper: GPU unavailable ({e.__class__.__name__}), using CPU", flush=True)
            _whisper = WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=16)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    segs, _ = _whisper.transcribe(np.frombuffer(raw, np.float32), word_timestamps=True, beam_size=5,
                                  condition_on_previous_text=False)
    return [{"word": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3)} for s in segs for w in s.words]


def longest_silence_s(x, head_s=1.5, tail_s=4.0, win_s=0.25, db=QC_SILENCE_DB):
    """Longest quiet run (seconds) outside the faded head/tail."""
    import numpy as np
    w = int(win_s * SR)
    n = len(x) // w
    if n < 2:
        return 0.0
    rms = np.sqrt(np.mean(x[:n * w].reshape(n, w) ** 2, axis=1))
    quiet = 20 * np.log10(rms + 1e-9) < db
    lo, hi = int(head_s / win_s), n - int(tail_s / win_s)
    best = run = 0
    for q in quiet[lo:max(lo, hi)]:
        run = run + 1 if q else 0
        best = max(best, run)
    return best * win_s


def is_jingle(path):
    return re.match(r"^j\d{3}_", Path(path).stem) is not None


def sine_and_fx(render, tmp_wav, trim_s=None):
    sys.path.insert(0, str(FM / "radio"))
    import broadcast as b
    subprocess.run([str(FM_PY), str(FM / "sines.py"), str(render), str(tmp_wav), "-k", str(SINE_K),
                    "--lowpass", str(SINE_LOWPASS)], check=True, capture_output=True)
    x = b.music_fx(b.load(tmp_wav))
    if trim_s is not None:   # jingle: cut to the form length, short fade-out
        x = b.fade(x[:int(trim_s * SR)], 0.03, 0.6)
    else:
        x = b.fade(x, 1.5, 4.0)
    return x


# ---- per-song pipeline -------------------------------------------------------------------------------------
def process(song_path, out_dir, render, ace_info, force):
    import ace_render
    import content as C
    text = Path(song_path).read_text()
    head, sections = ace_render.parse(text)
    song = C.Song(song_path, head, sections)
    sid = song.id or Path(song_path).stem
    lines = song.lyric_lines()
    t0 = time.time()
    words = []
    rec = None
    if lines:
        words = transcribe(render)
        (out_dir / "words.json").write_text(json.dumps(words))
        hyp = [t for w in words for t in tok(w["word"])]
        ref = [t for ln in lines for t in tok(ln)]
        rec = round(lyric_recovery(ref, hyp), 3)
    tmp = out_dir / "sine.wav"
    x = sine_and_fx(render, tmp)
    tmp.unlink(missing_ok=True)
    # keep the processed lossless audio (24-bit FLAC, mono 22050); build_catalog.py cuts the in-game segments from it
    # and encodes each segment to OGG exactly once. No whole-song OGG is produced any more.
    final = out_dir / "final.flac"
    ffmpeg_encode(x, final, ["-ar", str(SR), "-ac", "1", "-c:a", "flac", "-sample_fmt", "s32",
                             "-bits_per_raw_sample", "24"])
    dur = round(len(x) * 1000 / SR)
    sil = longest_silence_s(x)
    kept, dropped = align_lines(lines, words, sections=song.lyric_sections(), total_ms=dur) if lines else ([], [])
    flags = []
    if lines and rec < QC_LYRIC_MIN:
        flags.append(f"lyric score {rec:.2f} < {QC_LYRIC_MIN}")
    if not QC_DUR[0] <= dur / 1000 <= QC_DUR[1]:
        flags.append(f"duration {dur / 1000:.0f}s outside {QC_DUR[0]}-{QC_DUR[1]}s")
    if sil > QC_SILENCE_S:
        flags.append(f"long silence {sil:.1f}s")
    return {"id": sid, "title": song.title, "ms": dur, "duration_ms": dur, "file": final.name,
            "size": final.stat().st_size,
            "lines": kept, "dropped_lines": dropped, "lyric_lines_total": len(lines), "lyric_score": rec,
            "qc": {"ok": not flags, "flags": flags, "longest_silence_s": round(sil, 1)},
            "render": str(render), "seed": ace_info.get("seed"), "process_s": round(time.time() - t0, 1)}


PICK_FX = "pick:music_fx+fade(0.05,0.6),no-sines"


def picked(path, head=None):
    """`pick: <file in content/jingle_sources> <start>-<end>` -> (source path, start s, end s), else None."""
    if not is_jingle(path):
        return None
    m = re.search(r"^pick:\s*(\S+)\s+([\d.]+)-([\d.]+)(\s+raw)?\s*$", Path(path).read_text(), re.M)
    if not m:
        return None
    return (Path(path).parent.parent / "jingle_sources" / m[1], float(m[2]), float(m[3]), bool(m[4]))


def process_jingle(song_path, out_dir, render, ace_info, force):
    """ACE render -> 16-sine -> fx -> trim to the form length -> final.flac. No Whisper, no duration QC."""
    import ace_render
    import content as C
    text = Path(song_path).read_text()
    head, sections = ace_render.parse(text)
    j = C.Jingle(song_path, head, sections)
    jid = j.id or Path(song_path).stem
    target = ace_render.song_prompt(text)[3]
    t0 = time.time()
    pk = picked(song_path)
    if pk:            # long render, cut around the sung tagline (picked by ear); no sine pass, keeps the words clear
        sys.path.insert(0, str(FM / "radio"))
        import broadcast as b
        src = b.load(str(pk[0]))
        cut = src[int(pk[1] * SR):int(pk[2] * SR)]
        x = cut if pk[3] else b.fade(b.music_fx(cut), 0.05, 0.6)    # raw: a finished edit, no extra fx
        target = pk[2] - pk[1]
    else:
        tmp = out_dir / "sine.wav"
        x = sine_and_fx(render, tmp, trim_s=target)
        tmp.unlink(missing_ok=True)
    final = out_dir / "final.flac"
    ffmpeg_encode(x, final, ["-ar", str(SR), "-ac", "1", "-c:a", "flac", "-sample_fmt", "s32",
                             "-bits_per_raw_sample", "24"])
    dur = round(len(x) * 1000 / SR)
    flags = [f"render is only {dur / 1000:.1f}s, form wants {target:.1f}s"] if dur < target * 1000 - 300 else []
    return {"id": jid, "title": j.title, "ms": dur, "duration_ms": dur, "file": final.name, "size": final.stat().st_size,
            "lines": [{"ms": JINGLE_SUBTITLE_MS, "text": j.subtitle()}], "dropped_lines": [],
            "lyric_lines_total": len(j.lyric_lines()), "lyric_score": None,
            "qc": {"ok": not flags, "flags": flags, "longest_silence_s": 0.0},
            "render": str(render), "seed": ace_info.get("seed"), "process_s": round(time.time() - t0, 1)}


def main():
    ensure_main_venv()
    ap = argparse.ArgumentParser()
    ap.add_argument("songs", nargs="*")
    ap.add_argument("--content", default=str(DEFAULT_CONTENT))
    ap.add_argument("--build", default=str(DEFAULT_BUILD))
    ap.add_argument("--jingles", action="store_true", help="render every content/jingles/*.fms (plus any files given)")
    ap.add_argument("--force", action="store_true", help="re-render even if up to date (re-runs ACE)")
    ap.add_argument("--seed", type=int, help="override the .fms seed (re-roll)")
    ap.add_argument("--from-render", help="use this lossless render instead of running ACE-Step (one song only)")
    a = ap.parse_args()
    import ace_render
    import content as C
    paths = [Path(p) for p in a.songs]
    if a.jingles:
        paths += sorted((Path(a.content) / "jingles").glob("*.fms"))
    elif not paths:
        paths = sorted((Path(a.content) / "songs").glob("*.fms"))
    if a.from_render and len(paths) != 1:
        sys.exit("--from-render needs exactly one song")
    def out_root_for(p):
        return Path(a.build) / ("jingles" if is_jingle(p) else "songs")

    plan = []   # (path, id, out_dir, ace_hash, full_hash, render_path)
    for p in paths:
        text = p.read_text()
        head, _ = ace_render.parse(text)
        sid = head.get("id") or p.stem
        caption, lyrics, bpm, secs, seed = ace_render.song_prompt(text)
        if a.seed is not None:
            seed = a.seed
        if is_jingle(p):
            secs = max(10, round(secs))   # the worker's minimum
        ace_hash = sha(caption, lyrics, bpm, secs, seed, ACE_MODEL, ACE_LM)
        jx = (JINGLE_FX,) if is_jingle(p) else ()   # keeps existing song hashes unchanged
        if a.from_render:
            rp = Path(a.from_render)
            st = rp.stat()
            full = sha(text, SETTINGS, *jx, str(rp.resolve()), st.st_size, st.st_mtime_ns, a.seed)
        else:
            full = sha(text, SETTINGS, *jx, a.seed)
        pick = picked(p, head)
        if pick:      # a hand-picked take (content/jingle_sources): no ACE, the hash follows the source file
            st = pick[0].stat()
            full = sha(text, PICK_FX, str(pick[0]), st.st_size, st.st_mtime_ns)
        d = out_root_for(p) / sid
        mp = d / "meta.json"
        if not a.force and mp.exists() and json.loads(mp.read_text()).get("hash") == full and (d / "final.flac").exists():
            print(f"{sid}: up to date")
            continue
        plan.append((p, sid, d, ace_hash, full, seed))

    # 1. ACE-Step for songs without a usable lossless render (models load once for the whole batch)
    need = []
    for p, sid, d, ah, full, seed in plan:
        d.mkdir(parents=True, exist_ok=True)
        old = json.loads((d / "meta.json").read_text()) if (d / "meta.json").exists() else {}
        have = (d / "render.flac").exists() and old.get("ace_hash") == ah
        if not a.from_render and not picked(p) and (a.force or not have):
            need.append({"id": sid, "fms": str(p.resolve()), "out": str(d / "render.flac"), "seed": a.seed})
    if need:
        spec = Path(a.build) / "ace_jobs.json"
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text(json.dumps({"model": ACE_MODEL, "lm": ACE_LM, "jobs": need}))
        print(f"ACE-Step: rendering {len(need)} song(s) ...")
        r = subprocess.run([str(ACE_PY), str(PIPELINE / "_ace_worker.py"), str(spec)], stdout=subprocess.PIPE, text=True)
        done = {j["id"]: j for j in (json.loads(l) for l in r.stdout.splitlines() if l.startswith("{"))}
        bad = [n["id"] for n in need if not done.get(n["id"], {}).get("ok")]
        if bad:
            print("ACE FAILED for:", ", ".join(bad))
        plan = [t for t in plan if t[1] not in bad]

    # 2. sines + fx + encode + lyric timing
    flagged = 0
    for p, sid, d, ah, full, seed in plan:
        render = Path(a.from_render) if a.from_render else (picked(p) or [d / "render.flac"])[0]
        meta = (process_jingle if is_jingle(p) else process)(p, d, render, {"seed": seed}, a.force)
        meta.update({"hash": full, "ace_hash": ah, "settings": SETTINGS})
        (d / "meta.json").write_text(json.dumps(meta, indent=1))
        flagged += not meta["qc"]["ok"]
        print(f"{sid}: {meta['ms'] / 1000:.1f}s  final.flac {meta['size'] // 1024} KB  lyrics {meta['lyric_score']}  "
              f"lines {len(meta['lines'])}/{meta['lyric_lines_total']} (dropped {len(meta['dropped_lines'])})  "
              f"QC {'ok' if meta['qc']['ok'] else 'FLAGGED ' + '; '.join(meta['qc']['flags'])}")
    if flagged:
        print(f"{flagged} song(s) flagged by QC")


if __name__ == "__main__":
    main()
