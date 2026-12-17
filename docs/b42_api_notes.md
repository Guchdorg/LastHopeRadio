# Project Zomboid B42 modding API notes (for Survivor Radio)

Source: static analysis of `projectzomboid.jar` (build timestamp 14 Dec), vanilla `media/lua`, `media/scripts`, and workshop/mod examples.
Method: custom class-file parser/disassembler (`/tmp/claude-1000/s/358751593857/scratchpad/jp.py`, `dis.py`), extracted classes in `.../scratchpad/all/`. Nothing in the game install was modified.
"UNKNOWN" = could not be settled by static reading; needs an in-game test (list at the end).

---------------------------------------------------------------------------
## 1. Lua exposure

- Mechanism: `zombie/Lua/LuaManager$Exposer extends se.krka.kahlua...LuaJavaClassExposer`. `exposeAll()` calls `setExposed(Class)` for ~285 classes (`Exposer.exposed` HashSet; `shouldExpose(Class)` = `exposed.contains`). Globals come from `LuaManager$GlobalObject` (`exposeGlobalFunctions`). Kahlua annotations (`@LuaMethod`, `@Desc`) exist in `se/krka/kahlua/integration/annotations` but exposure is by class allow-list, and vanilla Lua calls plain public methods.
- Exposed (found in Exposer constant pool): `zombie.radio.devices.DeviceData`, `WaveSignalDevice`, `DevicePresets`, `zombie.iso.objects.IsoWaveSignal`, `IsoRadio`, `IsoTelevision`, `zombie.inventory.types.Radio`, `zombie.vehicles.VehiclePart`, `BaseVehicle`, `zombie.audio.BaseSoundEmitter`, `fmod.fmod.FMODSoundEmitter`, `zombie.audio.DummySoundEmitter`, `fmod.fmod.FMODAudio` (the `Audio` returned by SoundManager), `zombie.audio.GameSound`, `GameSoundClip`, `zombie.GameSounds`, `zombie.SoundManager`, `zombie.world.moddata.ModData`, `zombie.radio.ZomboidRadio`, `RadioAPI`, `RadioData`, `ChannelCategory`, `radio.scripting.{RadioScriptManager, RadioChannel, DynamicRadioChannel, RadioBroadCast, RadioLine, RadioScript}`, `zombie.Lua.LuaEventManager`, `zombie.scripting.objects.GameSoundScript`, `SoundTimelineScript`.
- NOT exposed: `fmod.javafmod` / `javafmodJNI` (raw FMOD calls: Channel_SetPosition, Sound_GetLength, CreateStream ...), `fmod.fmod.FMODManager`. So Lua cannot call raw FMOD.
- Useful global functions (`LuaManager$GlobalObject`): `getZomboidRadio()`, `getSoundManager()`, `getPlayer()`, `getSpecificPlayer(i)`, `getOnlinePlayers()`, `getGameTime()`, `getWorld()`, `getCell()`, `getClimateManager()`, `getSandboxOptions()`, `isServer()`, `isClient()`, `isMultiplayer()`, `sendClientCommand(...)`, `sendServerCommand(...)`, `stopSound(J)`, `isSoundPlaying(Object /*Double*/)`, `reloadSoundFiles()`, `triggerEvent(...)`.
- `IsoWorld.getFreeEmitter()` / `getFreeEmitter(FFF)` / `takeOwnershipOfEmitter(BaseSoundEmitter)` / `returnOwnershipOfEmitter` are public on exposed IsoWorld (DeviceData itself uses them), so a mod can obtain its own world emitter: `getWorld():getFreeEmitter(x,y,z)`.

---------------------------------------------------------------------------
## 2. DeviceData (`zombie/radio/devices/DeviceData`) - public signatures

