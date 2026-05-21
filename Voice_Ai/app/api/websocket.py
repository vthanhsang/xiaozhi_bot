"""
WebSocket endpoint — Conversation mode với intent detection.

Modes:
  normal            — trả lời bình thường (tiếng Việt mặc định)
  conversation_en   — trò chuyện tiếng Anh có topic, giữ history
  pronunciation     — (sau này)

Intent triggers:
  "nói chuyện tiếng anh [về X]" → conversation_en
  "stop / thôi / tạm biệt"      → về normal
"""

import asyncio
import json
import re
import numpy as np
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from app.services.whisper_service import transcribe
from app.services.llm_service import ask_llm
from app.services.tts_service import text_to_speech_pcm

router = APIRouter()

SAMPLE_RATE       = 16000
FRAME_SAMPLES     = 320
BYTES_PER_SAMPLE  = 2
SILENCE_TIMEOUT_S = 0.8
MIN_AUDIO_S       = 0.3
VAD_RMS_THRESHOLD = 0.005
AUDIO_CHUNK_SIZE  = 4096
CHUNK_DURATION_MS = (AUDIO_CHUNK_SIZE / BYTES_PER_SAMPLE / SAMPLE_RATE) * 1000

# ── Intent detection ──────────────────────────────────────────────
EN_CONV_TRIGGERS = [
    "nói chuyện tiếng anh", "trò chuyện tiếng anh",
    "luyện tiếng anh", "luyện nói tiếng anh",
    "speak english", "practice english",
    "chat in english", "conversation in english",
    "talk in english",
    r"b[àa]n?\s*tiếng\s*anh",   # bằng/bàn/ban tiếng anh
    r"tiếng\s*anh\s*về",         # "... tiếng anh về ..."
    r"nói\s*.*tiếng\s*anh",      # "nói ... tiếng anh"
    r"trò\s*chuyện\s*.*anh",     # "trò chuyện ... anh"
    r"luyện\s*.*tiếng\s*anh",    # "luyện ... tiếng anh"
    "bàn tiếng anh",    
    "ban tiếng anh", 
    "nói chuyện tiếng anh",
    "trò chuyện tiếng anh",
    "bằng tiếng anh",
    "luyện tiếng anh",
    "luyện nói tiếng anh",
    "speak english",
    "practice english",
    "chat in english",
    "conversation in english",
    "talk in english",
    "talk to me in english",
    "let's talk in english",
]
STOP_TRIGGERS = [
    "dừng lại", "thôi rồi", "tạm biệt", "kết thúc",
    "stop", "exit", "bye", "goodbye", "that's all",
]

def _detect_intent(text: str) -> dict:
    t = text.lower().strip()

    for kw in STOP_TRIGGERS:
        if kw in t:
            return {"intent": "stop"}

    for kw in EN_CONV_TRIGGERS:
        if kw in t:
            # Extract topic: "... về X" hoặc "... about X"
            topic = None
            m = re.search(r"(?:về chủ đề|chủ đề|về|about|on the topic of)\s+(.+)", t)
            if m:
                topic = m.group(1).strip().rstrip(".,!?")
            return {"intent": "start_conversation_en", "topic": topic}

    return {"intent": "normal"}


# ── Helpers ───────────────────────────────────────────────────────
def _rms(audio_np):
    return float(np.sqrt(np.mean(audio_np.astype(np.float32) ** 2))) / 32768.0

def _to_float(audio_np):
    return audio_np.astype(np.float32) / 32768.0

async def _send_end(ws, lock):
    async with lock:
        try:
            await ws.send_bytes(b"")
        except Exception:
            pass

async def _send_mode_change(ws, lock, mode: str):
    """Thông báo ESP32 biết mode đang là gì (để hiển thị LCD)."""
    async with lock:
        try:
            await ws.send_text(json.dumps({"type": "mode_change", "mode": mode}))
        except Exception:
            pass


