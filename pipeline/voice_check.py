"""Is there a human voice (singing, humming, choir) in an instrumental? Runs in the .cache/songeval venv.

The voice track is split off with HTDemucs, then AST (MIT/ast-finetuned-audioset-10-10-0.4593, BSD-3, in .cache/songeval/ast)
names what it hears there, in steps of 10 s. A saxophone ends up on the voice track too, but AST calls it a saxophone.

usage: voice_check.py a.flac b.flac     prints share (of the 10 s steps with a voice), max, at (s) and the raw steps
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tune_check as T  # noqa: E402

WORDS = {"Singing", "Humming", "Choir", "Vocal music", "A capella", "Chant", "Male singing", "Female singing", "Child singing",
         "Yodeling", "Synthetic singing", "Mantra", "Speech"}
SURE, QUIET = 0.4, -25       # AST's certainty; level under the whole mix (dB) below which a leftover means nothing
_ast = None


def measure(voice, mix):
    """voice track and whole song, stereo arrays from tune_check -> result"""
    global _ast
    import librosa
    import numpy as np
    import torch
    from transformers import ASTFeatureExtractor, ASTForAudioClassification
    if _ast is None:
        _ast = (ASTForAudioClassification.from_pretrained(str(T.HOME / "ast")).cuda().eval(),
                ASTFeatureExtractor.from_pretrained(str(T.HOME / "ast")))
    model, prep = _ast
    ids = [int(i) for i, n in model.config.id2label.items() if n in WORDS]
    v = librosa.resample(voice.mean(0), orig_sr=T.SR, target_sr=16000)
    ref, steps = mix.std() + 1e-9, []
    for i in range(0, max(1, len(v) - 80000), 160000):
        w = v[i:i + 163840]
        level = 20 * np.log10((w.std() + 1e-9) / ref)
        p = 0.0
        if level > QUIET:
            with torch.no_grad():
                p = float(torch.sigmoid(model(**prep(w, sampling_rate=16000, return_tensors="pt").to("cuda")).logits)[0, ids].max())
        steps.append(round(p, 2))
    return {"share": round(sum(p >= SURE for p in steps) / len(steps), 3), "max": max(steps), "at": 10 * steps.index(max(steps)),
            "steps": steps}


def check(path):
    x = T.load(path)
    return measure(T.split(x)[0], x)


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    for a in sys.argv[1:]:
        print(Path(a).name, json.dumps(check(a)), flush=True)
