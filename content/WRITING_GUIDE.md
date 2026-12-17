# Writing guide: 10-hour pilot batch (M3)

Read `bible.md`, then `SCHEMA.md`, then this guide. The pilot examples in `content/songs/` and `content/dj/` show the target
quality and voice. After writing, run `python3 pipeline/content.py validate` and fix every error before reporting.

## Pilot quotas (about 10 h: 180 songs, about 260 DJ clips, 12 jingles)
Songs per writer batch (ids are pre-assigned so batches can't collide):

| batch | genres (count) | song ids |
|---|---|---|
| A | country 26, bluegrass 9 | s0004–s0038 |
| B | classic_rock 22, heartland_rock 11 | s0039–s0071 |
| C | soft_rock 14, pop80s 14, new_wave 9 | s0072–s0108 |
| D | folk 14, gospel 5, blues 11, jazz_lounge 7 | s0109–s0145 |
| E | soul_rnb 13, alt_rock 13, hiphop 5, instrumental 7 | s0146–s0183 |

Use artists from `artists.yaml` whose genre matches. Spread songs across a genre's artists, about 1 to 3 songs each.
Song `vocal` must match the artist's vocal type. `year` must fall within the artist's active years.

## Songs: craft rules
- **Length:** aim for 2:45–3:20. ACE-Step renders `sum(bars of every section in form) × meter × 60 / bpm` seconds.
  Choose `bars` per section so the total lands at 165–200 s, and state the computed length in a header comment:
  `# est 3:05`. The validator warns outside 150–220 s.
- **Form:** real song structures. For example `intro verse chorus verse2 chorus bridge chorus outro`, or with a solo,
  or a pre-chorus. Instrumentals have no lyrics; use sections like `intro theme theme2 bridge theme outro`, and
  `vocal: none`.
- **Lyrics:**
  - Concrete images over abstractions (a screen door, county fair lights, a paper route, a tire swing, a night shift).
  - Each line is 60 characters or less. Verses are 4–8 lines; choruses 4 lines, short and singable, and they repeat word for word.
  - Vary rhyme schemes and sentence lengths across the batch. **Don't reuse a chorus hook or title phrase** from another song
    in your batch or in the existing files. Ban the tired stock: "fire in my soul", "dancing in the rain",
    "heart of gold", "ride or die", "burning bright", "chasing dreams".
  - About 1 in 4 songs should have a line that hits differently in the apocalypse without mentioning it: home, holding on,
    lost friends, the last light on the street, waiting for someone to come back. The rest are just good songs about life.
  - Era: before 1993. No phones in pockets, no internet. Rural and small-town Kentucky textures are welcome; so are cities.
  - Clean: "hell" and "damn" at most. Nothing sexual beyond a kiss. No violence beyond the general, in songs of the time.
- **`style`** (the ACE-Step prompt):
  - Start from the artist's `style`, then add the song's own tempo feel, instrumentation and vocal delivery. 12–30 words.
  - Include the era, e.g. "1970s", "late 80s production".
  - Never name real artists, songs, labels or brands. Never "modern".
- **Tags:** be honest and specific. Most songs have `tod`/`weather`/`season`/`phase` = `any`. Give specific values only
  when the song clearly fits: a sunrise song gets `tod: morning`, a rainy-day song gets `weather: rain`.
  Spread `energy` realistically for the genre (bluegrass breakdowns 4–5, ballads 1–2).
- `seed`: any integer from 1 to 99999, different per song.
- **QC lessons from the first 467 renders (98.5% pass):** the few failures were fast (bpm ≥ 150) wordy bluegrass,
  novelty patter songs with long tongue-twister lines, and songs with 3+ verses of dense text. Keep lines singable
  (6–10 syllables), at fast tempos keep verses to 4 lines, and give the chorus plain repeated words.

## DJ batches
**Batch F, character** (Milo's personality). It also adds the `banter_` and other files' clips:

| category | count |
|---|---|
| `banter` | 30 |
| `roof_report` | 8 |
| `ham` | 8 (a 5-step arc "ohio" continuing Buckeye Bill; it's already step 1 in `ham.txt`, so add steps 2–5, plus 3 standalone contacts) |
| `humor` | 8 |
| `lore` | 6 |
| `dedication` | 6 |
| `story` | the `static` arc steps 3–6, and a new 5-step arc `bigdoug`: the generator's troubles and his fuel runs |

**Batch G, function:**

| category | count |
|---|---|
| `greeting` | 12 (each tod × a few weathers, plus generic) |
| `signon` | 6 |
| `signoff_sleep` | 5 |
| `break_out` | 4 |
| `break_back` | 4 |
| `weather` | 14 (2 per weather value) |
| `tip` | 14 (mix of general, power/water-conditional and season) |
| `event` | 10 (at least 1 per event value) |
| `station_id` | 8 spoken |
| `automation_id` | 6 (recorded IDs that say he's asleep or that this is the overnight tape) |

**Batch H, intros** (after the songs exist):
- `intro` with `for_song` for about 40% of the 180 songs, about 72 total
- 20 generic `intro`
- 20 `backsell`

**DJ rules:**
- Follow the bible's voice, speech rules and branding: about 1 in 4 clips mention "Last Hope Radio" or "one hundred point four".
- One sentence per line, each 60 characters or less.
- Clips are 15–40 s (about 40–100 words). Intros and backsells are 5–12 s.
- Ids are `<category>_<slug>_<nn>`, unique across all files. Put clips in `content/dj/<category>.txt`. **Append to existing
  files; never rewrite clips already there.**
- Use condition tags whenever a clip refers to a state (rain, night, power off, day count).
- Intros name the song and the artist by `name` (from `artists.yaml`) and may use the artist's `dj_note`.