# ── Xử lý utterance ──────────────────────────────────────────────
async def _process_utterance(ws, lock, pcm_int16, session: dict) -> None:
    duration_s = len(pcm_int16) / SAMPLE_RATE
    rms        = _rms(pcm_int16)
    print(f"[WS] Utterance: {duration_s:.2f}s RMS={rms:.4f}")

    if duration_s < MIN_AUDIO_S or rms < VAD_RMS_THRESHOLD:
        print("[WS] Skip (too short/silent)")
        await _send_end(ws, lock)
        return

    # STT
    audio_float = _to_float(pcm_int16)
    # text, lang  = await asyncio.to_thread(transcribe, audio_float)
    # Trong _process_utterance, thay dòng transcribe
    force = (session["mode"] == "conversation_en")
    text, lang = await asyncio.to_thread(transcribe, audio_float, force)
    print(f"[WS] STT: '{text}' | lang={lang}")

    if not text or not text.strip():
        await _send_end(ws, lock)
        return

    # ── Intent detection ─────────────────────────────────────────
    intent_result = _detect_intent(text)
    intent        = intent_result["intent"]

    if intent == "start_conversation_en":
        topic = intent_result.get("topic")
        session["mode"]    = "conversation_en"
        session["topic"]   = topic

        # ── FIX: seed history với context ban đầu ──
        topic_str = topic if topic else "general conversation"
        session["history"] = [
            {
                "role": "assistant",
                "content": (
                    f"Great! Let's practice English together. "
                    f"Our topic today is: {topic_str}. "
                    f"I'll help correct any mistakes you make. Let's begin!"
                )
            }
        ]
        # ───────────────────────────────────────────

        confirm_vi = f"Được rồi, bắt đầu trò chuyện tiếng Anh về chủ đề '{topic}' nhé!" if topic \
                    else "Được rồi, bắt đầu trò chuyện tiếng Anh nhé!"
        print(f"[WS] → conversation_en mode | topic={topic}")

        await _send_mode_change(ws, lock, "conversation_en")
        async with lock:
            await ws.send_text(json.dumps({"type": "tts_text", "data": confirm_vi},
                                        ensure_ascii=False))
        pcm_bytes = await text_to_speech_pcm(confirm_vi, lang="vi")
        await _stream_pcm(ws, lock, pcm_bytes)
        await _send_end(ws, lock)
        return

    if intent == "stop":
        session["mode"]    = "normal"
        session["topic"]   = None
        session["history"] = []
        confirm = "Okay, đã dừng. Gọi tôi khi cần nhé!"
        print("[WS] → normal mode")

        await _send_mode_change(ws, lock, "normal")
        async with lock:
            await ws.send_text(json.dumps({"type": "tts_text", "data": confirm},
                                          ensure_ascii=False))
        pcm_bytes = await text_to_speech_pcm(confirm, lang="vi")
        await _stream_pcm(ws, lock, pcm_bytes)
        await _send_end(ws, lock)
        return

    # ── Xử lý theo mode ──────────────────────────────────────────
    mode = session["mode"]

    if mode == "conversation_en":
        reply = await asyncio.to_thread(
            ask_llm, text, "en",
            history=session["history"],
            topic=session["topic"],
        )
        # Cập nhật history
        session["history"].append({"role": "user",      "content": text})
        session["history"].append({"role": "assistant", "content": reply})
        # Giới hạn history 10 lượt (~20 entries) tránh context quá dài
        if len(session["history"]) > 20:
            session["history"] = session["history"][-20:]
        reply_lang = "en"

    else:
        # Normal mode — như cũ
        reply = await asyncio.to_thread(ask_llm, text, lang)
        reply_lang = lang

    print(f"[WS] Reply ({mode}): '{reply}'")

    async with lock:
        await ws.send_text(json.dumps({"type": "tts_text", "data": reply},
                                      ensure_ascii=False))
    pcm_bytes = await text_to_speech_pcm(reply, lang=reply_lang)
    await _stream_pcm(ws, lock, pcm_bytes)
    await _send_end(ws, lock)


async def _stream_pcm(ws, lock, pcm_bytes: bytes) -> None:
    chunks_sent = 0
    for i in range(0, len(pcm_bytes), AUDIO_CHUNK_SIZE):
        chunk = pcm_bytes[i:i + AUDIO_CHUNK_SIZE]
        async with lock:
            await ws.send_bytes(chunk)
        chunks_sent += 1
        await asyncio.sleep(CHUNK_DURATION_MS * 0.8 / 1000)
    print(f"[WS] Stream done ({chunks_sent} chunks)")


# ── WebSocket endpoint ────────────────────────────────────────────
@router.websocket("/ws/audio")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    lock    = asyncio.Lock()
    session = {"mode": "normal", "topic": None, "history": []}
    print("[WS] Client connected")

    frame_buffer       = []
    process_task       = None
    eos_event          = asyncio.Event()
    silence_timer_task = None

    def _reset_silence_timer():
        nonlocal silence_timer_task
        eos_event.clear()
        if silence_timer_task and not silence_timer_task.done():
            silence_timer_task.cancel()
        silence_timer_task = asyncio.create_task(_silence_watchdog())

    async def _silence_watchdog():
        try:
            await asyncio.sleep(SILENCE_TIMEOUT_S)
            eos_event.set()
        except asyncio.CancelledError:
            pass

    async def _flush_and_process():
        nonlocal frame_buffer, process_task
        if not frame_buffer:
            return
        utterance    = np.concatenate(frame_buffer, axis=0)
        frame_buffer = []
        if process_task and not process_task.done():
            try:
                await asyncio.wait_for(process_task, timeout=30.0)
            except asyncio.TimeoutError:
                process_task.cancel()
        # Truyền session vào để _process_utterance đọc/ghi mode
        process_task = asyncio.create_task(
            _process_utterance(ws, lock, utterance, session)
        )

    try:
        while True:
            receive_task = asyncio.create_task(ws.receive_bytes())
            eos_task     = asyncio.create_task(eos_event.wait())
            done, pending = await asyncio.wait(
                [receive_task, eos_task], return_when=asyncio.FIRST_COMPLETED
            )
            for t in pending:
                t.cancel()

            if eos_task in done:
                if frame_buffer:
                    await _flush_and_process()
                eos_event.clear()
                continue

            try:
                data = receive_task.result()
            except Exception:
                break

            if len(data) == 0 or len(data) % 2 != 0:
                continue

            frame = np.frombuffer(data, dtype=np.int16).copy()
            frame_buffer.append(frame)
            _reset_silence_timer()

    except WebSocketDisconnect:
        print("[WS] Disconnected")
        if frame_buffer:
            await _flush_and_process()
    except Exception as e:
        print(f"[WS] Error: {e}")
        try:
            await _send_end(ws, lock)
        except Exception:
            pass
    finally:
        if silence_timer_task:
            silence_timer_task.cancel()
        if process_task and not process_task.done():
            process_task.cancel()
        print("[WS] Session ended")