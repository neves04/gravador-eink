"""WhisperClient against a fake Wyoming server running in a background thread."""
import asyncio
import importlib.util
import pathlib
import threading

import pytest
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.event import async_read_event, async_write_event

from app.whisper_client import WhisperClient

_sim = importlib.util.spec_from_file_location(
    "sim", pathlib.Path(__file__).parent.parent / "tools" / "simulate_device.py")
sim = importlib.util.module_from_spec(_sim)
_sim.loader.exec_module(sim)


class FakeWyoming:
    """mode: 'ok' answers with a transcript, 'close' hangs up after the audio,
    'slow' never answers."""

    def __init__(self, mode="ok"):
        self.mode, self.received, self.language, self.start = mode, bytearray(), None, None
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        self.ready.wait(5)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        server = self.loop.run_until_complete(asyncio.start_server(self._handle, "127.0.0.1", 0))
        self.port = server.sockets[0].getsockname()[1]
        self.ready.set()
        self.loop.run_forever()

    async def _handle(self, reader, writer):
        while (ev := await async_read_event(reader)) is not None:
            if Transcribe.is_type(ev.type):
                self.language = Transcribe.from_event(ev).language
            elif AudioStart.is_type(ev.type):
                self.start = AudioStart.from_event(ev)
            elif AudioChunk.is_type(ev.type):
                self.received += AudioChunk.from_event(ev).audio
            elif AudioStop.is_type(ev.type):
                if self.mode == "ok":
                    await async_write_event(Transcript(text=" Olá, isto é uma nota. ").event(), writer)
                elif self.mode == "slow":
                    await asyncio.sleep(30)
                break
        writer.close()


def wav_file(tmp_path, seconds=2.5, rate=16000):
    p = tmp_path / "n.wav"
    p.write_bytes(sim.make_wav(seconds, rate=rate))
    return p


def test_sends_pcm_without_header_and_returns_text(tmp_path):
    srv = FakeWyoming("ok")
    p = wav_file(tmp_path)
    text = WhisperClient("127.0.0.1", srv.port, "pt").transcribe(str(p))
    assert text == "Olá, isto é uma nota."
    assert srv.language == "pt"
    assert (srv.start.rate, srv.start.width, srv.start.channels) == (16000, 2, 1)
    assert bytes(srv.received) == p.read_bytes()[44:]


def test_server_hanging_up_is_an_error(tmp_path):
    srv = FakeWyoming("close")
    with pytest.raises(ConnectionError):
        WhisperClient("127.0.0.1", srv.port, "pt").transcribe(str(wav_file(tmp_path)))


def test_read_timeout(tmp_path):
    srv = FakeWyoming("slow")
    c = WhisperClient("127.0.0.1", srv.port, "pt", timeout_base_s=0.5, timeout_factor=0)
    with pytest.raises(TimeoutError):
        c.transcribe(str(wav_file(tmp_path)))


def test_server_down(tmp_path):
    with pytest.raises(OSError):
        WhisperClient("127.0.0.1", 1, "pt").transcribe(str(wav_file(tmp_path)))
