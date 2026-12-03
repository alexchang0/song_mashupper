"""Beat-grid interpretation and heuristic 4/4 downbeat/phrase estimates."""

from __future__ import annotations

from dataclasses import dataclass

import librosa
import numpy as np

from app.audio.loader import LoadedAudio

BEATS_PER_BAR = 4
BARS_PER_PHRASE = 4
BEATS_PER_PHRASE = BEATS_PER_BAR * BARS_PER_PHRASE
HOP_LENGTH = 512


@dataclass
class TrackGrid:
    beats: np.ndarray
    downbeat_phase: int
    confidence: float
    detected_bpm: float | None
    selected_bpm: float
    interpretation: str
    duration: float
    downbeat_source: str = "accent heuristic"
    phrase_beats: int = BEATS_PER_PHRASE
    phrase_phase: int | None = None
    manual_downbeat_time: float | None = None

    @property
    def selected_phrase_phase(self) -> int:
        return self.downbeat_phase if self.phrase_phase is None else self.phrase_phase

    @property
    def downbeat_times(self) -> list[float]:
        return [float(t) for t in self.beats[self.downbeat_phase :: BEATS_PER_BAR]]

    @property
    def phrase_times(self) -> list[float]:
        return self.phrase_times_for(self.phrase_beats)

    def phrase_times_for(self, phrase_beats: int) -> list[float]:
        return [
            float(self.beats[index])
            for index in range(self.selected_phrase_phase, len(self.beats) - phrase_beats, phrase_beats)
        ]


def _selected_beat_times(
    beat_times: list[float] | np.ndarray,
    detected_bpm: float | None,
    selected_bpm: float,
    duration: float,
) -> tuple[np.ndarray, str]:
    beats = np.asarray(beat_times, dtype=np.float64)
    beats = beats[np.isfinite(beats) & (beats >= 0) & (beats < duration)]
    beats = np.unique(beats)
    interpretation = "detected pulse"

    if len(beats) >= 2 and detected_bpm and detected_bpm > 0:
        ratio = detected_bpm / selected_bpm
        if 1.7 <= ratio <= 2.3:
            # The tracker follows a subdivision (e.g. 126) while the selected
            # musical beat is half-time (e.g. 63). Keep alternating pulses.
            beats = beats[::2]
            interpretation = "half-time"
        elif 0.43 <= ratio <= 0.62:
            # The selected pulse is twice the tracker pulse; add midpoint beats.
            expanded = np.empty(len(beats) * 2 - 1, dtype=np.float64)
            expanded[::2] = beats
            expanded[1::2] = (beats[:-1] + beats[1:]) / 2
            beats = expanded
            interpretation = "double-time"
        elif abs(ratio - 1.0) > 0.08:
            interpretation = "manual BPM"

    if len(beats) < 17:
        # With too few beat observations, a regular grid is only a fallback.
        # Keep confidence at zero so the UI clearly asks for manual checking.
        anchor = float(beats[0]) if len(beats) else 0.0
        period = 60.0 / selected_bpm
        regular = anchor + np.arange(max(0, int((duration - anchor) / period))) * period
        if len(regular) >= 17:
            return regular, f"{interpretation}; regular-grid fallback"
        return beats, interpretation
    return beats, interpretation


def _zscore(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values, dtype=np.float64)
    spread = float(np.std(values))
    if spread < 1e-8:
        return np.zeros_like(values)
    return (values - float(np.mean(values))) / spread


