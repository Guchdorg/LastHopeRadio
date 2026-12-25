# Last Hope Radio content schema

Every song and DJ clip is a small text file with tags. The scheduler uses the tags to build the playlist.
Read `bible.md` first. This file defines the format and the tag vocabulary. The vocabularies are **closed**:
use only the listed values, and the validator (`pipeline/content.py`) rejects anything else.

## Budget for 100 hours
| Part | Hours | Count | Typical length |
|---|---|---|---|
| Songs | 88 | about 1,760 | 2:30–3:30 (aim for 3:00; set `form`/`bars` so ACE-Step renders full-length) |
| Song intros (`intro` with `for_song`, for about 40% of songs) plus about 120 generic ones | about 2 | about 800 | 5–12 s |
| Banter and everything else (all other categories) | about 10 | about 1,300 | 15–40 s |

**How breaks feel (scheduler targets):** most breaks are *not* song intros.
- **No talk:** 2–3 songs play back to back. About 30% of song boundaries.
- **Named intro:** about 1 in 3 breaks names the next song. Otherwise the break is banter, weather, a tip or a story beat, sometimes followed by a short generic lead-in.
- **Backsell:** about 1 in 5 breaks looks back at the song that just played ("That was June Halloway…").
- **Banter, lore, humor and story** together make up about half of all talk time.

## Vocabularies
- **genre**, with the catalog share (the playlist quota for the 1,760 songs):

  | genre | share | | genre | share |
  |---|---|---|---|---|
  | `country` | 14% | | `heartland_rock` | 6% |
  | `classic_rock` | 12% | | `blues` | 6% |
  | `soft_rock` | 8% | | `bluegrass` | 5% |
  | `folk` | 8% | | `new_wave` | 5% |
  | `pop80s` | 8% | | `jazz_lounge` | 4% |
  | `soul_rnb` | 7% | | `instrumental` | 4% |
  | `alt_rock` | 7% | | `gospel` | 3% |
  | | | | `hiphop` | 3% |

- **mood** (1–2): `hopeful` `melancholy` `upbeat` `tense` `tender` `wry` `defiant` `peaceful`
- **energy**: 1 (very calm) to 5 (very driving)
- **tod**, time of day (1+ or `any`): `morning` (06–11) `day` (11–17) `evening` (17–22) `night` (22–06)
- **weather** (1+ or `any`): `clear` `rain` `storm` `fog` `snow` `hot` `cold`
- **season** (1+ or `any`): `spring` `summer` `fall` `winter`
- **phase** (1+ or `any`): `early` (days 1–7) `weeks` (8–40) `months` (41+)
- **themes** (1–3): `home` `road` `love` `loss` `hope` `faith` `work` `friends` `family` `nature` `night` `humor` `memory` `rain` `freedom` `rebuilding` `small_town` `river`
- **vocal**: `m` `f` `duet` `group` `none`
- **source**: `library` (pre-1993 records, the default) or `tape` (post-outbreak "basement tapes", which need `phase: months`)

## Song files: `content/songs/<id>.fms`
These use the `.fms` format from FourierMusic (`FORMAT.md`). The header adds tags, and `ace_render.py` ignores unknown keys.
```
id: s0001_iron_road            # s + 4 digits + _ + slug; unique; never reused
title: Iron Road
artist: a012_rust_county_line   # an id from content/artists.yaml
year: 1987                      # 1955–1993, and within the artist's active years
genre: classic_rock
mood: defiant, upbeat
energy: 5
tod: day, evening
weather: any
season: any
phase: any
themes: road, freedom
vocal: m
source: library
bpm: 140
style: hard rock, heavy distorted electric guitars, driving drums, powerful gritty male vocal, anthemic chorus
seed: 33
form: intro verse chorus verse2 chorus solo bridge chorus outro
...sections with lyrics...
```
Rules:
- `style` is the ACE-Step prompt. Describe instruments, tempo and feel. **Never name real artists or songs.**
- **Lyric lines must be 60 characters or less**: each line becomes one subtitle line.
- Lyrics are about ordinary pre-1993 life. They may resonate with the apocalypse, but they don't mention it, unless `source: tape`.
- No real people, brands or places outside Kentucky's general geography. No profanity stronger than "hell" or "damn". Nothing graphic.

## DJ clip files: `content/dj/<category>.txt`
These use the `@segment` format that `radio/dj_tts.py` reads. Tag lines start with `#:`, so the TTS skips them as comments, and the pipeline reads them.
```
@greet_morning_rain_01
#: category=greeting tod=morning weather=rain phase=any
#: weight=1
Morning, fellow indoor enthusiasts. It's raining on Irvington, which means the roof gutter is
singing again. I put a pot under it. Free water is free water.
```
Tag keys (all optional except `category`):

