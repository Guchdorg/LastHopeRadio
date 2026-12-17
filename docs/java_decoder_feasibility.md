# Java runtime decoder for the sine codec: feasibility (Build 42.23)

Read-only research. Nothing in the game install or other mods was changed. Tools: a small Python class parser/disassembler (`/tmp/claude-1000/s/358751593857/scratchpad/{jp.py,dis.py}`), `objdump`/`nm` on `libfmodintegration64.so`, ZombieBuddy (ZB) sources from the user's backup copy, and a Java micro-benchmark (`.../scratchpad/bench/Bench.java`).

## 1. Verdict

**Feasible with caveats.** Java can generate PCM at runtime and feed an in-game radio emitter, and it can start at any offset. Nothing needs the native layer replaced.

- **Cheap.** About 1 to 6 ms of CPU per second of audio (section 6).
- **Decoder placement.** It must run on every client that wants to hear the station. A dedicated server does not need it (section 7).
- **Biggest risk.** The route depends on ZombieBuddy (agent plus per-jar approval prompt) and on unwrapped details of the game's FMOD JNI layer, which a game update can break. Two points need an in-game test: whether writes into a locked FMOD sample actually land (Route B), and real-time feed pacing (Route A).

## 2. Recommended route

Goal: Java-made PCM that plays through the **stock `FMODSoundEmitter`**, so the 3D position, occlusion/reverb (`FileSound.tick`) and `setVolume(handle, v)` all keep working. This is exactly how the Lua test mod already plays OGG/MP3.

### Route B (primary): a looping "ring" sample patched from Java, played by the stock emitter

1. The mod ships a silent looping placeholder WAV (for example 8 s, 22050 Hz, mono, PCM16, about 350 KB). A sound script uses it as `file =` with `loop = true`, `is3D = true`, like the existing clips.
2. The existing Lua path starts it on the device emitter with `emitter:playSoundImpl(name, square)`. For a file clip the returned handle is the **FMOD channel**: `FMODSoundEmitter$FileSound.getRef()J` is `getfield channel`.
3. Lua passes the handle to Java through a ZB `@LuaMethod(global=true)` function, for example `SRSynth.attach(handle, stationId)`.
4. Java gets the shared sample handle with `FMODManager.instance.loadSound(path)`. This is the same cached handle the emitter uses, because `FMODManager.fileToSoundMap` is path to handle. It gets the length with `javafmod.FMOD_Sound_GetLength(sound, FMOD_TIMEUNIT_PCMBYTES)`.
5. A Java worker thread decodes the sines and writes PCM into the sample, staying about 1 to 6 s ahead of the broadcast clock:
   - `javafmod.FMOD_Sound_Lock(J sound, J offsetBytes, J lenBytes, byte[] b1, byte[] b2, Long l1, Long l2, long[] h)I`
   - write the PCM through the raw pointers
   - `javafmod.FMOD_Sound_Unlock(J sound, long[] h)I`
6. **Starting at any offset.** Compute the broadcast time `T` (song id plus ms into the song). Make sure the ring holds the audio for `T` onward, then call `javafmod.FMOD_Channel_SetPosition(channel, T mod ringLenMs)`. The unit is hard-coded to ms (`edx = 1` in the JNI stub). `FMOD_Channel_GetPosition(channel, unit)J` reads the cursor back, so Java can resync a channel if it drifts more than about 50 ms.
7. **One decoded stream per station, not per radio.** Every radio tuned to the station plays the same shared ring, each channel seeked to the broadcast position. That matches real radio. Synthesis cost does not grow with radio count, and the memory is one ring (about 350 KB).

What the stock emitter then gives for free:
- `Channel_Set3DAttributes(x, y, z*3.0)`.
- `Channel_Set3DOcclusion(direct, reverb)` from room, building, door and window geometry.
- `Channel_SetReverbProperties`, min/max distance, and the volume set by `setVolume`.
- The `InGameNonBankSounds` channel group.
- Emitter creation and teardown with the device.

