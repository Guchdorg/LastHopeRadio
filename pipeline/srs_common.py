"""Shared helpers for the Last Hope Radio content pipeline (paths, hashing, ffmpeg, text splitting)."""
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
PIPELINE = PROJECT / "pipeline"
FM = Path(os.environ.get("FOURIER_MUSIC", Path.home() / "ai" / "FourierMusic"))
FM_PY = FM / ".venv/bin/python"
ACE_PY = FM / "engines/ACE-Step-1.5/.venv/bin/python"
TTS_PY = FM / "engines/tts/.venv/bin/python"
DEFAULT_CONTENT = PROJECT / "content"
DEFAULT_BUILD = PROJECT / "build"
MAX_LINE = 60
SR = 22050


def ensure_main_venv():
    """Re-exec under FourierMusic's main venv (numpy, scipy, faster-whisper) if we aren't in it."""
    if Path(sys.prefix).resolve() != (FM / ".venv").resolve() and FM_PY.exists():
        os.execv(str(FM_PY), [str(FM_PY), *sys.argv])


def sha(*parts):
    h = hashlib.sha1()
    for p in parts:
        if isinstance(p, str):
            p = p.encode()
        elif not isinstance(p, bytes):
            p = json.dumps(p, sort_keys=True).encode()
        h.update(p)
        h.update(b"\0")
    return h.hexdigest()


def ffmpeg_encode(samples, out_path, enc_args, in_sr=SR):
    """float samples (numpy, -1..1) -> encoded file via ffmpeg."""
    import numpy as np
    x = np.clip(samples, -1, 1).astype("<f4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "f32le", "-ar", str(in_sr), "-ac", "1", "-i", "-",
                    *enc_args, str(out_path)], input=x.tobytes(), check=True)


def duration_ms(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, check=True)
    return round(float(r.stdout.strip()) * 1000)


# ---- subtitle text splitting -------------------------------------------------------------------------------

_BREAKS = [r",\s", r";\s", r":\s", r"\s[-–—]+\s", r"\s(?:and|but|or|so|because|when|while|if|then|until)\s"]


def split_long(text, width=MAX_LINE):
    """Split one sentence into pieces <= width chars at the most natural break near the middle."""
    text = text.strip()
    if len(text) <= width:
        return [text]
    best = None
    for rank, pat in enumerate(_BREAKS):
        for m in re.finditer(pat, text):
            # break after the punctuation (for words like "and", break before the word)
            cut = m.end() if rank < 4 else m.start()
            left, right = text[:cut].strip(), text[cut:].strip()
            if not left or not right:
                continue
            fits = (len(left) <= width) + (len(right) <= width)
            score = (fits, -rank, -abs(len(left) - len(right)))
            if best is None or score > best[0]:
                best = (score, cut)
        if best and best[0][0] == 2:
            break
    if best is None:
        cut = text.rfind(" ", 0, width + 1)
        cut = cut if cut > 0 else (text.find(" ") if " " in text else len(text))
    else:
        cut = best[1]
    left, right = text[:cut].strip(), text[cut:].strip()
    if not right:
        return [left]
    return split_long(left, width) + split_long(right, width)


def sentences(text):
    """Split DJ text into sentences, then split sentences longer than MAX_LINE. Returns [(line, ends_sentence)]."""
    out = []
    # a sentence also ends after a closing quote: ..."Merry Christmas, everybody." | That was Hal.
    for sen in re.split(r'(?<=[.!?])\s+|(?<=[.!?]")\s+(?=[A-Z(])', " ".join(text.split())):
        if not sen:
            continue
        parts = split_long(sen)
        out += [(p, i == len(parts) - 1) for i, p in enumerate(parts)]
    return out


def asciify(t):
    for a, b in (("‘", "'"), ("’", "'"), ("“", '"'), ("”", '"'), ("–", "-"),
                 ("—", " - "), ("…", "...")):
        t = t.replace(a, b)
    return t
