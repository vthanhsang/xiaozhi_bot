"""
WebSocket endpoint cho Xiaozhi Bot.

Giao thức với ESP32:
  ESP32 → Server : binary (PCM int16, 16kHz mono)
  Server → ESP32 : text frame   {"type":"tts_text","data":"..."}  ← hiển thị lên TFT
  Server → ESP32 : binary frame (PCM int16, 16kHz mono, chunk 512 bytes)
  Server → ESP32 : binary frame b""  ← END signal, ESP32 chuyển về IDLE
"""

import asyncio
import json
import numpy as np
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.services.whisper_service import transcribe
from app.services.ollama_service import ask_llm
from app.services.tts_service import text_to_speech_pcm

router = APIRouter()

# Kích thước chunk gửi audio xuống ESP32 (bytes)
AUDIO_CHUNK_SIZE = 4096


def _send_json(data: dict) -> str:
    """Serialize dict thành JSON string để gửi qua ws.send_text()."""
    return json.dumps(data, ensure_ascii=False)


@router.websocket("/ws/audio")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    print("[WS] Client connected")

    try:
        while True:
            # Nhận audio PCM từ ESP32
            data = await ws.receive_bytes()
            print(f"[WS] Received {len(data)} bytes")

            # Bỏ qua nếu quá ngắn (< 0.5 giây = 16000 samples = 32000 bytes)
            if len(data) < 32000:
                print("[WS] Too short, skip → send END")
                await ws.send_bytes(b"")   # báo ESP32 quay về IDLE
                continue

            # PCM int16 → float32 
            audio_np = (np.frombuffer(data, dtype=np.int16)
                          .astype(np.float32) / 32768.0)

            # Kiểm tra silence (tránh gọi Whisper khi không có tiếng)
            rms = float(np.sqrt(np.mean(audio_np ** 2)))
            if rms < 0.005:
                print(f"[WS] Silence (RMS={rms:.4f}), skip → send END")
                await ws.send_bytes(b"")
                continue

            print(f"[WS] RMS={rms:.4f} — processing...")

            # STT: Whisper
            text = await asyncio.to_thread(transcribe, audio_np)
            print(f"[WS] STT: '{text}'")
            if not text or not text.strip():
                print("[WS] Empty STT result → send END")
                await ws.send_bytes(b"")
                continue

            # LLM: Ollama
            reply = await asyncio.to_thread(ask_llm, text)
            print(f"[WS] LLM reply: '{reply}'")
            if not reply:
                await ws.send_bytes(b"")
                continue

            # Gửi text lên ESP32 TRƯỚC khi stream audio 
            text_msg = _send_json({"type": "tts_text", "data": reply})
            await ws.send_text(text_msg)
            print(f"[WS] Sent text frame: {text_msg[:80]}...")

            # TTS: chuyển text → PCM bytes 
            print("[WS] TTS converting...")
            pcm_bytes = await text_to_speech_pcm(reply)
            print(f"[WS] TTS done: {len(pcm_bytes)} bytes")

            # Stream audio chunks về ESP32 
            total_chunks = 0
            for i in range(0, len(pcm_bytes), AUDIO_CHUNK_SIZE):
                chunk = pcm_bytes[i : i + AUDIO_CHUNK_SIZE]
                await ws.send_bytes(chunk)
                total_chunks += 1
                # Yield mỗi 10 chunk (~160ms) để tránh block event loop
                if total_chunks % 10 == 0:
                    await asyncio.sleep(0)

            # END signal: báo ESP32 kết thúc stream 
            await ws.send_bytes(b"")
            print(f"[WS] Stream done ({total_chunks} chunks sent)")

    except WebSocketDisconnect:
        print("[WS] Client disconnected (clean)")
    except Exception as e:
        print(f"[WS] Error: {e}")
        # Cố gắng gửi END để ESP32 không bị treo ở WAITING
        try:
            await ws.send_bytes(b"")
        except Exception:
            pass
    finally:
        print("[WS] Session ended")