def _beat_accent_scores(
    audio: LoadedAudio,
    beats: np.ndarray,
    onset: np.ndarray | None = None,
    chroma: np.ndarray | None = None,
) -> np.ndarray:
    if len(beats) < 8:
        return np.zeros(len(beats), dtype=np.float64)

    mono = librosa.to_mono(audio.samples.T)
    if onset is None:
        onset = librosa.onset.onset_strength(
            y=mono, sr=audio.sample_rate, hop_length=HOP_LENGTH
        )
    rms = librosa.feature.rms(
        y=mono, frame_length=2048, hop_length=HOP_LENGTH
    )[0]
    if chroma is None:
        chroma = librosa.feature.chroma_stft(
            y=mono, sr=audio.sample_rate, hop_length=HOP_LENGTH, tuning=0.0
        )
    onset_rate = audio.sample_rate / HOP_LENGTH
    onset_values = []
    rms_values = []
    harmonic_change = []
    period = float(np.median(np.diff(beats)))

    for beat_time in beats:
        center = int(round(beat_time * onset_rate))
        radius = max(1, int(round(0.09 * onset_rate)))
        onset_values.append(float(np.max(onset[max(0, center-radius):center+radius+1], initial=0)))
        rms_values.append(float(rms[min(len(rms)-1, max(0, center))]) if len(rms) else 0.0)

        before_start = max(0, int((beat_time - 0.45 * period) * onset_rate))
        before_end = max(before_start + 1, int((beat_time - 0.08 * period) * onset_rate))
        after_start = max(0, int((beat_time + 0.08 * period) * onset_rate))
        after_end = min(chroma.shape[1], max(after_start + 1, int((beat_time + 0.45 * period) * onset_rate)))
        before_end = min(chroma.shape[1], before_end)
        before = chroma[:, before_start:before_end]
        after = chroma[:, after_start:after_end]
        if before.size and after.size:
            left = np.mean(before, axis=1)
            right = np.mean(after, axis=1)
            denom = float(np.linalg.norm(left) * np.linalg.norm(right))
            harmonic_change.append(1.0 - float(np.dot(left, right) / denom) if denom > 1e-9 else 0.0)
        else:
            harmonic_change.append(0.0)

    return 0.5 * _zscore(np.asarray(onset_values)) + 0.15 * _zscore(np.asarray(rms_values)) + 0.35 * _zscore(np.asarray(harmonic_change))


