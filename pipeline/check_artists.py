#!/usr/bin/env python3
"""Validate content/artists.yaml. Uses PyYAML if present, else a tiny parser."""
import json, os, re, sys
from collections import Counter

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "content", "artists.yaml")
SHARES = {"country": 14, "classic_rock": 12, "soft_rock": 8, "folk": 8, "pop80s": 8, "soul_rnb": 7,
          "alt_rock": 7, "heartland_rock": 6, "blues": 6, "bluegrass": 5, "new_wave": 5,
          "jazz_lounge": 4, "instrumental": 4, "gospel": 3, "hiphop": 3}
VOCALS = {"m", "f", "duet", "group", "none"}
FIELDS = ["id", "name", "genre", "vocal", "hometown", "active", "style", "dj_note"]
TOTAL = 226   # 150 roster + a151_bs + 61 added 2026-12-15 + 3 early-90s country (a213-a215) + 2 love-ballad artists (a216-a217) + 2 Minneapolis funk artists (a218-a219) + 5 1980s tribute-soundalike acts (a220-a224) + Denny Z (a225) + Slugbark grunge trio (a226)


def tiny_parse(text):
    items, cur = [], None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^(- |  )(\w+):\s*(.*)$", line)
        if not m:
            raise ValueError("cannot parse: " + line)
        if m.group(1) == "- ":
            cur = {}
            items.append(cur)
        v = m.group(3).strip()
        if v.startswith('"'):
            v = json.loads(v)
        cur[m.group(2)] = v
    return items


def load():
    text = open(PATH, encoding="utf-8").read()
    try:
        import yaml
        return yaml.safe_load(text), "PyYAML"
    except ImportError:
        return tiny_parse(text), "tiny parser"


def main():
    arts, parser = load()
    errs = []
    ids, names = set(), set()
    for a in arts:
        i = a.get("id", "?")
        for f in FIELDS:
            if a.get(f) in (None, ""):
                errs.append(f"{i}: missing {f}")
        if i in ids: errs.append(f"duplicate id {i}")
        ids.add(i)
        if a.get("name", "").lower() in names: errs.append(f"duplicate name {a.get('name')}")
        names.add(a.get("name", "").lower())
        if not re.match(r"^a\d{3}_[a-z0-9_]+$", str(i)): errs.append(f"{i}: bad id format")
        if a.get("genre") not in SHARES: errs.append(f"{i}: bad genre {a.get('genre')}")
        if a.get("vocal") not in VOCALS: errs.append(f"{i}: bad vocal {a.get('vocal')}")
        m = re.match(r"^(\d{4})-(\d{4})$", str(a.get("active", "")))
        if not m: errs.append(f"{i}: bad active")
        else:
            s, e = int(m[1]), int(m[2])
            if not (1955 <= s <= e <= 1993): errs.append(f"{i}: years out of range {s}-{e}")
        n = len(str(a.get("style", "")).split())
        if not 8 <= n <= 16: errs.append(f"{i}: style has {n} words")
    nums = [int(str(a["id"])[1:4]) for a in arts if re.match(r"^a\d{3}", str(a.get("id", "")))]
    if nums != list(range(1, len(nums) + 1)): errs.append("ids not sequential from 001")
    if len(arts) != TOTAL: errs.append(f"expected {TOTAL} artists, got {len(arts)}")
    cnt = Counter(a.get("genre") for a in arts)
    print(f"parser: {parser}; artists: {len(arts)}")
    for g, s in SHARES.items():
        print(f"  {g:15s} {cnt.get(g, 0):3d}  (target {TOTAL * s / 100:.1f})")
        if cnt.get(g, 0) < 4: errs.append(f"genre {g} has fewer than 4")
    print("vocals:", dict(Counter(a.get("vocal") for a in arts)))
    for e in errs: print("ERROR", e)
    print("OK" if not errs else f"{len(errs)} errors")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
