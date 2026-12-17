"""Last Hope Radio trailer builder (about 30 s, 1920x1080, 30 fps).

Every frame is drawn with Pillow and graded with numpy; audio is mixed in numpy; ffmpeg encodes the MP4.
Footage: put clips in promo/footage/ named shot1.* .. shot6.* (mp4/mkv/webm/mov). A missing clip renders as a
labelled placeholder, so the edit, timing and sound can be reviewed before any footage exists.
Per-shot trim: optional promo/footage/trims.json {"shot1": 3.5, ...} = seconds into the clip to start from.

usage: python make_trailer.py [--stills] [--no-video] [--footage DIR] [--out DIR] [--credits TEXT]
"""
import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[2]
PROMO = ROOT / "promo"
OUT = PROMO / "trailer" / "out"
FOOT = PROMO / "footage"
CREDITS_3D = "3D: Blender  ·  street: Kling AI  ·  cat model: Meshy AI  ·  car: som_natalino (CC0)"
W, H, FPS, SR = 1920, 1080, 30, 48000
BAR = 138                                   # letterbox bars for a 2.39:1 picture
BOLD = "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"
COND = "/usr/share/fonts/dejavu/DejaVuSansCondensed-Bold.ttf"
REG = "/usr/share/fonts/dejavu/DejaVuSans.ttf"
SUB_RGB = (217, 242, 255)                   # the color the mod uses for radio subtitles

# ---- timeline (seconds) ------------------------------------------------------------------------------------
VO = [  # (line id, start)
    ("trailer_01", 1.4), ("trailer_02", 5.7), ("trailer_03", 8.4),
    ("trailer_04", 12.8), ("trailer_05", 17.8), ("trailer_06", 23.6),
]
SHOTS = [  # (name, start, end, placeholder description)
    ("dial", 0.0, 1.4, ""),
    ("shot1", 1.4, 5.5, "Hands holding a radio, tuning it to 100.4"),
    ("shot2", 5.5, 8.4, "Out a window at dusk: empty street, a few zombies"),
    ("shot3", 8.4, 12.6, "Slow pan across a dark room, radio on the table"),
    ("shot4", 12.6, 17.6, "Rain / storm through the window, then the lights go out"),
    ("shot5", 17.6, 23.4, "A generator outside at night (a cat, if you find one)"),
    ("shot6", 23.4, 27.0, "Driving at night, the dashboard radio glowing"),
    ("end", 27.0, 30.6, ""),
]
TITLE = (8.6, 12.4)                         # "LAST HOPE RADIO / 100.4 FM" over shot 3
JINGLE_AT = 27.0
T_END = SHOTS[-1][2]
CUTS = [s[1] for s in SHOTS[1:]]


def F(path, size):
    return ImageFont.truetype(path, size)


def lines_text():
    txt, cur = {}, None
    for l in (PROMO / "content/dj/trailer.txt").read_text().splitlines():
        if l.startswith("@"):
            cur = l[1:].strip()
        elif cur and l.strip() and not l.startswith("#"):
            txt[cur] = (txt.get(cur, "") + " " + l.strip()).strip()
    return txt


def read_audio(path, sr=SR):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "2", "-ar", str(sr), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2).copy()


def ease(x):
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


# ---- audio -------------------------------------------------------------------------------------------------
def make_audio(path):
    n = int(T_END * SR)
    mix = np.zeros((n, 2), np.float32)
    vo = np.zeros((n, 2), np.float32)
    best = json.loads((PROMO / "best.json").read_text())
    for lid, t0 in VO:
        a = read_audio(PROMO / "trailer_vo" / f"{lid}.wav")
        i = int(t0 * SR)
        a = a[: n - i]
        vo[i:i + len(a)] += a * 1.0
    # music bed: the clean studio render; band-limited "through a radio" until the title card, then opening up
    song = read_audio(ROOT / "build/songs/s0761_seven_sisters_quilt/render.flac")[: n]
    radio = read_audio_filtered(ROOT / "build/songs/s0761_seven_sisters_quilt/render.flac", n)
    t = np.arange(n) / SR
    open_at = TITLE[0] - 0.2
    xf = np.clip((t - open_at) / 0.8, 0, 1)[:, None]
    bed = radio * (1 - xf) + song[: n] * xf
    # duck under the voice (smoothed voice envelope)
    env = np.abs(vo).max(axis=1)
    k = int(0.25 * SR)
    env = moving_average_same(env, k)
    env = np.clip(env / (env.max() + 1e-9) * 3, 0, 1)
    gain = 0.30 * (1 - 0.55 * env)
    fade_in = np.clip((t - 0.3) / 1.0, 0, 1)
    fade_out = np.clip((JINGLE_AT + 0.4 - t) / 0.6, 0, 1)
    bed *= (gain * fade_in * fade_out)[:, None]
    # tuning static: a sweep under the dial shot, then a short burst on every cut
    rng = np.random.default_rng(3)
    noise = rng.standard_normal((n, 2)).astype(np.float32)
    noise = bandpass(noise, 500, 4500)
    st = np.zeros(n, np.float32)
    st += np.clip(1 - t / 1.6, 0, 1) ** 1.5 * 0.22
    for c in CUTS:
        st += np.exp(-((t - c) / 0.05) ** 2) * 0.16
    mix += bed + vo * 0.95 + noise * st[:, None]
    # the closing jingle (Milo's splice: "... Last Hope Radio!")
    jdir = ROOT / "build/jingles/j030_milo_cut_classic"
    jf = next((p for p in jdir.glob("*.flac")), None) or next(jdir.glob("*.ogg"))
    j = read_audio(jf)
    i = int(JINGLE_AT * SR)
    j = j[: n - i]
    mix[i:i + len(j)] += j * 0.85
    mix *= np.clip((T_END - t) / 0.3, 0, 1)[:, None]
    peak = np.abs(mix).max()
    if peak > 0.98:
        mix *= 0.98 / peak
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", str(path)],
                   input=mix.astype(np.float32).tobytes(), check=True)


