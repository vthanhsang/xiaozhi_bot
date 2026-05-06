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