# Suppressing RadioStatic / RadioTalk on our channel, and timed subtitles (B42)

Source: static bytecode analysis of `projectzomboid.jar` (disassembler in the scratchpad: `dis.py`, `jp.py`). Nothing in the game install was modified.
"UNTESTED" = needs an in-game check. Names such as `DeviceData.updateEmitter` are the real methods.

---------------------------------------------------------------------------
## 1. Exact device sound logic

### 1.1 Call chain
`DeviceData.update(boolean,boolean)`: power/battery bookkeeping, then `updateMediaPlaying()`, `updateEmitter()`, `updateSimple()`.
`updateSimple()` also calls `updateEmitter()` again when `GameClient.client` is true (so on MP clients it can run twice per update).

Paraphrase of `updateSimple()`: while the counters are non-negative, `voipCounter`, `signalCounter` and `soundCounter` each drop by 1.25 * game-time multiplier per update. It then calls `updateStaticSounds()`, calls `updateEmitter()` on a client, and (if world-sound triggering is on and `soundCounter <= 0`) adds a repeating zombie-attracting world sound and resets `soundCounter` to 300 plus a random 0..300.
`signalCounter` is only ever SET by `doReceiveSignal(dist)` (= 300, only if `isTurnedOn`). `doReceiveSignal` is called from every `AddDeviceText` implementation (see 1.4) unless the text is one of the four static strings `<bzzt> <fzzt> <wzzt> <szzt>` (`ZomboidRadio.isStaticSound`).
The static text path (`updateStaticSounds`) is silent in audio terms: when `nextStaticSound` (random 250..1500) expires and `signalCounter <= 0 && !isNoTransmit && !isPlayingMedia` it calls `parent.AddDeviceText(randomBzztFzzt, 1,1,1, null, null, -1)` (overhead static text only; `isStaticSound` so no `doReceiveSignal`). It never starts a sound.

