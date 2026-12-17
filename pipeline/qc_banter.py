#!/usr/bin/env python3
"""List DJ clips that can air between ANY two songs (not intro/backsell, no for_song) but name an artist
or a song title, so a human can check each one reads as standalone (a record on the shelf, a memory)
rather than as a reaction to the song just played. Usage: python3 pipeline/qc_banter.py"""
import re, glob, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
from content import parse_yaml_list

artists = [a["name"] for a in parse_yaml_list((ROOT / "content/artists.yaml").read_text()) if len(a.get("name", "")) > 4]
titles = []
for f in glob.glob(str(ROOT / "content/songs/s[0-9]*.fms")):
    m = re.search(r"^title:\s*(.+)$", open(f).read(), re.M)
    if m and len(m[1].split()) >= 3: titles.append(m[1].strip())   # short titles hit ordinary phrases
n = 0
for f in sorted(glob.glob(str(ROOT / "content/dj/*.txt"))):
    for m in re.finditer(r"^@(\S+)\n((?:#:.*\n)+)((?:(?!@).+\n?)*)", open(f).read(), re.M):
        tags, text = m[2], m[3]
        if "for_song" in tags or re.search(r"category=(intro|backsell)\b", tags): continue
        hit = [a for a in artists if re.search(r"\b" + re.escape(a) + r"\b", text)]
        hit += [t for t in titles if re.search(r"\b" + re.escape(t) + r"\b", text, re.I)]
        if hit:
            n += 1
            cat = re.search(r"category=(\S+)", tags)
            print(f"{Path(f).name}  @{m[1]}  [{cat[1] if cat else '?'}]  names: {', '.join(hit)}")
            print("    " + " ".join(text.split()))
print(f"\n{n} clip(s) to check by hand")
