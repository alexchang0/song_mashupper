"""Tempo-match and mix two decoded tracks into a short-lived WAV payload."""

from __future__ import annotations

import io

import librosa
import numpy as np
import soundfile as sf

from app.audio.alignment import BEATS_PER_PHRASE, TrackGrid, estimate_track_grid
from app.audio.loader import LoadedAudio, SAMPLE_RATE

PEAK_CEILING = 0.98
RMS_TARGET = 0.08
MAX_RMS_GAIN = 4.0
PITCH_CLASSES = ("C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B")


class MashupError(ValueError):
    """Raised when mashup settings or source tracks cannot be processed."""


def _validate_bpm(value: float, label: str) -> float:
    try:
        bpm = float(value)
    except (TypeError, ValueError) as exc:
        raise MashupError(f"Enter a valid {label} BPM.") from exc
    if not np.isfinite(bpm) or not 30 <= bpm <= 300:
        raise MashupError(f"{label} BPM must be between 30 and 300.")
    return bpm


def _stereo(samples: np.ndarray) -> np.ndarray:
    if samples.ndim != 2 or samples.shape[0] == 0 or samples.shape[1] == 0:
        raise MashupError("A track has no audio samples.")
    if samples.shape[1] == 1:
        return np.repeat(samples, 2, axis=1)
    if samples.shape[1] > 2:
        return samples[:, :2]
    return samples


def _key_pitch_class(value: str | None, label: str, *, optional: bool = False) -> int | None:
    if value in (None, "") and optional:
        return None
    if not isinstance(value, str):
        raise MashupError(f"Choose a valid {label}.")
    root = value.split()[0]
    if root not in PITCH_CLASSES:
        raise MashupError(f"Choose a valid {label}.")
    return PITCH_CLASSES.index(root)


def _semitone_shift(source_key: str | None, target_key: str) -> int:
    source_pitch = _key_pitch_class(source_key, "source key", optional=True)
    target_pitch = _key_pitch_class(target_key, "mashup key")
    if source_pitch is None:
        return 0
    # Choose the smallest chromatic interval to reduce unnecessary stretching.
    return int((target_pitch - source_pitch + 6) % 12 - 6)


def _pitch_shift_audio(audio: LoadedAudio, semitones: int) -> LoadedAudio:
    """Pitch-shift a new working copy without changing duration or source data."""
    if semitones == 0:
        return audio
    try:
        shifted = librosa.effects.pitch_shift(
            audio.samples.T, sr=audio.sample_rate, n_steps=semitones
        ).T
    except Exception as exc:
        raise MashupError("Could not pitch-shift one of the tracks.") from exc
    target_frames = len(audio.samples)
    if len(shifted) > target_frames:
        shifted = shifted[:target_frames]
    elif len(shifted) < target_frames:
        shifted = np.pad(shifted, ((0, target_frames - len(shifted)), (0, 0)))
    if not np.isfinite(shifted).all():
        raise MashupError("Pitch-shifting produced invalid audio samples.")
    return LoadedAudio(
        samples=np.asarray(shifted, dtype=np.float32),
        sample_rate=audio.sample_rate,
        duration=audio.duration,
    )


