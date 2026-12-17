#!/usr/bin/env python3
"""Kokoro TTS worker. Run with FourierMusic/engines/tts/.venv/bin/python (called by render_dj.py).

usage: _kokoro_worker.py jobs.json
jobs.json: {"voice": "am_puck", "speed": 0.92, "gap_s": 0.12, "clips": [{"id", "out": wav path,
            "lines": [{"text", "ends_sentence": bool}]}]}
Each line is rendered on its own so its start time is exact. Prints one JSON object per finished clip:
{"id", "out", "starts_ms": [...], "total_ms"}  (the wav is 24 kHz mono).
"""
import json
import sys

import numpy as np
import soundfile as sf
from kokoro import KPipeline

SR = 24000


def main():
    job = json.load(open(sys.argv[1]))
    pipe = KPipeline(lang_code="a")
    gap, short = int(job.get("gap_s", 0.12) * SR), int(0.04 * SR)
    for clip in job["clips"]:
        parts, starts, pos = [], [], 0
        for ln in clip["lines"]:
            chunks = [np.asarray(a, dtype=np.float32)
                      for _, _, a in pipe(ln["text"], voice=job["voice"], speed=job["speed"], split_pattern=r"\n+")]
            y = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
            starts.append(round(pos * 1000 / SR))
            pad = np.zeros(gap if ln.get("ends_sentence", True) else short, np.float32)   # shorter gap inside a split sentence
            parts += [y, pad]
            pos += len(y) + len(pad)
        audio = np.concatenate(parts)
        sf.write(clip["out"], audio, SR)
        print(json.dumps({"id": clip["id"], "out": clip["out"], "starts_ms": starts,
                          "total_ms": round(len(audio) * 1000 / SR)}), flush=True)


if __name__ == "__main__":
    main()