def moving_average_same(x, k):
    """np.convolve(x, np.ones(k) / k, mode="same") via a cumulative sum (the direct form is O(n*k), minutes long)."""
    p = np.concatenate([np.zeros(k - 1), x.astype(np.float64), np.zeros(k - 1)])
    cs = np.concatenate([[0.0], np.cumsum(p)])
    full = cs[k:] - cs[:-k]
    s = (k - 1) // 2
    return (full[s:s + len(x)] / k).astype(np.float32)


def read_audio_filtered(path, n):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-af", "highpass=f=350,lowpass=f=3200,"
                          "acompressor=threshold=0.1:ratio=4", "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2)[:n].copy() * 1.4


def bandpass(x, lo, hi):
    X = np.fft.rfft(x, axis=0)
    f = np.fft.rfftfreq(len(x), 1 / SR)
    X[(f < lo) | (f > hi)] = 0
    y = np.fft.irfft(X, n=len(x), axis=0).astype(np.float32)
    return y / (np.abs(y).max() + 1e-9)


# ---- footage -----------------------------------------------------------------------------------------------
class Clip:
    """Sequential frame reader for one shot, scaled to fill the frame."""

    def __init__(self, path, start):
        self.p = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-ss", str(start), "-i", str(path), "-vf",
             f"fps={FPS},scale={W}:{H - 2 * BAR}:force_original_aspect_ratio=increase,crop={W}:{H - 2 * BAR},pad={W}:{H}:0:{BAR}",
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
        self.last = None

    def frame(self):
        b = self.p.stdout.read(W * H * 3)
        if len(b) == W * H * 3:
            self.last = Image.frombytes("RGB", (W, H), b)
        return self.last


def footage_for(name):
    for ext in ("mp4", "mkv", "webm", "mov"):
        p = FOOT / f"{name}.{ext}"
        if p.exists():
            return p
    return None


# ---- drawing -----------------------------------------------------------------------------------------------
def gradient(top, bottom):
    a = np.linspace(0, 1, H)[:, None, None]
    img = (np.array(top)[None, None, :] * (1 - a) + np.array(bottom)[None, None, :] * a)
    return Image.fromarray(np.repeat(img, W, axis=1).astype(np.uint8))


BG = gradient((10, 14, 26), (26, 30, 48))


def placeholder(name, desc, t, t0):
    img = BG.copy()
    d = ImageDraw.Draw(img)
    # slow drifting glow so the placeholder is not a dead frame
    gx = W / 2 + 300 * math.sin((t - t0) * 0.6)
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).ellipse([gx - 500, H / 2 - 300, gx + 500, H / 2 + 300], fill=90)
    glow = glow.filter(ImageFilter.GaussianBlur(140))
    img = Image.composite(Image.new("RGB", (W, H), (150, 95, 30)), img, glow)
    d = ImageDraw.Draw(img)
    if not name:
        return img
    d.text((W / 2, H / 2 - 40), f"{name.upper()}  ·  YOUR FOOTAGE HERE", font=F(BOLD, 54), fill=(235, 225, 205),
           anchor="mm")
    d.text((W / 2, H / 2 + 40), desc, font=F(REG, 38), fill=(170, 180, 200), anchor="mm")
    return img


