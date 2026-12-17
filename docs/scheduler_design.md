# Survivor Radio: scheduler design (M2)

This is the spec for `SRS_Scheduler.lua`, a **pure Lua 5.1** module (Kahlua: no `goto`, no `//`, no bitwise operators,
no `os`/`io`, and no PZ API). It decides what airs next. The server (or the SP host) calls it, and it is tested
outside the game by `pipeline/sim_schedule/`. The content vocabulary is in `content/SCHEMA.md`.

## API
```lua
local S = SRS_Scheduler.new(catalog, state)   -- catalog = SRS_Catalog; state = persistent plain table (ModData)
local unit = S:next(ctx)                      -- returns the next unit to air
-- unit = { id = "<clip id>" | nil, kind = "song" | "dj" | "jingle" | "silence", ms = <duration>, reason = "<short debug string>" }
```
- **`state`** holds only plain tables, strings, numbers and booleans, so ModData can save it. `new()` fills in
  missing fields, so an empty table is a valid first state. Everything the scheduler remembers lives in `state`:
  RNG seed, histories, story progress, DJ mode, the unit queue, last-report times.
- **`ctx`**, built by `Context.lua` each call:
  ```lua
  { hour = 13.5,            -- game hour, 0 <= hour < 24 (float)
    day = 12,               -- days survived (integer, starts at 0)
    weather = {rain=true},  -- set of active conditions: clear rain storm fog snow hot cold
    season = "summer",      -- spring summer fall winter
    power = "on", water = "on",
    events = {"power_off"}, -- events that happened since the last call (may be empty)
    talk = 1.0,             -- sandbox talk multiplier: 0.5 = less talk, 1.5 = more
    sleepMode = "automation" -- "automation" | "deadair" | "mix"
  }
  ```
- **`kind = "silence"`** means dead air. The client plays nothing for `ms` and stops suppressing the radio's own static,
  so you hear real static. Default `ms` is 60000.
- **RNG:** Park–Miller minimal standard, `seed = (seed * 16807) % 2147483647`. It's exact in doubles. The seed is stored
  in `state.seed`, so a run is deterministic for a given state and ctx sequence. Never use `math.random`.

## DJ modes (`state.mode`)
`awake` → `break` (short break) → `awake` … → `asleep` → `awake`

- **Daily plan:** made when the day changes and stored in `state.plan[day]`, using the RNG.
  - wake hour: uniform 7.0–9.0
  - sleep hour: uniform 23.0–26.0 (past 24 means early next morning)
  - 0–2 short breaks: a start hour inside 10–20, lasting 0.5–1.5 game hours
- **Falling asleep:** when awake and the hour passes the sleep time, queue `signoff_sleep`, then switch to `asleep`.
- **Asleep:**
  - `automation`: songs only. Every 4 songs or so, an `automation_id` clip. The energy target is lowered by 0.5.
  - `deadair`: silence units.
  - `mix`: each sleep picks automation (70%) or dead air (30%).
- **Waking:** when the hour reaches the wake time, queue `signon` (prefer clips whose conditions match), then switch to `awake`.
  No `greeting` for 2 game hours after a sign-on.
- **Short break:** when it starts, queue `break_out`, then play automation music. When it ends, queue `break_back`.
- **Missed transitions:** if a long gap means the clock jumps past a transition (for example the player slept), apply the
  transition once at the next call. Never replay a missed sequence.

## Breaks while awake
`state.songsSinceBreak` counts songs since the last talk. At each song boundary, the chance of a break is:

| songs since break | 0 | 1 | 2 | 3+ |
|---|---|---|---|---|
| p(break) | 0 | 0.25 | 0.6 | 1.0 |

Multiply by `ctx.talk`, capped at 1.0. With talk = 1.0 this gives about 30% of song boundaries with no talk.

**What a break holds**, queued in this order, then the next song:
1. **Backsell** of the previous song, p = 0.2: `backsell`, generic.
2. **Main segment**: pick one, in this priority order:
   1. **Event:** any pending `ctx.events` that has an eligible `event` clip. Events also force a break at the next song boundary.
   2. **Greeting:** if the time of day changed since the last greeting, and there's been no sign-on in the last 2 game hours.
   3. **Station ID:** if there's been none for 1.5 game hours. It can be combined: an ID may follow another main segment.
   4. **Weather:** if the weather set changed since the last report, or it's been 4+ game hours. Needs an eligible `weather` clip.
   5. **Story beat:** p = 0.5 when an arc's next step is eligible and no story beat aired on this game day.
   6. **Otherwise, a weighted pick:**

      | category | weight |
      |---|---|
      | `banter` | 40 |
      | `tip` | 15 |
      | `roof_report` | 10 (day only) |
      | `ham` | 10 |
      | `humor` | 10 |
      | `lore` | 8 |
      | `dedication` | 7 |

      Skip categories with no eligible clip.
