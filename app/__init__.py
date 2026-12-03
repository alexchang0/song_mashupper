"""Flask application factory."""

import json
import math

from flask import Flask, jsonify, render_template, request, send_file

from app.audio.analysis import analyze_audio
from app.audio.alignment import estimate_track_grid, grid_summary
from app.audio.loader import AudioLoadError, crop_audio, load_audio, validate_filename
from app.audio.mashup import MashupError, encode_wav, generate_mashup

ALLOWED_EXTENSIONS = {".mp3", ".wav", ".flac"}


def _segments_from_request(form):
    if "segments_a" not in form and "segments_b" not in form:
        raise ValueError("Choose one excerpt from each song before analysis.")
    try:
        segments_a = json.loads(form.get("segments_a", "[]"))
        segments_b = json.loads(form.get("segments_b", "[]"))
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Segment selections are invalid. Add the song passages again.") from exc
    if not isinstance(segments_a, list) or not isinstance(segments_b, list):
        raise ValueError("Segment selections are invalid.")
    if len(segments_a) != 1 or len(segments_b) != 1:
        raise ValueError("Choose exactly one excerpt from each song.")

    result = {"song_a": [], "song_b": []}
    for name, selections in (("song_a", segments_a), ("song_b", segments_b)):
        for selection in selections:
            try:
                start = float(selection["start"])
                end = float(selection["end"])
            except (TypeError, KeyError, ValueError) as exc:
                raise ValueError("Each segment needs valid start and end times.") from exc
            if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
                raise ValueError("Segment end times must be after their start times.")
            if end - start > 30.0 + 1e-6:
                raise ValueError("Each selected segment is limited to 30 seconds.")
            result[name].append({"start": start, "end": end})
    return result


def _validate_segment_durations(segments, audios):
    for name, selections in segments.items():
        duration = audios[name].duration
        if any(segment["end"] > duration for segment in selections):
            raise ValueError("A selected segment ends after its song has finished.")


