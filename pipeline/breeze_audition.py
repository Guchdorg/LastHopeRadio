#!/usr/bin/env python3
"""Breeze TTS 2 voice auditions for Milo. Run with the Breeze venv python:

  engines/breeze-tts/.venv/bin/python pipeline/breeze_audition.py design
  engines/breeze-tts/.venv/bin/python pipeline/breeze_audition.py direction --refs d1_warm_nerd d2_anxious_earnest d3_cozy_lowkey
  ... direction --refs d3_cozy_lowkey --ref-seed 42 [--only tip_w_35]

Loads the model once, renders wavs, then post-processes `_radio.ogg` (broadcast.dj_fx + fade, DJ_OGG_ARGS)
with the FourierMusic venv python (subcommand `radio`, internal), and updates build/voice_test/manifest.json.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
VT = HERE.parent / "build" / "voice_test"
FM = Path(os.environ.get("FOURIER_MUSIC", Path.home() / "ai" / "FourierMusic"))
BREEZE = FM / "engines" / "breeze-tts"
FM_PY = FM / ".venv/bin/python"
CFG = 4.0


def load_model():
    sys.path.insert(0, str(BREEZE))
    from breeze_infer.runtime import load_runtime, resolve_device, update_generation_config_for_breeze
    from models.fast_streaming import FastBreezeStreamingRuntime, FastStreamingConfig
    tok, model, at = load_runtime(BREEZE / "breeze-tts-2", device=resolve_device(), attn_implementation="eager")
    update_generation_config_for_breeze(model)
    cfg = FastStreamingConfig(max_new_tokens=1500, max_seq_len=2048, fast_all=None, fast_text_encoder=False,
                              fast_backbone_prefill=False, fast_backbone_decode=False,
                              fast_depth_decoder=False, fast_codec=False, repetition_penalty=1.1)
    return tok, model, at, FastBreezeStreamingRuntime(model, at, cfg, tokenizer=tok)


def render(M, text, instruction, out, seed, ref_audio=None, ref_text=None, cfg=CFG):
    import soundfile as sf
    from breeze_infer.runtime import set_all_seeds
    from breeze_infer.templates import get_template, prepare_inputs, select_template_name
    tok, model, at, rt = M
    req = {"id": "r", "text": text, "speaker": "S0", "instruction": instruction}
    if ref_audio:
        req["ref_audio_path"] = str(ref_audio)
        req["ref_text"] = ref_text.strip()
    name = select_template_name(req)
    set_all_seeds(seed)
    inputs = prepare_inputs(tok, at, model, [req], get_template(name), guidance_scale=cfg,
                            guidance_scale_ref=None, guidance_scale_ins=None)
    out.parent.mkdir(parents=True, exist_ok=True)
    t = time.time()
    with sf.SoundFile(out, mode="w", samplerate=rt.sample_rate, channels=1, subtype="PCM_16") as f:
        for ch in rt.iter_audio_chunks(inputs, request_id="r", seed=seed):
            f.write(ch.audio)
    return time.time() - t


def secs(p):
    import soundfile as sf
    return round(sf.info(p).duration, 2)


def radio_batch(wavs):
    """Runs under FourierMusic venv."""
    sys.path.insert(0, str(FM / "radio"))
    sys.path.insert(0, str(HERE))
    import broadcast as b
    from srs_common import ffmpeg_encode
    from srs_formats import DJ_OGG_ARGS
    for w in wavs:
        w = Path(w)
        x = b.fade(b.dj_fx(b.load(w)), 0.05, 0.05)
        ffmpeg_encode(x, w.with_name(w.stem + "_radio.ogg"), DJ_OGG_ARGS)


def kokoro_secs(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True, check=True)
    return round(float(r.stdout.strip()), 2)


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "radio":
        return radio_batch(sys.argv[2:])
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["design", "direction"])
    ap.add_argument("--refs", nargs="+", default=["d1_warm_nerd_s42", "d2_anxious_earnest_s42", "d3_cozy_lowkey_s42"],
                    help="design takes used as reference, e.g. d4_kentucky_hint_s11 (direction mode); output in direction/<dN>_s<seed>/")
    ap.add_argument("--seed", type=int, default=42, help="direction render seed")
    ap.add_argument("--only", nargs="*", help="restrict to these design keys / direction ids")
    ap.add_argument("--spec", default="spec.json", help="spec file in build/voice_test (e.g. spec_hal.json)")
    a = ap.parse_args()
    spec = json.loads((VT / a.spec).read_text())
    mp = VT / "manifest.json"
    entries = json.loads(mp.read_text()) if mp.exists() else []
    M = load_model()
    import torch
    new, wavs, times = [], [], []
    if a.mode == "design":
        for key, ins in spec["designs"].items():
            if a.only and key not in a.only:
                continue
            for s in spec["seeds"]:
                out = VT / "design" / f"{key}_s{s}.wav"
                dt = render(M, spec["audition_text"], ins, out, s)
                times.append(dt)
                wavs.append(out)
                new.append(dict(group="design", voice=key, id=f"{key}_s{s}", text=spec["audition_text"],
                                instruction=ins, wav=str(out.relative_to(VT)),
                                radio=str(out.with_name(out.stem + "_radio.ogg").relative_to(VT)), secs=secs(out)))
                print(out.name, f"{dt:.1f}s", f"{new[-1]['secs']}s audio", flush=True)
    else:
        for ref in a.refs:
            rwav = VT / "design" / f"{ref}.wav"
            pp = ref.split("_"); short = (pp[1] if pp[0] == "hal" else pp[0]) + "_" + ref.rsplit("_", 1)[1]
            for t in spec.get("direction_tests", []):
                if a.only and t["id"] not in a.only:
                    continue
                out = VT / "direction" / short / f"{t['id']}.wav"
                dt = render(M, t["text"], t["instruction"], out, a.seed, rwav, spec["audition_text"])
                times.append(dt)
                wavs.append(out)
                new.append(dict(group="direction", voice=ref, id=t["id"], text=t["text"],
                                instruction=t["instruction"], wav=str(out.relative_to(VT)),
                                radio=str(out.with_name(out.stem + "_radio.ogg").relative_to(VT)), secs=secs(out)))
                print(out.relative_to(VT), f"{dt:.1f}s", f"{new[-1]['secs']}s audio", flush=True)
    print(f"peak GPU mem allocated {torch.cuda.max_memory_allocated() / 2**30:.2f} GiB, "
          f"reserved {torch.cuda.max_memory_reserved() / 2**30:.2f} GiB; mean {sum(times) / max(1, len(times)):.1f}s/clip")
    subprocess.run([str(FM_PY), str(Path(__file__).resolve()), "radio", *map(str, wavs)], check=True)
    keys = {(e["group"], e["voice"], e["id"]) for e in new}
    entries = [e for e in entries if (e["group"], e["voice"], e["id"]) not in keys]
    entries += new
    # Kokoro references
    entries = [e for e in entries if e["voice"] != "kokoro_current"]
    for t in spec.get("direction_tests", []):
        k = HERE.parent / "build" / "dj" / t["id"] / f"{t['id']}.ogg"
        if k.exists():
            rel = str(k.relative_to(VT)) if k.is_relative_to(VT) else "../dj/%s/%s.ogg" % (t["id"], t["id"])
            entries.append(dict(group="direction", voice="kokoro_current", id=t["id"], text=t["text"],
                                instruction=None, wav=rel, radio=rel, secs=kokoro_secs(k)))
    mp.write_text(json.dumps(entries, indent=1))


if __name__ == "__main__":
    main()
