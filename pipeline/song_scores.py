#!/usr/bin/env python3
"""Score the new songs with SongEval (ASLP-lab, CC BY-NC-SA 4.0; trained on ratings by 16 people with musical background).

usage: song_scores.py            score every finished song that has no score yet
       song_scores.py --follow   keep going while songs arrive; ends when all songs are scored
       song_scores.py --files a.flac b.flac     just print scores

Five scores from 1 to 5 go into build/yue2/songs/<id>/info.json as "songeval" (the comparison page shows them).
Setup, not in git: .cache/songeval/{repo (github.com/ASLP-lab/SongEval), muq (OpenMuQ/MuQ-large-msd-iter), venv}.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tune_check  # noqa: E402
from tune_check import HOME  # noqa: E402

NAMES = ("coherence", "musicality", "memorability", "clarity", "naturalness")    # order of the model's outputs


class Scorer:
    def __init__(self, device):
        import torch
        from muq import MuQ
        from safetensors.torch import load_file
        sys.path.insert(0, str(HOME / "repo"))
        from model import Generator
        self.torch, self.device = torch, device
        self.head = Generator(in_features=1024, ffd_hidden_size=4096, num_classes=5, attn_layer_num=4)
        self.head.load_state_dict(load_file(HOME / "repo/ckpt/model.safetensors"), strict=True)
        self.head.to(device).eval()
        self.muq = MuQ.from_pretrained(str(HOME / "muq")).to(device).eval()

    def __call__(self, path):
        import numpy as np
        torch = self.torch
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "24000", "-f", "f32le", "-"],
                             capture_output=True, check=True).stdout
        with torch.no_grad():
            wav = torch.from_numpy(np.frombuffer(raw, np.float32).copy()).unsqueeze(0).to(self.device)
            out = self.head(self.muq(wav, output_hidden_states=True)["hidden_states"][6]).squeeze(0).tolist()
        if self.device == "cuda":
            torch.cuda.empty_cache()         # the renderer shares this card
        assert all(x == x for x in out), f"{path}: the model returned NaN"
        return {k: round(v, 3) for k, v in zip(NAMES, out)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--follow", action="store_true")
    ap.add_argument("--files", nargs="*")
    ap.add_argument("--cpu", action="store_true")
    a = ap.parse_args()
    score = Scorer("cpu" if a.cpu else "cuda")
    if a.files:
        for f in a.files:
            t = time.time()
            print(Path(f).name, score(f), f"{time.time() - t:.1f}s", flush=True)
        return
    tune_check.run("songeval", score, a.follow)


if __name__ == "__main__":
    main()