def _stretch_bar(samples: np.ndarray, source_duration: float, target_duration: float) -> np.ndarray:
    rate = source_duration / target_duration
    if not 0.5 <= rate <= 2.0:
        raise MashupError(
            "A phrase needs more than a half-speed or double-speed change. "
            "Choose a closer target BPM or a different phrase."
        )
    try:
        stretched = librosa.effects.time_stretch(samples.T, rate=rate).T
    except Exception as exc:
        raise MashupError("Could not time-stretch one of the bars.") from exc
    target_frames = int(round(target_duration * SAMPLE_RATE))
    if len(stretched) > target_frames:
        stretched = stretched[:target_frames]
    elif len(stretched) < target_frames:
        stretched = np.pad(stretched, ((0, target_frames-len(stretched)), (0, 0)))
    # Avoid a hard sample discontinuity where independently stretched bars
    # are joined; preserve the exact bar duration.
    fade_frames = min(int(0.008 * SAMPLE_RATE), len(stretched) // 8)
    if fade_frames > 1:
        fade_in = np.linspace(0.0, 1.0, fade_frames, dtype=np.float32)[:, None]
        fade_out = np.linspace(1.0, 0.0, fade_frames, dtype=np.float32)[:, None]
        stretched[:fade_frames] *= fade_in
        stretched[-fade_frames:] *= fade_out
    if not np.isfinite(stretched).all():
        raise MashupError("Time-stretching produced invalid audio samples.")
    return np.asarray(stretched, dtype=np.float32)


def _phrase_audio(
    audio: LoadedAudio,
    grid: TrackGrid,
    count: int,
    target_bpm: float,
    phrase_beats: int,
) -> tuple[np.ndarray, list[dict]]:
    if audio.sample_rate != SAMPLE_RATE:
        raise MashupError(f"Tracks must be resampled to {SAMPLE_RATE} Hz before mixing.")
    samples = _stereo(audio.samples)
    phrase_starts = grid.selected_phrase_phase + np.arange(count) * phrase_beats
    target_bar_duration = 4 * 60.0 / target_bpm
    target_phrase_duration = phrase_beats * 60.0 / target_bpm
    bars_per_phrase = phrase_beats // 4
    output_bars = []
    report = []
    for phrase_number, beat_index in enumerate(phrase_starts):
        for bar_number in range(bars_per_phrase):
            bar_beat_index = int(beat_index + bar_number * 4)
            source_start = float(grid.beats[bar_beat_index])
            source_end = float(grid.beats[bar_beat_index + 4])
            first_frame = int(round(source_start * SAMPLE_RATE))
            end_frame = int(round(source_end * SAMPLE_RATE))
            bar = samples[first_frame:end_frame]
            if len(bar) < 2048:
                raise MashupError("A detected bar is too short to stretch reliably.")
            output_start = phrase_number * target_phrase_duration + bar_number * target_bar_duration
            output_bars.append(_stretch_bar(bar, source_end - source_start, target_bar_duration))
            report.append({
                "source_start_seconds": source_start,
                "source_end_seconds": source_end,
                "output_start_seconds": output_start,
                "beat_index": bar_beat_index,
            })
    return np.concatenate(output_bars, axis=0), report


def _drift_at_progress(grid: TrackGrid, phrase_report: list[dict], target_bpm: float) -> dict:
    target_period = 60.0 / target_bpm
    target_bar_duration = 4 * target_period
    errors = []
    total_duration = len(phrase_report) * target_bar_duration
    for bar in phrase_report:
        start_idx = bar["beat_index"]
        input_duration = bar["source_end_seconds"] - bar["source_start_seconds"]
        rate = input_duration / target_bar_duration
        for local_beat in range(5):
            actual = bar["output_start_seconds"] + (grid.beats[start_idx + local_beat] - bar["source_start_seconds"]) / rate
            expected = bar["output_start_seconds"] + local_beat * target_period
            errors.append((actual, float(actual - expected), local_beat))
    summary = {}
    for label, progress in (("start", 0.0), ("middle", 0.5), ("end", 1.0)):
        center = progress * total_duration
        interior = [item for item in errors if item[2] in (1, 2, 3)]
        nearest = min(interior or errors, key=lambda item: abs(item[0] - center))
        summary[label] = round(nearest[1] * 1000.0, 1)
    summary["max_abs_ms"] = round(max(abs(error) for _, error, _ in errors) * 1000.0, 1)
    return summary


def _segment_beat_range(grid: TrackGrid, segment: dict, phrase_beats: int) -> tuple[int, int]:
    """Snap an editor-selected range to detected beats and keep full phrases."""
    start = float(segment["start"])
    end = float(segment["end"])
    if not np.isfinite(start) or not np.isfinite(end) or start < 0 or end <= start or end > grid.duration:
        raise MashupError("Each selected segment must be a valid range inside its song.")
    first_beat = int(np.searchsorted(grid.beats, start, side="left"))
    last_beat = int(np.searchsorted(grid.beats, end, side="right")) - 1
    phase = grid.selected_phrase_phase
    first = first_beat + ((phase - first_beat) % phrase_beats)
    last = last_beat - ((last_beat - phase) % phrase_beats)
    if first >= len(grid.beats) or last <= first:
        needed_seconds = phrase_beats * 60.0 / grid.selected_bpm
        raise MashupError(
            f"Each segment must contain a complete aligned phrase of {phrase_beats} beats "
            f"(about {needed_seconds:.1f} seconds at the selected tempo). Choose a longer range."
        )
    return first, last


def _local_grid(grid: TrackGrid, first: int, end: int, phrase_beats: int) -> TrackGrid:
    beats = grid.beats[first : end + 1].copy()
    return TrackGrid(
        beats=beats,
        downbeat_phase=0,
        confidence=grid.confidence,
        detected_bpm=grid.detected_bpm,
        selected_bpm=grid.selected_bpm,
        interpretation=grid.interpretation,
        duration=float(beats[-1]),
        phrase_beats=phrase_beats,
        phrase_phase=0,
        manual_downbeat_time=grid.manual_downbeat_time,
        downbeat_source=grid.downbeat_source,
    )


def _combine_drifts(drifts: list[dict]) -> dict:
    return {
        "start": drifts[0]["start"],
        "middle": drifts[len(drifts) // 2]["middle"],
        "end": drifts[-1]["end"],
        "max_abs_ms": max(item["max_abs_ms"] for item in drifts),
    }


def _rms_match(samples: np.ndarray) -> np.ndarray:
    rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
    if rms <= 1e-8:
        return samples
    gain = min(MAX_RMS_GAIN, RMS_TARGET / rms)
    return samples * np.float32(gain)


def generate_mashup(
    song_a: LoadedAudio,
    song_b: LoadedAudio,
    *,
    bpm_a: float,
    bpm_b: float,
    target_bpm: float,
    volume_a: float = 0.75,
    volume_b: float = 0.75,
    beat_times_a: list[float] | None = None,
    beat_times_b: list[float] | None = None,
    detected_downbeat_times_a: list[float] | None = None,
    detected_downbeat_times_b: list[float] | None = None,
    segments_a: list[dict] | None = None,
    segments_b: list[dict] | None = None,
    detected_bpm_a: float | None = None,
    detected_bpm_b: float | None = None,
    phrase_beats_a: int = BEATS_PER_PHRASE,
    phrase_beats_b: int = BEATS_PER_PHRASE,
    manual_downbeat_a: float | None = None,
    manual_downbeat_b: float | None = None,
    source_key_a: str | None = None,
    source_key_b: str | None = None,
    target_key: str = "C",
) -> tuple[np.ndarray, dict]:
    """Return a stereo float mix and basic information about its processing."""
    bpm_a = _validate_bpm(bpm_a, "Song A")
    bpm_b = _validate_bpm(bpm_b, "Song B")
    target_bpm = _validate_bpm(target_bpm, "target")
    if segments_a is None and segments_b is None:
        segments_a = [{"start": 0.0, "end": song_a.duration}]
        segments_b = [{"start": 0.0, "end": song_b.duration}]
    if not segments_a or not segments_b or len(segments_a) != len(segments_b) or len(segments_a) > 30:
        raise MashupError("Select the same number of paired segments for both songs, from 1 to 30.")
    try:
        volume_a = float(volume_a)
        volume_b = float(volume_b)
    except (TypeError, ValueError) as exc:
        raise MashupError("Track volume must be a number between 0 and 1.5.") from exc
    if not all(np.isfinite(v) and 0 <= v <= 1.5 for v in (volume_a, volume_b)):
        raise MashupError("Track volume must be between 0 and 1.5.")

    try:
        grid_a = estimate_track_grid(
            song_a, beat_times_a if beat_times_a is not None else [], detected_bpm_a or bpm_a, bpm_a,
            manual_downbeat_time=manual_downbeat_a,
            detected_downbeat_times=detected_downbeat_times_a,
            phrase_beats=phrase_beats_a,
        )
        grid_b = estimate_track_grid(
            song_b, beat_times_b if beat_times_b is not None else [], detected_bpm_b or bpm_b, bpm_b,
            manual_downbeat_time=manual_downbeat_b,
            detected_downbeat_times=detected_downbeat_times_b,
            phrase_beats=phrase_beats_b,
        )
    except ValueError as exc:
        raise MashupError(str(exc)) from exc
    if not 0.5 <= target_bpm / bpm_a <= 2.0 or not 0.5 <= target_bpm / bpm_b <= 2.0:
        raise MashupError("Keep the target BPM within half to double each selected track BPM.")

    semitones_a = _semitone_shift(source_key_a, target_key)
    semitones_b = _semitone_shift(source_key_b, target_key)

    # Segment pairs are assembled in user order. Each pair uses the same number
    # of complete selected phrase units, snapped to the detected beat grids.
    aligned_phrase_beats = max(phrase_beats_a, phrase_beats_b)
    shifted_a = _pitch_shift_audio(song_a, semitones_a)
    shifted_b = _pitch_shift_audio(song_b, semitones_b)
    rendered_a = []
    rendered_b = []
    report_a = []
    report_b = []
    drift_a = []
    drift_b = []
    phrase_count = 0
    selected_segment_ranges = []
    for segment_a, segment_b in zip(segments_a, segments_b):
        first_a, end_a = _segment_beat_range(grid_a, segment_a, aligned_phrase_beats)
        first_b, end_b = _segment_beat_range(grid_b, segment_b, aligned_phrase_beats)
        common_beats = min(end_a - first_a, end_b - first_b)
        end_a = first_a + common_beats
        end_b = first_b + common_beats
        count = common_beats // aligned_phrase_beats
        local_a = _local_grid(grid_a, first_a, end_a, aligned_phrase_beats)
        local_b = _local_grid(grid_b, first_b, end_b, aligned_phrase_beats)
        audio_a, bars_a = _phrase_audio(shifted_a, local_a, count, target_bpm, aligned_phrase_beats)
        audio_b, bars_b = _phrase_audio(shifted_b, local_b, count, target_bpm, aligned_phrase_beats)
        drift_a.append(_drift_at_progress(local_a, bars_a, target_bpm))
        drift_b.append(_drift_at_progress(local_b, bars_b, target_bpm))
        output_offset = sum(len(part) for part in rendered_a) / SAMPLE_RATE
        for report in bars_a:
            report["output_start_seconds"] += output_offset
        for report in bars_b:
            report["output_start_seconds"] += output_offset
        rendered_a.append(audio_a)
        rendered_b.append(audio_b)
        report_a.extend(bars_a)
        report_b.extend(bars_b)
        phrase_count += count
        selected_segment_ranges.append({
            "song_a_start_seconds": bars_a[0]["source_start_seconds"],
            "song_a_end_seconds": bars_a[-1]["source_end_seconds"],
            "song_b_start_seconds": bars_b[0]["source_start_seconds"],
            "song_b_end_seconds": bars_b[-1]["source_end_seconds"],
            "aligned_beats": common_beats,
        })
    stretched_a = np.concatenate(rendered_a, axis=0)
    stretched_b = np.concatenate(rendered_b, axis=0)

    # Match average levels with a capped boost, then apply user controls.
    # Both tracks contain the same number of complete aligned phrases.
    frames = min(len(stretched_a), len(stretched_b))
    if frames < 1:
        raise MashupError("The tracks do not have a usable duration in common.")
    track_a = _rms_match(stretched_a[:frames]) * np.float32(volume_a)
    track_b = _rms_match(stretched_b[:frames]) * np.float32(volume_b)
    mix = track_a + track_b

    peak_before_limiter = float(np.max(np.abs(mix)))
    if peak_before_limiter > PEAK_CEILING:
        mix *= np.float32(PEAK_CEILING / peak_before_limiter)
    mix = np.asarray(mix, dtype=np.float32)

    metadata = {
        "duration_seconds": frames / SAMPLE_RATE,
        "sample_rate": SAMPLE_RATE,
        "channels": 2,
        "target_bpm": target_bpm,
        "target_key": target_key,
        "source_key_a": source_key_a,
        "source_key_b": source_key_b,
        "pitch_shift_semitones_a": semitones_a,
        "pitch_shift_semitones_b": semitones_b,
        "phrase_count": phrase_count,
        "segment_count": len(segments_a),
        "bar_count": phrase_count * (aligned_phrase_beats // 4),
        "phrase_duration_seconds": aligned_phrase_beats * 60.0 / target_bpm,
        "phrase_beats_a": phrase_beats_a,
        "phrase_beats_b": phrase_beats_b,
        "aligned_phrase_beats": aligned_phrase_beats,
        "phrase_start_a_seconds": report_a[0]["source_start_seconds"],
        "phrase_start_b_seconds": report_b[0]["source_start_seconds"],
        "selected_segment_ranges": selected_segment_ranges,
        "downbeat_confidence_a": grid_a.confidence,
        "downbeat_confidence_b": grid_b.confidence,
        "downbeat_source_a": grid_a.downbeat_source,
        "downbeat_source_b": grid_b.downbeat_source,
        "interpretation_a": grid_a.interpretation,
        "interpretation_b": grid_b.interpretation,
        "manual_downbeat_a": grid_a.manual_downbeat_time,
        "manual_downbeat_b": grid_b.manual_downbeat_time,
        "drift_a_ms": _combine_drifts(drift_a),
        "drift_b_ms": _combine_drifts(drift_b),
        "peak_before_limiter": peak_before_limiter,
        "peak_after_limiter": float(np.max(np.abs(mix))),
    }
    return mix, metadata


def encode_wav(samples: np.ndarray) -> io.BytesIO:
    """Encode float samples as a downloadable 16-bit PCM WAV in memory."""
    buffer = io.BytesIO()
    sf.write(buffer, samples, SAMPLE_RATE, format="WAV", subtype="PCM_16")
    buffer.seek(0)
    return buffer
