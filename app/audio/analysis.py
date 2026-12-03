"""Initial musical feature extraction, kept independent of the web layer."""

from __future__ import annotations

import numpy as np
import librosa
import hashlib
from collections import OrderedDict
from threading import Lock

from app.audio.alignment import estimate_track_grid, grid_summary
from app.audio.loader import LoadedAudio

PITCH_NAMES = ("C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B")
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

_beat_tracker = None
_beat_tracker_lock = Lock()
_beat_cache: OrderedDict[tuple[int, str], tuple[list[float], list[float]]] = OrderedDict()
_beat_cache_lock = Lock()


def _get_beat_tracker():
    """Load Beat This once; its weights are cached by torch after first use."""
    global _beat_tracker
    if _beat_tracker is None:
        with _beat_tracker_lock:
            if _beat_tracker is None:
                from beat_this.inference import Audio2Beats

                _beat_tracker = Audio2Beats(checkpoint_path="final0", device="cpu", dbn=False)
    return _beat_tracker


def _track_beats(samples: np.ndarray, sample_rate: int) -> tuple[list[float], list[float]]:
    """Reuse predictions across analyze, preview, and generate requests."""
    contiguous = np.ascontiguousarray(samples, dtype=np.float32)
    fingerprint = (sample_rate, hashlib.blake2b(memoryview(contiguous).cast("B"), digest_size=16).hexdigest())
    with _beat_cache_lock:
        cached = _beat_cache.get(fingerprint)
        if cached is not None:
            _beat_cache.move_to_end(fingerprint)
            return cached

        beats, downbeats = _get_beat_tracker()(contiguous, sample_rate)
        result = (
            [float(value) for value in beats],
            [float(value) for value in downbeats],
        )
        _beat_cache[fingerprint] = result
        _beat_cache.move_to_end(fingerprint)
        while len(_beat_cache) > 8:
            _beat_cache.popitem(last=False)
        return result


def _estimate_key(chroma: np.ndarray) -> tuple[str | None, float | None]:
    if chroma.shape[1] == 0 or float(chroma.std()) < 1e-6:
        return None, None
    profile = chroma.mean(axis=1)
    scores = []
    for mode, template in (("Major", MAJOR_PROFILE), ("Minor", MINOR_PROFILE)):
        for shift in range(12):
            scores.append((float(np.corrcoef(profile, np.roll(template, shift))[0, 1]), shift, mode))
    scores.sort(reverse=True)
    best = scores[0]
    confidence = max(0.0, min(1.0, (best[0] - scores[1][0]) / 0.25))
    if not np.isfinite(best[0]) or confidence < 0.08:
        return None, confidence if np.isfinite(confidence) else None
    return f"{PITCH_NAMES[best[1]]} {best[2]}", confidence


def analyze_audio(audio: LoadedAudio, filename: str) -> dict:
    """Return estimated and measured summary features for one decoded track."""
    mono = librosa.to_mono(audio.samples.T)
    duration = audio.duration
    if duration <= 0:
        raise ValueError("Audio must contain at least one sample.")

    hop_length = 512
    rms = librosa.feature.rms(y=mono, frame_length=2048, hop_length=hop_length)[0]
    rms_mean = float(np.mean(rms)) if rms.size else 0.0

    tempo: float | None = None
    librosa_tempo: float | None = None
    beat_times: list[float] = []
    downbeat_times: list[float] = []
    onset_env: np.ndarray | None = None
    key: str | None = None
    key_confidence: float | None = None
    chroma: np.ndarray | None = None
    try:
        onset_env = librosa.onset.onset_strength(y=mono, sr=audio.sample_rate, hop_length=hop_length)
        tempo_values, beat_frames = librosa.beat.beat_track(
            onset_envelope=onset_env, sr=audio.sample_rate, hop_length=hop_length, units="frames"
        )
        if np.size(tempo_values) and np.isfinite(np.ravel(tempo_values)[0]):
            librosa_tempo = float(np.ravel(tempo_values)[0])
    except (ValueError, FloatingPointError):
        pass

    # Beat This tracks each beat through tempo changes and predicts downbeats.
    # Keep Librosa's tempo separately as a useful comparison/initial UI value.
    tracked_beats, tracked_downbeats = _track_beats(audio.samples, audio.sample_rate)
    beat_times = [float(value) for value in tracked_beats if np.isfinite(value) and 0 <= value < duration]
    downbeat_times = [float(value) for value in tracked_downbeats if np.isfinite(value) and 0 <= value < duration]
    if len(beat_times) > 1:
        intervals = np.diff(beat_times)
        intervals = intervals[(intervals > 0.2) & (intervals < 2.0)]
        if intervals.size:
            tempo = float(60.0 / np.median(intervals))
    if tempo is None:
        tempo = librosa_tempo

    try:
        chroma = librosa.feature.chroma_stft(y=mono, sr=audio.sample_rate, hop_length=hop_length)
        key, key_confidence = _estimate_key(chroma)
    except (ValueError, FloatingPointError):
        pass

    rhythm = {
        "downbeat_times_seconds": [],
        "phrase_times_seconds": [],
        "phrase_duration_seconds": None,
        "downbeat_confidence": None,
        "downbeat_phase": None,
        "beat_interval_median_seconds": round(float(np.median(np.diff(beat_times))), 4)
        if len(beat_times) > 1 else None,
        "beat_interval_bpm": round(60.0 / float(np.median(np.diff(beat_times))), 1)
        if len(beat_times) > 1 and np.median(np.diff(beat_times)) > 0 else None,
    }
    if tempo is not None and beat_times:
        try:
            grid = estimate_track_grid(
                audio, beat_times, tempo, tempo, onset=onset_env, chroma=chroma,
                detected_downbeat_times=downbeat_times,
            )
            summary = grid_summary(grid)
            rhythm.update({
                "downbeat_times_seconds": summary["downbeat_times_seconds"],
                "phrase_times_seconds": summary["phrase_times_seconds"],
                "phrase_duration_seconds": summary["phrase_duration_seconds"],
                "downbeat_confidence": summary["downbeat_confidence"],
                "downbeat_phase": summary["downbeat_phase"],
            })
        except ValueError:
            pass

    return {
        "filename": filename,
        "duration_seconds": round(duration, 2),
        "tempo_bpm": round(tempo, 1) if tempo is not None else None,
        "librosa_tempo_bpm": round(librosa_tempo, 1) if librosa_tempo is not None else None,
        "beat_times_seconds": [round(value, 3) for value in beat_times],
        "detected_downbeat_times_seconds": [round(value, 3) for value in downbeat_times],
        **rhythm,
        "key_estimate": key,
        "key_confidence": round(key_confidence, 2) if key_confidence is not None else None,
        "rms_mean": round(rms_mean, 5),
        "rms_dbfs": round(20 * np.log10(max(rms_mean, 1e-8)), 1),
        "sample_rate": audio.sample_rate,
        "channels": int(audio.samples.shape[1]),
    }
