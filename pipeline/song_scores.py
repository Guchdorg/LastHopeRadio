#!/usr/bin/env python3
"""Score the new songs with SongEval (ASLP-lab, CC BY-NC-SA 4.0; trained on ratings by 16 people with musical background).

usage: song_scores.py            score every finished song that has no score yet
       song_scores.py --follow   keep going while songs arrive; ends when all songs are scored
       song_scores.py --dirs DIR...   both this score and tune_check.py for every song folder in DIR without them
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


def both(dirs):
    import json
    import warnings
    warnings.filterwarnings("ignore")
    for key, make in (("songeval", lambda: Scorer("cuda")), ("tune", lambda: tune_check.check),
                      ("voice", lambda: __import__("voice_check").check)):
        todo = [p.parent for d in dirs for p in sorted(d.glob("*/info.json")) if key not in (i := json.loads(p.read_text()))
                and (key != "voice" or i.get("method") == "solo")]
        score = make() if todo else None
        for d in todo:
            try:
                res = score(d / "render.flac")
                tune_check.update_info(d, **{key: res})
                print(d.name, key, json.dumps(res), flush=True)
            except Exception as e:  # noqa: BLE001  counts as not checked
                print(f"{d.name} {key}: {e.__class__.__name__}: {str(e)[:150]}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--follow", action="store_true")
    ap.add_argument("--files", nargs="*")
    ap.add_argument("--dirs", nargs="*", type=Path)
    ap.add_argument("--cpu", action="store_true")
    a = ap.parse_args()
    if a.dirs:
        return both(a.dirs)
    score = Scorer("cpu" if a.cpu else "cuda")
    if a.files:
        for f in a.files:
            t = time.time()
            print(Path(f).name, score(f), f"{time.time() - t:.1f}s", flush=True)
        return
    tune_check.run("songeval", score, a.follow)


if __name__ == "__main__":
    main()
