# tts_service.py
import asyncio
import edge_tts
import io
import re

# ── Giọng theo ngôn ngữ ───────────────────────────────────────────
VOICE_VI = "vi-VN-HoaiMyNeural"     # Tiếng Việt
VOICE_EN = "en-US-JennyNeural"      # Tiếng Anh

def _get_voice(lang: str) -> str:
    return VOICE_EN if lang == "en" else VOICE_VI


# ── Clean text ────────────────────────────────────────────────────
def clean_for_tts(text: str) -> str:
    text = text.strip()
    text = text.replace('"', '').replace('"', '').replace('"', '')
    text = text.replace("'", '').replace('*', '')
    text = text.replace('#', '').replace('`', '')
    if text and text[-1] not in '.!?':
        last_punct = max(text.rfind('.'), text.rfind('!'), text.rfind('?'))
        if last_punct > len(text) // 2:
            text = text[:last_punct + 1]
    return text.strip()


# ── TTS chính ─────────────────────────────────────────────────────
async def text_to_speech_pcm(text: str, lang: str = "vi") -> bytes:
    """
    lang: "vi" hoặc "en" — chọn đúng giọng theo ngôn ngữ
    """
    text  = clean_for_tts(text)
    voice = _get_voice(lang)
    print(f"[TTS] lang={lang} voice={voice} text='{text}'")

    async def _stream_edge():
        communicate = edge_tts.Communicate(text, voice)
        mp3_buf     = io.BytesIO()
        chunk_count = 0
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                mp3_buf.write(chunk["data"])
                chunk_count += 1
        print(f"[TTS] Stream xong, {chunk_count} audio chunks")
        return mp3_buf.getvalue()

    try:
        mp3_bytes = await asyncio.wait_for(_stream_edge(), timeout=15)
    except asyncio.TimeoutError:
        raise RuntimeError("[TTS] Edge TTS timeout")
    except Exception as e:
        print(f"[TTS] Edge TTS error: {e}")
        raise

    if not mp3_bytes:
        raise RuntimeError("Edge TTS returned 0 bytes")

    print(f"[TTS] Edge raw: {len(mp3_bytes)} bytes")

    ffmpeg_proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-f", "mp3", "-i", "pipe:0",
        "-f", "s16le", "-ar", "16000", "-ac", "1",
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    pcm, _ = await ffmpeg_proc.communicate(input=mp3_bytes)
    print(f"[TTS] PCM output: {len(pcm)} bytes")
    return pcm