```
public BaseSoundEmitter getEmitter()                       // may be null (see below)
public int   getChannel()                                  // frequency, e.g. 100400
public void  setChannel(int) / setChannel(int,boolean) / setChannelRaw(int)
public boolean getIsTurnedOn() / setIsTurnedOn(boolean) / setTurnedOnRaw(boolean)
public float getDeviceVolume() / setDeviceVolume(float) / setDeviceVolumeRaw(float)   // 0..1
public int   getHeadphoneType() / setHeadphoneType(int)    // 0 = none (no headphones getter returning item)
public void  addHeadphones(InventoryItem, ItemContainer) / addHeadphonesToInventory(ItemContainer)
public WaveSignalDevice getParent() / setParent(...)       // IsoWaveSignal, Radio (inventory) or VehiclePart
public IsoObject getIsoObject()                            // IsoObject / holder of a Radio / vehicle (see below)
public boolean isInventoryDevice() / isVehicleDevice() / isIsoDevice()
public boolean getIsPortable() / getIsTelevision() / isTelevision() / getIsTwoWay() / getIsHighTier()
public float getPower()  / setPower(float)                 // battery charge
public boolean getHasBattery() / getIsBatteryPowered()
public boolean canBePoweredHere()                          // grid/generator check
public int   getMinChannelRange() / getMaxChannelRange()
public int   getDeviceVolumeRange() / getDeviceSoundVolumeRange() / getTransmitRange()
public boolean isReceivingSignal()
public boolean isNoTransmit() / isEmergencyBroadcast()
public void  playSoundSend(String name, boolean useDeviceVolume)   // -> playSound(name, vol, true)  (networked)
public void  playSoundLocal(String name, boolean useDeviceVolume)  // -> playSound(name, vol, false) (local only)
public void  playSound(String name, float volume, boolean send)
public void  stopOrTriggerSoundByName(String)
public void  cleanSoundsAndEmitter()
public void  transmitPresets()
public boolean hasMedia() / isPlayingMedia() / StartPlayMedia() / StopPlayMedia()  // VHS/CD media
```
(`getHeadphoneType` is the only headphones query; no getter for the item.)

How `playSound(String,float,boolean)` works (bytecode): `setEmitterAndPos()`; if emitter != null: `send ? emitter.playSound(name) : emitter.playSoundImpl(name, (IsoObject)null)`; then `setSoundVolume(handle, vol)`. `setSoundVolume(J,F)` = if the emitter instance uses FMOD param "DeviceVolume" set the param, else `emitter.setVolume(handle, vol)`.

Emitter lifetime (`updateEmitter()`): the emitter exists only while the device is on AND the nearest listener is within squared distance 256 (about 16 tiles). Otherwise `cleanSoundsAndEmitter()` frees it. `setEmitterAndPos()` obtains it from `IsoWorld.getFreeEmitter(x,y,z)` + `takeOwnershipOfEmitter`, and positions it at the object (+0.5 for non-vehicle/non-portable). So `deviceData:getEmitter()` can be nil/null for far or off devices; mod code must guard.

`getIsoObject()` for inventory radios: `Radio.getOutermostContainer().getParent()` (the holder); for VehiclePart: `getVehicle()`.

DeviceData's own sounds (all via sound scripts in `media/scripts/generated/sounds/objects/sounds_object_radio.txt`, which wrap FMOD events `Object/Radio/*`):
- `RadioButton` (toggle click), `RadioZap` (played via `playSoundLocal` when leaving a loop; `VehicleRadioZap` via `playSoundSend` for vehicles; none for TV), `TuneIn`.
- Loop sounds in `updateEmitter()` (stored in `radioLoopSound`, a long handle):
  - talk loop name: `RadioTalk`; `VehicleRadioProgram` if vehicle device; `BroadcastEmergency` if `isEmergencyBroadcast()` (channel is in the "Emergency" category list). Started when `signalCounter > 0` (a broadcast line is currently being received) and that name is not already playing.
  - static loop name: `RadioStatic`, TV = `TelevisionTestBeep`, vehicle = `VehicleRadioStatic`. Started (after a `RadioZap`) when `signalCounter <= 0` (nothing being received) or `radioLoopSound == 0`.
  - Both loops get volume = `deviceVolume`.
- `updateStaticSounds()` / `nextStaticSound`: a timer (`setNextStaticSound`: random 250..1500 units) that, when it expires and the device is on, has parent, `signalCounter <= 0`, not `isNoTransmit`, not `isPlayingMedia`, calls `parent.AddDeviceText(...)` with static text (the "<static>" chatter text). It does not play audio itself (`doTriggerWorldSound = true`).
- Implication for the mod: a device tuned to a channel that is not actively airing a scripted line plays the `RadioStatic` loop. A music mod has to either (a) accept static underneath, (b) keep a script line airing so `RadioTalk` plays instead and override `RadioTalk`/`RadioStatic` in a mod sound script, or (c) stop the loop each tick. See UNKNOWN list.

---------------------------------------------------------------------------
## 3. BaseSoundEmitter / FMODSoundEmitter

