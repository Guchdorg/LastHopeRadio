#!/usr/bin/env python3
"""Work out the subtitle times of finished songs again from their saved Whisper words (words.json), without audio work.

  relyric.py                     dry run over build/yue2/songs
  relyric.py --write             update "lines" and "dropped_lines" in each meta.json
  relyric.py --songs DIR ...     another song folder
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from srs_common import ensure_main_venv  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--songs", type=Path, default=Path("build/yue2/songs"))
    ap.add_argument("--content", type=Path, default=Path("content/songs"))
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    ensure_main_venv()
    import render_song as R      # first: it puts FourierMusic on the path
    import ace_render
    import content as C
    n = total = heard = est = gone = before = 0
    for path in sorted(a.content.rglob("*.fms")):
        song = C.Song(path, *ace_render.parse(path.read_text()))
        d = a.songs / (song.id or path.stem)
        lines = song.lyric_lines()
        if not lines or not (d / "meta.json").exists() or not (d / "words.json").exists():
            continue
        m = json.loads((d / "meta.json").read_text())
        kept, dropped = R.align_lines(lines, json.loads((d / "words.json").read_text()),
                                      sections=song.lyric_sections(), total_ms=m["ms"])
        assert len(kept) + len(dropped) == len(lines), d.name
        assert all(x["ms"] < y["ms"] for x, y in zip(kept, kept[1:])), f"{d.name}: times out of order"
        n, total, before = n + 1, total + len(lines), before + len(m["dropped_lines"])
        k = sum("est" in x for x in kept)
        heard, est, gone = heard + len(kept) - k, est + k, gone + len(dropped)
        if a.write:
            tmp = d / "meta.json.tmp"
            tmp.write_text(json.dumps({**m, "lines": kept, "dropped_lines": dropped}, indent=1))
            tmp.replace(d / "meta.json")
    print(f"{n} songs, {total} lines: {heard} heard, {est} estimated, {gone} left out (were left out: {before})")


if __name__ == "__main__":
    main()
