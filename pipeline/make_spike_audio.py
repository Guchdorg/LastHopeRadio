#!/usr/bin/env python3
"""Build spike test audio for the PZ Last Hope Radio mod. Re-runnable.
usage: $FOURIER_MUSIC/.venv/bin/python make_spike_audio.py [out_dir]
Reuses the radio processing from FourierMusic/radio/broadcast.py (imported, not copied)."""
import json, os, subprocess, sys
from pathlib import Path
import numpy as np

FM = Path(os.environ.get("FOURIER_MUSIC", Path.home() / "ai" / "FourierMusic"))
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / 'spike_audio'
SONGS = {'satellite_summer': 'satellite_summer.ace.flac', 'iron_road': 'iron_road.ace.flac',
         'brick_by_brick': 'brick_by_brick.ace.flac'}
DJ = ['signon', 'intro_iron_road', 'tip_helicopter', 'signoff_night']
BED_SECONDS, BED_XFADE = 30, 1.0

sys.path.insert(0, str(FM / 'radio'))
import broadcast as b  # noqa: E402
SR = b.SR

# name -> (ffmpeg encoder args, extension)
FORMATS = {
    'mp3':     ['-c:a', 'libmp3lame', '-ar', '22050', '-b:a', '32k'],
    'lo.mp3':  ['-c:a', 'libmp3lame', '-ar', '11025', '-b:a', '16k'],
    'ogg':     ['-c:a', 'libvorbis', '-q:a', '0', '-ar', '22050'],
    'opus.ogg': ['-c:a', 'libopus', '-b:a', '16k', '-f', 'ogg'],
    'wav':     ['-c:a', 'pcm_s16le', '-ar', '22050'],
}


def encode(x, path, args):
    x = np.clip(x, -1, 1).astype('<f4')
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'f32le', '-ar', str(SR), '-ac', '1', '-i', '-',
                    '-ac', '1', *args, str(path)], input=x.tobytes(), check=True)


def duration_ms(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)],
                       capture_output=True, text=True, check=True)
    return round(float(r.stdout.strip()) * 1000)


def make_bed():
    n, xf = BED_SECONDS * SR, int(BED_XFADE * SR)
    raw = b.bed(n + xf)
    loop = raw[:n].copy()
    t = np.linspace(0, np.pi / 2, xf)
    # tail overshoot (raw[n:]) fades in over the head so the loop point is continuous
    loop[:xf] = raw[:xf] * np.sin(t) + raw[n:n + xf] * np.cos(t)
    return loop


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    clips = []
    for k, f in SONGS.items():
        clips.append((f'song_{k}', 'song', b.fade(b.music_fx(b.load(FM / 'songs/genres' / f)), 1.5, 4.0)))
    for k in DJ:
        x = b.dj_fx(b.load(FM / 'radio/dj/am_puck' / f'{k}.wav'))
        clips.append((f'dj_{k}', 'dj', b.fade(x, 0.05, 0.05)))
    clips.append(('bed_static', 'bed', make_bed()))
    manifest = []
    for name, kind, x in clips:
        entry = {'name': name, 'kind': kind, 'duration_ms': None, 'sizes': {},
                 'peak_dbfs': round(20 * np.log10(np.abs(x).max() + 1e-12), 2),
                 'rms_dbfs': round(20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-12), 2)}
        for ext, args in FORMATS.items():
            p = OUT / f'{name}.{ext}'
            encode(x, p, args)
            entry['sizes'][ext] = p.stat().st_size
        entry['duration_ms'] = duration_ms(OUT / f'{name}.wav')
        manifest.append(entry)
        print(name, entry['duration_ms'], entry['sizes'])
    (OUT / 'manifest.json').write_text(json.dumps({'clips': manifest}, indent=2))


if __name__ == '__main__':
    main()