Public abstract methods on `zombie/audio/BaseSoundEmitter` (FMODSoundEmitter extends it; same signatures; handle = `long`):
```
long  playSound(String)                          // MP client with a moving-object parent: also sends PlaySound packet to others
long  playSound(String, IsoGameCharacter)
long  playSound(String, int, int, int)
long  playSound(String, IsoGridSquare)
long  playSound(String, boolean)
long  playSound(String, IsoObject)
long  playSoundImpl(String, IsoGridSquare)
long  playSoundImpl(String, boolean, IsoObject)
long  playSoundImpl(String, IsoObject)           // local only, no packet. Use this for the radio (pass nil)
long  playSoundLooped(String) / playSoundLoopedImpl(String)
long  playClip(GameSoundClip, IsoObject)
long  playAmbientSound(String) / playAmbientLoopedImpl(String)
int   stopSound(long)   void stopSoundLocal(long)   int stopSoundDelayRelease(long)
int   stopSoundByName(String)
void  stopOrTriggerSound(long) / stopOrTriggerSoundLocal(long) / stopOrTriggerSoundByName(String)
void  stopAll()
boolean isPlaying(long)    boolean isPlaying(String)
void  setVolume(long, float)    void setVolumeAll(float)    void setPitch(long, float)
void  setPos(float,float,float)  void set3D(long, boolean)
void  setParameterValue(long, FMOD_STUDIO_PARAMETER_DESCRIPTION, float)
void  setParameterValueByName(long, String, float)
boolean isUsingParameter(long, String)
void  setTimelinePosition(long, String)          // see seeking
void  triggerCue(long)   boolean hasSustainPoints(long)   boolean restart(long)
void  tick()   boolean isEmpty()   boolean hasSoundsToStart()
```
- Return value of `playSound*` = `long` handle = `Sound.getRef()` of the created FileSound/EventSound, or `0` on failure (`playClip`: `addSound(...) == null ? 0 : sound.getRef()`). Vanilla Lua: `self.sawSound = self.character:getEmitter():playSound("Sawing")` then `getEmitter():isPlaying(handle)` / `:stopSound(handle)` (ISBuildAction.lua:79-96,159-160). Handles are Java longs; Lua numbers are doubles, fine unless > 2^53.
- Characters: `IsoGameCharacter:getEmitter()` exists in vanilla Lua; `VehiclePart.getEmitter()` exists; `IsoWorld.getFreeEmitter(FFF)`.
- Seeking: NOT possible for file clips from Lua.
  - `setTimelinePosition(long handle, String markerName)`: the 2nd arg is a timeline MARKER NAME, not milliseconds. `FMODSoundEmitter$EventSound.setTimelinePosition(String)` looks up `ScriptManager.getSoundTimeline(clip.event).getPosition(name)` (a `SoundTimelineScript` marker table) and calls `javafmodJNI.FMOD_Studio_EventInstance_SetTimelinePosition(eventInstance, int)`. It needs `clip.event` (FMOD Studio bank event) and returns silently otherwise.
  - `FMODSoundEmitter$FileSound.setTimelinePosition(String)` is an empty method (`0 return`). So file-based clips (`file = ...`) cannot be seeked.
  - Raw `javafmod.FMOD_Channel_SetPosition(JJ)I` / `FMOD_Channel_GetPosition(JI)J` exist but `javafmod` is not exposed to Lua.
  - `SoundManager.getMusicPosition()F` exists on the exposed SoundManager but is for the music system only.
  - Workaround: pre-split long songs into N-second segment files and let the scheduler start at a segment boundary (time-aligned "virtual position"), or always start songs at 0 and treat "tuning in mid-song" as joining at the next segment. There is also no length query from Lua (no `GameSound`/clip duration getter, `FMOD_Sound_GetLength` unreachable), so durations must come from the mod's own manifest; use `isPlaying(handle)` to detect natural end.
- `FileSound.tick`: if the GameSound is looped it sets `FMOD_Channel_SetMode(ch, 2 /*LOOP_NORMAL*/)`; it applies 3D attributes, volume (`getVolume()`), pitch, min/max distance, occlusion/reverb by room/building geometry each tick. Emitter positions are set by `setPos`.

---------------------------------------------------------------------------
## 4. Events