def create_app(test_config=None):
    app = Flask(__name__)
    # Leave room for multipart boundaries around two 50 MiB file uploads.
    app.config.from_mapping(MAX_CONTENT_LENGTH=102 * 1024 * 1024)
    if test_config:
        app.config.update(test_config)

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.errorhandler(413)
    def too_large(_error):
        return jsonify(error="The combined upload must be about 100 MB or smaller."), 413

    @app.post("/api/analyze")
    def analyze():
        results = {}
        try:
            segments = _segments_from_request(request.form)
            audios = {}
            for field, label in (("song_a", "Song A"), ("song_b", "Song B")):
                upload = request.files.get(field)
                if upload is None or not upload.filename:
                    return jsonify(error=f"Choose a file for {label}."), 400
                validate_filename(upload.filename)
                audio = load_audio(upload.stream, upload.filename)
                audios[field] = audio
            _validate_segment_durations(segments, audios)
            for field, label in (("song_a", "Song A"), ("song_b", "Song B")):
                excerpt = segments[field][0]
                audio = crop_audio(audios[field], excerpt["start"], excerpt["end"])
                upload = request.files[field]
                results[field] = analyze_audio(audio, upload.filename)
                results[field]["excerpt_start_seconds"] = round(excerpt["start"], 3)
                results[field]["excerpt_end_seconds"] = round(excerpt["end"], 3)
                results[field]["source_duration_seconds"] = round(audios[field].duration, 2)
        except AudioLoadError as exc:
            return jsonify(error=str(exc)), 400
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except Exception:
            app.logger.exception("Audio analysis failed")
            return jsonify(error="Audio analysis failed. Try a shorter or different file."), 500
        return jsonify(songs=results)

    @app.post("/api/alignment-preview")
    def alignment_preview():
        songs = {}
        try:
            segments = _segments_from_request(request.form)
            for field, label, bpm_field, phrase_beats_field in (
                ("song_a", "Song A", "bpm_a", "phrase_beats_a"),
                ("song_b", "Song B", "bpm_b", "phrase_beats_b"),
            ):
                upload = request.files.get(field)
                if upload is None or not upload.filename:
                    return jsonify(error=f"Choose a file for {label}."), 400
                validate_filename(upload.filename)
                source_audio = load_audio(upload.stream, upload.filename)
                _validate_segment_durations({field: segments[field]}, {field: source_audio})
                excerpt = segments[field][0]
                audio = crop_audio(source_audio, excerpt["start"], excerpt["end"])
                analysis = analyze_audio(audio, upload.filename)
                analysis["excerpt_start_seconds"] = round(excerpt["start"], 3)
                analysis["excerpt_end_seconds"] = round(excerpt["end"], 3)
                analysis["source_duration_seconds"] = round(source_audio.duration, 2)
                selected_bpm = request.form.get(bpm_field) or analysis["tempo_bpm"]
                if selected_bpm is None:
                    return jsonify(error=f"Enter a BPM for {label}; none was detected."), 400
                suffix = field[-1]
                downbeat_time = request.form.get(f"manual_downbeat_{suffix}")
                grid = estimate_track_grid(
                    audio,
                    analysis["beat_times_seconds"],
                    analysis["tempo_bpm"],
                    float(selected_bpm),
                    manual_downbeat_time=float(downbeat_time) if downbeat_time else None,
                    detected_downbeat_times=analysis["detected_downbeat_times_seconds"],
                    phrase_beats=int(request.form.get(phrase_beats_field, 16)),
                )
                summary = grid_summary(grid)
                summary["available_downbeats"] = len(grid.downbeat_times)
                songs[field] = {"analysis": analysis, "alignment": summary}
        except (AudioLoadError, ValueError) as exc:
            return jsonify(error=str(exc)), 400
        except Exception:
            app.logger.exception("Alignment preview failed")
            return jsonify(error="Could not estimate phrase alignment for these files."), 500
        return jsonify(songs=songs)

    @app.post("/api/mashup")
    def mashup():
        try:
            segments = _segments_from_request(request.form)
            uploads = {}
            analyses = {}
            for field, label in (("song_a", "Song A"), ("song_b", "Song B")):
                upload = request.files.get(field)
                if upload is None or not upload.filename:
                    return jsonify(error=f"Choose a file for {label}."), 400
                validate_filename(upload.filename)
                source_audio = load_audio(upload.stream, upload.filename)
                uploads[field] = (upload.filename, source_audio)
            _validate_segment_durations(segments, {key: value[1] for key, value in uploads.items()})
            for field, _label in (("song_a", "Song A"), ("song_b", "Song B")):
                filename, source_audio = uploads[field]
                excerpt = segments[field][0]
                audio = crop_audio(source_audio, excerpt["start"], excerpt["end"])
                uploads[field] = (filename, audio)
                analyses[field] = analyze_audio(audio, filename)
                analyses[field]["excerpt_start_seconds"] = round(excerpt["start"], 3)
                analyses[field]["excerpt_end_seconds"] = round(excerpt["end"], 3)
                analyses[field]["source_duration_seconds"] = round(source_audio.duration, 2)

            bpm_a = request.form.get("bpm_a") or analyses["song_a"]["tempo_bpm"]
            bpm_b = request.form.get("bpm_b") or analyses["song_b"]["tempo_bpm"]
            if bpm_a is None or bpm_b is None:
                return jsonify(
                    error="A tempo could not be estimated for one track. Enter its BPM manually."
                ), 400
            target_bpm = request.form.get("target_bpm")
            if not target_bpm:
                return jsonify(error="Choose a target BPM."), 400
            downbeat_a = request.form.get("manual_downbeat_a")
            downbeat_b = request.form.get("manual_downbeat_b")
            phrase_beats_a = request.form.get("phrase_beats_a", 16)
            phrase_beats_b = request.form.get("phrase_beats_b", 16)
            source_key_a = request.form.get("source_key_a") or None
            source_key_b = request.form.get("source_key_b") or None
            target_key = request.form.get("target_key", "C")

            mix, metadata = generate_mashup(
                uploads["song_a"][1],
                uploads["song_b"][1],
                bpm_a=bpm_a,
                bpm_b=bpm_b,
                target_bpm=target_bpm,
                volume_a=request.form.get("volume_a", 0.75),
                volume_b=request.form.get("volume_b", 0.75),
                beat_times_a=analyses["song_a"]["beat_times_seconds"],
                beat_times_b=analyses["song_b"]["beat_times_seconds"],
                detected_downbeat_times_a=analyses["song_a"]["detected_downbeat_times_seconds"],
                detected_downbeat_times_b=analyses["song_b"]["detected_downbeat_times_seconds"],
                detected_bpm_a=analyses["song_a"]["tempo_bpm"],
                detected_bpm_b=analyses["song_b"]["tempo_bpm"],
                phrase_beats_a=int(phrase_beats_a),
                phrase_beats_b=int(phrase_beats_b),
                manual_downbeat_a=float(downbeat_a) if downbeat_a else None,
                manual_downbeat_b=float(downbeat_b) if downbeat_b else None,
                source_key_a=source_key_a,
                source_key_b=source_key_b,
                target_key=target_key,
            )
            response = send_file(
                encode_wav(mix),
                mimetype="audio/wav",
                as_attachment=True,
                download_name="mashup.wav",
                max_age=0,
            )
            response.headers["X-Mashup-Duration"] = f"{metadata['duration_seconds']:.3f}"
            response.headers["X-Mashup-Target-Bpm"] = f"{metadata['target_bpm']:.1f}"
            response.headers["X-Mashup-Peak"] = f"{metadata['peak_after_limiter']:.4f}"
            response.headers["X-Mashup-Alignment"] = json.dumps({
                key: metadata[key]
                for key in (
                    "phrase_count", "segment_count", "bar_count", "phrase_duration_seconds", "phrase_start_a_seconds",
                    "phrase_start_b_seconds", "downbeat_confidence_a", "downbeat_confidence_b",
                    "downbeat_source_a", "downbeat_source_b",
                    "interpretation_a", "interpretation_b", "drift_a_ms", "drift_b_ms",
                    "manual_downbeat_a", "manual_downbeat_b", "phrase_beats_a", "phrase_beats_b",
                    "aligned_phrase_beats",
                    "source_key_a", "source_key_b", "target_key", "pitch_shift_semitones_a",
                    "pitch_shift_semitones_b",
                )
            })
            return response
        except AudioLoadError as exc:
            return jsonify(error=str(exc)), 400
        except MashupError as exc:
            return jsonify(error=str(exc)), 400
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except Exception:
            app.logger.exception("Mashup generation failed")
            return jsonify(error="Mashup generation failed. Try shorter or different files."), 500

    return app
