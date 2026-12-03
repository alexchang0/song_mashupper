"""Decode uploaded audio into the app's standard float32 representation."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import PurePath
import shutil
import tempfile

import librosa
import numpy as np
import soundfile as sf

SAMPLE_RATE = 44_100
SUPPORTED_EXTENSIONS = {".mp3", ".wav", ".flac"}


class AudioLoadError(ValueError):
    """Raised when an upload is unsupported or cannot be decoded."""


@dataclass
class LoadedAudio:
    samples: np.ndarray  # frames x channels, float32
    sample_rate: int
    duration: float


def validate_filename(filename: str) -> None:
    if not filename or PurePath(filename).suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise AudioLoadError("Use an MP3, WAV, or FLAC audio file.")


def load_audio(file_object, filename: str) -> LoadedAudio:
    """Read one file-like object and resample to 44.1 kHz without saving it."""
    validate_filename(filename)
    try:
        samples, source_rate = sf.read(file_object, dtype="float32", always_2d=True)
        if samples.size == 0:
            raise AudioLoadError("The audio file is empty.")
        if source_rate != SAMPLE_RATE:
            # Librosa expects channels x frames for multichannel audio.
            channels_first = samples.T
            samples = librosa.resample(
                channels_first, orig_sr=source_rate, target_sr=SAMPLE_RATE
            ).T
        if not np.isfinite(samples).all():
            raise AudioLoadError("The audio file contains invalid sample values.")
        samples = np.asarray(samples, dtype=np.float32)
        return LoadedAudio(
            samples=samples,
            sample_rate=SAMPLE_RATE,
            duration=samples.shape[0] / SAMPLE_RATE,
        )
    except AudioLoadError:
        raise
    except Exception as exc:
        # SoundFile handles WAV/FLAC. Librosa's decoder fallback can handle MP3
        # when FFmpeg or another supported backend is installed.
        temporary_path = None
        try:
            file_object.seek(0)
            # audioread backends commonly require a filesystem path. Keep this
            # decoder fallback short lived; uploads are never retained.
            with tempfile.NamedTemporaryFile(
                suffix=PurePath(filename).suffix.lower(), delete=False
            ) as temporary_file:
                temporary_path = temporary_file.name
                shutil.copyfileobj(file_object, temporary_file)
            channels_first, source_rate = librosa.load(
                temporary_path, sr=SAMPLE_RATE, mono=False, dtype=np.float32
            )
            if channels_first.size == 0:
                raise AudioLoadError("The audio file is empty.")
            if channels_first.ndim == 1:
                samples = channels_first[:, None]
            else:
                samples = channels_first.T
            if not np.isfinite(samples).all():
                raise AudioLoadError("The audio file contains invalid sample values.")
            return LoadedAudio(
                samples=np.asarray(samples, dtype=np.float32),
                sample_rate=SAMPLE_RATE,
                duration=samples.shape[0] / SAMPLE_RATE,
            )
        except AudioLoadError:
            raise
        except Exception as decode_exc:
            raise AudioLoadError(
                "Could not decode this file. Check that it is a valid audio file; "
                "MP3 decoding may require FFmpeg."
            ) from decode_exc
        finally:
            if temporary_path is not None:
                try:
                    os.unlink(temporary_path)
                except OSError:
                    pass


def crop_audio(audio: LoadedAudio, start_seconds: float, end_seconds: float) -> LoadedAudio:
    """Return a copied excerpt, with timestamps relative to the excerpt start."""
    start_seconds = float(start_seconds)
    end_seconds = float(end_seconds)
    if (
        not np.isfinite(start_seconds)
        or not np.isfinite(end_seconds)
        or start_seconds < 0
        or end_seconds <= start_seconds
        or end_seconds > audio.duration
    ):
        raise AudioLoadError("The selected excerpt must be a valid range within the song.")
    first = int(round(start_seconds * audio.sample_rate))
    last = int(round(end_seconds * audio.sample_rate))
    excerpt = np.asarray(audio.samples[first:last], dtype=np.float32).copy()
    if len(excerpt) == 0:
        raise AudioLoadError("The selected excerpt contains no audio samples.")
    return LoadedAudio(
        samples=excerpt,
        sample_rate=audio.sample_rate,
        duration=len(excerpt) / audio.sample_rate,
    )