3. **Intro**, p = 0.33. Pick the next song **first**. If it has an eligible `intro` with `for_song`, use it. Otherwise use a generic `intro`
   (no `for_song`) half the time.

## Picking a song
1. **Hard exclusions:**
   - The song is in the no-repeat window: the last `floor(0.6 * #songs)` songs played. If that leaves nothing, shrink the window.
   - The artist is among the last 8 songs.
   - Both of the last 2 songs had the same genre as this one.
   - `source = "tape"` and `ctx.day < 41`.
   - The energy differs from the last song's by more than 2.
2. **Weight** = product of these factors:
   - **Fit** for time of day (`tod`), `weather`, `season` and `phase`: a match gives `M`, `any` gives 1.0, a mismatch gives `X`.

     | tag | M | X |
     |---|---|---|
     | tod | 1.5 | 0.3 |
     | weather | 1.6 | 0.5 |
     | season | 1.3 | 0.6 |
     | phase | 1.3 | 0.25 |

     For weather, a song matches if any of its listed weather values is in `ctx.weather`.
   - **Energy:** `exp(-((e - target)^2) / 2)`, then × 0.5 if `|e - lastEnergy| == 2`.
     The target is interpolated linearly through hour → value:
     `0→1.5, 5→1.5, 7→2.5, 10→3.5, 13→4, 16→4, 19→3, 22→2, 24→1.5` (minus 0.5 while asleep or on automation).
   - **Genre balance:** `clamp(sqrt(targetShare / max(recentShare, 0.01)), 0.5, 2.0)`. `recentShare` is the share over the last 100 songs.
     `targetShare` comes from the SCHEMA table, which the catalog carries as `SRS_Catalog.genreShare`, or from a table inside the scheduler.
   - **Novelty:** `1 / (1 + 0.5 * playCount)`.
3. **Draw** one song at random by weight.

## Picking a DJ clip (any category)
1. **Eligible** when:
   - the category matches
   - every condition tag matches ctx (`any` always matches; `days=N-M`, `power`, `water`, `event`)
   - `once` clips haven't played yet
   - `arc` clips are the next step of their arc
   - `for_song`/`after` clips are only picked through their own rules
2. **Weight** = `weight × specificity × recency`:
   - **specificity:** × 2 for each non-`any` condition that matches (specific beats generic: a rainy-morning greeting wins when it's raining in the morning)
   - **recency:** 0.05 if the clip is among the last 150 DJ clips, otherwise 1.0
3. **After picking** a clip with an `after` follower, queue the follower straight away.

## Saved state (summary)
- `seed`, `mode`, `plan`, `queue` (pending units)
- `songHist` (ring of song ids), `djHist` (ring of DJ ids)
- `playCount[id]`
- `artistHist` and `genreHist` (rings)
- `lastEnergy`
- `arcStep[arc]`, `onceDone[id]`
- `last` times in game hours: `greeting`, `station_id`, `weather`, `story` (day), `signon`
- `lastWeatherKey`, `lastTod`, `songsSinceBreak`, `pendingEvents`

**Ring cap:** `songHist` up to 0.6 × #songs, `djHist` 150, the rest 100.

## Simulator acceptance (`pipeline/sim_schedule/`)
**Setup:** 30 game days with a synthetic catalog of about 1,760 songs and 2,000 DJ clips, tagged with realistic distributions, plus the real pilot catalog.
- **Time:** advance game time by `unit.ms` (1 real hour = 24 game hours).
- **Scripted weather:** rain on days 3–4, fog on day 6, a storm on day 9, cold from day 20, snow from day 25.
- **Scripted events:** power off on day 12, water off on day 15.

**Pass when:**
- There are no song repeats inside the window, and artist and genre separation always hold.
- Talk is **12% ± 2%** of airtime, counting awake time only. Report automation separately.
- About 30% (± 8%) of song boundaries have no talk. About 1 in 3 breaks has an intro, and about 1 in 5 has a backsell.
- The mean song energy per hour bucket follows the target curve, with a correlation above 0.8.
- `signoff_sleep` and `signon` each happen exactly once per game day, at the planned hours (± one unit).
- Every story beat plays once, in order, at most one per day.
- Events produce their clip at the next break after the event.
- Weather clips match the scripted weather.
- Specific greetings win when their conditions match.
- The per-genre share over 30 days is within ± 3 points of the targets.
- The run is deterministic: the same seed gives an identical sequence.

**Also print:** the first game day as a readable rundown (hour, unit, reason), plus a summary table.


## Jingles
`kind = "jingle"` clips (whole files, like DJ clips) replace a `station_id` slot, or an `automation_id` slot while asleep, with probability `CFG.jingleP` (0.5) when an eligible jingle exists (phase respected, DJ-style recency penalty, and the last `jingleNoRepeat` jingles are excluded). Jingle choices use their own RNG stream (`state.jingleSeed`). A jingle unit counts as the ID it replaces for the ID timers. The client treats it as any non-song unit.