**Open point for Route B:** the JNI `Sound_Lock` copies the locked region **out** into the Java `byte[]`s, and `Sound_Unlock(J, long[])` takes no data, so Java cannot write back through the arrays. The `long[] h` almost certainly receives the raw native pointers and lengths: the disassembly stores four values via `SetLongArrayRegion`, and `Sound_Unlock` reads them back. Writing therefore needs native memory access. Options, in order of preference:
- `sun.misc.Unsafe.copyMemory(byte[]/short[] to address)`. `jdk.unsupported` is present in the game's JRE 25, and it compiles on the user's JDK 21 toolchain. JDK 24+ prints a deprecation warning on first use.
- `java.lang.foreign` (final API since Java 22). The game already runs with `--enable-native-access=ALL-UNNAMED` (`ProjectZomboid64.json`). Compiling against it needs a JDK 22+ javac. The JDK 21 used by the user's build scripts treats it as a preview API, and preview-compiled classes would not load on Java 25.
- `jdk.internal.misc.Unsafe` is exported by the game's own vmArgs (`--add-exports=java.base/jdk.internal.misc=ALL-UNNAMED`) but can be dropped in a future update. Avoid it.

### Route A (fallback if Lock/Unlock write-through fails): a RAW "voice-chat" stream, injected into the emitter's lookup

`javafmod` already contains the proven voice-chat PCM path (section 3.4), and it needs no native memory access:

1. `long raw = javafmod.FMOD_System_CreateRAWPlaySound(mode 0x492, 2 /*PCM16*/, 22050)`.
   - Mode 0x492 = `OPENUSER | CREATESTREAM | LOOP_NORMAL | 3D`, the same as `VoiceManager.getUserPlaySound`. The native code forces mono.
2. Put it where the emitter will find it: reflectively `fileToSoundMap.put(ZomboidFileSystem.getAbsolutePath("media/sound/<placeholder>"), raw)`. The key is the `getAbsolutePath` string, so a tiny placeholder file must exist at that path.
3. When Lua then calls `emitter:playSoundImpl(...)`, `FMODSoundEmitter.addSound` calls `FMODManager.loadSound(file)` (a map hit), then `System_PlaySound(raw, true)`, `Channel_SetChannelGroup`, and so on. The result is the stock 3D/occlusion path with a Java-fed source.
4. Java then streams the audio with `javafmod.FMOD_System_RAWPlayData(raw, short[] pcm, len)` from a pacing thread. Calls are limited to 512 samples each (section 3.5).
5. "Start at any offset" is trivial here: synthesize from that offset.

Costs and cautions for Route A:
- Each RAW sound is a `CREATESTREAM` sound, which supports one playing instance. Concurrent radios need a pool of RAW sounds and placeholder names.
- The sound has a 64 KB ring and a tiny jitter buffer (section 3.5).
- There is no way to flush the ring. Recreate the RAW sound on re-tune.
- Pacing is open-loop unless the feeder tracks `Channel_GetPosition`.

### Route C (not recommended): Java FFI into libfmod

`SymbolLookup.libraryLookup("libfmod.so")` would let Java call `FMOD_System_CreateSound` with its own exinfo and a PCM read callback upcall, and then put that sound into `fileToSoundMap`. It is the cleanest in principle (FMOD pulls samples on demand, no drift). It needs a JDK 22+ compiler, struct layouts for this FMOD build, and has a crash risk in a mixer-thread upcall. Keep it as a last resort.

### Rejected: temp-file segments (the user's idea (a))

It works with no native tricks but is the worst fit:
- Mechanics: write a WAV, call `FMODManager.loadSound(path)`, play it, then remove it from the private `fileToSoundMap` and call `javafmod.FMOD_Sound_Release(handle)` after the channel stops.
- Gapless chaining of consecutive segments is not possible, because the emitter starts new sounds on its next `tick`. Expect a gap or a click at each seam.
- Seeking within a segment does work via `Channel_SetPosition`.
- `OPENMEMORY` is impossible: `javafmod.FMOD_System_CreateSound(String, J)` passes `exinfo = NULL`.

## 3. Evidence

### 3.1 ZombieBuddy and the user's two projects (Q1)