def dial(t):
    img = BG.copy()
    d = ImageDraw.Draw(img)
    x0, x1, y0, y1 = 260, 1660, 400, 680
    d.rounded_rectangle([x0, y0, x1, y1], 40, fill=(38, 28, 14), outline=(200, 150, 70), width=8)
    d.rounded_rectangle([x0 + 26, y0 + 26, x1 - 26, y1 - 26], 28, fill=(250, 205, 120))
    lo, hi = 88, 108
    X = lambda f: x0 + 90 + (x1 - x0 - 180) * (f - lo) / (hi - lo)
    for f10 in range(lo * 10, hi * 10 + 1, 2):
        x = X(f10 / 10)
        big = f10 % 20 == 0
        d.line([(x, y1 - 60), (x, y1 - (120 if big else 90))], fill=(60, 40, 15), width=6 if big else 3)
    for f in (90, 94, 98, 102, 106):
        d.text((X(f), y0 + 100), str(f), font=F(BOLD, 52), fill=(60, 40, 15), anchor="mm")
    f = 88.6 + (100.4 - 88.6) * ease(t / 1.15) + 0.25 * math.sin(t * 40) * max(0, 1 - t / 1.2)
    nx = X(f)
    d.line([(nx, y0 + 45), (nx, y1 - 45)], fill=(205, 30, 20), width=12)
    d.text((W / 2, y1 + 110), "100.4 FM" if t > 1.0 else "", font=F(BOLD, 64), fill=(245, 235, 215), anchor="mm")
    return img


def title_overlay(img, t):
    a = ease((t - TITLE[0]) / 0.6) * (1 - ease((t - (TITLE[1] - 0.5)) / 0.5))
    if a <= 0:
        return img
    dark = Image.blend(img, Image.new("RGB", (W, H), (0, 0, 0)), 0.45 * a)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    rise = 20 * (1 - ease((t - TITLE[0]) / 0.8))
    d.text((W / 2, H / 2 - 90 + rise), "LAST HOPE", font=F(COND, 170), fill=(245, 235, 215, int(255 * a)), anchor="mm")
    d.text((W / 2, H / 2 + 70 + rise), "RADIO", font=F(COND, 150), fill=(245, 180, 70, int(255 * a)), anchor="mm")
    d.text((W / 2, H / 2 + 190 + rise), "1 0 0 . 4   F M", font=F(BOLD, 44), fill=(200, 205, 220, int(255 * a)),
           anchor="mm")
    glow = layer.filter(ImageFilter.GaussianBlur(18))
    out = dark.convert("RGBA")
    out.alpha_composite(glow)
    out.alpha_composite(layer)
    return out.convert("RGB")


def end_card(t):
    t0 = SHOTS[-1][1]
    img = BG.copy()
    a = ease((t - t0) / 0.5)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    A = int(255 * a)
    d.text((W / 2, 330), "LAST HOPE RADIO", font=F(COND, 150), fill=(245, 235, 215, A), anchor="mm")
    d.text((W / 2, 470), "Tune any radio to 100.4", font=F(BOLD, 62), fill=(245, 180, 70, A), anchor="mm")
    d.text((W / 2, 580), "A free radio station mod for Project Zomboid  ·  Build 42", font=F(REG, 40),
           fill=(190, 198, 215, A), anchor="mm")
    d.text((W / 2, 650), "Free on the Steam Workshop", font=F(BOLD, 44), fill=(220, 226, 240, A), anchor="mm")
    d.text((W / 2, 800), "100% AI-generated  ·  music: ACE-Step  ·  voices: Breeze TTS 2  ·  writing: Claude",
           font=F(REG, 28), fill=(130, 140, 160, A), anchor="mm")
    d.text((W / 2, 845), CREDITS_3D,
           font=F(REG, 24), fill=(115, 124, 142, A), anchor="mm")
    out = img.convert("RGBA")
    out.alpha_composite(layer.filter(ImageFilter.GaussianBlur(14)))
    out.alpha_composite(layer)
    return out.convert("RGB")


def subtitle(img, t, texts, durs):
    for lid, t0 in VO:
        if t0 <= t < t0 + durs[lid] + 0.3:
            text = texts[lid]
            a = min(1, (t - t0) / 0.15, (t0 + durs[lid] + 0.3 - t) / 0.2)
            d = ImageDraw.Draw(img)
            font = F(BOLD, 40)
            words, rows, row = text.split(), [], ""
            for w_ in words:
                if d.textlength((row + " " + w_).strip(), font=font) > 1300:
                    rows.append(row)
                    row = w_
                else:
                    row = (row + " " + w_).strip()
            rows.append(row)
            y = H - BAR - 40 - 52 * (len(rows) - 1)
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            dl = ImageDraw.Draw(layer)
            for r in rows:
                for dx, dy in ((2, 2), (-2, 2), (2, -2), (-2, -2), (0, 3)):
                    dl.text((W / 2 + dx, y + dy), r, font=font, fill=(0, 0, 0, int(200 * a)), anchor="mm")
                dl.text((W / 2, y), r, font=font, fill=SUB_RGB + (int(255 * a),), anchor="mm")
                y += 52
            out = img.convert("RGBA")
            out.alpha_composite(layer)
            return out.convert("RGB")
    return img


