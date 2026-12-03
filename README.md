# Song Mashupper

This repository has two versions of the project:

- `main` keeps the Flask/Python implementation.
- `gh-pages` is the browser-only edition intended for GitHub Pages. Its entry point is the root `index.html`; it does not call the Flask routes.

## Browser edition

The browser app lets a user choose one start point in each uploaded file. It takes up to 30 seconds from each start, analyzes the excerpts locally, displays estimated BPM/key and beat markers, and lets the user select the downbeat and phrase length. Mashup generation pitch-shifts each track toward a separately selected final key, stretches detected bars to a target BPM, normalizes their loudness within a gain limit, mixes them simultaneously, limits the peak, and creates a downloadable WAV.

### Try it locally

Serve the repository root over HTTP (ES modules and WebAssembly do not work reliably from `file://`):

```sh
python3 -m http.server 8000
```

Open <http://localhost:8000>. The browser needs internet access to load the pinned Essentia.js and SoundTouchJS builds from their CDNs. Uploaded audio is decoded and processed in the browser and is not sent to this repository or a backend. Each upload is limited to 50 MB; actual limits depend on the device's available memory and audio decoder.

### Publish with GitHub Pages

In repository **Settings → Pages**, choose **Deploy from a branch**, select `gh-pages` and `/(root)`, then save. GitHub Pages will serve the static app from this branch. The app uses relative local asset paths, so it works from the repository Pages URL.

## Browser packages and notices

- [Essentia.js 0.1.3](https://github.com/MTG/essentia.js) supplies key, tempo, and beat estimates through WebAssembly. It is licensed under AGPL-3.0. This repository contains the app source; review that license's obligations before distributing or hosting a modified version.
- [SoundTouchJS AudioWorklet 2.1.1](https://github.com/cutterbl/SoundTouchJS) supplies offline pitch-preserving tempo changes and semitone shifts. Its processor is included in this branch as `soundtouch-processor.js`; the package notice and MPL-2.0 terms are in `LICENSE.soundtouchjs`.
- The browser Web Audio API decodes audio and renders the excerpts; the app writes PCM WAV directly in JavaScript.

Essentia.js is loaded from a pinned CDN URL; the SoundTouchJS processor is served by GitHub Pages from this branch. This avoids needing a server-side build step. The first analysis can take longer while WebAssembly files load. Processing time and memory use vary by browser and device.

## Limitations

Beat and key estimates can be wrong, particularly on short or harmonically ambiguous excerpts. Without a manual downbeat, the app treats the first beat in its selected tempo interpretation as the start. Tempo overrides can select half-time/double-time interpretations; generated bars are individually resynchronized from detected beat timestamps. This reduces cumulative drift but cannot correct missed or false beat detections. The phase-vocoder/WSOLA-based stretching and pitch shift can introduce artifacts. BPM and starting-beat alignment do not guarantee musical compatibility.

The original Flask implementation and its Python tests remain in this branch for reference; the static website does not use them.
