import unittest

import numpy as np
import soundfile as sf

from app.audio.loader import LoadedAudio, SAMPLE_RATE
from app.audio.mashup import MashupError, encode_wav, generate_mashup


def tone(frequency, seconds=8.0, amplitude=0.35, channels=1):
    time = np.arange(int(SAMPLE_RATE * seconds), dtype=np.float32) / SAMPLE_RATE
    signal = amplitude * np.sin(2 * np.pi * frequency * time)
    samples = signal[:, None] if channels == 1 else np.column_stack((signal, signal))
    return LoadedAudio(samples=samples.astype(np.float32), sample_rate=SAMPLE_RATE, duration=seconds)


class MashupTests(unittest.TestCase):
    def make_mix(self, *, bpm_a=120, bpm_b=120, target=120, volume_a=0.75, volume_b=0.75):
        audio_a = tone(440, seconds=14, channels=2)
        audio_b = tone(660, seconds=14, channels=1, amplitude=0.04)
        return generate_mashup(
            audio_a, audio_b,
            bpm_a=bpm_a,
            bpm_b=bpm_b,
            target_bpm=target,
            volume_a=volume_a,
            volume_b=volume_b,
            beat_times_a=np.arange(0.5, audio_a.duration, 60 / bpm_a).tolist(),
            beat_times_b=np.arange(0.5, audio_b.duration, 60 / bpm_b).tolist(),
            detected_bpm_a=bpm_a,
            detected_bpm_b=bpm_b,
        )

    def test_stretches_different_tempos_to_target_and_uses_shared_duration(self):
        mix, metadata = self.make_mix(bpm_a=120, bpm_b=90, target=120)
        expected_duration = 16 * 60 / 120
        self.assertAlmostEqual(metadata["duration_seconds"], expected_duration, delta=0.04)
        self.assertEqual(mix.shape[1], 2)
        self.assertAlmostEqual(metadata["target_bpm"], 120)
        self.assertGreaterEqual(metadata["phrase_count"], 1)
        self.assertEqual(metadata["bar_count"], metadata["phrase_count"] * 4)
        self.assertLess(metadata["drift_a_ms"]["max_abs_ms"], 1.0)
        self.assertLess(metadata["drift_b_ms"]["max_abs_ms"], 1.0)

    def test_both_sources_are_present_and_quieter_track_is_rms_matched(self):
        mix, _ = self.make_mix()
        spectrum = np.abs(np.fft.rfft(mix[:, 0]))
        frequencies = np.fft.rfftfreq(len(mix), d=1 / SAMPLE_RATE)
        for frequency in (440, 660):
            peak_bin = np.argmin(np.abs(frequencies - frequency))
            self.assertGreater(spectrum[peak_bin], 20)
        bins = [np.argmin(np.abs(frequencies - frequency)) for frequency in (440, 660)]
        self.assertAlmostEqual(spectrum[bins[0]] / spectrum[bins[1]], 1.0, delta=0.08)

    def test_independent_volume_adjustment_changes_track_level(self):
        quiet_a, _ = self.make_mix(volume_a=0.5, volume_b=0)
        loud_a, _ = self.make_mix(volume_a=1.0, volume_b=0)
        ratio = np.sqrt(np.mean(loud_a**2)) / np.sqrt(np.mean(quiet_a**2))
        self.assertAlmostEqual(ratio, 2.0, delta=0.03)

    def test_peak_is_below_ceiling_and_export_is_pcm16_wav(self):
        mix, metadata = generate_mashup(
            tone(440, seconds=10, amplitude=1.0, channels=2),
            tone(660, seconds=10, amplitude=1.0, channels=2),
            bpm_a=120,
            bpm_b=120,
            target_bpm=120,
        )
        self.assertLessEqual(float(np.max(np.abs(mix))), 0.98001)
        self.assertLessEqual(metadata["peak_after_limiter"], 0.98001)
        buffer = encode_wav(mix)
        audio, rate = sf.read(buffer, dtype="float32", always_2d=True)
        self.assertEqual(rate, SAMPLE_RATE)
        self.assertEqual(audio.shape[1], 2)
        self.assertAlmostEqual(len(audio) / rate, metadata["duration_seconds"], places=3)
        buffer.seek(0)
        self.assertEqual(sf.info(buffer).subtype, "PCM_16")

    def test_rejects_extreme_stretch_ratio(self):
        with self.assertRaises(MashupError):
            self.make_mix(bpm_a=60, bpm_b=120, target=240)

    def test_all_phrase_lengths_affect_generated_audio_and_keep_track_settings_independent(self):
        audio_a = tone(440, seconds=24, channels=2)
        audio_b = tone(660, seconds=24, channels=1)
        beat_times = np.arange(0.5, 24, 0.5).tolist()
        for phrase_beats in (8, 16, 32):
            _, metadata = generate_mashup(
                audio_a, audio_b,
                bpm_a=120, bpm_b=120, target_bpm=120,
                beat_times_a=beat_times, beat_times_b=beat_times,
                detected_bpm_a=120, detected_bpm_b=120,
                manual_downbeat_a=1.5,
                phrase_beats_a=phrase_beats,
                phrase_beats_b=phrase_beats,
            )
            self.assertAlmostEqual(metadata["phrase_start_a_seconds"], 1.5, places=3)
            self.assertEqual(metadata["phrase_beats_a"], phrase_beats)
            self.assertEqual(metadata["phrase_beats_b"], phrase_beats)
            self.assertEqual(metadata["aligned_phrase_beats"], phrase_beats)
            self.assertAlmostEqual(
                metadata["duration_seconds"],
                metadata["phrase_count"] * phrase_beats * 60 / 120,
                delta=0.04,
            )

        _, mixed = generate_mashup(
            audio_a, audio_b,
            bpm_a=120, bpm_b=120, target_bpm=120,
            beat_times_a=beat_times, beat_times_b=beat_times,
            detected_bpm_a=120, detected_bpm_b=120,
            phrase_beats_a=8, phrase_beats_b=32,
        )
        self.assertEqual(mixed["phrase_beats_a"], 8)
        self.assertEqual(mixed["phrase_beats_b"], 32)
        self.assertEqual(mixed["aligned_phrase_beats"], 32)
        self.assertAlmostEqual(mixed["duration_seconds"], 16, delta=0.04)


if __name__ == "__main__":
    unittest.main()