_yy, _xx = np.mgrid[0:H, 0:W]
_R = (((_xx - W / 2) / (W / 2)) ** 2 + ((_yy - H / 2) / (H / 2)) ** 2) ** 1.2
VIGNETTE = (1 - 0.55 * _R).clip(0.35, 1)[..., None]
VIGNETTE_3D = (1 - 0.22 * _R).clip(0.7, 1)[..., None]     # Blender shots are already graded (AgX)
RNG = np.random.default_rng(7)


def grade(img, footage, t):
    a = np.asarray(img).astype(np.float32) / 255
    a = a * (VIGNETTE_3D if footage else VIGNETTE)
    a = a + RNG.normal(0, 0.010 if footage else 0.018, (H // 2, W // 2, 1)).repeat(2, 0).repeat(2, 1)
    # static flash on cuts
    for c in CUTS:
        k = max(0.0, 1 - abs(t - c) / 0.07)
        if k > 0:
            n = RNG.random((H // 4, W // 4, 1)).repeat(4, 0).repeat(4, 1)
            a = a * (1 - 0.65 * k) + n * 0.65 * k
    a[:BAR] = 0
    a[H - BAR:] = 0
    a *= min(1.0, (T_END - t) / 0.4)
    return Image.fromarray((a.clip(0, 1) * 255).astype(np.uint8))


# ---- render ------------------------------------------------------------------------------------------------
def shot_at(t):
    for s in SHOTS:
        if s[1] <= t < s[2]:
            return s
    return SHOTS[-1]


def render(stills_only=False, video=True):
    OUT.mkdir(parents=True, exist_ok=True)
    texts = lines_text()
    durs = {k: v["ms"] / 1000 for k, v in json.loads((PROMO / "best.json").read_text()).items()}
    trims = json.loads((FOOT / "trims.json").read_text()) if (FOOT / "trims.json").exists() else {}
    clips = {}
    stills_at = {s[0]: (s[1] + s[2]) / 2 for s in SHOTS}
    stills_at["shot3"] = 10.6       # with the title card
    stills_at["dial"] = 1.3
    nframes = int(T_END * FPS)
    frames = range(nframes) if not stills_only else sorted({int(v * FPS) for v in stills_at.values()})
    enc = None
    if video and not stills_only:
        audio = OUT / "trailer_audio.wav"
        make_audio(audio)
        enc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                                "-r", str(FPS), "-i", "-", "-i", str(audio), "-c:v", "libx264", "-preset", "slow",
                                "-crf", "17", "-pix_fmt", "yuv420p", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k", "-shortest",
                                "-movflags", "+faststart", str(OUT / "trailer_preview.mp4")], stdin=subprocess.PIPE)
    for fi in frames:
        t = fi / FPS
        name, t0, t1, desc = shot_at(t)
        foot = False
        if name == "dial":
            img = dial(t)
        elif name == "end":
            img = end_card(t)
        else:
            src = footage_for(name)
            if src:
                if name not in clips:
                    clips[name] = Clip(src, float(trims.get(name, 0)) + (t - t0))
                img = clips[name].frame() or placeholder(name, desc, t, t0)
                foot = True
            else:
                hide = name == "shot3" and TITLE[0] - 0.3 <= t < TITLE[1]    # keep the title card clean
                img = placeholder("" if hide else name, "" if hide else desc, t, t0)
            if name == "shot3":
                img = title_overlay(img, t)
        img = subtitle(img, t, texts, durs)
        img = grade(img, foot, t)
        if enc:
            enc.stdin.write(img.tobytes())
        for sname, st in stills_at.items():
            if int(st * FPS) == fi:
                img.resize((960, 540), Image.LANCZOS).save(OUT / f"still_{sname}.jpg", quality=88)
        if fi % 150 == 0:
            print(f"  {t:5.1f}s / {T_END}s", flush=True)
    if enc:
        enc.stdin.close()
        enc.wait()
        print("->", OUT / "trailer_preview.mp4")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--stills", action="store_true", help="only write one still per shot")
    ap.add_argument("--no-video", action="store_true")
    ap.add_argument("--footage", type=Path, help="footage folder (default promo/footage)")
    ap.add_argument("--out", type=Path, help="output folder (default promo/trailer/out)")
    ap.add_argument("--credits", help="replace the end card's 3D credits line")
    a = ap.parse_args()
    FOOT = a.footage.resolve() if a.footage else FOOT
    OUT = a.out.resolve() if a.out else OUT
    CREDITS_3D = a.credits or CREDITS_3D
    render(stills_only=a.stills, video=not a.no_video)
