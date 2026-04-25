from fastapi import APIRouter, WebSocket
import numpy as np
import asyncio
from app.services.whisper_service import transcribe
from app.services.ollama_service import ask_llm
from app.services.tts_service import text_to_speech_pcm

router = APIRouter()

@router.websocket("/ws/audio")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    print("Client connected")
    try:
        while True:
            data = await ws.receive_bytes()
            print(f"Received audio: {len(data)} bytes")

            if len(data) < 16000:  # bỏ qua nếu quá ngắn (<0.1s)
                print("Too short, skipping")
                await ws.send_bytes(b'')  # báo ESP32 về LISTENING
                continue

            # PCM int16 → float32 numpy
            audio_np = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0

            # Kiểm tra có tiếng không (tránh gọi Whisper khi im lặng)
            if np.max(np.abs(audio_np)) < 0.01:
                print("Silence, skipping")
                continue

            # STT
            text = await asyncio.to_thread(transcribe, audio_np)
            print("TEXT:", text)
            if not text:
                continue

            # LLM
            reply = await asyncio.to_thread(ask_llm, text)
            print("REPLY:", reply)


            # TTS → PCM bytes 
            print("→ TTS converting...")
            pcm_bytes = await text_to_speech_pcm(reply)
            print(f"→ Sending {len(pcm_bytes)} bytes to ESP32...")

            CHUNK = 512 

            for i in range(0, len(pcm_bytes), CHUNK):
                await ws.send_bytes(pcm_bytes[i:i+CHUNK])
                await asyncio.sleep(0.001)  


            await ws.send_bytes(b"")
            print("→ Sent OK")

    except Exception as e:
        print("Error:", e)
    finally:
        print("Client disconnected")