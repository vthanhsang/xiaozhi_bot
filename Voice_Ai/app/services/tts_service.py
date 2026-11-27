# app/services/tts_service.py
import asyncio
import io
import re
import time
from typing import AsyncIterator

import edge_tts

from app.core import config as cfg

_edge_down_until = 0.0
_sem = asyncio.Semaphore(cfg.TTS_MAX_PARALLEL)


def _get_voice(lang: str) -> str:
    return cfg.VOICE_EN if lang == "en" else cfg.VOICE_VI


# ── Clean text ────────────────────────────────────────────────────
_STRIP_TABLE = str.maketrans("", "", '"*#`_\u201c\u201d')
_APOS_TABLE  = str.maketrans({"\u2018": "'", "\u2019": "'"})


def clean_for_tts(text: str) -> str:
    text = text.translate(_APOS_TABLE).translate(_STRIP_TABLE).strip()
    if text and text[-1] not in ".!?":
        last = max(text.rfind("."), text.rfind("!"), text.rfind("?"))
        if last > len(text) // 2:
            text = text[: last + 1]
    return text.strip()


def split_sentences(text: str) -> list[str]:
    raw = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", text) if s.strip()]
    parts, buf = [], ""
    for s in raw:
        buf = f"{buf} {s}".strip()
        if len(buf) >= cfg.TTS_MIN_CHARS:
            parts.append(buf)
            buf = ""
    if buf:
        if parts:
            parts[-1] = f"{parts[-1]} {buf}"
        else:
            parts.append(buf)
    return parts or [text]


# ── Edge TTS ──────────────────────────────────────────────────────
async def _edge_mp3(text: str, voice: str) -> bytes:
    async def _once() -> bytes:
        buf = io.BytesIO()
        async for chunk in edge_tts.Communicate(text, voice).stream():
            if chunk["type"] == "audio":
                buf.write(chunk["data"])
        return buf.getvalue()

    last_err: Exception | None = None
    for attempt in range(1, cfg.TTS_EDGE_RETRIES + 1):
        try:
            data = await asyncio.wait_for(_once(), timeout=cfg.TTS_EDGE_TIMEOUT_S)
            if data:
                return data
            last_err = RuntimeError("Edge TTS returned 0 bytes")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            last_err = e
        print(f"[TTS] Edge attempt {attempt}/{cfg.TTS_EDGE_RETRIES} failed: {last_err!r}")
        if attempt < cfg.TTS_EDGE_RETRIES:
            await asyncio.sleep(cfg.TTS_EDGE_RETRY_DELAY_S)
    raise RuntimeError(f"Edge TTS failed after {cfg.TTS_EDGE_RETRIES} attempts: {last_err!r}")


# ── gTTS dự phòng ─────────────────────────────────────────────────
def _gtts_mp3_sync(text: str, lang: str) -> bytes:
    from gtts import gTTS
    buf = io.BytesIO()
    gTTS(text=text, lang=lang).write_to_fp(buf)
    return buf.getvalue()


async def _gtts_mp3(text: str, lang: str) -> bytes:
    return await asyncio.wait_for(
        asyncio.to_thread(_gtts_mp3_sync, text, "en" if lang == "en" else "vi"),
        timeout=cfg.TTS_GTTS_TIMEOUT_S,
    )


# ── mp3 → PCM int16 mono ──────────────────────────────────────────
async def _mp3_to_pcm(mp3_bytes: bytes) -> bytes:
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-loglevel", "error",
            "-f", "mp3", "-i", "pipe:0",
            "-f", "s16le", "-ar", str(cfg.TTS_SAMPLE_RATE), "-ac", "1", "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        raise RuntimeError("ffmpeg chưa được cài (sudo apt install ffmpeg)")

    pcm, err = await proc.communicate(input=mp3_bytes)
    if proc.returncode != 0 or not pcm:
        raise RuntimeError(f"ffmpeg lỗi (code={proc.returncode}): "
                           f"{err.decode(errors='ignore')[:200]}")
    return pcm


# ── Tổng hợp một đoạn ngắn → PCM ──────────────────────────────────
async def _synth(text: str, lang: str) -> bytes:
    global _edge_down_until
    t0  = time.perf_counter()
    src = "edge"

    async with _sem:
        mp3 = b""
        if time.monotonic() >= _edge_down_until:
            try:
                mp3 = await _edge_mp3(text, _get_voice(lang))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                _edge_down_until = time.monotonic() + cfg.TTS_EDGE_COOLDOWN_S
                print(f"[TTS] Edge failed → gTTS {cfg.TTS_EDGE_COOLDOWN_S}s: {e!r}")
        if not mp3:
            src = "gtts"
            mp3 = await _gtts_mp3(text, lang)
        t_synth = time.perf_counter() - t0

    pcm = await _mp3_to_pcm(mp3)
    # 2 bytes/sample * sample_rate
    print(f"[TTS] {src} | {len(text)} chars | synth {t_synth:.2f}s | "
          f"total {time.perf_counter() - t0:.2f}s | "
          f"{len(pcm) / (2 * cfg.TTS_SAMPLE_RATE):.1f}s audio")
    return pcm


# ── API chính ─────────────────────────────────────────────────────
async def text_to_speech_stream(text: str, lang: str = "vi") -> AsyncIterator[bytes]:
    """Yield PCM (int16 mono) theo từng câu, câu đầu có sớm nhất có thể."""
    text = clean_for_tts(text)
    if not text:
        raise RuntimeError("Text rỗng sau khi clean")

    parts = split_sentences(text)
    print(f"[TTS] lang={lang} voice={_get_voice(lang)} parts={len(parts)}")

    tasks = [asyncio.create_task(_synth(p, lang)) for p in parts]
    try:
        for t in tasks:
            yield await t
    finally:
        for t in tasks:
            t.cancel()


async def text_to_speech_pcm(text: str, lang: str = "vi") -> bytes:
    """Trả toàn bộ PCM một lần (cho ESP32...)."""
    chunks = [pcm async for pcm in text_to_speech_stream(text, lang)]
    return b"".join(chunks)