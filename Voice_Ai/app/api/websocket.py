"""
WebSocket endpoint — nhận PCM stream từ ESP32, xử lý STT→LLM→TTS, trả về PCM.

Protocol ESP32 → Server:
  - Nhiều binary frame, mỗi frame 640 bytes (320 samples × int16, 16kHz)
  - Im lặng kéo dài > SILENCE_TIMEOUT_S → coi là EOS
  - Disconnect → flush buffer và xử lý nếu đủ dữ liệu

Protocol Server → ESP32:
  - text frame : {"type":"tts_text","data":"..."}
  - binary frame: PCM int16 16kHz, chunk 2048 bytes
  - binary frame: b""  ← END signal
"""

import asyncio
import json
import numpy as np
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from app.services.whisper_service import transcribe
# from app.services.ollama_service import ask_llm
from app.services.llm_service import ask_llm
from app.services.tts_service import text_to_speech_pcm
# from app.services.tts_service import save_wav

router = APIRouter()

# ── Params ────────────────────────────────────────────────────────
SAMPLE_RATE       = 16000
FRAME_SAMPLES     = 320          # 640 bytes / 2
FRAME_DURATION_S  = FRAME_SAMPLES / SAMPLE_RATE   # 0.02s
BYTES_PER_SAMPLE  = 2      # 16-bit

# = 4096 / 2 / 16000 * 1000 = 128ms

# EOS: nếu không nhận frame nào trong thời gian này → kết thúc utterance
SILENCE_TIMEOUT_S = 0.8          # 800ms, khớp TRAILING_SILENCE_MS trên ESP32

MIN_AUDIO_S       = 0.3          # bỏ qua nếu audio < 300ms
VAD_RMS_THRESHOLD = 0.005        # bỏ qua nếu toàn silence
AUDIO_CHUNK_SIZE  = 4096         # bytes mỗi chunk TTS gửi về
# Thời gian thực của 1 chunk (ms)
CHUNK_DURATION_MS = (AUDIO_CHUNK_SIZE / BYTES_PER_SAMPLE / SAMPLE_RATE) * 1000

# ── Helpers ───────────────────────────────────────────────────────
def _rms(audio_np: np.ndarray) -> float:
    return float(np.sqrt(np.mean(audio_np.astype(np.float32) ** 2))) / 32768.0


def _to_float(audio_np: np.ndarray) -> np.ndarray:
    return audio_np.astype(np.float32) / 32768.0


async def _send_end(ws: WebSocket, lock: asyncio.Lock) -> None:
    async with lock:
        try:
            await ws.send_bytes(b"")
        except Exception:
            pass

# import soundfile as sf

# def save_audio(audio_np, filename="debug.wav", sample_rate=16000):
#     sf.write(filename, audio_np, sample_rate)

# ── Xử lý 1 utterance (chạy sau khi có đủ audio) ─────────────────
async def _process_utterance(
    ws: WebSocket,
    lock: asyncio.Lock,
    pcm_int16: np.ndarray,
) -> None:
    """STT → LLM → TTS → stream về ESP32."""

    # 1. VAD: bỏ qua nếu quá ngắn hoặc quá yên tĩnh
    duration_s = len(pcm_int16) / SAMPLE_RATE
    rms        = _rms(pcm_int16)
    print(f"[WS] Utterance: {duration_s:.2f}s, RMS={rms:.4f}, "
          f"{len(pcm_int16)*2} bytes")

    if duration_s < MIN_AUDIO_S or rms < VAD_RMS_THRESHOLD:
        print(f"[WS] Skip (too short or silence)")
        await _send_end(ws, lock)
        return

    # save_audio(_to_float(pcm_int16), "debug3.wav")

    # 2. Whisper STT
    audio_float = _to_float(pcm_int16)
    print("[WS] STT start...")
    text = await asyncio.to_thread(transcribe, audio_float)
    print(f"[WS] STT: '{text}'")

    if not text or not text.strip():
        print("[WS] Empty STT → END")
        await _send_end(ws, lock)
        return

    # 3. Ollama LLM
    print("[WS] LLM start...")
    reply = await asyncio.to_thread(ask_llm, text)
    print(f"[WS] LLM: '{reply}'")
    


    if not reply:
        await _send_end(ws, lock)
        return

    # 4. Gửi text để TFT hiển thị
    async with lock:
        await ws.send_text(json.dumps({"type": "tts_text", "data": reply},
                                      ensure_ascii=False))
    print("[WS] Sent tts_text frame")

    # 5. TTS → PCM → stream
    print("[WS] TTS start...")
    pcm_bytes = await text_to_speech_pcm(reply)
    print(f"[WS] TTS done: {len(pcm_bytes)} bytes")

    # save_wav(pcm_bytes, "tts_debug.wav")
    # print("[WS] Saved tts_debug.wav")

    chunks_sent = 0
    for i in range(0, len(pcm_bytes), AUDIO_CHUNK_SIZE):
        chunk = pcm_bytes[i : i + AUDIO_CHUNK_SIZE]
        async with lock:
            await ws.send_bytes(chunk)
        chunks_sent += 1

        # Delay 80% duration → ESP32 luôn có buffer nhưng không bị flood
        await asyncio.sleep(CHUNK_DURATION_MS * 0.8 / 1000)

    # 6. END signal
    await _send_end(ws, lock)
    print(f"[WS] Stream done ({chunks_sent} chunks)")