`OnDeviceText` is raised from four places with this argument list (7 args after the event name):
```
LuaEventManager.triggerEvent("OnDeviceText", guid:String, interactCodes:String, x:Float, y:Float, z:Float, line:String, device:WaveSignalDevice)
```
- `zombie/radio/ZomboidRadio.DistributeTransmission(IIILjava/lang/String;Ljava/lang/String;Ljava/lang/String;FFFIZ)V` at bytecode 392 (loads: arg5 guid, arg6 codes, device.getX/Y/Z, arg4 line, device 13) and at ~489 (server relay).
- `DeviceData.updateMediaPlaying()V` at 302 (VHS/CD lines: guid, codes, parent X/Y/Z, line).
- `WaveSignalDevice.AddDeviceText(IsoPlayer,...)` (default method, ldc at 295), `IsoWaveSignal.AddDeviceText(String,F,F,F,String,String,I,Z)` (81), `Radio.AddDeviceText` (89 / 58), `VehiclePart.AddDeviceText` (82).
- Vanilla Lua handler: `media/lua/shared/RadioCom/ISRadioInteractions.lua:261`
  `function self.OnDeviceText( _guid, _interactCodes, _x, _y, _z, _line )` registered at `:341` `Events.OnDeviceText.Add( self.OnDeviceText )`. x/y/z = -1 means "everywhere" (see `:266`). The trailing 7th arg (device) is present but ignored by vanilla.
- Radio-related LuaEvents (constant pool of `LuaEventManager`): `OnLoadRadioScripts` (args `_scriptManager, _isNewGame`, see `ISDynamicRadio.lua:27`), `OnDeviceText`, `OnRadioInteraction`, `OnInitRecordedMedia`. Related: `OnEquipPrimary`/`OnEquipSecondary` (used by ISRadioWindow.lua:408-410 to auto-open the radio panel), `EveryHours` (ISDynamicRadio.lua `OnEveryHour`), `OnLoadSoundBanks`, `OnAmbientSound`, `OnWorldSound`.
- `OnInitGlobalModData(isNewGame)` and `OnReceiveGlobalModData(key, table)` exist (see 7).

---------------------------------------------------------------------------
## 5. Device discovery (client Lua)

Vanilla patterns:
- World radios/TVs: iterate context-menu `worldObjects` and test `instanceof(object, "IsoWaveSignal")` (`media/lua/client/ISUI/ISRadioAndTvMenu.lua:7`); then `object:getDeviceData()`. A floor `Radio` item has a paired `IsoRadio` object on its square: loop `square:getObjects()`, `instanceof(tObj, "IsoRadio")`, match `tObj:getModData().RadioItemID == item:getID()` (`:15-30`).
- Radios in inventory/hands: `instanceof(item, "Radio")` and `item:getDeviceData()`; held/worn check `object:getEquipWornOrHotbarParent() == playerObj` (`ISRadioAndTvMenu.lua:28`); ISRadioWindow opens on equip (`ISRadioWindow.lua:408`). Portable check: `item:getDeviceData():getIsPortable()` (ISInventoryPane.lua:1135, ISInventoryPaneContextMenu.lua:199). For scanning: `player:getInventory():getAllEval(...)`, `player:getPrimaryHandItem()`, `player:getSecondaryHandItem()` (standard API; no vanilla radio code shown using them, so check in game).
- Vehicle radios: `vehicle:getPartById("Radio")` then `part:getDeviceData()` and `part:getInventoryItem()` (ISVehicleDashboard.lua:381,541); or loop `for i=1,vehicle:getPartCount() do local part = vehicle:getPartByIndex(i-1); if part:getDeviceData() and part:getInventoryItem() then ... end end` (`ISVehicleMenu.lua:152-155`; only front seats `seat <= 1` can use it). Current vehicle: `player:getVehicle()`.
- Generic type test used by ISRadioWindow (`:225`): `instanceof(dev,"Radio")` -> InventoryItem, `instanceof(dev,"IsoWaveSignal")` -> IsoObject, `instanceof(dev,"VehiclePart")` -> VehiclePart.
- Shortcut for world + vehicle devices: `getZomboidRadio():getDevices()` returns the `ArrayList<WaveSignalDevice>` of devices registered by `IsoWaveSignal` (addToWorld) and `VehicleParts`; inventory `Radio` items are NOT registered there (only the callers `IsoWaveSignal`, `VehicleParts`, `ZomboidRadio` reference `RegisterDevice`). `getBroadcastDevices()` lists the two-way ones. Each has `getDeviceData()`, `getX/Y/Z()`, `getSquare()`.

