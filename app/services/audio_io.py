"""Audio input/output services for microphone recording and speaker playback."""

import logging
import queue
import subprocess
import threading
from typing import Optional

import numpy as np
import sounddevice as sd

from app.configuration import Configuration
from app.constants import AUDIO_CHANNELS, AUDIO_DTYPE

logger = logging.getLogger(__name__)


class AudioInput:
    """Captures audio from microphone and queues it for processing."""

    def __init__(self, config: Configuration, audio_queue: queue.Queue) -> None:
        """Initialize audio input."""
        self._config = config
        self._audio_queue = audio_queue
        self._stream: Optional[sd.RawInputStream] = None
        self._muted = threading.Event()
        logger.info("AudioInput initialized (sample_rate=%d)", config.audio.sample_rate)

    def set_muted(self, muted: bool) -> None:
        """Mute or unmute frame queuing (used while the bot is responding)."""
        if muted:
            self._muted.set()
        else:
            self._muted.clear()

    def start(self) -> None:
        """Open and start microphone stream (raises immediately if mic fails)."""
        if self._stream is not None:
            logger.warning("AudioInput already running")
            return

        def callback(indata, frames, time_info, status):
            if status:
                logger.warning("Audio status: %s", status)
            if self._muted.is_set():
                return
            frame = bytes(indata)
            try:
                self._audio_queue.put_nowait(frame)
            except queue.Full:
                # Drop oldest frame so the realtime PortAudio callback never blocks.
                try:
                    self._audio_queue.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._audio_queue.put_nowait(frame)
                except queue.Full:
                    pass

        stream = sd.RawInputStream(
            samplerate=self._config.audio.sample_rate,
            channels=AUDIO_CHANNELS,
            dtype=AUDIO_DTYPE,
            blocksize=self._config.audio.frame_samples(),
            callback=callback,
        )
        try:
            stream.start()
        except Exception:
            stream.close()
            raise

        self._stream = stream
        logger.info("AudioInput started")

    def stop(self) -> None:
        """Stop and close microphone stream."""
        stream, self._stream = self._stream, None
        if stream is None:
            return
        try:
            stream.stop()
            stream.close()
        except Exception as exc:
            logger.error("Error stopping AudioInput: %s", exc)
        logger.info("AudioInput stopped")


class AudioOutput:
    """Converts MP3 to PCM and plays through speakers."""

    def __init__(self, config: Configuration) -> None:
        """Initialize audio output."""
        self._queue: queue.Queue = queue.Queue()
        self._output_rate = config.audio.output_sample_rate
        self._ffmpeg_timeout = config.external_apis.ffmpeg_timeout
        self._is_running = True

        self._stream = sd.OutputStream(
            samplerate=self._output_rate,
            channels=AUDIO_CHANNELS,
            dtype=AUDIO_DTYPE,
            blocksize=config.audio.output_blocksize,
        )
        self._stream.start()

        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logger.info("AudioOutput initialized (sample_rate=%d)", self._output_rate)

    def enqueue(self, mp3_bytes: bytes) -> None:
        """Queue MP3 audio for playback."""
        if mp3_bytes and self._is_running:
            self._queue.put(mp3_bytes)

    def wait_until_done(self) -> None:
        """Block until all queued audio clips have finished playing."""
        if self._thread.is_alive():
            self._queue.join()

    def close(self) -> None:
        """Interrupt active playback, stop worker thread, and close audio stream."""
        if not self._is_running:
            return
        logger.info("Closing AudioOutput")
        self._is_running = False

        # Abort stream first so any blocking write() in _loop unblocks immediately.
        try:
            self._stream.abort()
        except Exception as exc:
            logger.error("Error aborting output stream: %s", exc)

        # Drain unplayed items so queue.join() cannot stall on shutdown.
        while True:
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except queue.Empty:
                break

        self._queue.put(None)
        if self._thread.is_alive():
            self._thread.join(timeout=2)

        try:
            self._stream.close()
        except Exception as exc:
            logger.error("Error closing output stream: %s", exc)

    def _loop(self) -> None:
        """Playback worker loop."""
        while self._is_running:
            try:
                mp3_data = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue

            try:
                if mp3_data is None:
                    break
                self._play_mp3(mp3_data)
            except Exception as exc:
                logger.error("Playback error: %s", exc)
            finally:
                self._queue.task_done()

    def _play_mp3(self, mp3_bytes: bytes) -> None:
        """Convert MP3 to PCM and write to output stream."""
        pcm_audio = self._convert_mp3_to_pcm(mp3_bytes)
        if not pcm_audio or not self._is_running:
            return
        audio_array = np.frombuffer(pcm_audio, dtype=np.int16)
        if len(audio_array) > 0:
            self._stream.write(audio_array)

    def _convert_mp3_to_pcm(self, mp3_bytes: bytes) -> Optional[bytes]:
        """Convert MP3 to PCM using FFmpeg."""
        try:
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    "pipe:0",
                    "-f",
                    "s16le",
                    "-acodec",
                    "pcm_s16le",
                    "-ar",
                    str(self._output_rate),
                    "-ac",
                    str(AUDIO_CHANNELS),
                    "pipe:1",
                ],
                input=mp3_bytes,
                capture_output=True,
                timeout=self._ffmpeg_timeout,
            )
            if result.returncode != 0:
                logger.error("FFmpeg failed: %s", result.stderr.decode("utf-8", errors="replace"))
                return None
            return result.stdout or None
        except subprocess.TimeoutExpired:
            logger.error("FFmpeg timeout (%ds)", self._ffmpeg_timeout)
            return None
        except Exception as exc:
            logger.error("MP3 conversion error: %s", exc)
            return None
