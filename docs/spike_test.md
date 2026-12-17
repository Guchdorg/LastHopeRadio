# SurvivorRadioSpike in-game checklist

Mod: `~/Zomboid/mods/SurvivorRadioSpike` (symlink to `<project>/spike/Contents/mods/SurvivorRadioSpike`).
Log: `~/Zomboid/console.txt`. Every mod line starts with `[SRS]`. Filter with `grep '\[SRS\]' ~/Zomboid/console.txt`.
Rebuild audio/catalog any time: `python3 <project>/spike/build_spike.py`.

Playlist loop: `dj_signon (20.3s) -> song_satellite_summer (124s) -> dj_intro_iron_road (15.2s) -> song_iron_road (6 segments of 20s, last 3s) -> dj_tip_helicopter (20.5s) -> song_brick_by_brick (128s) -> dj_signoff_night (19s)`. One full loop is about 6 minutes.

## 0. Setup
## Without debug mode (hotkeys)
Debug mode is optional. Hold **Shift** and press:
- **F7**: status, written to console.txt and shown above your character
- **F8**: switch format (ogg → mp3 → opus), starting with the next clip
- **F9**: skip to the next clip
- **F10**: memory stress test (about 40 s). Run `ps -o rss= -p $(pgrep -f ProjectZomboid64)` before and after.

Without debug mode you can't spawn items, so find a radio in a house or use a car radio.

1. Add `-debug` to the Steam launch options. Start the game, enable "Survivor Radio Spike" in Mods, start a NEW singleplayer game (so the channel registers fresh).
2. Open the debug console (the in-game debug menu has a Lua console; or `F11`/Lua window in debug mode) and run `SRS.status()`.
3. Expect in console.txt:
   - `[SRS] [station] registered channel at 100400`
   - `[SRS] [station] narrowed emergency channel range to 88000..100200`
   - `[SRS] [station] emergency freq=... survivor freq=100400` (the emergency freq must not be 100400)
   - `[SRS] client loaded`, then `[SRS] [station] seq=1 id=dj_signon ms=20320`
   - Also vanilla `name = Survivor Radio, freq = 100400 ...` from DynamicRadio.
   - If you instead see `no cached channel` or `DynamicRadio.channels not found`, report it.
4. Spawn a radio: debug menu item spawner, add a "Radio" style item (a handheld/walkie-style FM radio and a "Home radio"/HAM radio if available). Turn it on, tune to 100.4 (frequency 100400), raise the volume.

## 1. World radio (placed on the floor)
1. Place the radio on the ground, turn on, tune to 100.4, stand nearby.
2. Observe: DJ sign-on audio plays within about 1 s of the item changing. Look for `[SRS] start SRS_dj_signon_ogg handle=<nonzero>`.
3. Note whether the vanilla `RadioStatic` hiss is audible underneath, and whether the subtitle "Survivor Radio: dj_signon" appears over the radio (this is the airing `RadioLine`). Note whether the vanilla talk sound (RadioTalk blip) plays while the line shows.
4. Lines to check: `stopSoundByName(RadioStatic) ok=true ret=...` (limited to 40 lines). `ret` non-zero means the vanilla loop existed and was stopped. If static still audible or you hear repeated zaps (RadioZap) the silencing fails or fights the device's restart logic: note it.
5. If `playSoundImpl(...,nil) ok=false` or `FAILED to play` appears, copy that line. `playMode` in `SRS.status()` shows which call worked (`impl` or `plain`).
6. Walk away: sound should fade with distance (distanceMax 25) and stop beyond about 16 tiles (device emitter freed): expect `deactivate device (noemitter)` or `(gone)` and `stop handle ... ok=true`. Return: expect `late join ... -> bed` (loud static bed) until the next item starts, then normal playback.
7. Turn the radio off: `deactivate device (off)`. Change channel: `(channel)`. Both should silence our audio at once.

## 2. Handheld
Pick the radio up (inventory, then equip in hand). Repeat tests 1.2 to 1.7. Check that playback follows the character, and note whether moving indoors/outdoors muffles it. Run `SRS.status()`: the device line should show `active=true(ok)` and a nonzero handle.