def estimate_track_grid(
    audio: LoadedAudio,
    beat_times: list[float] | np.ndarray,
    detected_bpm: float | None,
    selected_bpm: float,
    *,
    onset: np.ndarray | None = None,
    chroma: np.ndarray | None = None,
    manual_downbeat_time: float | None = None,
    detected_downbeat_times: list[float] | np.ndarray | None = None,
    phrase_beats: int = BEATS_PER_PHRASE,
) -> TrackGrid:
    """Estimate a 4/4 downbeat phase from accents over the selected beat grid.

    This is a lightweight accent heuristic, not a trained downbeat detector.
    Its confidence is a relative score separation and is not a probability.
    """
    if not np.isfinite(selected_bpm) or not 30 <= selected_bpm <= 300:
        raise ValueError("Selected BPM must be between 30 and 300.")
    if phrase_beats not in (8, 16, 32):
        raise ValueError("Phrase length must be 8, 16, or 32 beats.")
    if manual_downbeat_time is not None and (not np.isfinite(manual_downbeat_time) or manual_downbeat_time < 0 or manual_downbeat_time >= audio.duration):
        raise ValueError("Selected beat markers must fall within the audio duration.")

    period = 60.0 / selected_bpm
    beats, interpretation = _selected_beat_times(
        beat_times, detected_bpm, selected_bpm, audio.duration
    )
    if manual_downbeat_time is not None and interpretation == "half-time":
        # The beat detector's first pulse may have either half-time parity.
        # Let the clicked raw beat choose which alternating pulse stream is
        # used, so either detected beat can serve as the user's downbeat.
        raw_beats = np.asarray(beat_times, dtype=np.float64)
        raw_beats = np.unique(raw_beats[np.isfinite(raw_beats) & (raw_beats >= 0) & (raw_beats < audio.duration)])
        raw_index = int(np.argmin(np.abs(raw_beats - manual_downbeat_time))) if len(raw_beats) else 0
        if len(raw_beats) and abs(float(raw_beats[raw_index]) - manual_downbeat_time) <= 0.16:
            beats = raw_beats[raw_index::2]
    if len(beats) < phrase_beats + 1:
        raise ValueError("Not enough detected beats for one complete phrase at the selected length.")

    accents = _beat_accent_scores(audio, beats, onset=onset, chroma=chroma)
    phase_scores = np.array([
        float(np.mean(accents[phase::BEATS_PER_BAR]))
        for phase in range(BEATS_PER_BAR)
    ])
    order = np.argsort(phase_scores)
    best_phase = int(order[-1])
    best_score = float(phase_scores[best_phase])
    runner_up = float(phase_scores[order[-2]])
    score_spread = float(np.std(phase_scores))
    confidence = float(np.clip((best_score - runner_up) / max(2.0 * score_spread, 1e-8), 0.0, 1.0))
    if "regular-grid fallback" in interpretation:
        confidence = min(confidence, 0.1)
    downbeat_phase = best_phase
    downbeat_source = "accent heuristic"
    if detected_downbeat_times is not None and len(detected_downbeat_times):
        detected_downbeats = np.asarray(detected_downbeat_times, dtype=np.float64)
        detected_downbeats = detected_downbeats[np.isfinite(detected_downbeats)]
        if len(detected_downbeats):
            # Map Beat This's downbeat estimate onto the tempo interpretation
            # currently selected by the user (including half/double time).
            anchor = float(detected_downbeats[0])
            index = int(np.argmin(np.abs(beats - anchor)))
            tolerance = min(0.2, 0.3 * period)
            if abs(float(beats[index]) - anchor) <= tolerance:
                downbeat_phase = index % BEATS_PER_BAR
                confidence = 0.9
                downbeat_source = "Beat This"
    phrase_phase = downbeat_phase

    def marker_index(value: float | None, label: str) -> int | None:
        if value is None:
            return None
        index = int(np.argmin(np.abs(beats - value)))
        tolerance = min(0.16, 0.25 * period)
        if abs(float(beats[index]) - value) > tolerance:
            raise ValueError(f"Selected {label} does not match a beat at the chosen BPM. Check the BPM interpretation.")
        return index

    if manual_downbeat_time is not None:
        downbeat_phase = marker_index(manual_downbeat_time, "downbeat")
        confidence = 1.0
        downbeat_source = "manual selection"
    if manual_downbeat_time is not None:
        # Phrase counting starts from beat 1; length only changes the interval
        # between boundaries and does not alter the selected audio tempo.
        phrase_phase = downbeat_phase
    return TrackGrid(
        beats=beats,
        downbeat_phase=downbeat_phase,
        confidence=confidence,
        detected_bpm=float(detected_bpm) if detected_bpm is not None else None,
        selected_bpm=float(selected_bpm),
        interpretation=interpretation,
        duration=audio.duration,
        downbeat_source=downbeat_source,
        phrase_beats=phrase_beats,
        phrase_phase=phrase_phase,
        manual_downbeat_time=manual_downbeat_time,
    )


def grid_summary(grid: TrackGrid) -> dict:
    phrases = grid.phrase_times
    if not phrases:
        raise ValueError("The track does not contain one complete phrase at the selected length.")
    full_phrase_count = len(phrases)
    selected_start_time = phrases[0]
    selected_start_index = grid.selected_phrase_phase
    source_phrase_duration = float(
        grid.beats[selected_start_index + grid.phrase_beats] - grid.beats[selected_start_index]
    )
    return {
        "detected_bpm": grid.detected_bpm,
        "selected_bpm": grid.selected_bpm,
        "interpretation": grid.interpretation,
        "downbeat_phase": grid.downbeat_phase,
        "downbeat_confidence": round(grid.confidence, 3),
        "downbeat_source": grid.downbeat_source,
        "downbeat_times_seconds": [round(t, 3) for t in grid.downbeat_times],
        "phrase_times_seconds": [round(t, 3) for t in phrases],
        "selected_phrase_start_seconds": round(selected_start_time, 3),
        "phrase_beats": grid.phrase_beats,
        "phrase_bars": grid.phrase_beats // BEATS_PER_BAR,
        "phrase_duration_seconds": round(grid.phrase_beats * 60.0 / grid.selected_bpm, 3),
        "source_phrase_duration_seconds": source_phrase_duration,
        "available_full_phrases": int(full_phrase_count),
        "beat_times_seconds": [round(float(t), 3) for t in grid.beats],
        "manual_downbeat_time_seconds": grid.manual_downbeat_time,
    }