| key | values | meaning |
|---|---|---|
| `category` | see below | required |
| `tod` `weather` `season` `phase` | the vocabularies above, comma-separated | conditions; `any` is the default |
| `power` | `on` `off` `any` | grid power state |
| `water` | `on` `off` `any` | water mains state |
| `days` | `N-M` or `N-` | inclusive range of game days (the first day is 1); days 1-2 = intern, 3-6 = rookie |
| `event` | `power_off` `water_off` `first_snow` `storm_over` `day3` `day7` `day30` `day100` `helicopter` | fires once, right after the event. `christmas` is different: it airs while the computer's real date is December 25 (any game date), at most once per game day |
| `weight` | number, default 1 | relative pick weight |
| `once` | `yes` | play at most once per save |
| `arc` / `step` | arc name / integer | story beats, played in step order, at most one per game day |
| `for_song` | song id | intro or backsell for that song only |
| `after` | clip id | play directly after that clip (for multi-part breaks) |

Categories:
- `station_id`
- `greeting` (paired with tod and weather)
- `signon`
- `signoff_sleep`
- `break_out`
- `break_back`
- `weather`
- `tip`
- `intro` (with `for_song`, or generic without it)
- `backsell`
- `banter`: general chatter, nerd tangents, musings, small observations (the biggest category)
- `roof_report`: what he sees from the roof with binoculars
- `ham`: shortwave contacts and what they report; some go quiet over time
- `lore`
- `story` (with `arc`/`step`)
- `event`
- `humor`
- `trading_post`: the Last Hope Radio Trading Post, listener swap notes Milo reads out (day or evening)
- `kitchen`: Last Hope Radio Kitchen, one practical cooking or food tip plus a small win or failure (any awake hour)
- `donation`: the Last Hope Radio pledge drive, earnest asks plus anonymous supporter shout-outs; never guilt (any awake hour)
- `milo_minute`: the Milo Minute body, one 60-90 s sincere ramble (world, his life, advice, or a warm story); phase-tagged
- `mm_open`: short bumper that opens the Milo Minute ("It's seven o'clock. This is the Milo Minute.")
- `mm_close`: short bumper that closes it ("That was the Milo Minute. It was four minutes.")
- `mm_promo`: daytime teaser for tonight's Milo Minute; tag `tod=morning`/`day` (airs 08:00-18:00 only)
- `dedication`
- `automation_id` (recorded IDs played while he's asleep)

**The 7 PM slot.** The Milo Minute airs once per game day, at the first break-fill (never mid-song) while the DJ is awake between 19:00 and 21:00 (`CFG.mmHour`, `CFG.mmLateH`): optional backsell, `mm_open`, one `milo_minute` body, `mm_close`, then a song. If the window is missed (asleep, on a break) it is skipped that day; pending events go first. `milo_minute`, `mm_open` and `mm_close` never air outside that slot. `mm_promo` is a normal weighted category, eligible 08:00-18:00, at most every 5 game hours, and never after that day's Minute.

**Jingles** (sung station IDs) are short `.fms` files in `content/jingles/<id>.fms` (id `j` + 3 digits + `_` + slug), rendered like songs (5–12 s, `genre`/`style`, lyrics such as "Last Hope Radio, one hundred point four"). The scheduler uses a jingle for about half of all station-ID slots and for automation IDs. Header keys: `id`, `title`, `genre`, `style`, `bpm`, `seed`, `form`, `phase` (`any`, or `months` for Milo's rough re-sung versions), plus the lyric sections; optional `subtitle` (default "Last Hope Radio, 100.4"). Length must be 5-12 s (`content.py validate` errors outside that). Render with `render_song.py --jingles` (ACE renders at least 10 s; the result is trimmed to the form length). In the catalog they are `kind = "jingle"` clips; the scheduler (`CFG.jingleP` = 0.5) airs one in place of a `station_id`, or an `automation_id` while he sleeps. `content.py validate` also warns when a song's estimated length is outside 150-220 s.

Text rules (TTS: Kokoro `am_puck`):
- Plain sentences, numbers spelled out, no acronyms, no stage directions, no symbols.
- Each sentence becomes one subtitle line, so **keep sentences to 60 characters or less** where you can. The pipeline splits longer ones at commas.
- Intros name the song and the artist naturally: "This is Iron Road, by Rust County Line."

## Artists: `content/artists.yaml`
```yaml
- id: a012_rust_county_line
  name: Rust County Line
  genre: classic_rock          # primary genre (vocabulary above)
  vocal: m
  hometown: Elizabethtown, Kentucky   # a real town is fine; the people are fictional
  active: 1979-1991
  style: gritty bar-band rock, twin guitars, harmonica   # reused in every song's style line
  dj_note: Milo saw them at a county fair when he was twelve.  # one line he can riff on
```
Fictional names only. Check every name against well-known real artists and avoid near-misses.
