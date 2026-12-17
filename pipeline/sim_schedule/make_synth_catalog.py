#!/usr/bin/env python3
"""Write a synthetic Last Hope Radio catalog (SRS_Catalog.lua format) for scheduler simulation.

About 1,760 songs (genre shares from SCHEMA, about 150 artists, energy tied to genre, mostly-`any` tags)
about 2,000 DJ clips spread over every category, and 12 jingles (3 of them phase months). Deterministic for a given --seed.

    python3 make_synth_catalog.py OUT.lua [--seed N]
"""
import argparse
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from build_catalog import GENRE_SHARE, catalog_lua  # noqa: E402

N_SONGS = 1760
N_ARTISTS = 150
TODS = ["morning", "day", "evening", "night"]
WEATHERS = ["clear", "rain", "storm", "fog", "snow", "hot", "cold"]
SEASONS = ["spring", "summer", "fall", "winter"]
EVENTS = ["power_off", "water_off", "first_snow", "storm_over", "day3", "day7", "day30", "day100", "helicopter"]

# Mean energy per genre (1 calm .. 5 driving).
GENRE_ENERGY = {"country": 3, "classic_rock": 4, "soft_rock": 2, "folk": 2, "pop80s": 4, "soul_rnb": 3,
                "alt_rock": 4, "heartland_rock": 4, "blues": 3, "bluegrass": 3, "new_wave": 4,
                "jazz_lounge": 2, "instrumental": 2, "gospel": 3, "hiphop": 4}


def pick_tag(rng, values, p_any, max_n=2):
    """Mostly ['any']; otherwise 1..max_n specific values."""
    if rng.random() < p_any:
        return ["any"]
    return sorted(rng.sample(values, rng.randint(1, max_n)), key=values.index)


def make_songs(rng):
    genres = list(GENRE_SHARE)
    # Artists per genre, proportional to share (at least 3), then topped up to N_ARTISTS.
    counts = {g: max(3, round(GENRE_SHARE[g] * N_ARTISTS)) for g in genres}
    while sum(counts.values()) != N_ARTISTS:
        g = rng.choice(genres)
        counts[g] += 1 if sum(counts.values()) < N_ARTISTS else -1
        counts[g] = max(3, counts[g])
    artists, n = {}, 0
    for g in genres:
        artists[g] = [f"a{n + k:03d}_{g}_{k}" for k in range(counts[g])]
        n += counts[g]
    quota = {g: round(GENRE_SHARE[g] * N_SONGS) for g in genres}
    while sum(quota.values()) < N_SONGS:
        quota[rng.choice(genres)] += 1
    while sum(quota.values()) > N_SONGS:
        quota[rng.choice(genres)] -= 1
    clips = []
    i = 0
    for g in genres:
        for _ in range(quota[g]):
            i += 1
            sid = f"s{i:04d}_{g}"
            energy = max(1, min(5, round(rng.gauss(GENRE_ENERGY[g], 0.9))))
            tape = rng.random() < 0.02
            tags = {
                "title": f"Song {i}", "artist": rng.choice(artists[g]), "genre": g, "energy": energy,
                "vocal": rng.choice(["m", "f", "duet", "group", "none"]),
                "source": "tape" if tape else "library", "year": rng.randint(1955, 1993),
                "mood": [rng.choice(["hopeful", "melancholy", "upbeat", "tense", "tender", "wry"])],
                "tod": pick_tag(rng, TODS, 0.6),
                "weather": pick_tag(rng, WEATHERS, 0.75),
                "season": pick_tag(rng, SEASONS, 0.75),
                "phase": ["months"] if tape else pick_tag(rng, ["early", "weeks", "months"], 0.85, 1),
                "themes": [rng.choice(["home", "road", "love", "loss", "hope", "river"])],
                "artist_name": "Artist",
            }
            fr = random.Random(sid)          # own stream: features don't reshuffle the rest of the catalog
            tags["feat"] = sorted(k for k, p in (("vocal", 0.9), ("male", 0.45), ("female", 0.35), ("slow", 0.3),
                                                ("fast", 0.3), ("fiddle", 0.25), ("guitar", 0.6)) if fr.random() < p)
            clips.append({"id": sid, "kind": "song", "ms": rng.randint(150, 220) * 1000,
                          "sound": "SRS_" + sid, "tags": tags, "lines": []})
    rng.shuffle(clips)
    return clips


class DJ:
    def __init__(self, rng):
        self.rng = rng
        self.clips = []
        self.n = 0

    def add(self, cat, tags=None, short=False, cid=None, secs=None):
        self.n += 1
        cid = cid or f"{cat}_{self.n:04d}"
        t = {"category": cat}
        t.update(tags or {})
        ms = secs if secs else self.rng.randint(5, 12) if short else self.rng.randint(15, 40)
        self.clips.append({"id": cid, "kind": "dj", "ms": ms * 1000 + self.rng.randint(0, 999),
                           "sound": "SRS_" + cid, "tags": t, "lines": []})
        return cid


