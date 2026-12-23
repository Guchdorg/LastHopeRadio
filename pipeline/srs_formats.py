"""Encoder settings for the "baked sine" comparison formats (shared by make_sine_audio.py and spike/build_spike.py).
fmt -> (file suffix, ffmpeg args). All mono."""
SONG_FORMATS = {
    # normal (non-sine) control
    "mp3lo":    (".mp3lo.mp3",   ["-ar", "11025", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "8k"]),
    # 16-sine "B" (sines.py -k 16 --lowpass 3500)
    "s16mp3":   (".s16mp3.mp3",  ["-ar", "11025", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "16k"]),
    "s16mp3lo": (".s16mp3lo.mp3", ["-ar", "11025", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "8k"]),
    "s16ogg":   (".s16ogg.ogg",  ["-ar", "22050", "-ac", "1", "-c:a", "libvorbis", "-q:a", "0"]),
    # high-quality Vorbis: about 31 kbps on 16-sine content (about 1.4 GB per 100 h)
    "s16oggq5": (".s16oggq5.ogg", ["-ar", "22050", "-ac", "1", "-c:a", "libvorbis", "-q:a", "5"]),
}
SINE_FORMATS = ["s16mp3", "s16mp3lo", "s16ogg", "s16oggq5"]
# formats that exist only for songs: other clips (DJ, bed) play this format instead
FALLBACK = {"mp3lo": "mp3", "s16mp3": "mp3", "s16mp3lo": "mp3", "s16ogg": "mp3", "s16oggq5": "ogg"}

# Final in-game encodings (22050 Hz mono OGG Vorbis). Used by render_song.py / render_dj.py.
SONG_OGG_ARGS = ["-ar", "22050", "-ac", "1", "-c:a", "libvorbis", "-q:a", "5"]   # jingles; songs until v1.1 (16-sine "B")
SONG_CLEAN_ARGS = [*SONG_OGG_ARGS[:-1], "3"]   # songs since the "underwater" complaints: no sines, no radio filter
DJ_OGG_ARGS = ["-ar", "22050", "-ac", "1", "-c:a", "libvorbis", "-q:a", "4"]     # same as the spike's DJ ogg
