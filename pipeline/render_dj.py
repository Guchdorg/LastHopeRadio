#!/usr/bin/env python3
"""Render DJ clips -> dj_fx -> OGG, with per-sentence subtitle timing.

usage: render_dj.py [content/dj/*.txt ...] [--content ROOT] [--build DIR] [--force] [--only ID ...]
                    [--engine breeze|kokoro] [--batch N] [--single] [--seed N]
Engines:
  breeze (default)  Breeze TTS 2 Voice Direction: reference voice content/voice/milo_ref.wav + a per-clip instruction
                    from content/voice/directions.json; whole clip in one generation (batched by instruction);
                    faster-whisper word timestamps give subtitle starts and an ASR QC score (re-render with seed+1
                    up to 2 times if the score < 0.85 or the duration is absurd).
  kokoro            Kokoro am_puck (speed 0.92), sentence by sentence (old path).
Output: build/dj/<id>/<id>.ogg + meta.json ({id, ms, lines: [{ms, text}], tags, engine, asr_score, seed, ...}).
Up-to-date clips (same text + settings + instruction) are skipped.
"""
import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from srs_common import (DEFAULT_BUILD, DEFAULT_CONTENT, FM, PIPELINE, PROJECT, TTS_PY, duration_ms,  # noqa: E402
                        ensure_main_venv, ffmpeg_encode, sentences, sha)
from srs_formats import DJ_OGG_ARGS  # noqa: E402

VOICE, SPEED, GAP_S = "am_puck", 0.92, 0.12
SETTINGS = {"voice": VOICE, "speed": SPEED, "gap_s": GAP_S, "enc": DJ_OGG_ARGS, "fade": 0.05, "v": 1}   # kokoro

BREEZE_PY = FM / "engines/breeze-tts/.venv/bin/python"
VOICE_DIR = PROJECT / "content" / "voice"
CFG, SEED, MAX_RETRIES, MIN_SCORE = 4.0, 42, 2, 0.85
WHISPER_MODEL = "medium.en"
NV = FM / "engines/ACE-Step-1.5/.venv/lib/python3.12/site-packages/nvidia"
EVENT_RE = re.compile(r"\(\s*[A-Za-z][A-Za-z ,'-]{1,30}\)")   # vocal events like (laugh), (clears throat)


def strip_events(t):
    return " ".join(EVENT_RE.sub(" ", t).split())


def norm_words(t):
    return [w for w in (re.sub(r"[^a-z0-9]", "", x) for x in strip_events(t).lower().replace("'", "").replace("\u2019", "").split()) if w]


def resolve_instruction(d, dirs):
    r = d.raw_tags
    for prefix, text in dirs.get("clip", {}).items():      # a whole multi-part piece, by the start of its clip ids
        if d.id.startswith(prefix):
            return text
    if r.get("arc"):
        hit = dirs.get("arc_step", {}).get(f"{r['arc']}:{r.get('step', '')}") or dirs.get("arc", {}).get(r["arc"])
        if hit:
            return hit
    days = d.tags().get("days", {})
    mx = days.get("max")
    if mx is not None and mx <= 2 and "intern" in dirs:
        return dirs["intern"]
    if mx is not None and mx <= 6 and "rookie" in dirs:
        return dirs["rookie"]
    return dirs["category"].get(d.category) or dirs["default"]


