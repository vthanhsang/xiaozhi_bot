# import edge_tts
# import asyncio
# import io

# async def text_to_speech_pcm(text: str, retries: int = 3) -> bytes:
#     if not text or not text.strip():
#         raise ValueError("Empty text")
    
#     text = text.strip()
#     print(f"[TTS] Converting: '{text[:50]}...'")
    
#     mp3_bytes = b""
        
#     for attempt in range(retries):
#         try:
#             communicate = edge_tts.Communicate(text, "vi-VN-HoaiMyNeural")
#             mp3_buf = io.BytesIO()
            
#             async for chunk in communicate.stream():
#                 if chunk["type"] == "audio":
#                     mp3_buf.write(chunk["data"])
            
#             mp3_bytes = mp3_buf.getvalue()
            
#             if len(mp3_bytes) > 0:
#                 break  # thành công
                
#             print(f"[TTS] Attempt {attempt+1}: 0 bytes, retrying...")
#             await asyncio.sleep(1)
            
#         except Exception as e:
#             print(f"[TTS] Attempt {attempt+1} error: {e}")
#             await asyncio.sleep(1)
    
#     if len(mp3_bytes) == 0:
#         raise RuntimeError(f"edge-tts failed after {retries} retries")
    
#     # MP3 → PCM s16le 16kHz mono
#     proc = await asyncio.create_subprocess_exec(
#         "ffmpeg", "-i", "pipe:0",
#         "-f", "s16le",
#         "-ar", "16000",
#         "-ac", "1",
#         "pipe:1",
#         stdin=asyncio.subprocess.PIPE,
#         stdout=asyncio.subprocess.PIPE,
#         stderr=asyncio.subprocess.PIPE,  # ← bắt stderr để debug
#     )
#     stdout, stderr = await proc.communicate(input=mp3_bytes)
    
#     if proc.returncode != 0:
#         print(f"[TTS] ffmpeg error: {stderr.decode()}")
#         raise RuntimeError("ffmpeg conversion failed")
    
#     print(f"[TTS] PCM output: {len(stdout)} bytes")
#     return stdout
import asyncio
import os
MODEL_PATH = os.path.expanduser("~/Bot-xiaozhi/xiaozhi-bot-/Voice_Ai/vi_VN-vivos-x_low.onnx")
async def text_to_speech_pcm(text: str) -> bytes:
    text = text.strip()
    print(f"[TTS] Converting: '{text}'")

    # Bước 1: Piper → raw PCM bytes
    piper_proc = await asyncio.create_subprocess_exec(
        "piper",
        "--model", MODEL_PATH,
        "--output-raw",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    piper_pcm, _ = await piper_proc.communicate(input=text.encode())

    if not piper_pcm:
        raise RuntimeError("Piper returned 0 bytes")

    print(f"[TTS] Piper raw PCM: {len(piper_pcm)} bytes")

    # Bước 2: ffmpeg resample 22050 → 16000Hz
    ffmpeg_proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-f", "s16le", "-ar", "22050", "-ac", "1", "-i", "pipe:0",
        "-f", "s16le", "-ar", "16000", "-ac", "1",
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    stdout, _ = await ffmpeg_proc.communicate(input=piper_pcm)

    print(f"[TTS] PCM output: {len(stdout)} bytes")
    return stdout