def make_dj(rng, song_ids):
    d = DJ(rng)
    # Station IDs, automation IDs, sign-offs, breaks.
    for _ in range(25):
        d.add("station_id", short=True)
    for _ in range(40):
        d.add("automation_id", short=True)
    for _ in range(14):
        d.add("signoff_sleep", {"tod": rng.choice([["night"], ["evening", "night"], ["any"]])})
    d.add("signoff_sleep", {"power": "off"})
    for _ in range(12):
        d.add("break_out", short=True)
        d.add("break_back", short=True)
    # Sign-ons: generic morning, weather variants, power/water variants.
    for _ in range(8):
        d.add("signon", {"tod": ["morning"]})
    for w in ["rain", "fog", "snow", "cold", "storm", "hot"]:
        for _ in range(3):
            d.add("signon", {"tod": ["morning"], "weather": [w]})
    for _ in range(4):
        d.add("signon", {"power": "off"})
    for _ in range(3):
        d.add("signon", {"water": "off"})
    for _ in range(4):
        d.add("signon")
    # Greetings: per tod generic, per tod and weather specific.
    for tod in TODS:
        for _ in range(3):
            d.add("greeting", {"tod": [tod]})
        for w in ["rain", "storm", "fog", "snow", "cold", "hot"]:
            for _ in range(3):
                d.add("greeting", {"tod": [tod], "weather": [w]})
    for _ in range(3):
        d.add("greeting")
    # Weather reports per condition.
    for w in WEATHERS:
        for _ in range(12):
            d.add("weather", {"weather": [w]})
    for _ in range(6):
        d.add("weather")
    # Tips.
    for _ in range(60):
        d.add("tip", {"phase": pick_tag(rng, ["early", "weeks", "months"], 0.7, 1)})
    for _ in range(15):
        d.add("tip", {"power": "off"})
    for _ in range(15):
        d.add("tip", {"water": "off"})
    for _ in range(5):
        d.add("tip", {"power": "on"})
        d.add("tip", {"water": "on"})
    for _ in range(10):
        lo = rng.randint(0, 30)
        d.add("tip", {"days": {"min": lo, "max": lo + rng.randint(5, 40)}})
    # Intros: for ~40% of songs, plus 120 generic. Backsells.
    for sid in rng.sample(song_ids, round(len(song_ids) * 0.4)):
        d.add("intro", {"for_song": sid}, short=True)
    for _ in range(120):
        d.add("intro", short=True)
    for _ in range(50):
        d.add("backsell", short=True)
    # Ordinary categories.
    def bulk(cat, n, p_any=0.7, extra=None):
        for _ in range(n):
            tags = {"tod": pick_tag(rng, TODS, p_any), "weather": pick_tag(rng, WEATHERS, 0.9)}
            tags = {k: v for k, v in tags.items() if v != ["any"]}
            if extra:
                tags.update(extra(rng))
            d.add(cat, tags)
    bulk("banter", 320, 0.8)
    bulk("roof_report", 70, 0.5)
    bulk("ham", 70, 0.8)
    bulk("humor", 100, 0.9)
    bulk("trading_post", 60, 0.9)
    bulk("kitchen", 60, 0.9)
    bulk("donation", 50, 0.9)
    bulk("lore", 80, 0.9)
    bulk("dedication", 60, 0.9)
    # Milo Minute: promos (daytime), open/close bumpers, phase-tagged 60-90 s bodies.
    for _ in range(6):
        d.add("mm_promo", {"tod": ["morning", "day"]}, short=True)
    for _ in range(4):
        d.add("mm_promo", {"tod": ["day"]}, short=True)
    for _ in range(5):
        d.add("mm_open", short=True)
        d.add("mm_close", short=True)
    for ph in ("early", "weeks", "months"):
        for _ in range(8):
            d.add("milo_minute", {"phase": [ph]}, secs=rng.randint(60, 90))
    # Two story arcs of five steps.
    for arc in ("static", "ledger"):
        for step in range(1, 6):
            d.add("story", {"arc": arc, "step": step, "once": True}, cid=f"story_{arc}_{step:02d}")
    # Events: several clips each; some also constrained by time of day.
    for ev in EVENTS:
        for k in range(6):
            tags = {"event": ev}
            if k >= 4:
                tags["tod"] = [rng.choice(TODS)]
            d.add("event", tags)
    # First-week arc. Intern clips (days 1-2): the only DJ clips (besides events) allowed on days 1-2, so every
    # slot type the sims touch needs a few. Rookie clips (days 3-6): boosted over generic clips on those days.
    I = {"days": {"min": 1, "max": 2}}
    for cat, n in (("signon", 4), ("signoff_sleep", 3), ("break_out", 3), ("break_back", 3), ("automation_id", 4),
                   ("station_id", 3), ("greeting", 4), ("weather", 4), ("banter", 10), ("tip", 5), ("intro", 6),
                   ("backsell", 3)):
        for _ in range(n):
            d.add(cat, dict(I), short=cat in ("break_out", "break_back", "station_id", "automation_id", "intro", "backsell"))
    # Intern clips for categories that are unlocked later must never air on days 1-2 (the unlock days win).
    for cat in ("kitchen", "trading_post", "ham"):
        d.add(cat, dict(I))
    Rk = {"days": {"min": 3, "max": 6}}
    for cat, n in (("banter", 12), ("tip", 6), ("ham", 4), ("humor", 4), ("lore", 3), ("roof_report", 3),
                   ("dedication", 3), ("greeting", 3), ("weather", 3), ("station_id", 3)):
        for _ in range(n):
            d.add(cat, dict(Rk), short=cat == "station_id")
    for cat in ("kitchen", "trading_post", "donation"):
        for _ in range(3):
            d.add(cat, dict(Rk))
    # Long-form pieces: a head plus 2-3 `after` parts, ~30 s each.
    for i in range(12):
        prev = d.add("longform", {"days": {"min": 3}}, cid=f"longform_{i:02d}_1", secs=30)
        for k in range(2, 3 + i % 2 + 1):
            prev = d.add("longform", {"after": prev}, cid=f"longform_{i:02d}_{k}", secs=30)
    # Station mentions (`brand`, derived from the text in the real pipeline): IDs plus some intros/greetings.
    br = random.Random("brand")
    for c in d.clips:
        cat = c["tags"]["category"]
        if cat in ("station_id", "automation_id") or (cat in ("intro", "greeting", "donation") and br.random() < 0.15):
            c["tags"]["brand"] = True
    # Backsells / generic intros that describe the song (`match`).
    for i, m in enumerate((["vocal"], ["vocal", "male"], ["slow"], ["fiddle"], ["guitar"], ["fast"]) * 2):
        d.add("backsell", {"match": m}, short=True, cid=f"backsell_match_{i:02d}")
        d.add("intro", {"match": m}, short=True, cid=f"intro_match_{i:02d}")
    # Lead-in clips ("here's a song for you"): must be the last talk before a song.
    heads0 = set([c["id"] for c in d.clips if c["tags"]["category"] == "banter"][:20])   # get followers below
    for c in d.clips:
        if c["tags"]["category"] in ("dedication", "banter", "greeting") and c["id"] not in heads0 \
                and d.rng.random() < 0.25:
            c["tags"]["lead"] = True
    # A few `after` follower pairs (multi-part breaks).
    heads = [c["id"] for c in d.clips if c["tags"]["category"] == "banter"][:20]
    for h in heads:
        d.add("banter", {"after": h}, cid=h + "_part2")
    # Hal Whitaker (voice=hal): generic clips plus the calendar-arc beats, and Milo's first words (milo0)
    for cat, n in (("station_id", 8), ("greeting", 8), ("weather", 8), ("bulletin", 8), ("intro", 14),
                   ("backsell", 10), ("banter", 8), ("tip", 6)):
        for i in range(n):
            t = {"voice": "hal"}
            if cat == "intro" or (cat == "station_id" and i < 4):
                t["lead"] = True
            if cat == "station_id":
                t["brand"] = True
            d.add(cat, t, cid=f"hal_{cat}_{i + 1:02d}")
    for arc, n, lead in (("hal1", 10, {10}), ("hal2", 4, {3, 4}), ("milo0", 3, {1, 3})):
        for k in range(1, n + 1):
            t = {"arc": arc, "step": k, "once": True}
            if arc != "milo0":
                t["voice"] = "hal"
            if k in lead:
                t["lead"] = True
            d.add("handoff", t, cid=f"handoff_{arc}_{k:02d}")
    return d.clips


