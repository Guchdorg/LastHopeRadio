# Survivor Radio (M2 runtime) in-game checklist

Mod folder: `~/Zomboid/mods/SurvivorRadio` (real copy; rebuild and reinstall with `mod/build.sh`).
Log: `~/Zomboid/console.txt`. Every line starts with `[SR]`.

## 0. Setup
1. **Disable the spike mod** ("Survivor Radio Spike") in the Mods list. Both mods register 100.4 and would collide. (`mod/build.sh` does not touch the spike.)
2. Enable **Survivor Radio**. Start a **new** singleplayer game. The frequency is fixed when the save is created, so an old save keeps the channel it already had.
3. Sandbox page "Survivor Radio": check Frequency (100.4), Talk amount, Overnight mode, Subtitle color. For this test set **Debug logging and hotkeys** on.
4. Find a radio (house, car) or use a handheld. Turn it on, tune to **100.4**, raise the volume.

## 1. What to expect in about 20 real minutes
The pilot catalog is tiny (3 songs of 103, 124 and 128 s, and 26 DJ clips), so expect repeats and the same few DJ lines.
- Music airs as consecutive ~30 s segments. You should hear no static, no clicks and no gaps at the segment joins. Listen for a tiny tick every 30 s: that is a segment boundary.
- Between songs the DJ (Milo) talks some of the time, not always. Station IDs, greetings, weather, tips and banter come from the clips that fit the game state (hour, weather, power, water).
- Subtitles appear above the radio: `[img=music] lyric [img=music]` for songs, plain text for the DJ. Amber if you chose Amber.
- **Late join:** switch the radio on mid-song. You should hear normal static until the next segment boundary (up to ~30 s), then music in sync with other radios. Turn on a second radio later and check they match. For a DJ clip you wait for the next unit.
- **Silence units** (dead air, overnight with Overnight mode = Dead air or Mix) should play the radio's own static, not our silence.
- **Pause (SP):** pause the game for 30 s and unpause. The song should resume in step with its subtitles and the station should not skip ahead. Verify that the sound itself pauses; if the song keeps playing while paused and the lyrics lag afterwards, report it.
- Switching the radio off and on, changing the channel, or walking away and back should all re-sync as above. Car radio and a held radio should work too.
- Events: turn power off by waiting, or use the debug menu (power or water shutoff). Expect an `event power_off` log line and a matching DJ clip at the next break.

## 2. Debug hotkeys (only with the Debug sandbox option on)
- **Shift+F7**: status (current unit, elapsed, devices with their waiting/handle state), also shown above your character.
- **Shift+F9**: skip to the next scheduler unit (songs: the rest of the song is skipped).
With Debug off the hotkeys do nothing and there is no speech-bubble feedback.

## 3. Log lines to grep
`grep '\[SR\]' ~/Zomboid/console.txt`
- Startup (always logged): `registered channel at 100400`, `narrowed emergency channel range to 88000..100200`, `station loaded`, `station ready, frequency 100400`, `client loaded` (debug only).
- Problems (always logged): `ERROR`, `FAILED playSoundImpl`, `WARNING: emergency channel collided`, `placeholder ... returned 0`, `subtitle show failed`, `no sound for unit`.
- Debug only: `seq=N kind=song id=... seg=2/4 ms=... reason=...` (every unit/segment), `event <name>`, `now seq=...` (client received), `start SRS_<id>_s02 handle=...`, `late join N ms into seq M: waiting`, `placeholder re-arm`, `subtitle (...)`, `handle N playing=false` (a segment ended), `sync sent`.
- Quick checks: `grep -c 'start SRS_' ` should rise steadily; `grep 'late join'` shows the waiting logic; `grep ERROR` should be empty.

## 4. Open questions this test answers
- Is the segment join audibly gapless?
- Does `isGamePaused()` keep station, subtitles and audio together across a pause?
- Does removing our placeholders during silence/waiting bring the vanilla static back cleanly (no zap loop)?
- Does the day/night DJ routine (sign-off, dead air, sign-on) behave over a full game day? (Use a long day length or the debug time controls.)

