#!/usr/bin/env python3
"""Bake the 3 songs through FourierMusic sines.py (-k 16 --lowpass 3500), apply the same radio processing
as make_spike_audio.py, and write spike_audio/sines/. Also encodes full-length files of every song format
for size measurement and writes sizes.json. Re-runnable.
usage: $FOURIER_MUSIC/.venv/bin/python make_sine_audio.py"""
import json, re, subprocess, sys
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_spike_audio as m  # reuses SONGS, FM, encode(), b (broadcast), duration_ms
from srs_formats import SONG_FORMATS

b = m.b
OUT = HERE.parent / 'spike_audio' / 'sines'
PY = m.FM / '.venv/bin/python'


def flatness_bw(x):
    """mean spectral flatness (geometric/arithmetic mean of power) and 95% energy rolloff (Hz)."""
    n = 2048
    fr = np.lib.stride_tricks.sliding_window_view(x, n)[::1024] * np.hanning(n)
    p = np.abs(np.fft.rfft(fr, axis=1)) ** 2 + 1e-12
    band = slice(int(90 / (b.SR / n)), None)
    flat = np.exp(np.mean(np.log(p[:, band]), axis=1)) / np.mean(p[:, band], axis=1)
    cum = np.cumsum(p.mean(axis=0)); cum /= cum[-1]
    return float(np.mean(flat)), float(np.searchsorted(cum, 0.95) * b.SR / n)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    sizes = {}
    for k, f in m.SONGS.items():
        src = m.FM / 'songs/genres' / f
        raw = OUT / f'{k}.raw.wav'
        r = subprocess.run([str(PY), str(m.FM / 'sines.py'), str(src), str(raw), '-k', '16', '--lowpass', '3500'],
                           capture_output=True, text=True, check=True)
        print(r.stdout.strip())
        mt = re.search(r'([\d.]+) KB raw\s+([\d.]+) KB packed', r.stdout)
        x = b.fade(b.music_fx(b.load(raw)), 1.5, 4.0)
        normal = b.fade(b.music_fx(b.load(src)), 1.5, 4.0)
        for tag, sig in (('sine', x), ('normal', normal)):
            wav = OUT / (f'song_{k}.wav' if tag == 'sine' else f'normal_{k}.wav')
            m.encode(sig, wav, ['-c:a', 'pcm_s16le', '-ar', '22050'])
        secs = len(x) / b.SR
        e = {'seconds': round(secs, 2), 'sine_raw_kb': float(mt.group(1)), 'sine_packed_kb': float(mt.group(2)),
             'sizes': {}, 'flatness': {}, 'bw95': {}}
        for fmt, (suf, args) in SONG_FORMATS.items():
            wav = OUT / (f'normal_{k}.wav' if fmt == 'mp3lo' else f'song_{k}.wav')
            p = OUT / f'size_{k}{suf}'
            subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(wav), *args, str(p)], check=True)
            e['sizes'][fmt] = p.stat().st_size
        for tag, sig in (('normal', normal), ('sine', x)):
            e['flatness'][tag], e['bw95'][tag] = flatness_bw(sig)
        sizes[k] = e
        print(k, e)
    (OUT / 'sizes.json').write_text(json.dumps(sizes, indent=2))


if __name__ == '__main__':
    main()
