import io
import json
import unittest

import numpy as np
import soundfile as sf

from app import create_app
from app.audio.analysis import analyze_audio
from app.audio.loader import AudioLoadError, SAMPLE_RATE, load_audio, validate_filename


def wav_bytes(rate=22_050, seconds=3.0, frequency=440.0):
    t = np.arange(int(rate * seconds), dtype=np.float32) / rate
    signal = 0.4 * np.sin(2 * np.pi * frequency * t)
    buffer = io.BytesIO()
    sf.write(buffer, np.column_stack((signal, signal)), rate, format="WAV")
    buffer.seek(0)
    return buffer


def click_wav_bytes(seconds=24.0, bpm=100.0, frequency=440.0):
    rate = SAMPLE_RATE
    samples = np.zeros(int(rate * seconds), dtype=np.float32)
    click_length = int(0.06 * rate)
    t = np.arange(click_length, dtype=np.float32) / rate
    envelope = np.exp(-t * 70)
    click = 0.7 * np.sin(2 * np.pi * frequency * t) * envelope
    for start_time in np.arange(0.3, seconds - 0.1, 60 / bpm):
        start = int(start_time * rate)
        samples[start:start + click_length] += click
    buffer = io.BytesIO()
    sf.write(buffer, samples, rate, format="WAV")
    buffer.seek(0)
    return buffer


class LoaderTests(unittest.TestCase):
    def test_resamples_and_preserves_stereo(self):
        audio = load_audio(wav_bytes(), "tone.wav")
        self.assertEqual(audio.sample_rate, SAMPLE_RATE)
        self.assertEqual(audio.samples.dtype, np.float32)
        self.assertEqual(audio.samples.shape[1], 2)
        self.assertAlmostEqual(audio.duration, 3.0, places=2)

    def test_loads_flac(self):
        signal = np.zeros((44_100, 2), dtype=np.float32)
        buffer = io.BytesIO()
        sf.write(buffer, signal, SAMPLE_RATE, format="FLAC")
        buffer.seek(0)
        audio = load_audio(buffer, "silence.flac")
        self.assertEqual(audio.samples.shape, signal.shape)

    def test_rejects_unsupported_extension(self):
        with self.assertRaises(AudioLoadError):
            validate_filename("song.ogg")

    def test_rejects_corrupt_audio(self):
        with self.assertRaises(AudioLoadError):
            load_audio(io.BytesIO(b"not audio"), "broken.wav")


class AnalysisTests(unittest.TestCase):
    def test_returns_expected_feature_fields(self):
        audio = load_audio(wav_bytes(rate=SAMPLE_RATE, seconds=8), "tone.wav")
        result = analyze_audio(audio, "tone.wav")
        self.assertEqual(result["filename"], "tone.wav")
        self.assertAlmostEqual(result["duration_seconds"], 8.0, places=1)
        self.assertGreater(len(result["beat_times_seconds"]), 0)
        self.assertIsNotNone(result["rms_dbfs"])


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.client = create_app({"TESTING": True}).test_client()

    def test_analyzes_two_tracks(self):
        response = self.client.post("/api/analyze", data={
            "song_a": (wav_bytes(), "one.wav"),
            "song_b": (wav_bytes(frequency=523.25), "two.wav"),
        }, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(set(response.json["songs"]), {"song_a", "song_b"})

    def test_requires_both_files(self):
        response = self.client.post("/api/analyze", data={"song_a": (wav_bytes(), "one.wav")})
        self.assertEqual(response.status_code, 400)

    def test_reports_invalid_audio(self):
        response = self.client.post("/api/analyze", data={
            "song_a": (io.BytesIO(b"not audio"), "broken.wav"),
            "song_b": (wav_bytes(), "two.wav"),
        }, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Could not decode", response.json["error"])

    def test_mashup_route_returns_wav_using_manual_bpm_values(self):
        response = self.client.post("/api/mashup", data={
            "song_a": (click_wav_bytes(bpm=100), "one.wav"),
            "song_b": (click_wav_bytes(bpm=100, frequency=523.25), "two.wav"),
            "bpm_a": "100",
            "bpm_b": "100",
            "target_bpm": "100",
            "volume_a": "0.5",
            "volume_b": "1.0",
            "phrase_beats_a": "8",
            "phrase_beats_b": "16",
        }, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 200, response.get_json(silent=True))
        self.assertEqual(response.mimetype, "audio/wav")
        self.assertEqual(response.headers["X-Mashup-Target-Bpm"], "100.0")
        audio, rate = sf.read(io.BytesIO(response.data), dtype="float32", always_2d=True)
        self.assertEqual(rate, SAMPLE_RATE)
        self.assertEqual(audio.shape[1], 2)
        self.assertGreater(audio.shape[0], 0)
        alignment = json.loads(response.headers["X-Mashup-Alignment"])
        self.assertEqual(alignment["bar_count"], alignment["phrase_count"] * 4)
        self.assertEqual(alignment["phrase_beats_a"], 8)
        self.assertEqual(alignment["phrase_beats_b"], 16)
        self.assertEqual(alignment["aligned_phrase_beats"], 16)

    def test_alignment_preview_returns_downbeats_and_phrase_markers(self):
        response = self.client.post("/api/alignment-preview", data={
            "song_a": (click_wav_bytes(), "one.wav"),
            "song_b": (click_wav_bytes(frequency=523.25), "two.wav"),
            "bpm_a": "100",
            "bpm_b": "100",
            "phrase_beats_a": "8",
            "phrase_beats_b": "32",
        }, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 200, response.json)
        alignment = response.json["songs"]["song_a"]["alignment"]
        self.assertGreater(len(alignment["downbeat_times_seconds"]), 0)
        self.assertGreater(len(alignment["phrase_times_seconds"]), 0)
        self.assertEqual(alignment["phrase_beats"], 8)

    def test_alignment_preview_uses_manual_detected_beat_markers(self):
        audio_bytes = click_wav_bytes()
        loaded = load_audio(audio_bytes, "one.wav")
        analysis = analyze_audio(loaded, "one.wav")
        beats = analysis["beat_times_seconds"]
        self.assertGreaterEqual(len(beats), 35)
        downbeat = beats[2]
        response = self.client.post("/api/alignment-preview", data={
            "song_a": (click_wav_bytes(), "one.wav"),
            "song_b": (click_wav_bytes(frequency=523.25), "two.wav"),
            "bpm_a": "100",
            "bpm_b": "100",
            "manual_downbeat_a": str(downbeat),
            "phrase_beats_a": "8",
            "phrase_beats_b": "16",
        }, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 200, response.json)
        alignment = response.json["songs"]["song_a"]["alignment"]
        self.assertAlmostEqual(alignment["downbeat_times_seconds"][0], downbeat, places=3)
        self.assertAlmostEqual(alignment["phrase_times_seconds"][0], downbeat, places=3)
        self.assertEqual(alignment["phrase_beats"], 8)
        self.assertAlmostEqual(alignment["phrase_times_seconds"][1], beats[10], places=3)


if __name__ == "__main__":
    unittest.main()
