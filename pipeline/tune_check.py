"""Is the singer in tune with the band? Split voice and band (HTDemucs), follow the sung pitch (CREPE), cut it into held
notes and compare them with the band's own tuning and key. Runs in the .cache/songeval venv (see song_scores.py).

usage: tune_check.py [--part I/N] [--follow]     songs without a result yet; the result goes into info.json as "tune":
  off_cents    average distance of the held notes from the band's nearest semitone (untouched good songs: 5-12)
  off_share    share of the held singing that is more than 30 cents off;  worst_off, worst_at: the worst 15 s, and when
  outside_key  share on notes outside the band's key (blue notes count as inside); worst_key, worst_key_at likewise
"""
import argparse
import fcntl
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME, SONGS = ROOT / ".cache/songeval", ROOT / "build/yue2/songs"
def in_venv():
    py = HOME / "venv/bin/python"
    if Path(sys.prefix) != HOME / "venv":
        os.execv(py, [str(py), *sys.argv])


in_venv()            # also when song_scores.py imports this file
import numpy as np  # noqa: E402

SR, HOP = 44100, 160          # CREPE works at 16 kHz: 10 ms steps
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])    # Krumhansl key profiles
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
_model = None


def load(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2).T.copy()


def split(x):
    """stereo array -> (voice, band without drums), stereo"""
    global _model
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model
    if _model is None:
        _model = get_model("htdemucs").cuda().eval()
    w = torch.from_numpy(x)
    m, s = w.mean(), w.std() + 1e-8
    with torch.no_grad():
        y = apply_model(_model, ((w - m) / s)[None], device="cuda", shifts=0, overlap=0.1)[0] * s + m
    y = dict(zip(_model.sources, y.cpu().numpy()))
    return y["vocals"], y["bass"] + y["other"], y["drums"]


def notes(voice):
    """-> [(start s, length s, pitch in semitones (MIDI, fractional))] of the held notes"""
    import librosa
    import torch
    import torchcrepe
    v = librosa.resample(voice.mean(0), orig_sr=SR, target_sr=16000)
    with torch.no_grad():
        f0, conf = torchcrepe.predict(torch.from_numpy(v)[None], 16000, HOP, 65, 1000, "full", batch_size=256,
                                      device="cuda", return_periodicity=True, decoder=torchcrepe.decode.viterbi)
    f0, conf = f0[0].cpu().numpy(), conf[0].cpu().numpy()
    rms = librosa.feature.rms(y=v, frame_length=1024, hop_length=HOP)[0][:len(f0)]
    f0, conf = f0[:len(rms)], conf[:len(rms)]
    midi = 69 + 12 * np.log2(f0 / 440)
    ok = (conf > 0.6) & (rms > 0.06 * np.percentile(rms, 95))
    out, i = [], 0
    while i < len(midi):
        if not ok[i]:
            i += 1
            continue
        j = i + 1
        while j < len(midi) and ok[j] and abs(midi[j] - np.median(midi[max(i, j - 12):j])) < 0.7:
            j += 1
        if j - i >= 15:
            mid = midi[i + (j - i) // 5: j - (j - i) // 10]
            if np.percentile(mid, 80) - np.percentile(mid, 20) < 0.7:        # a slide has no pitch to judge
                out.append((i * HOP / 16000, (j - i) * HOP / 16000, float(np.median(mid))))
        i = j
    return out


def measure(voice, band):
    import librosa
    ns = notes(voice)
    if sum(n[1] for n in ns) < 8:
        return None
    b = librosa.resample(band.mean(0), orig_sr=SR, target_sr=22050)
    tuning = float(librosa.estimate_tuning(y=b, sr=22050, bins_per_octave=12))
    chroma = librosa.feature.chroma_cqt(y=b, sr=22050, hop_length=2048, tuning=tuning)
    p = chroma.mean(1)
    fits = [(np.corrcoef(p, np.roll(prof, k))[0, 1], k, mode) for k in range(12) for mode, prof in ((0, MAJOR), (1, MINOR))]
    _, key, mode = max(fits)
    scale = {(key + s) % 12 for s in ((0, 2, 3, 5, 7, 8, 10, 11) if mode else (0, 2, 4, 5, 7, 9, 11, 10, 3))}
    length = np.array([n[1] for n in ns])
    pitch = np.array([n[2] for n in ns]) - tuning
    cents = 100 * (pitch - np.round(pitch))
    pc = np.round(pitch).astype(int) % 12
    fit = []
    for (t, d, _), c in zip(ns, pc):           # how strongly the band plays the sung note at that moment
        k = chroma[:, int(t * 22050 / 2048): int((t + d) * 22050 / 2048) + 2].mean(1)
        fit.append(float((k < k[c]).mean()))
    start = np.array([n[0] for n in ns])
    off, out = abs(cents) > 30, np.array([c not in scale for c in pc])

    def worst(bad):
        """(share, start s) of the 15 s with the largest bad share, among those with at least 4 s of held notes"""
        best = (0.0, 0)
        for t in start:
            k = (start >= t) & (start < t + 15)
            if length[k].sum() >= 4:
                best = max(best, (round(float(length[k & bad].sum() / length[k].sum()), 3), round(float(t))))
        return best
    w = length / length.sum()
    bias = np.angle((w * np.exp(2j * np.pi * cents / 100)).sum()) * 100 / (2 * np.pi)
    return {"off_cents": round(float((w * abs(cents)).sum()), 1), "off_share": round(float(w[off].sum()), 3),
            "bias": round(float(bias), 1), "outside_key": round(float(w[out].sum()), 3),
            "band_fit": round(float((w * np.array(fit)).sum()), 3), "notes": len(ns), "note_s": round(float(length.sum())),
            **dict(zip(("worst_off", "worst_at"), worst(off))), **dict(zip(("worst_key", "worst_key_at"), worst(out)))}


def update_info(d, **new):
    """Add results to a song's info.json; the scorers run side by side, so one at a time."""
    with open(SONGS.parent / "info.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        info = {**json.loads((d / "info.json").read_text()), **new}
        tmp = d / "info.json.score"
        tmp.write_text(json.dumps(info, indent=1))
        os.replace(tmp, d / "info.json")


def run(key, score, follow, part=(0, 1)):
    """Score every finished song without `key`; with follow, until all songs of the mod are done."""
    ids = sorted(p.stem for p in (ROOT / "content/songs").rglob("*.fms"))[part[0]::part[1]]
    failed = {}
    while True:
        done = 0
        for i in ids:
            d = SONGS / i
            if not (d / "info.json").exists():
                continue
            if key in json.loads((d / "info.json").read_text()):
                done += 1
            elif failed.get(i, 0) < 3:
                try:
                    res = score(d / "render.flac")
                    update_info(d, **{key: res})
                    done += 1
                    print(i, json.dumps(res), flush=True)
                except Exception as e:                       # usually short of GPU memory: again in the next round
                    failed[i] = failed.get(i, 0) + 1
                    print(f"{i}: {e.__class__.__name__}: {str(e)[:150]}", flush=True)
                    time.sleep(5)
        print(f"{key}: {done} of {len(ids)} songs", flush=True)
        if not follow or done >= len(ids):
            return
        time.sleep(30)


def check(path):
    voice, band, _ = split(load(path))
    return measure(voice, band) or {"notes": 0}              # hardly any held notes: instrumental or spoken


def main():
    import warnings
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", default="0/1")
    ap.add_argument("--follow", action="store_true")
    a = ap.parse_args()
    warnings.filterwarnings("ignore")
    run("tune", check, a.follow, tuple(map(int, a.part.split("/"))))


if __name__ == "__main__":
    main()