**What it is.** A Java agent (`-javaagent:ZombieBuddy.jar --`, or `-agentlib:zbNative --` on Windows) built on ByteBuddy. It patches game classes with `@Patch` advice (`@Patch.OnEnter`, `@Patch.OnExit`, `skipOn`) or method delegation, and it exposes Java to Lua through `@Exposer.LuaClass` and `@LuaMethod(global=true)`. There are no mixins. Source: `.../3619862853/mods/ZombieBuddy/doc/ModdingGuide.md`, `.../java/src/main/java/me/zed_0xff/zombie_buddy/`.

**Declaring and loading a Java mod.**
- `mod.info` keys: `require=\ZombieBuddy`, `javaJarFile=media/java/client/X.jar`, `javaPkgName=pkg`, optional `ZBVersionMin`.
- Entry point: `<pkg>.Main.main(String[])` (optional). Preload mods may also have `PreMain.premain`.
- `@Patch` and `@Exposer.LuaClass` classes under the package are auto-discovered.
- The jar is added to the system class path (`Loader.java:512`, `appendToSystemClassLoaderSearch`), so mod classes can see game classes directly.

**Multiplayer.**
- `JavaModInfo.java:130-145`: on a dedicated server (`Utils.isServer()`), jars under `media/java/client/` are skipped. On a client, jars under `media/java/server/` are skipped.
- `patches/Patch_GameServer.java` hooks `zombie.network.GameServer.startServer`, so ZB works on a dedicated server too.
- A client-only audio jar under `media/java/client/` means **the server does not need ZB or the jar**.

**Players must install it.**
- ZB jar in the game dir plus the launch option (Windows has an installer).
- Every new or changed jar triggers a native approval dialog with its SHA-256. The decision is persisted in `~/.zombie_buddy/mod_approvals.json`.
- Optional ZBS (Ed25519) signing gives auto-approval for trusted authors.
- The ZB README states that Java mods have unrestricted system access.
- On this machine `ProjectZomboid64.json` has no `-javaagent`, so ZB is presumably activated from Steam launch options. This is untested.