---------------------------------------------------------------------------
## 6. Sound scripts

Examples with `file =` clips:
1. Vanilla, `media/scripts/generated/sounds/zombies/sounds_zombie_voice_tutorial.txt`: a `module Base` block containing one `sound TutorialZombie` entry with `category = Zombie` and a nested `clip` block that sets `file = media/sound/<name>.wav` and `distanceMax`.
2. Workshop mod ViewpointWindSway (`.../workshop/content/108600/3823558761/mods/ViewpointWindSway/42/media/scripts/sounds_ViewpointWindSway.txt`), files in `42/media/sound/*.ogg`:
```
sound VWS_Breeze { category = World, master = Ambient, loop = true, is3D = false,
    clip { file = media/sound/VWS_Breeze.ogg, volume = 1.0, } }
```
3. Vanilla event-based (not file): `sound RadioTalk { category = Object, clip { event = Object/Radio/Program, distanceMax = 100, } }` (sounds_object_radio.txt).

Allowed fields (from `GameSoundScript.Load` / `LoadClip` string constants):
- sound block: `category` (free string), `is3D` (bool), `loop` (bool), `master` (enum `GameSound$MasterVolume`: `Primary`, `Ambient`, `Music`, `VehicleEngine`), `maxInstancesPerEmitter` (int), and nested `clip { }` blocks (several clips = random pick via `getRandomClip()`).
- clip block: `file` (path), `event` (FMOD event path), `volume` (float), `pitch` (float), `distanceMin`, `distanceMax` (float), `reverbFactor` (float), `reverbMaxRange` (float), `stopImmediate` (bool). `GameSoundClip` also has runtime `priority` but it is not parsed from script. Fields separated by commas, trailing comma OK.

Auto sounds (no script needed): `GameSounds.getOrCreateSound(name)` for an unscripted name creates a GameSound with category `AUTO`, then looks for FMOD event `<name>`, else a file `media/sound/<name>.wav` then `media/sound/<name>.ogg` (via `ZomboidFileSystem.getAbsolutePath`), and logs "couldn't find an FMOD event or .ogg or .wav file for sound ..." if none. So `emitter:playSoundImpl("song_xyz", nil)` works with `media/sound/song_xyz.ogg` and no script; scripts add loop/volume/3D control.

Formats: `file =` has no extension check in script loading or `FMODManager.loadSound`; the path goes to `FMOD_System_CreateSound` and FMOD sniffs the content. `libfmod.so` contains codecs: MPEG (mp3), Ogg Vorbis, FLAC, FSB5/FSBVorbis (plus WAV). No Opus codec string found, so Ogg-Opus (`*.opus.ogg`) is probably NOT playable. Vanilla ships both `.ogg` and `.wav` in `media/sound`; the only auto-lookup extensions are .wav and .ogg; `.mp3` is untested in vanilla but should work when referenced explicitly by `file =`. Recommendation: Ogg Vorbis (`.ogg`).

Load/stream behavior (important):
- Not loaded at startup: `GameSounds.loadNonBankSounds()` is a stub that iterates clips and does nothing. First play of a `file` clip calls `FMODManager.loadSound(path)` from `FMODSoundEmitter.addSound` (offset ~283), which then does `FMOD_System_PlaySound(sound, paused=true)` etc. (Unscripted auto sounds are loaded immediately when `getOrCreateSound` creates them.)
- Not streamed: `FMODManager.loadSound(String)` calls `javafmod.FMOD_System_CreateSound(path, 16L)` (16 = `FMOD_3D`; 18 = `FMOD_3D|FMOD_LOOP_NORMAL` for the `(String,boolean)` overload). The JNI wrapper (`libfmodintegration64.so`, `Java_fmod_javafmodJNI_FMOD_1System_1CreateSound`) passes the mode straight through to `FMOD_System_CreateSound` (disassembled: `mov edx, ebx` -> mode unchanged). The `FMOD_CREATESTREAM` constant in `FMODManager` is not used for these (only referenced in `VoiceManager`). Without `FMOD_CREATESTREAM`, FMOD decodes the whole file to PCM in RAM.
- Cached forever: `FMODManager.fileToSoundMap` (HashMap path -> sound handle) is never emptied; `FMOD_Sound_Release` is only called from `SoundManager$Music`, not for this map. Memory therefore grows with every distinct file played, until process exit (or an unknown reload path).
- Budget (if FMOD default decode applies): PCM16 = 44100 Hz x 2 ch x 2 B = ~10.6 MB/min stereo, ~5.3 MB/min at 44.1 kHz mono, ~2.6 MB/min at 22.05 kHz mono. A 3.5 min stereo song = ~37 MB. 100 hours of music fully played in one session would be tens of GB; even a few hours of unique music is large. Mitigate by: mono, 22.05-32 kHz for songs, small segments for DJ lines, caps on distinct tracks per session (reuse a rotating subset per "show"), short segment files. This is a high-priority item to test with real files (watch RSS).
- Mod file lookup: `ZomboidFileSystem.getAbsolutePath(relPath)` maps lowercase relative path -> absolute across active mods, so `file = media/sound/<name>.ogg` resolves from the mod's `42/media/sound/` (as in ViewpointWindSway).

