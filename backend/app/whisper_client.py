"""Client for an external Whisper server speaking the Wyoming protocol (TCP).

Sequence: Transcribe(language) -> AudioStart -> AudioChunk... -> AudioStop, then read
events until Transcript. Only the final text is used (no timestamps)."""
import asyncio
import logging
import wave

from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient

log = logging.getLogger("whisper")
RATE, WIDTH, CHANNELS = 16000, 2, 1
CHUNK_FRAMES = RATE  # 1 s of audio per AudioChunk


class AudioFormatError(Exception):
    """The file is not 16 kHz / 16-bit / mono PCM: retrying will not help."""


class WhisperClient:
    def __init__(self, host: str, port: int, language: str,
                 timeout_base_s: float = 600, timeout_factor: float = 1.0,
                 connect_timeout_s: float = 10):
        self.host, self.port, self.language = host, port, language
        self.timeout_base_s, self.timeout_factor = timeout_base_s, timeout_factor
        self.connect_timeout_s = connect_timeout_s

    def transcribe(self, wav_path: str) -> str:
        return asyncio.run(self._transcribe(wav_path))

    async def _transcribe(self, wav_path: str) -> str:
        with wave.open(wav_path, "rb") as w:
            fmt = (w.getframerate(), w.getsampwidth(), w.getnchannels())
            if fmt != (RATE, WIDTH, CHANNELS):
                raise AudioFormatError(f"unsupported WAV format {fmt}, expected {(RATE, WIDTH, CHANNELS)}")
            duration = w.getnframes() / RATE
            client = AsyncTcpClient(self.host, self.port)
            await asyncio.wait_for(client.connect(), self.connect_timeout_s)
            try:
                await client.write_event(Transcribe(language=self.language).event())
                await client.write_event(AudioStart(RATE, WIDTH, CHANNELS).event())
                # Only the PCM is sent: the wave module skips the WAV header.
                while pcm := w.readframes(CHUNK_FRAMES):
                    await client.write_event(AudioChunk(RATE, WIDTH, CHANNELS, pcm).event())
                await client.write_event(AudioStop().event())

                deadline = self.timeout_base_s + self.timeout_factor * duration
                async with asyncio.timeout(deadline):
                    while True:
                        event = await client.read_event()
                        if event is None:
                            raise ConnectionError("Whisper server closed the connection")
                        if Transcript.is_type(event.type):
                            return Transcript.from_event(event).text.strip()
            finally:
                await client.disconnect()
