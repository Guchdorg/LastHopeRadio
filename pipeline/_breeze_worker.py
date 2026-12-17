#!/usr/bin/env python3
"""Breeze TTS 2 worker. Run with FourierMusic/engines/breeze-tts/.venv/bin/python (called by render_dj.py).

usage: _breeze_worker.py job.json [--batch N] [--single]
job.json: {"ref_audio", "ref_text", "cfg", "clips": [{"id", "text", "instruction", "out": wav path, "seed"}]}
Each clip's WHOLE text is rendered in one generation. Clips sharing (instruction, seed) are batched (sorted by text
length so padding waste is small). Prints one JSON line per finished clip:
{"id", "out", "dur_s", "gen_s" (wall time of its batch), "batch", "seed", "max_new_tokens"}
--single uses the streaming runtime one clip at a time (for speed comparison).
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

BREEZE = Path(os.environ.get("FOURIER_MUSIC", Path.home() / "ai" / "FourierMusic")) / "engines" / "breeze-tts"
sys.path.insert(0, str(BREEZE))
import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
import torch  # noqa: E402

FRAME_RATE = 12.5
SR = 24000


def max_tokens(text):
    """Frames budget from word count: ~2.8 words/s typical; allow ~2x slack. Clamped to the model limit 1500."""
    words = len(re.sub(r"\([^)]*\)", " ", text).split())
    return int(min(1500, max(150, FRAME_RATE * (words / 1.4 + 6))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("job")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--single", action="store_true")
    a = ap.parse_args()
    job = json.load(open(a.job))
    from breeze_infer import api
    from breeze_infer.runtime import load_runtime, resolve_device, update_generation_config_for_breeze
    from breeze_infer.batch import BatchDepthDecoder
    tok, model, at = load_runtime(BREEZE / "breeze-tts-2", device=resolve_device(), attn_implementation="eager")
    update_generation_config_for_breeze(model)
    st = api.app.state
    st.tokenizer, st.model, st.audio_tokenizer = tok, model, at
    st.batch_head_weights = api._checkpoint_head_weights(model)
    st.batch_depth_decoder = BatchDepthDecoder(model, max_batch_size=api.MAX_BATCH_TEXTS)
    ref, ref_text, cfg = Path(job["ref_audio"]), job["ref_text"].strip(), float(job.get("cfg", 4.0))

    rt = None
    if a.single:
        from models.fast_streaming import FastBreezeStreamingRuntime, FastStreamingConfig
        rt = FastBreezeStreamingRuntime(model, at, FastStreamingConfig(
            max_new_tokens=1500, max_seq_len=2048, fast_all=None, fast_text_encoder=False,
            fast_backbone_prefill=False, fast_backbone_decode=False, fast_depth_decoder=False, fast_codec=False,
            repetition_penalty=1.1), tokenizer=tok)

    groups = {}
    for c in job["clips"]:
        groups.setdefault((c["instruction"], int(c["seed"])), []).append(c)
    for (ins, seed), cl in groups.items():
        cl.sort(key=lambda c: len(c["text"]))
        n = 1 if a.single else a.batch
        for i in range(0, len(cl), n):
            part = cl[i:i + n]
            mnt = max(max_tokens(c["text"]) for c in part)
            t = time.time()
            if a.single:
                from breeze_infer.templates import get_template, prepare_inputs, select_template_name
                from breeze_infer.runtime import set_all_seeds
                req = {"id": "r", "text": part[0]["text"], "speaker": "S0", "instruction": ins,
                       "ref_audio_path": str(ref), "ref_text": ref_text}
                set_all_seeds(seed)
                inputs = prepare_inputs(tok, at, model, [req], get_template(select_template_name(req)),
                                        guidance_scale=cfg, guidance_scale_ref=None, guidance_scale_ins=None)
                chunks = [ch.audio for ch in rt.iter_audio_chunks(inputs, request_id="r", seed=seed)]
                wavs = [np.concatenate(chunks)]
            else:
                pcm = api._generate_batch_pcm([c["text"] for c in part], instruction=ins, cfg_scale=cfg, seed=seed,
                                              reference_path=ref, ref_text=ref_text, max_new_tokens=mnt)
                wavs = [np.frombuffer(p, "<i2").astype(np.float32) / 32768 for p in pcm]
            dt = time.time() - t
            for c, w in zip(part, wavs):
                Path(c["out"]).parent.mkdir(parents=True, exist_ok=True)
                sf.write(c["out"], w, SR)
                print(json.dumps({"id": c["id"], "out": c["out"], "dur_s": round(len(w) / SR, 2),
                                  "gen_s": round(dt, 2), "batch": len(part), "seed": seed,
                                  "max_new_tokens": mnt}), flush=True)
    print(json.dumps({"peak_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2)}), flush=True)


if __name__ == "__main__":
    main()
