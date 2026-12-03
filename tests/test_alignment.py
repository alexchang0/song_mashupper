import unittest

import numpy as np

from app.audio.alignment import estimate_track_grid, grid_summary
from app.audio.loader import LoadedAudio, SAMPLE_RATE


def accented_click_track(seconds=24.0, bpm=120.0, first_downbeat_beat=2):
    beat_period = 60.0 / bpm
    beat_times = 0.25 + np.arange(int((seconds - 0.5) / beat_period)) * beat_period
    samples = np.zeros((int(seconds * SAMPLE_RATE), 1), dtype=np.float32)
    click_length = int(0.08 * SAMPLE_RATE)
    envelope = np.exp(-np.arange(click_length, dtype=np.float32) / (0.012 * SAMPLE_RATE))
    for index, start_time in enumerate(beat_times):
        start = int(start_time * SAMPLE_RATE)
        strength = 0.9 if index % 4 == first_downbeat_beat else 0.25
        end = min(len(samples), start + click_length)
        samples[start:end, 0] += strength * envelope[:end-start]
    return LoadedAudio(samples=samples, sample_rate=SAMPLE_RATE, duration=seconds), beat_times.tolist()


class AlignmentTests(unittest.TestCase):
    def test_estimates_downbeat_phase_when_first_detected_beat_is_not_bar_one(self):
        audio, beats = accented_click_track(first_downbeat_beat=2)
        grid = estimate_track_grid(audio, beats, 120, 120)
        self.assertEqual(grid.downbeat_phase, 2)
        self.assertGreater(grid.confidence, 0.2)
        summary = grid_summary(grid)
        self.assertAlmostEqual(summary["phrase_times_seconds"][0], beats[2], places=2)

    def test_half_time_uses_alternating_detected_pulses(self):
        audio, beats = accented_click_track(bpm=252, first_downbeat_beat=0)
        grid = estimate_track_grid(audio, beats, 252, 126)
        self.assertEqual(grid.interpretation, "half-time")
        self.assertAlmostEqual(float(np.median(np.diff(grid.beats))), 60 / 126, delta=0.01)

    def test_manual_downbeat_selects_half_time_pulse_parity(self):
        audio, beats = accented_click_track(seconds=24, bpm=126, first_downbeat_beat=0)
        grid = estimate_track_grid(
            audio, beats, 126, 63, manual_downbeat_time=beats[1]
        )
        self.assertEqual(grid.interpretation, "half-time")
        self.assertAlmostEqual(grid.beats[0], beats[1], places=5)
        self.assertAlmostEqual(float(np.median(np.diff(grid.beats))), 60 / 63, delta=0.01)

    def test_manual_downbeat_anchors_measure_and_phrase_boundaries(self):
        audio, beats = accented_click_track(seconds=32, first_downbeat_beat=0)
        grid = estimate_track_grid(
            audio, beats, 120, 120,
            manual_downbeat_time=beats[2],
        )
        summary = grid_summary(grid)
        self.assertAlmostEqual(summary["downbeat_times_seconds"][0], beats[2], places=3)
        self.assertAlmostEqual(summary["phrase_times_seconds"][0], beats[2], places=3)
        self.assertEqual(summary["phrase_times_seconds"][1], round(beats[18], 3))

    def test_three_phrase_lengths_are_independent_of_selected_tempo(self):
        audio, beats = accented_click_track(seconds=40)
        expected = {8: beats[10], 16: beats[18], 32: beats[34]}
        for length, second_boundary in expected.items():
            grid = estimate_track_grid(audio, beats, 120, 120, phrase_beats=length)
            summary = grid_summary(grid)
            self.assertEqual(summary["phrase_beats"], length)
            self.assertAlmostEqual(summary["phrase_duration_seconds"], length * 0.5, places=3)
            self.assertAlmostEqual(summary["phrase_times_seconds"][1], second_boundary, places=3)

    def test_rejects_unsupported_phrase_length(self):
        audio, beats = accented_click_track(seconds=32)
        with self.assertRaisesRegex(ValueError, "Phrase length"):
            estimate_track_grid(audio, beats, 120, 120, phrase_beats=12)


if __name__ == "__main__":
    unittest.main()