def make_jingles(rng):
    """12 sung jingles: 9 for any phase, 3 rough Milo versions for phase months. 5-12 s."""
    out = []
    for i in range(1, 13):
        cid = f"j{i:03d}_jingle_{i}"
        months = i > 9
        out.append({"id": cid, "kind": "jingle", "ms": rng.randint(5, 12) * 1000 + rng.randint(0, 999),
                    "sound": "SRS_" + cid, "tags": {"title": f"Jingle {i}", "genre": "country",
                                                    "phase": ["months"] if months else ["any"]},
                    "lines": [{"ms": 300, "text": "[img=music] Last Hope Radio, 100.4 [img=music]"}]})
    for i in range(13, 21):     # Hometown 100.4 package (era=hometown): before the rename only
        cid = f"j{i:03d}_hometown_{i}"
        out.append({"id": cid, "kind": "jingle", "ms": rng.randint(6, 10) * 1000 + rng.randint(0, 999),
                    "sound": "SRS_" + cid, "tags": {"title": f"Hometown {i}", "genre": "soft_rock",
                                                    "phase": ["any"], "era": "hometown"},
                    "lines": [{"ms": 300, "text": "[img=music] Hometown 100.4 [img=music]"}]})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    songs = make_songs(rng)
    dj = make_dj(rng, [s["id"] for s in songs])
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    jingles = make_jingles(rng)
    Path(a.out).write_text(catalog_lua(songs + dj + jingles, header="SYNTHETIC catalog for scheduler simulation."))
    print(f"{len(songs)} songs, {len(dj)} dj clips, {len(jingles)} jingles -> {a.out}")


if __name__ == "__main__":
    main()