# ── WebSocket endpoint ─────────────────────────────────────────────
@router.websocket("/ws/audio")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    lock = asyncio.Lock()
    print("[WS] Client connected")

    # Buffer tích lũy PCM int16
    frame_buffer: list[np.ndarray] = []
    # Task xử lý utterance hiện tại (chờ cho xong trước khi nhận utterance mới)
    process_task: asyncio.Task | None = None
    # Timer EOS: reset mỗi khi nhận frame mới
    eos_event   = asyncio.Event()
    silence_timer_task: asyncio.Task | None = None

    def _reset_silence_timer():
        nonlocal silence_timer_task
        eos_event.clear()
        if silence_timer_task and not silence_timer_task.done():
            silence_timer_task.cancel()
        silence_timer_task = asyncio.create_task(_silence_watchdog())

    async def _silence_watchdog():
        """Đặt EOS sau SILENCE_TIMEOUT_S không nhận frame nào."""
        try:
            await asyncio.sleep(SILENCE_TIMEOUT_S)
            eos_event.set()
        except asyncio.CancelledError:
            pass

    async def _flush_and_process():
        """Gom buffer hiện tại và xử lý utterance."""
        nonlocal frame_buffer, process_task

        if not frame_buffer:
            return

        # Gom tất cả frame thành 1 array
        utterance = np.concatenate(frame_buffer, axis=0)
        frame_buffer = []

        # Chờ utterance trước xử lý xong (tránh overlap)
        if process_task and not process_task.done():
            print("[WS] Waiting for previous task to finish...")
            try:
                await asyncio.wait_for(process_task, timeout=30.0)
            except asyncio.TimeoutError:
                print("[WS] Previous task timeout — cancelling")
                process_task.cancel()

        process_task = asyncio.create_task(
            _process_utterance(ws, lock, utterance)
        )

    try:
        # Loop chính: nhận frame + theo dõi EOS song song
        while True:

            # Chờ frame mới hoặc EOS timeout
            receive_task = asyncio.create_task(ws.receive_bytes())
            eos_task     = asyncio.create_task(eos_event.wait())

            done, pending = await asyncio.wait(
                [receive_task, eos_task],
                return_when=asyncio.FIRST_COMPLETED,
            )

            # Cancel task không thắng
            for t in pending:
                t.cancel()

            # ── EOS timeout ──────────────────────────────────────
            if eos_task in done:
                if frame_buffer:
                    total_samples = sum(len(f) for f in frame_buffer)
                    print(f"[WS] EOS timeout — flush {total_samples} samples "
                          f"({total_samples/SAMPLE_RATE:.2f}s)")
                    await _flush_and_process()
                eos_event.clear()
                continue

            # ── Nhận frame ───────────────────────────────────────
            try:
                data = receive_task.result()
            except Exception:
                # receive_bytes raise khi disconnect
                break

            n = len(data)
            print(f"[WS] Received {n} bytes")

            # Validate: bỏ qua frame lạ (không phải bội số 2)
            if n == 0 or n % 2 != 0:
                print(f"[WS] Bad frame size {n}, skip")
                continue

            # Decode int16
            frame = np.frombuffer(data, dtype=np.int16).copy()

            # Accumulate
            frame_buffer.append(frame)
            total_s = sum(len(f) for f in frame_buffer) / SAMPLE_RATE
            print(f"[WS] Buffer: {total_s:.2f}s "
                  f"({sum(len(f)*2 for f in frame_buffer)} bytes)")

            # Reset silence timer mỗi khi có frame
            _reset_silence_timer()

    except WebSocketDisconnect:
        print("[WS] Client disconnected")
        # Flush buffer nếu còn dữ liệu
        if frame_buffer:
            total_s = sum(len(f) for f in frame_buffer) / SAMPLE_RATE
            print(f"[WS] Disconnect flush: {total_s:.2f}s")
            await _flush_and_process()

    except Exception as e:
        print(f"[WS] Error: {e}")
        try:
            await _send_end(ws, lock)
        except Exception:
            pass

    finally:
        # Dọn dẹp
        if silence_timer_task:
            silence_timer_task.cancel()
        if process_task and not process_task.done():
            process_task.cancel()
        print("[WS] Session ended")