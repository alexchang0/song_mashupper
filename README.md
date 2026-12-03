# Song Mashupper

A local Music Information Retrieval experiment. Upload two tracks to inspect musical features, preview estimated 4/4 downbeats and phrase boundaries, then tempo-match and mix aligned phrases into a downloadable WAV.

Flask provides the local website and endpoints. Audio decoding, feature analysis, alignment, and mixing are kept in separate modules. Uploads are processed in memory and are not retained.

## Requirements

- Python 3.12 (tested with 3.12.4)
- Beat This for beat and downbeat detection (PyTorch CPU inference)
- FFmpeg or another librosa-supported backend for MP3 decoding; WAV and FLAC are handled by SoundFile

On macOS, install FFmpeg with `brew install ffmpeg`. On other systems, use the operating system's package manager.

## Run locally

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python run.py
```

Open <http://127.0.0.1:5000>, choose two tracks, preview each original, and choose one start point per song before selecting **Analyze selected excerpts**. Each selection is up to 30 seconds, ending at the song's end if sooner. Only those two excerpts are analyzed and mashed up. After analysis, the players and beat timelines are restricted to the chosen excerpts; beat positions and downbeat selections are excerpt-relative. Use the detected BPM or choose half-time/double-time; the numeric BPM fields remain editable. Choose each song's phrase length independently: Half-time (8 bars), Normal (4 bars), or Double-time (2 bars). Then generate and play the WAV in the page or download it.

Beat This's model weights (about 78 MB) download from the upstream project on first analysis and are cached by PyTorch. Subsequent analyses reuse the loaded model and cached beat predictions. The official package is MIT licensed and requires PyTorch and torchaudio: [Beat This repository](https://github.com/CPJKU/beat_this).

Detected keys appear in the mashup controls and can be corrected per song. Choose a final mashup key center to transpose tracks toward that tonic. Pitch shifting preserves each track's major/minor mode, so it does not convert between modes. If a source key is unknown and left blank, that track is not transposed.

Run automated checks with:

```sh
python -m unittest discover -s tests -v
```

## Alignment approach

- Beat This supplies the beat and downbeat timestamps, including local tempo changes. Its median beat spacing is shown as the primary tempo estimate, while Librosa's global tempo remains visible for comparison. The active BPM input and half/double-time controls remain user-editable.
- In automatic mode, Beat This's first detected downbeat anchors the 4/4 grid. A manually selected downbeat overrides it. Downbeat detections are still estimates and can be wrong.
- A selected half-time BPM uses every other detected pulse; double-time inserts intermediate beats. A selected downbeat anchors the measure grid; with no selection, Beat This's downbeat anchors it when available, with the accent heuristic as a fallback.
- Phrase lengths are 8, 16, or 32 beats (2, 4, or 8 bars). When the two songs use different phrase lengths, the generator aligns at their shared boundary interval, the longer setting, while each preview retains its own phrase markers. These options do not change either source BPM or the target BPM.
- Key analysis uses a chroma profile. Per-song source key overrides determine the semitone interval to the selected output tonic; pitch shifting runs before tempo stretching and works on copies of the uploaded audio.
- The selected phrase length groups 2, 4, or 8 bars. The generator stretches each 4-beat bar independently to four target beats, then joins the configured number of bars into each alignment chunk. This resets beat phase at each bar and chunk boundary, limiting cumulative drift while retaining local tempo changes detected in the source.
- Only complete phrases available in both tracks are mixed. The output is stereo 44.1 kHz float during processing and 16-bit PCM WAV on export.

Time stretching uses Librosa's fixed-rate phase vocoder per bar. The bar duration comes from its detected beat timestamps; the selected BPM chooses the beat interpretation and the target BPM defines the output bar length. Within-bar timing can still vary. The interface reports estimated beat residuals at the beginning, middle, and end, plus the largest residual; bar boundaries are resynchronized by construction.

## Test recordings and current observations

Local files in `test_audio/` are ignored by Git. On the current Friends Forever and Canon recordings, Beat This produced 453 and 451 beat timestamps respectively. Median spacing was about 81.1 BPM and 73.2 BPM; Librosa reported 161.5 BPM and 126 BPM. Canon's Beat This intervals gradually tighten across the recording (roughly 0.86 to 0.78 seconds), reflecting a tempo change that a single global BPM does not capture. Friends Forever's timestamps include a few early closely spaced detections. These estimates should be reviewed in the timeline and BPM can still be overridden manually.

Beat tracking and downbeat estimates can still fail or return extra/missing events. A fixed 4/4 model will not fit pickups, unusual meters, rubato, or every musical phrase. Bar-by-bar phase-vocoder processing and pitch shifting can introduce audible artifacts. Key estimates can be wrong, and chromatic transposition cannot change a track's major/minor mode. BPM, key-center, and starting-beat alignment do not guarantee musical compatibility; this version does not select sections or separate stems.
