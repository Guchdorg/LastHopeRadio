# Shared brief: Last Hope Radio song batch
This is a Project Zomboid (Build 42) radio mod set in Kentucky in July 1993. Project root: <project>.
A GPU queue renders each song file with ACE-Step, so every file must be valid and singable.

READ FIRST:
- content/SCHEMA.md: the tag vocabularies and the song file format
- content/WRITING_GUIDE.md: lyric rules and QC lessons. These are mandatory. Keep lines singable at 6–10 syllables, and at 125 bpm or faster keep lines short.
- content/bible.md: era rules. Nothing after 1993, no real artists, brands or songs, original lyrics only.
- content/artists.yaml: use existing artist ids only, with a matching genre and a year inside the artist's active years. No more than 2 songs per artist.
  Strongly prefer the newer artists, a152 through a212: they have few songs so far, and the older ones already have 5–10 each.
- content/TITLES_USED.txt: never reuse a title.
- 4–5 recent examples, e.g. content/songs/s0760*.fms, s0775*.fms. Match the full header, including `seed`, `bpm`, `style` (name the decade or era), `form`, and the `# est m:ss` line, which must be 150–220 s.

Genre quota per 40 songs:
| genre | songs |
|---|---|
| country | 6 |
| classic_rock | 6 |
| soft_rock | 3 |
| folk | 3 |
| pop80s | 3 |
| soul_rnb | 3 |
| alt_rock | 3 |
| blues | 3 |
| heartland_rock | 2 |
| new_wave | 2 |
| bluegrass | 2 |
| jazz_lounge | 1 |
| instrumental | 1 (no lyrics, vocal: none, as in the existing instrumental files) |
| hiphop | 1 |
| gospel | 1 |

Spread the other tags evenly:
- energy 1–5
- all four tod values, with at least 8 night and 8 morning songs
- a mix of weather, season and themes

ALSO write one Milo intro per song in your intro file, following content/dj/intro_w3.txt:
- id: `@intro_<sNNNN>_01`
- tag line: `#: category=intro for_song=<full song id>`
- 2–4 spoken lines, 12–40 words, naming the title and the artist display name
- no station name
- spoken text only, numbers spelled out
- Milo Pratt's voice: kind, nerdy, dryly funny

Write ONLY your own files. Keep helper scripts in your own scratch folder.

WHEN DONE:
1. Run `python3 pipeline/content.py validate --quiet` and fix all errors and warnings from your files. Six warnings already exist (s0001–s0003, s0652, event_day3_rename_01, lore_station_name_01); ignore those.
2. Append your titles to content/TITLES_USED.txt.
3. Report the files written, the genre counts and the validator result in under 120 words.