## 3. Car radio
Get in a vehicle with a working radio (debug: spawn a car, add key, start). Tune the car radio to 100.4. Observe playback and whether the vanilla `VehicleRadioStatic`/`VehicleRadioProgram` bleeds through (see `stopSoundByName(VehicleRadio...` lines). Exit the car: sound should stop (or move to the parked car's emitter if you stand near).

## 4. Headphones
Put headphones on a radio (right-click radio > add headphones, headphones in inventory). `SRS.status()` shows `headphones=<n>`. Observe: does our audio still play out loud in the world (bad: should be private), is it silent, or is it audible only to you? Note which.

## 5. Formats
Run, in order, waiting for the next item after each:
1. `SRS.setFormat("mp3")` (low-bitrate 11 kHz mono). Expect `start SRS_..._mp3 handle=<nonzero>`. Note the sound quality.
2. `SRS.setFormat("opus")`. Expect either audio or `FAILED to play` / handle 0 plus a vanilla "couldn't find ... sound" error; either result is an answer. Static bed may play instead if opus fails (check `bed handle=`).
3. `SRS.setFormat("ogg")` back to normal. `SRS.skip()` forces the next item immediately.
Report which formats make sound and any decode stalls (a freeze when an item starts; compare timestamps on `start` lines).

## 6. Segment gaps (song_iron_road)
1. Set the format you want to test, `SRS.skip()` until `id=dj_intro_iron_road`, then listen to `song_iron_road_s00` to `_s05` back to back.
2. Station log: `seq=N id=song_iron_road_s00 ms=20000` ... `_s05 ms=3000`, 20 s apart. Listen at each boundary for a gap, click or overlap (the scheduler is real-time and polled every 200 ms, so expect about 0-200 ms of slop plus start latency). Repeat in `mp3` format to hear MP3 encoder-delay gaps. Rate each boundary: seamless, small gap, big gap.
3. Compare client `start` timestamps in console.txt to see actual spacing.
4. Late join: toggle the radio off and on mid-segment. Expect `late join ... -> bed` until the next segment, then audio resumes at the segment start.

## 7. Memory stress
1. Note baseline: `ps -o rss= -p $(pgrep -f ProjectZomboid64)` (kB).
2. Run `SRS.stress()` (stand anywhere; turn the radio off first so only the stress clips play).
3. Console prints `stress N/20 stress_NN_ogg handle=...` every 2 s, then `stress stopped`. Each file is the 124 s 22 kHz mono song, about 5.5 MB decoded if FMOD decodes fully to RAM. Run the `ps` command after about every 5 clips and again at the end, then wait one minute and run it once more.
4. Interpretation: growth of roughly 5 MB per clip (about 110 MB total) that never drops back means files are decoded to RAM and cached forever (as the API notes predict). Flat RSS means they are streamed or freed. Also note the time it takes for the first play of each clip (a stutter).
5. To see whether the same file played again costs memory: run `SRS.stress()` again. RSS should not grow (cached path).

## 8. Dedicated server, two clients (brief)
1. Copy/link the mod into the server's mods folder, add `SurvivorRadioSpike` to `Mods=` in the server ini, then start with `start-server.sh`.
2. Join with two clients on the same host (or LAN). Both place or hold a radio at 100.4 near each other.
3. Server log: `[SRS] [station] station loaded (isServer=true)`, `seq=` lines. Client log: `sync sent ok=true`, then `now seq=...`.
4. Observe: both hear the same item at about the same time (offset under a second); `SRS.skip()` on one client skips for both; no double playback (watch for `falling back to playSound(name)` which would send network packets).
5. Late joiner: join mid-song, expect `late join -> bed` then synced start at the next item.

## v4: static suppression and subtitles
Rebuilt with `build_spike.py` and installed with `spike/install.sh` (real copy; re-run after any change).
Listen and look for, on a floor radio first, then a held radio, TV and car radio:
1. Tune to 100.4: no radio hiss and no garbled talk blips under the DJ or songs. Our audio plays at the usual level.
2. Tune away (or turn off): the vanilla static comes back (with its zap) on its own. Tune back: it goes quiet again within a moment (one short blip on tune is acceptable).
3. Subtitle lines appear above the radio (or above you for a held radio) as the DJ speaks. DJ lines are plain text; songs show the title first, then lyrics with a music icon on each side. Check the icons render (if you see a box or nothing, report it) and that text is not near-black.
4. Shift+F11 toggles subtitles (speech bubble says the new state). Shift+F7/F8/F9/F10 are unchanged. The old mute toggle is gone.
5. Iron Road plays as 6 segments; lyric lines should continue across the segment boundaries.
Note that line timing is approximate (spread by character count / evenly over the song), so it will drift from the audio. Brick by Brick has many lines, so a few may stack quickly.

Log lines to grep (`grep '\[SRS\]' ~/Zomboid/console.txt`):
- `placeholder re-arm` (first 20 only). Many of these after the first seconds, or a repeating pattern every ~500 ms, means DeviceData is still starting its own sound.
- `placeholder ... returned 0` : a sound script name was missing for that device type.
- `placeholder playSoundImpl(... ) error` : the call threw.
- `subtitle (AddDeviceText|SayRadio rgb=... ok=...)` (first 10 only) and `subtitle show failed`.
- `deactivate device (...)`, `start SRS_...`, `FAILED playSoundImpl`.

## What to report back
- Which of ogg/mp3/opus play; audible quality.
- Whether the static/talk bleed-through can be silenced (section 1.4).
- Subtitles shown or not.
- Headphone behaviour; car radio behaviour.
- Segment boundary quality.
- RSS growth per clip.
- Any `[SRS]` line containing `error`, `FAILED` or `WARNING`.
- Whether the in-game tuner could select exactly 100.4.