---------------------------------------------------------------------------
## 7. Networking and ModData

Server -> client (server Lua; only acts when `GameServer.server` is true, no-op in SP/listen-less client):
```lua
sendServerCommand(module, command, argsTable)            -- all clients
sendServerCommand(playerObj, module, command, argsTable) -- one client
-- vanilla: server/BuildingObjects/ISEmptyGraves.lua:47  sendServerCommand('erosion','disableForSquare', args)
--          server/BuildingObjects/ISBuildUtil.lua:291   sendServerCommand(playerObj,'ui','dirtyUI',{})
-- client receive (client/ServerCommands.lua:214,225):
Events.OnServerCommand.Add(function(module, command, args) ... end)
```
Client -> server:
```lua
sendClientCommand(playerObj, module, command, argsTable)  -- (also legacy sendClientCommand(module,command,args))
-- vanilla: client/DebugUIs/ISTriggerThunderUI.lua:35  sendClientCommand(self.character, 'event', 'thunder', args)
-- server receive (server/ClientCommands.lua:1336,1347):
Events.OnClientCommand.Add(function(module, command, player, args) ... end)
```
Bytecode: `LuaManager$GlobalObject.sendClientCommand(IsoPlayer,String,String,KahluaTable)`: on server it directly fires `OnClientCommand`, on client `GameClient.sendClientCommand`, in single player `SinglePlayerClient.sendClientCommand` (so server Lua in SP still receives it). `sendServerCommand` does nothing unless `GameServer.server` (so in SP the "server" side cannot push to the client via it; run the logic client-side or call the handler directly in SP). `sendServerCommandV` / `sendClientCommandV` take varargs.
Arg tables carry primitives/strings/nested tables only (KahluaTable serialization).

Global ModData (`zombie/world/moddata/ModData`, exposed statics): `getTableNames()`, `exists(key)`, `getOrCreate(key)`, `get(key)`, `create()`, `create(key)`, `remove(key)`, `add(key, table)`, `transmit(key)`, `request(key)`.
- Server: `local d = ModData.getOrCreate("MyKey"); d.x = 1; ModData.transmit("MyKey")` (vanilla: server/Foraging/forageServer.lua:26,49).
- Client: register `Events.OnInitGlobalModData.Add(function(isNewGame) data = ModData.getOrCreate("MyKey") end)` (client/Foraging/forageClient.lua:7-9); to pull from the server `ModData.request("MyKey")`; the reply fires `Events.OnReceiveGlobalModData.Add(function(key, table) ... end)` (`GlobalModDataPacket.parse`: triggers with `(key, table)` or `(key, false)` if the server has no such table). I found no vanilla Lua listener for `OnReceiveGlobalModData`; the event signature comes from the packet class.
- Game-time ModData: `getGameTime():getModData()` (used by DynamicRadio to persist channel frequencies).

---------------------------------------------------------------------------
## 8. DynamicRadio and channel frequencies