**Build and packaging** (the author's other Java mods use JDK 21, `javac --release 21`):
- The game is Java 25 bytecode, so `stubs/` holds compile-only stand-ins for the game classes. They are not packaged.
- `tools/checkrefs.py` runs `javap -v` on the built jar and verifies every game or ZB member it references against the real installed jars.
- The jar is made with `jar cf` into `mod/<Id>/42/media/java/client/<Name>.jar`.
- `mod.info` has `versionMin=42.22`, `require=\ZombieBuddy`, `loadModAfter=\ZombieBuddy`, `ZBVersionMin=2.3.0`, `javaJarFile`, `javaPkgName`.
- No Gradle is used.

### 3.2 FMOD from Java (Q2)

`fmod.javafmod` (public statics) delegates to `fmod.javafmodJNI`. Most functions take opaque `SWIGTYPE_p_*` pointer types that Java cannot construct, and the game's own code uses only a small `long`-handle subset.

| Need | Exposed and usable from Java | Note |
|---|---|---|
| Create sound | `FMOD_System_CreateSound(String path, J mode)J` | JNI passes `exinfo = NULL` (`xor ecx,ecx` before `FMOD_System_CreateSound@plt`). No OPENMEMORY, no exinfo, no callbacks. |
| Create PCM stream | `FMOD_System_CreateRAWPlaySound(J mode, J format, J rate)J` | The native exinfo sets 1 channel and a `pcmreadcallback`/`pcmsetposcallback`. See 3.5. |
| Other create calls | `CreateStream`, `CreateDSP`, `RegisterDSP` | Take `SWIGTYPE_p_FMOD_CREATESOUNDEXINFO`, `_DSP_DESCRIPTION` etc. Java has no way to build these or a callback pointer, so a custom DSP read callback is **not** reachable. |
| Release | `FMOD_Sound_Release(J)I`, `FMOD_RAWPlaySound_Release(J)I` | |
| Play | `FMOD_System_PlaySound(J sound, Z paused)J` returns a channel; `FMOD_Channel_SetChannelGroup(JJ)`, `FMOD_System_CreateChannelGroup(String)J` | |
| 3D | `FMOD_Channel_Set3DAttributes(J,FFFFFF)I`, `Set3DMinMaxDistance(JFF)`, `Set3DOcclusion(JFF)`, `javafmodJNI.FMOD_Channel_Set3DLevel(JF)`, `FMOD_Channel_SetReverbProperties(JIF)` | |
| Volume, pause, pitch, loop | `SetVolume(JF)`, `SetPaused(JZ)`, `SetPitch(JF)`, `SetMode(JJ)`, `SetLoopCount(JI)`, `Stop(J)`, `IsPlaying(J)Z` | |
| Position | `FMOD_Channel_SetPosition(JJ)I` (ms; stub sets edx=1), `FMOD_Channel_GetPosition(JI)J` (unit arg), `FMOD_Sound_GetLength(JJ)J` | |
| Sample data | `FMOD_Sound_Lock(JJJ[B[BLjava/lang/Long;Ljava/lang/Long;[J)I`, `FMOD_Sound_Unlock(J[J)I`, `FMOD_Sound_GetData(J[BLFMODSoundData;)I` | Lock copies out only; see Route B. |
| PCM injection | `FMOD_System_RAWPlayData(J,[S,J)I` (native) and `(J,[B,J)I` (Java wrapper: bytes to little-endian shorts, then `len/2`) | |
| Global tweak | `FMOD_System_SetRawPlayBufferingPeriod(J)J` | Sets a global `buf_delay`. |

The native library exports about 900 symbols, including `Java_fmod_javafmodJNI_FMOD_1System_1CreateStream`. The callback-bearing signatures are unusable from Java as noted. The strings `_Z15pcmreadcallbackP10FMOD_SOUNDPvj` and `_Z17pcmsetposcallbackP10FMOD_SOUNDijj` are used only by the RAW-play path.

### 3.3 The game's sound path (Q3)

- `FMODManager.loadSound(String)J` calls `ZomboidFileSystem.getAbsolutePath`, checks `fileToSoundMap`, otherwise `javafmod.FMOD_System_CreateSound(path, 16)` (3D), and stores the result. `loadSound(String, Z)` uses mode 18 (3D | LOOP_NORMAL). `fileToSoundMap` is `private final HashMap`.
- `FMODSoundEmitter.addSound(GameSoundClip, F, IsoObject)`:
  - for a `file` clip it calls `FMODManager.loadSound(file)`, `FMOD_System_PlaySound(sound, true)`, `Channel_SetVolume`, `Channel_SetPriority`, `Channel_SetChannelGroup(channelGroupInGameNonBankSounds)`, and `Channel_SetMode(..., 8)` when the clip is not 3D;
  - then it creates a `FileSound` (fields `sound`, `channel`, `is3d`, `lx/ly/lz`, `ambient`) and queues it in `toStart`.
- `FileSound.tick` (per frame):
  - sets `Channel_Set3DAttributes(ch, x, y, z*3.0, ...)`;
  - sets `Set3DLevel`, `Set3DMinMaxDistance` and `SetReverbProperties`;
  - computes `Set3DOcclusion` (0.33/0.6/0.8/0.9... depending on room, building, door and window);
  - applies `getVolume()` and `SetPitch`.
- Game-wide behavior: in `FMODManager`, `FMOD_Sound_Release` is not called for this map. This matches the earlier notes. The user's 20-OGG test saw no RSS growth, so the cache is not the problem it looked like; it still never frees.
- `StoryEmitter.playSound` is a second in-game consumer of raw `PlaySound` plus `Set3DAttributes` and `Set3DOcclusion`.

### 3.4 Does the game stream audio? (Q4)

Yes, voice chat is the PCM streaming path (`zombie.core.raknet.VoiceManager`, `zombie.core.raknet.RakVoice`):

- Constants: `sampleRate = 16000`, `period = 300`, `buffering = 8000` (`<clinit>`).
- `getUserPlaySound(S)J` creates, per remote player:
  `FMOD_System_CreateRAWPlaySound(is3D ? 1170 : 1154, 2, sampleRate)`, then `FMOD_System_PlaySound(sound, ...)`, `Channel_SetVolume`, `Channel_SetPriority`, `Channel_Set3DMinMaxDistance`, `Channel_SetChannelGroup(fmodChannelGroup)`.
  - 1170 = 0x492 = OPENUSER (0x400) | CREATESTREAM (0x80) | LOOP_NORMAL (0x2) | 3D (0x10). 1154 is the same without 3D.
  - Format argument 2 means PCM16.
- `UpdateVMClient` receives frames with `RakVoice.ReceiveFrame(J, [B)Z`, positions the channel (`Channel_Set3DAttributes`, `Channel_Set3DLevel`), then pushes with `FMOD_System_RAWPlayData(sound, buf, buf.length)`.
- Radio case: for a voice relayed through a nearby radio, it calls `checkForNearbyRadios`, then `setUserPlaySound(ch, DeviceData.getDeviceVolume())` and `DeviceData.doReceiveMPSignal(dist)`.
- `InitVMClient` calls `FMOD_System_SetRawPlayBufferingPeriod(buffering)` with 8000.
- Microphone capture uses `CreateRecordSound`, `RecordStart`, `GetRecordPosition` and `FMOD_Sound_GetData`.
- Music is mostly FMOD Studio events (`SoundManager.DoMusic`). `SoundManager$Music.stop()` releases its sound.

### 3.5 RAW play native behavior (from disassembly of `libfmodintegration64.so`)

- **Create.** `Java_fmod_javafmodJNI_FMOD_1System_1CreateRAWPlaySound` builds the exinfo with 1 channel, `defaultfrequency = rate`, `format` from arg 2 (1 to 4 for 8, 16, 24, 32 bit), `decodebuffersize = rate/100`, `length = rate*bytesPerSample/5` (a 0.2 s looping user sound), plus the read and set-position callbacks. It allocates a 64 KB ring (struct `0x10038`) and registers it in a global list.
- **Push.** `RAWPlayData` finds the ring by sound handle and rejects the call if `len*2 > 0x400` bytes. **The limit is 512 PCM16 samples per call** (about 23 ms at 22050 Hz). It returns `FMOD_ERR_INVALID_PARAM` (0x1c) otherwise.
- **Read callback (`pcmreadcallback`).**
  - `buf_delay` starts at 0 (it is in `.bss`) and is raised to the largest read request size. It is set explicitly by `SetRawPlayBufferingPeriod` (valid 100 to 32768 bytes).
  - If more than `2*buf_delay` bytes are buffered, the oldest data is **skipped** (latency clamp).
  - If fewer bytes than requested are available, it writes `buf_delay` bytes of zeros into the ring, outputs silence, and re-buffers.
  - The feeder therefore must keep the fill level between `buf_delay` and `2*buf_delay` bytes. At the voice default of 8000 bytes that is 4000 to 8000 samples, about 180 to 360 ms at 22050 Hz.
- `buf_delay` is **global** and shared with voice chat. In multiplayer the voice code already sets 8000.

### 3.6 Memory

- Per radio-ring (Route B): one shared 8 s ring, about 350 KB.
- Route A: a 64 KB native ring per RAW sound.
- Decoder working set: roughly one slice of code (16 x 2 bytes) plus a 1 to 6 s PCM chunk, under 0.3 MB.
- **100 hours of 16-sine data is about 290 MB at 2.9 MB/h** (`FourierMusic/NOTES.md:57`). Songs are decoded only as the broadcast reaches them, so nothing large stays resident. Nothing needs to be kept in memory after it has been written to the ring.

## 4. Whether Java can feed PCM through what is exposed (Q2 conclusion)

Yes, but only through three narrow paths:

1. `CreateRAWPlaySound` plus `RAWPlayData`. This is the sanctioned PCM pipe and is already used by voice chat.
2. `Sound_Lock` / `Sound_Unlock` on a loaded sample, with the raw pointers written to through Unsafe or FFI.
3. Whole-file load via `FMODManager.loadSound`.

A custom DSP, a PCM read callback and `OPENMEMORY` are not available through the JNI wrapper. They would only come through Route C.

## 5. Decoder details that matter (from `FourierMusic/sines.py`)

- Constants: `SR=22050, HOP=512`. Each code is 16 bits (10-bit pitch in quarter-semitone steps from 27.5 Hz, 6-bit loudness in 1.5 dB steps), with up to 16 codes per slice (`-k 16`).
- Each slice adds a Hann-windowed sine grain of `2*HOP` samples at `i*HOP`. Matching pitch (within 2 codes) continues the previous phase; new tones get a random phase.
- **Start at any offset.** Begin at slice `i` with an empty `prev` and discard the first `HOP` samples. Better, begin at `i-1`, discard the first `HOP` samples, and accept random phases only for the first slice. Seeking needs no index beyond `slice = offsetMs * 22050 / 1000 / 512`.
- **Two things are not in the per-slice codes and must go in the file header:**
  - the per-song normalization gain (`y / abs(y).max() * 0.9`), which is a whole-clip peak;
  - the lowpass. `sosfiltfilt` is zero-phase and offline. In Java use a causal 2-pole Butterworth biquad (or two cascaded) at 3500 Hz. The magnitude is close, and the phase difference is inaudible for this sound.
- Phase state is a small array of 16 doubles. Precision of float versus double is not an issue at this size.

## 6. CPU cost (Q5)

Measured with `bench/Bench.java` (JDK 21, 32-thread desktop, 60 s of synthetic data, 16 grains per slice, 22050 Hz, 512 hop, 1024-sample grains), after JIT warm-up:

| Method | CPU per second of audio | Real-time factor |
|---|---|---|
| `Math.sin` per sample | about 6.1 ms | about 165x |
| complex-phasor rotation (one `sin`/`cos` per grain) | about 1.13 ms | about 880x |

- Work per audio second is 43 slices x 16 grains x 1024 samples, about 0.7 million grain-samples.
- Five independent decoders: about 30 ms/s (3 percent of one core) with `Math.sin`, or 5.7 ms/s (0.6 percent) with phasors.
- With the shared broadcast model (Route B) there is one decoder, about 0.1 to 0.6 percent of a core.
- Phasor drift over a 1024-sample grain is negligible in double precision.
- The decoder is therefore trivial. The real constraints are pacing (Route A) and the memory-write mechanics (Route B), not CPU. Run it on its own thread, not on the game thread.

## 7. Does the decoder run everywhere?

- **Every client that should hear the station needs ZB and the jar.** Audio is client-side. The server does not render sound. In single player the one machine is the client.
- **A dedicated server needs no decoder, no ZB and no jar.** Put the jar in `media/java/client/` so ZB skips it on servers (`JavaModInfo.java:130-145`). The server needs only the Lua that registers the channel (100.4) and any shared schedule data.
- **Keep clients in step with no network traffic.** Derive the broadcast position from shared world time (game time/seed from the server) plus a fixed schedule, and keep the song and DJ order deterministic from a seed. Every client then computes the same station time.
- **Clients without ZB.** The Lua should detect that the Java side is missing (the global `SRSynth` is nil, or `ZombieBuddy.getJavaModStatus` says not loaded) and fall back: the baked OGG/MP3 fallback being tested, or a short "this station needs ZombieBuddy" loop on the tuned channel.
- **ZB can be present but the jar unapproved.** The player may click No in the approval dialog. The Lua must treat that the same as ZB missing.

## 8. Risks (Q6)

1. **Game updates.** Build 42.23 already broke other users' Java mods (`GameClient.sendPlayerHit` and `WeaponHit` removed, an anti-cheat method return type changed). Our surface:
   - `javafmod` statics, backed by `libfmodintegration64.so` symbol names;
   - private `FMODManager.fileToSoundMap` (Route A only);
   - `FMODSoundEmitter$FileSound.getRef` returning the channel;
   - `FMODManager.instance.loadSound`.
   Mitigate with the user's `checkrefs.py` step in `build.sh` and a startup self-test that disables the Java path (falling back to baked files) if any reflective lookup fails.
2. **Multiplayer and servers.** The audio path is client-side only. The host process on a listen server is a client and loads the jar normally. Dedicated servers skip `media/java/client/` jars. Voice chat and RAW playback share the global `buf_delay` (Route A): do not change it in multiplayer sessions where voice is enabled.
3. **Steam Workshop and user friction.** The Workshop has no ZB-specific prohibition that I could find, and ZB itself and other Java mods (Viewpoint, True Ballistics) are published there. I did not verify Steam's current rules; this is unconfirmed. The real friction is on players:
   - the ZB jar plus a launch option (manual on Linux and macOS);
   - a native approval dialog for the mod's jar;
   - no automatic ZB update path on macOS and Linux beyond the mod's own self-updater.
   Many players will not do this, so the baked-audio fallback is not optional if the station is meant for everyone.
4. **Security perception.** Java mods are unrestricted. Signing (ZBS) and open source help trust.
5. **Native fragility.** Writing through raw pointers (Route B) can crash the JVM if a sample is released or reloaded underneath the writer. The writer must verify the handle on every write and never write past the Lock-returned length.

## 9. UNKNOWN / needs in-game test

1. **Route B: does `Sound_Lock` return usable native pointers in `long[] h`, and do writes through them land in the playing sample?** Check the layout of `h` (assumed ptr1, ptr2, len1, len2), whether the `byte[]` args must be at least `len` long, and what happens when a lock range wraps the loop end.
2. **Route B: is the default-mode sample (mode 16, no `CREATESAMPLE`) stored as PCM16 and writable while a channel is playing it?** Test with the WAV placeholder versus an OGG placeholder.
3. **Route B: seek precision and resync.** `Channel_SetPosition` is in ms. Measure drift between channels and the broadcast clock over 10+ minutes and whether a re-seek is audible. Also check behavior when the game is paused (`pauseSoundAndMusic`) and when two radios attach at different times.
4. **Route A: real-time pacing.** Can a 20 ms Java ticker keep 4000 to 8000 samples buffered without glitches (GC pauses with Shenandoah, FMOD output clock versus `System.nanoTime` drift)? Does `FMOD_Channel_GetPosition` on the RAW channel (0.2 s loop) give a usable consumed-sample counter for closed-loop feeding?
5. **Route A: does a `CREATESTREAM` RAW sound behave when played, stopped and played again through `FMODSoundEmitter`, and does `FileSound.stop` (which only calls `Channel_Stop`) leave the ring in a safe state?** Is a pool of sound names needed for concurrent radios?
6. **Volume.** Does `FileSound.getVolume()` already include the player's sound-effects slider, so a Java-fed clip matches the volume of our file clips? (The Lua test shows `setVolume(handle, vol)` is enough for file clips.)
7. **Is `Channel_SetPosition` on the emitter's channel ever overridden?** `FileSound.tick` does not reset the position as far as the disassembly shows, but it calls `SetPaused(false)` on the first frame.
8. **Thread-safety of calling `javafmod` from a non-game thread.** Voice chat does it from its own thread, so it is likely fine. `FMOD_System_Init` flags were not decoded here.
9. **How ZB is activated on this machine** (launch options versus `ProjectZomboid64.json`), and whether the approval prompt appears on a Steam Deck / Linux without a display.
10. **Steam Workshop acceptance of a Java-dependent mod** and how the page should present the ZB requirement.
11. **Lowpass and normalization parity.** Compare the Java causal lowpass against the Python `sosfiltfilt` output by ear and by spectrum, and confirm that the stored per-song gain reproduces the 0.9 peak.
12. **Does a separate Java-side tuner hook (the radio's frequency and power state) exist?** Lua can already read the device state; Java does not need to. It is untested whether the `emitter` is cleaned and recreated often enough (about 16 tiles) to make re-attach and re-seek frequent.

## 10. Suggested spike order

1. Spike 1 (about half a day): a ZB client jar with a `@LuaMethod` global that, given a channel handle, calls `Channel_GetPosition`/`Channel_SetPosition` and `Sound_GetLength` on the placeholder WAV. Confirms handle semantics and the seek.
2. Spike 2: `Sound_Lock` with Unsafe writes of a generated sine tone into the looping placeholder. Confirms the write path (unknown 1 and 2).
3. Spike 3: port `sines.decode` to Java (phasor method plus causal lowpass), compare to the Python output, then feed it through spike 2.
4. If spike 2 fails, switch to Route A and run spikes 4 and 5.