Paraphrase of `DeviceData.updateEmitter()` (decompiled from the game's Java; not reproduced here):
- On a server it returns immediately. If the device is off, or the nearest listener is more than 16 tiles away, the emitter is released (`cleanSoundsAndEmitter()`), except that a button-click sound already playing is allowed to finish first.
- Otherwise it creates/positions the emitter (`setEmitterAndPos()`), then picks the talk sound (`RadioTalk`, `VehicleRadioProgram` for vehicles, `BroadcastEmergency` if the device is an emergency broadcast; emergency wins).
- Talk start: if `signalCounter > 0` and the talk sound is not playing, it stops the current loop sound, starts the talk sound with `playSoundImpl(talk, null)` and applies the device volume.
- Static start/keep: if there is no loop sound, or `signalCounter <= 0` and the static sound (`RadioStatic`, `TelevisionTestBeep` for TVs, `VehicleRadioStatic` for vehicles) is not playing, it stops/triggers the current loop sound, plays a zap sound (`RadioZap` / `VehicleRadioZap`, not for TVs), and starts the static sound with the device volume.
- Last step: `emitter.tick()`.
Key facts:
* There is no "silent" branch. When the device is on and within 16 tiles, either talk (`signalCounter>0`) or static (`signalCounter<=0`) is started. Nothing consults `isPlayingMedia`, `noTransmit`, channel category, `hasMedia`, or whether anything is "airing".
* The only thing checked for "keep playing" is `emitter.isPlaying(String name)`. In `FMODSoundEmitter`, `isPlaying(String)` compares `Sound.name` (the GameSound script name) over both the `toStart` and `instances` lists. It is NOT tied to `radioLoopSound`.
* `radioLoopSound == 0` forces a static start even when `signalCounter > 0` (the `||` short-circuit at bytecode 288). It becomes 0 in `cleanSoundsAndEmitter()` and in `setChannel(int,boolean)` (which calls `stopSound(radioLoopSound)`, sets it to 0, and plays a Zap).
* Why `stopSoundByName("RadioStatic")` stutters: the handle stays non-zero, `signalCounter <= 0` and `isPlaying("RadioStatic")` is now false, so next update stops (noop), plays `RadioZap` and starts a new static. Repeated per frame = corrupted loop.
* `setEmitterAndPos()` (called by every `updateEmitter`) ends with `if radioLoopSound != 0: setSoundVolume(radioLoopSound, deviceVolume)`. `setSoundVolume(h,v)` is: `if emitter.isUsingParameter(h,"DeviceVolume") return; else emitter.setVolume(h, v)`. So any volume Lua sets on the real static handle is overwritten every update (unless the FMOD event `Object/Radio/Static` uses the `DeviceVolume` parameter; UNKNOWN, parameter lives inside the FMOD bank).
* `EventSound.tick` applies `FMOD_Studio_EventInstance_SetVolume(Sound.volume * clip.effectiveVolume)` whenever it differs from the last applied value.
* `doReceiveSignal` also adds a zombie-attracting `WorldSound` every 120 ticks if `deviceVolume>0` (vanilla behavior for any line).

### 1.3 `isNoTransmit`, media, etc.
* `DistributeTransmission` (per device, matching channel): `if device.isPlayingMedia() || device.isNoTransmit(): return` (it returns from the whole method, not `continue`). So `noTransmit` devices never get a signal (no talk), but static still plays (the static start does not look at noTransmit). It also aborts delivery to later devices in the list, which would break other radios, so do not use it.
* `updateMediaPlaying` plays media text lines through `AddDeviceText` too (same talk path), and between lines static plays. Media does not remove the static loop.
* `channelChangedRecently`, `soundCounterStatic`: written/stored fields, unused by the loop logic above (no effect).

### 1.4 Vehicle / TV / inventory variants
Only the sound names differ (see 1.2): TV static `TelevisionTestBeep`, vehicle `VehicleRadioStatic` / talk `VehicleRadioProgram`, emergency category (per `GetChannelList("Emergency")` containing the device channel; never for TVs) talk `BroadcastEmergency`. `RadioZap` / `VehicleRadioZap` / `TelevisionZap` are played via `playSoundLocal/Send` on tune and when static restarts.
`AddDeviceText` implementations:
* `IsoWaveSignal.AddDeviceText(String,F,F,F,String,String,I[,Z])` (floor radio/TV): `if deviceData!=null && isTurnedOn: if !isStaticSound(text): deviceData.doReceiveSignal(dist); if deviceVolume>0: chatElement.addChatLine(text,r,g,b,UIFont.Medium,volumeRange,"default",1,1,1,1,1,1); if codes!=null: triggerEvent("OnDeviceText", guid,codes,x,y,z,text,this)`. The trailing `boolean` is ignored. Also an `(String,I,I,I,String,String,I[,Z])` 0..255 variant that divides by 255.
* `VehiclePart.AddDeviceText`: same logic with the part's `chatElement`.
* `Radio.AddDeviceText` (inventory): `if !isStaticSound: doReceiveSignal(dist)`; `p = getPlayer()`; if `p!=null && deviceVolume>0 && !p.hasTrait(DEAF)`: `p.SayRadio(text,r,g,b,UIFont.Medium,volumeRange,channel,"radio")`; codes!=null triggers `OnDeviceText` with x,y,z=-1.
* `WaveSignalDevice.AddDeviceText(IsoPlayer,...)` (default method, used by `DistributeToPlayerInternal` for players near a device): `doReceiveSignal` then overhead text on the holder/object `ChatElement`, then `ChatManager.showRadioMessage(text,channel)` (or `showStaticRadioSound`), then `OnDeviceText`.

### 1.5 Channel airing (why airing a line gives RadioTalk)
`RadioChannel.UpdateScripts/update`: `if airingBroadcast != null`: counts down per line; each line's text goes through `ZomboidRadio.SendTransmission -> DistributeTransmission -> device.AddDeviceText -> doReceiveSignal -> signalCounter = 300`. With no airing broadcast nothing is sent, `signalCounter` stays `<= 0` -> static. A broadcast with empty lines sends nothing (static). A line with text always sends -> talk (only the 4 static strings skip `doReceiveSignal`, and then static plays). `getAirCounterMultiplier` is just line pacing of the channel (`RadioChannel`), `setAiringBroadcast` etc. are public and exposed, but none of this changes which sound the device picks. `RadioLine` text/codes do not select the talk sound; there is no silent line type.

---------------------------------------------------------------------------
## 2. Candidates (Lua-exposed? effect)

Exposure: `DeviceData`, `WaveSignalDevice`, `IsoWaveSignal`, `Radio`, `VehiclePart`, `BaseSoundEmitter`/`FMODSoundEmitter`, `ZomboidRadio`, `RadioChannel`, `RadioBroadCast`, `RadioLine`, `IsoPlayer`, `UIFont` are exposed. `ChatElement`, `ChatManager`, `RadioChat` are NOT exposed.

| Candidate | Lua access | Result |
|---|---|---|
| Airing empty/special broadcast | `RadioChannel/RadioBroadCast/RadioLine` exposed | Empty = static; any text = talk. No silent type. Does not work |
| `isPlayingMedia`/`setMediaIndex`/`StartPlayMedia` | public | Media lines use the same talk path; static still plays between; also requires media item. Does not work |
| `setNextStaticSound` | private | not callable, and it only schedules text, not audio |
| `setNoTransmit(true)` | public | stops talk only (no signal), static still plays, and aborts `DistributeTransmission` for later devices. Bad |
| Channel category (TV/Emergency) | n/a | Only swaps sound names (BroadcastEmergency still sound). Does not work |
| `getAirCounterMultiplier` | public | pacing only |
| `setDeviceVolume(0)` | public | silences static+talk, but also kills text (`AddDeviceText` requires volume>0), world sound, shows 0 in UI, and is networked (`transmitDeviceDataState`). Poor |
| `deviceSpeakerSoundMod` | private static final | n/a |
| `emitter:stopSoundByName("RadioStatic")` | public | stutter (see 1.2) |
| `emitter:setVolume(h,0)` / `setVolumeAll(0)` on device emitter | public | overwritten each `updateEmitter` by `setSoundVolume` (unless event has `DeviceVolume` param; UNKNOWN); `radioLoopSound` has no getter, handle unknown to Lua |
| Fill the "is playing by name" check (placeholder) | public | WORKS by bytecode, see 3 |

---------------------------------------------------------------------------
## 3. Recommended: "name-occupancy" placeholder sounds (clean, per-device, no global change)

Observation: `updateEmitter` only restarts static when `!emitter.isPlaying("RadioStatic")` (name match over the emitter's instance lists), and only starts talk when `!emitter.isPlaying(talkName)`. If our own silent (volume 0) instance of `RadioStatic` already lives on THAT device's emitter, DeviceData believes its loop is alive and does nothing. Our placeholder is never touched by DeviceData:
* `setSoundVolume(radioLoopSound, deviceVolume)` targets the stale old handle (matches no instance), so our volume 0 stays.
* The same trick with the talk name keeps `RadioTalk` from starting when a text line is shown (`signalCounter>0 && isPlaying(talk)` -> skip start; the static block is skipped since `radioLoopSound != 0 && signalCounter > 0`).

Re-arm conditions (where DeviceData forces a real start anyway):
* `radioLoopSound == 0`: after `cleanSoundsAndEmitter` (device off / player leaves 16 tiles; emitter and our placeholders are destroyed, so `isPlaying(h)` becomes false) and after `setChannel` (placeholder survives but one real static is started once). So re-run the replace step when the placeholder is not playing OR when the device has just become tuned to our channel.
* Replace step = `stopSoundByName(name)` (kills real + ours) then play a new silent placeholder in the same Lua call (DeviceData cannot run in between; single-threaded) so it never sees a gap.
* When tuning away: stop ONLY the placeholder handle (`emitter:stopSound(h)`). Vanilla then sees `isPlaying(name)` false and restarts static with a Zap on its own. (If the real one was already started by `setChannel` there are two statics for a moment; harmless.)

Lua (per tick for each device tuned to 100400; `emitter = deviceData:getEmitter()` may be nil, skip then):
```lua
local OURS = 100400
-- per-device state: st = { emitter=, hs=0, ht=0, tuned=false }
local function names(dd)
    local stat = dd:getIsTelevision() and "TelevisionTestBeep" or "RadioStatic"
    local talk = "RadioTalk"
    if dd:isVehicleDevice() then stat = "VehicleRadioStatic"; talk = "VehicleRadioProgram" end
    if dd:isEmergencyBroadcast() then talk = "BroadcastEmergency" end -- same order as DeviceData
    return stat, talk
end
local function occupy(em, name)
    em:stopSoundByName(name)               -- remove the real (or stale placeholder) instance
    local h = em:playSoundImpl(name, nil)  -- same overload DeviceData uses (String, IsoObject)
    if h and h ~= 0 then em:setVolume(h, 0) end
    return h or 0
end
local function tickDevice(dd, st)
    local em = dd:getEmitter()
    if not em then st.hs, st.ht, st.tuned = 0, 0, false; return end
    local stat, talk = names(dd)
    if dd:getChannel() == OURS then
        local fresh = not st.tuned
        if fresh or st.hs == 0 or not em:isPlaying(st.hs) then st.hs = occupy(em, stat) end
        if fresh or st.ht == 0 or not em:isPlaying(st.ht) then st.ht = occupy(em, talk) end
        st.tuned = true
    elseif st.tuned then                   -- tuned away: release only our placeholders
        if st.hs ~= 0 then em:stopSound(st.hs) end
        if st.ht ~= 0 then em:stopSound(st.ht) end
        st.hs, st.ht, st.tuned = 0, 0, false
    end
end
```
(Our music keeps being played with `em:playSoundImpl(musicName, nil)` as now.) Do NOT call `occupy(em, talk)` each tick: only on arm/re-arm, as above.

Risks / UNTESTED:
1. Kahlua overload resolution for `playSoundImpl(name, nil)`: `(String,IsoGridSquare)` vs `(String,IsoObject)`; the mod already calls `playSoundImpl(name, square)` so use the same nil/square form that works there. Either overload goes to `playClip` and creates the same instance.
2. A possible one-frame blip of real static (and Zap) right after tune/emitter creation, because DeviceData runs before our Lua tick. Probably hidden by the tune Zap.
3. `stopSoundByName` may fade out (clip `isStopImmediate`); a short tail is possible only on first replacement.
4. The sound scripts `VehicleRadioStatic`, `VehicleRadioProgram`, `TelevisionTestBeep`, `BroadcastEmergency` must exist (they are in `sounds_ambience.txt` / vehicle scripts; `playSoundImpl` returns 0 if absent, then our guard `h ~= 0` keeps trying every tick; acceptable but check).
5. Sound `getRef` is not guaranteed collision-free with the stale handle that DeviceData holds (`radioLoopSound`): if our placeholder's handle numerically equals the stale one, DeviceData would set its volume to deviceVolume. Verify in a test by listening with device volume > 0.
6. If the emitter-lifetime assumption (`getEmitter()` nil when far) differs per device type, re-test on a floor radio, TV, held walkman, vehicle radio.

### Ranking
1. Placeholder occupancy (above): per-device, uses only public emitter API, works with text lines too, no effect on other channels/mods.
2. Hybrid with lyrics via `Radio`/`IsoPlayer:SayRadio` (see section 5): no signal at all, so talk is never an issue for held radios; use placeholder only for the static.
3. `setVolumeAll(0)` on the device emitter every tick, music on a separate emitter from `getWorld():getFreeEmitter(x,y,z)`: only works if the radio events use the `DeviceVolume` param (UNKNOWN) otherwise the engine re-raises volume at every `updateEmitter` and it flickers (race with Lua tick order).
4. `setDeviceVolume(0)` + mod-side volume: breaks text, world sound, UI, MP sync. Avoid.
5. Airing a line: RadioTalk always. Avoid.
6. `stopSoundByName("RadioStatic")` per frame: stutter. Rejected.

### Questions 3 and 4 directly
* Handle: `radioLoopSound` is `protected long`, no getter; `getEmitter():isPlaying(String)` only returns a boolean; there is no list/enumeration of instances. Lua cannot obtain the engine's static handle. Even if it did, `setVolume` is overwritten each `updateEmitter` unless `isUsingParameter(h,"DeviceVolume")`.
* Script level: sound names are hard-coded in `updateEmitter`; script overrides (`sound RadioStatic {...}` in a mod) are global (all radios/channels/mods), and the only per-device FMOD parameter is `DeviceVolume` = `deviceVolume`. Nothing selects sounds per channel. Rejected.

---------------------------------------------------------------------------
## 5. Timed subtitles (text without RadioTalk)

### 5.1 Path of a vanilla line
`RadioChannel` update -> `ZomboidRadio.SendTransmission(x,y,z,line,guid(broadcast id),codes,r,g,b,distance,isTV)` -> `DistributeTransmission` (server: only fires `OnDeviceText` for volume>0 devices; SP/client: every on device with same channel and TV flag, applying `doDeviceRangeDistortion` scramble by distance) -> `device.AddDeviceText(line,r,g,b,guid,codes,dist)`:
* sound: only through `doReceiveSignal(dist)` inside `AddDeviceText` (-> `signalCounter=300` -> RadioTalk next `updateEmitter`). Text display itself plays no sound.
* text: `ChatElement.addChatLine(text,r,g,b,UIFont.Medium,range,"default",bbcode=1,images=1,chatIcons=1,colors=1,fonts=1,equalize=1)`; this creates a `TextDrawObject` in the `PlayerLines` of every local player, text color (r,g,b 0..1) via `setDefaultColors`, with distance based scrambling (`ChatElement.getScrambleValue(player, range)`; beyond the range text is replaced by `scrambleString`).
* The overhead line is a bubble above the device (floor radio/TV/vehicle) or above the holding player (inventory radio via `IsoPlayer.SayRadio(...,"radio")`). `SayRadio` -> `IsoGameCharacter.ProcessSay`, radio branch: `chatElement.addChatLine(... tag "radio")` + `ChatManager.showRadioMessage(text, channel)` (or `showStaticRadioSound` for static strings) = radio tab entry in the chat window. Floor/vehicle devices get only the overhead line from the 7-arg `AddDeviceText`; the chat-window entry for those comes from the separate `WaveSignalDevice.AddDeviceText(IsoPlayer,...)` variant used when `DistributeToPlayerInternal` handles a player. All of this is client-side display (no packets in these methods; `GameServer` skips `addChatLine`).
* `OnDeviceText` event fires only when `codes != null`.

### 5.2 Can Lua call it? Is the sound avoidable?
* `IsoWaveSignal`, `VehiclePart`, `Radio` `AddDeviceText` are public in exposed classes: callable from Lua (`deviceData:getParent():AddDeviceText(...)`). All of them call `doReceiveSignal` unless the text is exactly one of `<bzzt> <fzzt> <wzzt> <szzt>`. The trailing boolean overload flag is ignored. There is no variant that skips the signal.
* `ChatElement` is not exposed, so `getChatElement():addChatLine()` is not callable from Lua.
* Therefore:
  * Inventory radio held/worn: call `IsoPlayer:SayRadio(...)` directly. It never touches `DeviceData` (no `signalCounter`, no talk), gives the vanilla overhead text AND the radio chat tab entry. Identical look to vanilla (`Radio.AddDeviceText` does exactly this call).
  * Floor radio/TV and vehicle: call `parent:AddDeviceText(...)`; the talk loop is prevented by the talk placeholder of section 3 (needs `signalCounter>0 && isPlaying(talk)`, which the placeholder guarantees). Side effect: `doReceiveSignal` also adds the usual zombie-attracting world sound (same as vanilla lines) and sets `lastRecordedDistance`.

### 5.3 Fonts / the music note (U+266A)
`UIFont.Medium` uses `media/fonts/zomboidMedium.fnt` (EN: `media/fonts/EN/1x/zomboidMedium.fnt`; also Small/Large/Dialogue). Char ids present go up to 8527 (U+214F); 8211, 8217, 8230 (en dash, apostrophe, ellipsis) exist; U+266A (9834) and U+266B (9835) are absent in every checked `.fnt` (Medium, Small, Large, Dialogue, sdfRegular, sdfRobertoSans, zomboidNormal*). So the literal `♪` will not render (blank or missing glyph).
Vanilla solution: `TextDrawObject` markup `[img=music]` (valid-image whitelist: `music` -> `Icon_music_notes`; also `media/ui/CarKey.png`, `ArrowUp.png`, `ArrowDown.png`). It appears about 118k times in vanilla radio/TV script text, and `setSettings(...)` has images on for both the floor-device and the `SayRadio` path. So use:
`"[img=music] Never gonna give you up [img=music]"`. ASCII fallback if the image is ever refused: `"~ text ~"` or `"* text *"`.
Other markup parsed by `TextDrawObject` when enabled: `[col=r,g,b]`, `[font=Small|Medium|Large|...]`, `[br/]`, `[size=..]`.

### 5.4 Duration and length limits
* `ChatElement` constructor: `maxCharsPerLine = 75`; the `TextDrawObject.ReadString(font,text,75)` wraps at that width. Keep lyric lines at most about 60 characters (and DJ sentences split at about 70) to avoid wrapping into 2+ rows. Per-device `maxChatLines` is passed in by the owner's constructor (stack size; default 10 for the 10-slot arrays seen).
* Display time: `PlayerLines.lineDisplayTime = 314` internal ticks; each `ChatElement.update` decrements the live line's clock by `1.25 * GameTime.multiplier` (older stacked lines are decremented 1.2x faster per slot). So a line lives about 314 / 1.25 = 251 updates at game speed 1 (roughly 4-8 s depending on the engine update rate; UNTESTED). Duration is NOT length-dependent and not settable from Lua. Newer lines stack; the old ones fade out; no way to clear from Lua (ChatElement unexposed). So schedule one line at its timestamp and avoid sending lines more often than about every 2 s.
* Text is scrambled with distance: beyond the device's `getDeviceVolumeRange()` the line is shown as grayed scrambled text.

### 5.5 Lua to show one timed line
```lua
-- r,g,b in 0..1 (vanilla RadioLine colors, e.g. 0.8,0.9,1.0)
local function showLine(dd, text, r, g, b)
    local parent = dd:getParent()
    if dd:isInventoryDevice() then
        -- held/worn Radio: vanilla look (overhead on holder + radio chat tab), NO signal, NO RadioTalk
        local p = getSpecificPlayer(0)  -- or the player holding it (parent:getPlayer())
        if p then
            p:SayRadio(text, r, g, b, UIFont.Medium, dd:getDeviceVolumeRange(), dd:getChannel(), "radio")
        end
    else
        -- IsoWaveSignal (radio/TV) or VehiclePart: overhead text above device.
        -- RadioTalk is prevented by the talk placeholder (section 3), so keep tickDevice() running.
        parent:AddDeviceText(text, r, g, b, nil, nil, -1)
    end
end
-- usage
showLine(dd, "[img=music] Never gonna give you up [img=music]", 0.8, 0.9, 1.0)
```
Notes: need `dd:getIsTurnedOn()` and `dd:getDeviceVolume() > 0` (both gated inside vanilla; below that nothing shows). For a held radio only the carrying player sees it, as vanilla. In MP these are client-side display calls: run them on each client that has the device nearby, driven by the mod's own clock; nothing is sent. Floor/vehicle AddDeviceText overload ambiguity in Kahlua (float-r,g,b `(String,F,F,F,String,String,I)` vs int 0..255 `(String,I,I,I,String,String,I)`): UNTESTED; if Lua picks the int overload, colors are r/255 (nearly black), in which case pass 0..255 integers instead (255-scale) or verify once in-game.

---------------------------------------------------------------------------
## 6. Needs in-game test
1. Placeholder approach on: floor radio, TV, held walkman, vehicle radio; confirm no audible static/talk after the first frames, and clean recovery (static + zap) when tuning away.
2. Whether `playSoundImpl(name, nil)` resolves; whether `emitter == lastEmitter` style identity is needed (we use `isPlaying(h)` so not).
3. Handle collision with DeviceData's stale `radioLoopSound` (unlikely).
4. Whether `Object/Radio/Static` uses the `DeviceVolume` FMOD parameter (decides whether option 3 would work; not needed for option 1).
5. `AddDeviceText` overload selection (float vs 0..255 int) and real on-screen duration of a line.
6. `[img=music]` rendering in the floor-radio overhead (setSettings flags are all 1 there; for `SayRadio` flags are `bbcode,images,chatIcons=1`, `colors,fonts=0`, which should still allow images).

---------------------------------------------------------------------------
## 7. Music icon in subtitles ([img=music]) - static analysis result

Symptom (in game): lyric text shows, "[img=music]" literal is not shown, no icon drawn.

Findings (class.method, bytecode):
- IsoWaveSignal.AddDeviceText(String,F,F,F,String,String,I[,Z]) -> ChatElement.addChatLine(text,r,g,b,UIFont.Medium,range,"default", 1,1,1,1,1,1). Same path vanilla DeviceData.updateMediaPlaying uses (it calls parent.AddDeviceText(MediaLineData.getTranslatedText(), c.r,c.g,c.b, guid, codes, -1)). guid/codes are only used for the OnDeviceText Lua event; they do NOT affect images.
- ChatElement.addChatLine -> TextDrawObject.setSettings(bbcode,images,chatIcons,colors,fonts,equalize) = all true (floor radio / VehiclePart). SayRadio -> IsoGameCharacter.ProcessSay("radio") passes 1,1,1,0,0,1 (bbcode,images,chatIcons on). So flags are NOT the problem, and the same applies to held radios.
- TextDrawObject.ReadString: on '[' (bbcode on) takes the next 3 chars lowercased as tag name ("img"), then readTag requires '=' at index+4 (readTagValue) and reads to ']'. Token is exactly "[img=music]"; no leading/trailing space needed, works mid-line. Tag name is case-insensitive (lowercased), value is case-sensitive.
- readTag("img"): needs allowImages||allowChatIcons. value "music" is rewritten to "Icon_music_notes"; if allowChatIcons and in validImages {Icon_music_notes, media/ui/CarKey.png, media/ui/ArrowUp.png, media/ui/ArrowDown.png} -> tex = Texture.getSharedTexture("Icon_music_notes"), isTextImage. Otherwise (allowImages only) it tries "media/ui/<name>" and fails -> tex null, tag consumed, nothing drawn. THIS matches the symptom (tag eaten, no icon).
- DrawRaw draws an image element only if isImage && tex != null; w/h = tex size (x0.75 if not isTextImage). Tint = text r,g,b,a (alpha follows the line fade).
- Icon_music_notes exists in media/texturepacks/RadioIcons.pack.
- ZomboidRadio.scrambleString passes [...] tags through intact, so out-of-range scrambling does not eat the tag.

Conclusion: no Lua-side argument (guid, codes, distance) or alternative overload changes image handling; the current call is already identical to vanilla's. Cannot find a static difference. Confidence the engine path is as above: high. Confidence in a specific cause of the missing icon: low.

Suggested in-game discriminators (cheap):
1. Check console.txt for texture errors mentioning Icon_music_notes (getSharedTexture logs FileIO errors).
2. Send one line "[img=media/ui/ArrowUp.png] test" via AddDeviceText: if that arrow draws, the music texture lookup is the issue; if not, images fail generally (e.g. runtime flags differ from this jar; verify version).
3. Check SUB_R/G/B are really 0..1 floats on the called overload (image is tinted by text colour; int overload would make text and icon near black).