- `media/lua/server/radio/ISDynamicRadio.lua`: `DynamicRadio.channels` is a plain Lua table declared at file load, containing one vanilla entry:
```lua
{ name="Automated Emergency Broadcast System", freq={88000,108000}, category="Emergency",
  uuid="EMRG-711984", register=true, airCounterMultiplier=1.0 }
```
  `DynamicRadio.OnLoadRadioScripts(_scriptManager,_isNewGame)` is registered with `Events.OnLoadRadioScripts.Add` at the end of that file. Server Lua files all load before the event fires (it fires when RadioScriptManager inits), vanilla first, then mods. So a mod file in `media/lua/server/` doing `table.insert(DynamicRadio.channels, {name=..., freq=100400, category="Radio", uuid="...fixed uuid...", register=true})` is picked up. Fields read: `name, freq (number or {min,max}), category (Radio|Emergency|Television|Military|Amateur|Bandit, else Other), uuid, register, airCounterMultiplier`. With `register=true` the code creates `DynamicRadioChannel.new(name, freq, cat, uuid)` and `_scriptManager:AddChannel(ch,false)`; the result is cached in `DynamicRadio.cache[uuid]` (use `DynamicRadio.cache[uuid]:setAiringBroadcast(bc)`; mod scripts register in `DynamicRadio.scripts` with `channelUUID` and `OnEveryHour(channel, gametime, radio)`, see `ISWeatherChannel.lua:81-98`).
- Persistence: for saved games `gt:getModData().dynamicRadio` restores numeric `freq` by matching `uuid`; then `modData.dynamicRadio = DynamicRadio.channels` is rewritten.
- Category matters at runtime: `DeviceData.isEmergencyBroadcast()` checks whether the device channel is in `ZomboidRadio.GetChannelList("Emergency")`; emergency channels use the `BroadcastEmergency` loop instead of `RadioTalk`. Use category "Radio" for our channel.
- Frequency collisions:
  - `ZomboidRadio.getRandomFrequency(II)I`: `Rand.Next(min,max)` rounded down to a multiple of 200 (`/200*200`), retried while `knownFrequencies.contains(f)`. `getRandomFrequency()` = `(88000,108000)`. `knownFrequencies` is filled only by `ZomboidRadio.addChannelName(...)` (i.e. channels already added from RadioData.xml / earlier AddChannel calls).
  - In `OnLoadRadioScripts` ALL random frequencies are resolved in the first loop, BEFORE any dynamic channel is registered by `AddChannel` in the second loop. Dynamic channels with fixed numeric freq are therefore not yet in `knownFrequencies`. So the Emergency channel CAN be assigned 100400 (100400 is a multiple of 200, vanilla RadioData.xml has no channel at 100400: nearest are 98000 NNR, 101200 KnoxTalk, 107600 Unknown, 95000 Military, 94200 USR, 93200 LBMW, 91200 civilian; and 104.7 = 104700 is not a multiple of 200 so the random picker can never choose it, but the UI step may still allow it, check).
  - If both end up on one frequency, `RadioScriptManager.AddChannel(ch,false)` skips a channel whose frequency key already exists in `channels` (silently, only a DebugLog line) and `ZomboidRadio.addChannelName(name,freq,cat,false)` skips if `channelNames` already has the key. The first registered wins (Emergency is first in the list), so ours would be dropped.
  - Mitigations: (1) mod file narrows vanilla range at load time: `DynamicRadio.channels[1].freq = {88000, 100200}` (verify `uuid=="EMRG-711984"`), or `{100600,108000}`; (2) register our own handler that checks `DynamicRadio.cache["EMRG-711984"]:GetFrequency()` and logs; (3) existing saves keep their old EMRG frequency from ModData, so check at load and warn/rebind. `Rand.Next(min,max)` upper bound is exclusive/inclusive unknown; use a margin.
- Tuning range: items define `MinChannel/MaxChannel` in item scripts (common 88000-108000 for FM; others 200..1000000 for TV/ham). 100400 is within FM range.

---------------------------------------------------------------------------
## 9. Sandbox options

- File: `<mod>/42/media/sandbox-options.txt` (or `common`). Format (see the `sandbox-options.txt` of any B42 mod):
```
VERSION = 1,

option SurvivorRadio.Enabled
{
    type = boolean, default = true, page = SurvivorRadio,
    translation = SurvivorRadio_Enabled,
}
option SurvivorRadio.TalkPercent
{
    type = integer, min = 5, max = 40, default = 12, page = SurvivorRadio,
    translation = SurvivorRadio_TalkPercent,
}
option SurvivorRadio.Mode
{
    type = enum, numValues = 3, default = 1, page = SurvivorRadio,
    translation = SurvivorRadio_Mode, valueTranslation = SurvivorRadio_Mode,
}
```
  Types seen: `boolean`, `integer` (min/max/default), `enum` (numValues, valueTranslation); double/string exist in vanilla (not verified here). Line breaks/commas are interchangeable; option name is `<Group>.<Name>`.