## 5. Music duck, volume, note lines
- **Volume:** sound-script base is now 0.42 (was 0.35, about +20%). Max device volume should sound about 20% louder. UI clicks must not distort.
- **Duck:** with SurvivorRadio.DuckGameMusic on (default) and the game soundtrack audible (music volume above 0, music action style as you like):
  1. Tune a radio to 100.4 within about 12 tiles (and inside its volume range), or hold/wear one, or sit in a car with its radio on. Within about 2 s the soundtrack should fall to about 10%.
  2. Turn the radio off, walk away, or hit a dead-air unit: the soundtrack comes back over about 3 s.
  3. Die, quit to menu, or disconnect while ducked: music volume returns to your slider value. Check Options > Sound: the music slider must still show your real value (we never write options).
  4. Turn the sandbox option off: no ducking.
- **Debug log** (Debug sandbox on): `[SR] duck on method=SoundManager.setMusicVolume ...` and `[SR] duck off (reason)`.
- **Note lines:** a music sign appears at 0.5 s into songs and every 6 s during instrumental stretches (Iron Road solo around 1:03 and 1:09). It is a bare `[img=music]` line shown via AddDeviceText/SayRadio; confirm it renders.

## 6. Static text suppression and car radio (session 2)
**Static text.** Tune any radio (floor, held, car) to 100.4 while a song or DJ clip plays and watch above the radio for 30+ s.
- No `<bzzt> <fzzt> <wzzt> <szzt>` lines between our subtitles (the player calls `DeviceData.doReceiveSignal(-1)` every tick while a unit plays, so `signalCounter` never reaches 0).
- During dead air / late-join waiting (nothing of ours playing) vanilla static SOUND and static TEXT are expected again, after up to about 4 s. No garbled RadioTalk should be heard at the switch (the talk placeholder is kept 6 s after our last signal).
- Tune away: normal vanilla static text and sound as before. Watch the zombie-attraction side effect is unchanged (vanilla world sound every 120 ticks while a signal is active).

**Car radio** (enter a car, ignition on, radio on, tune 100.4):
1. Inside: full level, clean. Log (Debug on) shows `start SRS_..._car handle=...` (the `_car` twin; floor/held radios must NOT show `_car`).
2. Step out, stand 1 tile from the car: level drops to about 45% within 0.3 s (no click). Get back in: back to full over 0.3 s. The song must not restart on either transition.
3. Walk away in a line: expected relative level (inverse rolloff, min 2.5, vs a floor radio at min 10): 2 tiles 1.0 (floor 1.0), 5 tiles 0.5 (1.0), 10 tiles 0.25 (1.0), 16 tiles 0.16 (0.63). The car stereo should be clearly quieter by 5 to 10 tiles, and gone at 16 tiles (the game stops any radio emitter beyond 16 tiles, `DeviceData.updateEmitter`). Multiply by 0.45 outside the car.
4. Muffling: no low-pass is applied for car radios (see report); expect only the lower volume. Walking into a building with the car outside should still get the game's normal wall/door occlusion.
5. `grep -c '_car' ~/Zomboid/mods/SurvivorRadio/media/scripts/SurvivorRadio_sounds.txt` equals the number of sounds; no `FAILED playSoundImpl` in console.txt.

**Car windows (drop-off tier and outside level).** Score = windshield 0.35 + rear windshield 0.35 + 0.15 per side window (ids Windshield, WindshieldRear, WindowFront/Middle/RearLeft/Right) that is missing, broken (health 0) or rolled down; capped at 1. Tier: <0.25 `_car` (min 2.5), <0.6 `_carmid` (min 5), else the normal sound (min 10). Outside level = 0.45 + 0.55 x score. Polled every 2 s.
1. Sealed car (all windows up): log `car windows score=0.00 tier=_car`; step out, level 0.45 and steep drop-off.
2. Roll down one side window or smash it (score 0.15): still `_car`, outside level about 0.54. Roll down/smash 2 side windows (0.30): after the next segment boundary (up to 30 s) log shows `playing tier=_carmid`, drop-off gentler. Smash the windshield (0.35+): same tier switch rules, outside level about 0.65+.
3. Smash windshield + rear (0.70): normal sound tier, outside level about 0.84. Remove a window part with the mechanics UI: counts as open.
4. The tier never changes mid-segment (audio must not restart); the outside volume changes smoothly within 0.3 s. Debug on prints `car windows score=... tier=...`.
