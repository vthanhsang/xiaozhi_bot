import asyncio
import edge_tts
import io
import re

VOICE = "vi-VN-HoaiMyNeural"  
VOICE_EN = "en-US-JennyNeural" 

def _get_voice(lang: str) -> str:
    return VOICE_EN if lang == "en" else VOICE_VI


def clean_for_tts(text: str) -> str:
    text = text.strip()
    
    # Xóa/thay thế ký tự gây lỗi Edge TTS
    text = text.replace('"', '')      # bỏ dấu ngoặc kép
    text = text.replace('"', '')      # unicode left quote
    text = text.replace('"', '')      # unicode right quote  
    text = text.replace("'", '')      # single quote
    text = text.replace('*', '')      # markdown bold
    text = text.replace('#', '')      # markdown header
    text = text.replace('`', '')      # backtick
    
    # Cắt tại dấu câu cuối nếu bị truncate
    if text and text[-1] not in '.!?':
        last_punct = max(text.rfind('.'), text.rfind('!'), text.rfind('?'))
        if last_punct > len(text) // 2:
            text = text[:last_punct + 1]
    
    return text.strip()

async def text_to_speech_pcm(text: str) -> bytes:
    text = clean_for_tts(text)  
    # text = text.strip()
    print(f"[TTS] Converting: '{text}'")

    async def _stream_edge():
        communicate = edge_tts.Communicate(text, VOICE)
        mp3_buf = io.BytesIO()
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

# import wave

# def save_wav(pcm_data: bytes, filename="tts_output.wav", sr=16000):
#     with wave.open(filename, "wb") as wf:
#         wf.setnchannels(1)      # mono
#         wf.setsampwidth(2)      # int16 = 2 bytes
#         wf.setframerate(sr)
#         wf.writeframes(pcm_data)