- Translations: `media/lua/shared/Translate/EN/Sandbox.json` (B42 uses JSON; keys `Sandbox_<Group>`, `Sandbox_<Group>_<Name>`, `Sandbox_<Group>_<Name>_tooltip`, enum values `Sandbox_<Group>_<Name>_option1..N`). Example in `PZ_Viewpoint_Eyes_Updated/mods/42/media/lua/shared/Translate/EN/Sandbox.json`. (Note: the `translation = X` entry and the key `Sandbox_X` correspond; check pz3dMinimap which uses `aparosaPz3dMinimap_ZombieRadar` -> `Sandbox_aparosaPz3dMinimap_ZombieRadar`.)
- Reading: `SandboxVars.SurvivorRadio.TalkPercent` (e.g. `local sv = SandboxVars and SandboxVars.DGVEyes`, DGVE_Core.lua:1013). Available on both client and server; server values authoritative in MP.
- Mod folder layout from the examples: `mods/<id>/42/mod.info` (+ `common/`), `media/lua/{client,server,shared}`, `media/scripts`, `media/sound`.

---------------------------------------------------------------------------
## UNKNOWN / needs in-game test

1. Memory: confirm that `file =` Ogg clips are decoded fully into RAM and never freed (watch process RSS while playing 10-20 distinct ~3.5 min songs; compare mono 22.05/32 kHz vs stereo 44.1 kHz). Also whether first-play of a large file stalls the main thread (decode time of a 4 min song) and whether FMOD default includes any compressed-sample behaviour.
2. Whether `.mp3` works via `file =` (MPEG codec is compiled into libfmod; no vanilla example) and whether `.opus.ogg` fails (no Opus codec found).
3. Silencing/replacing `RadioStatic` / `RadioTalk` while our channel is tuned: does a mod `sound RadioStatic {...}` override in module Base (GameSounds.addSound replaces by name?), can we `stopSound(radioLoopSound)`/`stopSoundByName("RadioStatic")` each tick without the zap/restart loop, or should the channel air a dummy `RadioBroadCast` so `RadioTalk` is used and then override `RadioTalk` to a silent clip? Note `radioLoopSound` is a protected field (no Lua getter).
4. Using `DeviceData:getEmitter():playSoundImpl(name, nil)` from Lua: is the nil overload resolved unambiguously among `(String,IsoObject)` / `(String,IsoGridSquare)`; does volume follow `getDeviceVolume()` (we must set `emitter:setVolume(handle, vol)` ourselves); 3D falloff vs `distanceMax` for file clips; muffling indoors/occlusion; and headphones (`getHeadphoneType()`): does the audio need to be 2D/non-positional for headphones.
5. Emitter lifetime: confirm `getEmitter()` is nil/null when the device is off or > ~16 tiles from every listener, and that a playing sound handle stops/continues correctly when DeviceData cleans the emitter (`cleanSoundsAndEmitter` probably calls `stopAll`). Alternative: own emitter from `getWorld():getFreeEmitter(x,y,z)` or `player:getEmitter()` (non-positional for the player holding a radio).
6. Vanilla multiplayer: `emitter:playSound(name)` sends a PlaySound packet when the parent is an `IsoMovingObject`; verify using `playSoundImpl` avoids duplicate playback across clients and that every client has the same sound names loaded.
7. Sound handle uniqueness/lifetime (`long`, 0 = failure), `isPlaying(handle)` accuracy for natural end (used for scheduling), and `isSoundPlaying(Double)` precision for large handles.
8. Time-of-song sync across players/devices without seeking: need segment-based files or deterministic schedule + start-at-beginning policy; measure gaps between consecutive segments.
9. DynamicRadio frequency placement in practice: does the EMRG channel collide with 100400 (rare, ~1/100); does narrowing `DynamicRadio.channels[1].freq` at server-Lua load time work in MP; the in-game tuner step size (is 100400 selectable; is 104700, which is not a multiple of 200, selectable?).
10. Whether `OnReceiveGlobalModData` fires for the sender/host in listen-server/SP, and SP behaviour of `sendServerCommand` (appears to be a no-op outside a dedicated/host server process).
11. Whether TVs (`getIsTelevision`) should be supported (our channel is audio only; `TelevisionTestBeep` loop is used for TVs).
12. `player:getInventory():getAllEval` / hand item APIs for scanning inventory radios were not seen in vanilla radio code and need a quick in-game confirm.