_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def int_words(n):
    if n < 20:
        return [_ONES[n]]
    if n < 100:
        return [_TENS[n // 10]] + (_ONES[n % 10:n % 10 + 1] if n % 10 else [])
    if n < 1000:
        return [_ONES[n // 100], "hundred"] + (int_words(n % 100) if n % 100 else [])
    if n < 10000:
        return [*int_words(n // 1000), "thousand"] + (int_words(n % 1000) if n % 1000 else [])
    return list(" ".join(_ONES[int(c)] for c in str(n)).split())


def spell_numbers(word):
    """'100.4' -> ['one','hundred','point','four']; non-numeric words pass through."""
    if not re.search(r"\d", word):
        return [word]
    out = []
    for tok in re.findall(r"\d+(?:\.\d+)?|[^\d.]+", word):
        if re.match(r"^\d", tok):
            a, _, b = tok.partition(".")
            out += int_words(int(a)) + (["point"] + [_ONES[int(c)] for c in b] if b else [])
        else:
            out.append(tok)
    return out


# ---- whisper alignment / QC ---------------------------------------------------------------------------------
_whisper = None


def transcribe(path):
    global _whisper
    import numpy as np
    from faster_whisper import WhisperModel
    if _whisper is None:
        try:
            _whisper = WhisperModel(WHISPER_MODEL, device="cuda", compute_type="float16")
            _whisper.transcribe(np.zeros(16000, np.float32))
        except Exception as e:
            print(f"whisper: GPU unavailable ({e.__class__.__name__}), using CPU", flush=True)
            _whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8", cpu_threads=16)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    segs, _ = _whisper.transcribe(np.frombuffer(raw, np.float32), word_timestamps=True, beam_size=5,
                                  condition_on_previous_text=False)
    return [{"word": x, "start": w.start, "end": w.end} for s in segs for w in s.words
            for x in spell_numbers(w.word.strip())]


def align(line_texts, hyp, dur_s):
    """Per-line start ms. Fuzzy word alignment of the line word sequence against whisper words; falls back to
    character share. Returns (starts_ms, method, asr_score)."""
    ref, owner = [], []
    for i, t in enumerate(line_texts):
        for w in norm_words(t):
            ref.append(w)
            owner.append(i)
    hw = [re.sub(r"[^a-z0-9]", "", h["word"].lower()) for h in hyp]
    keep = [i for i, w in enumerate(hw) if w]
    hw = [hw[i] for i in keep]
    hyp = [hyp[i] for i in keep]
    sm = difflib.SequenceMatcher(None, ref, hw, autojunk=False)
    ref_t = {}
    matched = 0
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            ref_t[blk.a + k] = hyp[blk.b + k]["start"]
            matched += 1
    score = matched / max(1, len(ref))
    starts = [None] * len(line_texts)
    for ri, t in sorted(ref_t.items()):
        if starts[owner[ri]] is None:
            starts[owner[ri]] = t
    ok = len(ref) > 0 and sum(s is not None for s in starts) >= max(1, 0.6 * len(starts)) and score >= 0.5
    if ok:
        # fill gaps by interpolating on word index between known neighbours
        first_w = {}
        for ri, o in enumerate(owner):
            first_w.setdefault(o, ri)
        known = [(first_w[i], starts[i]) for i in range(len(starts)) if starts[i] is not None and i in first_w]
        for i in range(len(starts)):
            if starts[i] is None and i in first_w:
                lo = max((k for k in known if k[0] < first_w[i]), key=lambda k: k[0], default=(0, 0.0))
                hi = min((k for k in known if k[0] > first_w[i]), key=lambda k: k[0], default=(len(ref), dur_s))
                fr = (first_w[i] - lo[0]) / max(1, hi[0] - lo[0])
                starts[i] = lo[1] + fr * (hi[1] - lo[1])
        ms, prev = [], -1
        for i, s in enumerate(starts):
            s = 0 if s is None else s
            m = max(0, round(s * 1000) - 60)
            m = max(m, prev + 10) if i else 0 if m < 300 else m
            ms.append(m)
            prev = m
        return ms, "whisper", score
    tot = sum(len(t) for t in line_texts) or 1
    ms, acc = [], 0
    for t in line_texts:
        ms.append(round(acc / tot * dur_s * 1000))
        acc += len(t)
    return ms, "chars", score


def duration_flags(n_words, dur_s, mnt):
    f = []
    if dur_s < n_words / 4.5 + 0.3:
        f.append("too_short")
    if dur_s > n_words / 1.3 + 6 or dur_s * 12.5 >= mnt - 3:
        f.append("runaway")
    return f


SLICE = 200   # clips per render_breeze pass (each pass loads the model once per retry round)


VOICES = {"milo": ("milo_ref.wav", "milo_ref.json", "directions.json"),
          "hal": ("hal_ref.wav", "hal_ref.json", "directions_hal.json")}


def clip_voice(d):
    return d.raw_tags.get("voice") or "milo"


def render_breeze(todo, out_root, a, b, voice="milo"):
    ref_wav = VOICE_DIR / VOICES[voice][0]
    ref_json = json.loads((VOICE_DIR / VOICES[voice][1]).read_text())
    ref_text = ref_json["ref_text"]
    tmp = Path(tempfile.mkdtemp(prefix="srs_dj_"))
    pending = {d.id: (d, lines, h, ins) for d, lines, h, ins in todo}
    best = {}          # id -> dict(score, wav, dur, hyp, flags, seed, round)
    stats = {"gen": [], "audio": 0.0, "asr_s": 0.0}
    for rnd in range(MAX_RETRIES + 1):
        if not pending:
            break
        seed = a.seed + rnd
        clips = [{"id": i, "text": d.text, "instruction": ins, "seed": seed,
                  "out": str(tmp / f"{i}_r{rnd}.wav")} for i, (d, _, _, ins) in pending.items()]
        job = {"ref_audio": str(ref_wav), "ref_text": ref_text, "cfg": CFG, "clips": clips}
        jp = tmp / f"job_r{rnd}.json"
        jp.write_text(json.dumps(job))
        cmd = [str(BREEZE_PY), str(PIPELINE / "_breeze_worker.py"), str(jp), "--batch", str(a.batch)]
        if a.single:
            cmd.append("--single")
        print(f"round {rnd}: seed {seed}, {len(clips)} clips", flush=True)
        t0 = time.time()
        res = {}
        env = dict(os.environ)
        env["LD_LIBRARY_PATH"] = env.get("LD_LIBRARY_PATH", "").replace(
            ":".join(str(NV / x / "lib") for x in ("cublas", "cudnn")) + ":", "")
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, env=env)
        seen_batches = set()
        for ln in proc.stdout:
            if ln.startswith("{"):
                j = json.loads(ln)
                if "id" in j:
                    res[j["id"]] = j
                    key = (j["gen_s"], j["batch"], j["seed"], j["max_new_tokens"])
                    stats["gen"].append((j["gen_s"] / j["batch"], j["dur_s"]))
                    print(f"  rendered {j['id']} {j['dur_s']}s (batch {j['batch']}, {j['gen_s']}s)", flush=True)
                else:
                    print("  worker:", ln.strip(), flush=True)
            else:
                print("  worker|", ln.rstrip(), flush=True)
        rc = proc.wait()
        if rc:
            print(f"Breeze worker exited {rc}; keeping finished clips", flush=True)
        stats["worker_wall"] = stats.get("worker_wall", 0) + time.time() - t0
        for i, j in res.items():
            d, lines, h, ins = pending[i]
            t1 = time.time()
            hyp = transcribe(j["out"])
            stats["asr_s"] += time.time() - t1
            texts = [t for t, _ in lines]
            _, _, score = align(texts, hyp, j["dur_s"])
            nw = len(norm_words(d.text))
            flags = duration_flags(nw, j["dur_s"], j["max_new_tokens"])
            rank = score - (0.5 if flags else 0)
            if i not in best or rank > best[i]["rank"]:
                best[i] = {"rank": rank, "score": score, "wav": j["out"], "dur": j["dur_s"], "hyp": hyp,
                           "flags": flags, "seed": seed, "retries": rnd}
            else:
                best[i]["retries"] = rnd
            print(f"  QC {i}: asr {score:.2f}{' ' + ','.join(flags) if flags else ''}", flush=True)
        # finalize passing clips (or all, on the last round / when the worker produced nothing)
        for i in list(pending):
            bi = best.get(i)
            if bi and ((bi["score"] >= MIN_SCORE and not bi["flags"]) or rnd == MAX_RETRIES):
                finalize(pending.pop(i), bi, out_root, b, a)
            elif not bi and rnd == MAX_RETRIES:
                print(f"FAILED {i}")
                pending.pop(i)
    ok = [(g / max(d, 0.01)) for g, d in stats["gen"]]
    gen_total = sum(g for g, _ in stats["gen"])
    print(f"GPU gen {gen_total:.0f}s for {sum(d for _, d in stats['gen']):.0f}s audio "
          f"({gen_total / max(1e-9, sum(d for _, d in stats['gen'])):.2f} s/s); worker wall {stats.get('worker_wall', 0):.0f}s; "
          f"whisper {stats['asr_s']:.0f}s", flush=True)


def finalize(item, bi, out_root, b, a):
    d, lines, h, ins = item
    sub = [(strip_events(t), e) for t, e in lines]
    sub = [(t, e) for t, e in sub if t]
    starts, method, _ = align([t for t, _ in sub], bi["hyp"], bi["dur"])
    x = b.fade(b.dj_fx(b.load(bi["wav"])), 0.05, 0.05)
    odir = out_root / d.id
    odir.mkdir(parents=True, exist_ok=True)
    ogg = odir / f"{d.id}.ogg"
    ffmpeg_encode(x, ogg, DJ_OGG_ARGS)
    meta = {"id": d.id, "hash": h, "ms": duration_ms(ogg), "file": ogg.name, "size": ogg.stat().st_size,
            "lines": [{"ms": s, "text": t} for s, (t, _) in zip(starts, sub)],
            "tags": d.tags(), "source": f"{d.path.name}:{d.line}", "engine": "breeze",
            "asr_score": round(bi["score"], 3), "seed": bi["seed"], "retries": bi["retries"],
            "instruction": ins, "align": method}
    if bi["flags"]:
        meta["qc_flags"] = bi["flags"]
    (odir / "meta.json").write_text(json.dumps(meta, indent=1))
    print(f"{d.id}: {meta['ms'] / 1000:.1f}s, {len(sub)} lines, asr {meta['asr_score']}, retries {bi['retries']}, "
          f"{method}, {meta['size'] // 1024} KB", flush=True)


def main():
    nv = ":".join(str(NV / x / "lib") for x in ("cublas", "cudnn"))
    if nv not in os.environ.get("LD_LIBRARY_PATH", ""):   # faster-whisper GPU needs these before the process starts
        os.environ["LD_LIBRARY_PATH"] = nv + ":" + os.environ.get("LD_LIBRARY_PATH", "")
        os.execv(sys.executable, [sys.executable, *sys.argv])
    ensure_main_venv()
    import content as C
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--content", default=str(DEFAULT_CONTENT))
    ap.add_argument("--build", default=str(DEFAULT_BUILD))
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--engine", choices=["breeze", "kokoro"], default="breeze")
    ap.add_argument("--batch", type=int, default=8, help="breeze: max clips per batched generation")
    ap.add_argument("--single", action="store_true", help="breeze: unbatched streaming runtime (speed comparison)")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--only", nargs="*", default=[], help="render only these clip ids")
    ap.add_argument("--dry-run", action="store_true", help="only print how many clips need rendering")
    a = ap.parse_args()
    files = [Path(f) for f in a.files] or sorted((Path(a.content) / "dj").glob("*.txt"))
    out_root = Path(a.build) / "dj"

    breeze = a.engine == "breeze"
    if breeze:
        dirs_v, bset_v = {}, {}
        for v, (wav, js, dj) in VOICES.items():
            dirs_v[v] = json.loads((VOICE_DIR / dj).read_text())
            rj = json.loads((VOICE_DIR / js).read_text())
            bset_v[v] = {"engine": "breeze", "ref_sha": sha((VOICE_DIR / wav).read_bytes()),
                         "ref_text": rj["ref_text"], "cfg": CFG, "seed": a.seed, "enc": DJ_OGG_ARGS, "fade": 0.05, "v": 2}
    rt_p = VOICE_DIR / "retakes.json"      # {clip_id: n}: flagged in the web player -> fresh take with seed + 1000*n
    retakes = json.loads(rt_p.read_text()) if rt_p.exists() else {}
    todo, skipped = [], 0
    for f in files:
        clips, errs = C.parse_dj_file(f)
        if errs:
            sys.exit("\n".join(errs))
        for d in clips:
            if a.only and d.id not in a.only:
                continue
            lines = sentences(d.text)
            ins = resolve_instruction(d, dirs_v[clip_voice(d)]) if breeze else None
            rt = int(retakes.get(d.id, 0)) if breeze else 0
            h = sha(d.text, {**bset_v[clip_voice(d)], "instruction": ins, **({"retake": rt} if rt else {})}) if breeze \
                else sha(d.text, SETTINGS)
            mp = out_root / d.id / "meta.json"
            if not a.force and mp.exists() and json.loads(mp.read_text()).get("hash") == h \
                    and (out_root / d.id / f"{d.id}.ogg").exists():
                skipped += 1
                continue
            todo.append((d, lines, h, ins) if breeze else (d, lines, h))
    print(f"{len(todo)} to render, {skipped} up to date")
    if not todo or a.dry_run:
        return

    sys.path.insert(0, str(FM / "radio"))
    import broadcast as b  # FourierMusic radio processing (imported, not copied)
    if breeze:
        import copy
        groups = {}
        for t in todo:
            groups.setdefault((clip_voice(t[0]), int(retakes.get(t[0].id, 0))), []).append(t)
        for voice, rt in sorted(groups):
            aa = copy.copy(a)
            aa.seed = a.seed + 1000 * rt
            items = sorted(groups[(voice, rt)], key=lambda t: (t[3] or "", t[0].id))   # same instruction together -> batches
            for i in range(0, len(items), SLICE):      # finish + save in slices so clips go live as we go
                print(f"slice {i // SLICE + 1}/{-(-len(items) // SLICE)}: {len(items[i:i + SLICE])} clips", flush=True)
                print(f"voice {voice}", flush=True)
                render_breeze(items[i:i + SLICE], out_root, aa, b, voice)
        return
    todo = [t[:3] for t in todo]
    tmp = Path(tempfile.mkdtemp(prefix="srs_dj_"))
    job = {"voice": VOICE, "speed": SPEED, "gap_s": GAP_S, "clips": [
        {"id": d.id, "out": str(tmp / f"{d.id}.wav"),
         "lines": [{"text": t, "ends_sentence": e} for t, e in lines]} for d, lines, _ in todo]}
    (tmp / "job.json").write_text(json.dumps(job))
    r = subprocess.run([str(TTS_PY), str(PIPELINE / "_kokoro_worker.py"), str(tmp / "job.json")],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit("Kokoro worker failed:\n" + r.stderr[-2000:])
    res = {}
    for ln in r.stdout.splitlines():
        if ln.startswith("{"):
            j = json.loads(ln)
            res[j["id"]] = j
    for d, lines, h in todo:
        j = res.get(d.id)
        if not j:
            print(f"FAILED {d.id}")
            continue
        x = b.fade(b.dj_fx(b.load(j["out"])), 0.05, 0.05)
        odir = out_root / d.id
        odir.mkdir(parents=True, exist_ok=True)
        ogg = odir / f"{d.id}.ogg"
        ffmpeg_encode(x, ogg, DJ_OGG_ARGS)
        meta = {"id": d.id, "hash": h, "ms": duration_ms(ogg), "file": ogg.name, "size": ogg.stat().st_size,
                "lines": [{"ms": s, "text": t} for s, (t, _) in zip(j["starts_ms"], lines)],
                "tags": d.tags(), "source": f"{d.path.name}:{d.line}", "engine": "kokoro"}
        (odir / "meta.json").write_text(json.dumps(meta, indent=1))
        print(f"{d.id}: {meta['ms'] / 1000:.1f}s, {len(lines)} lines, {meta['size'] // 1024} KB")


if __name__ == "__main__":
    main()
