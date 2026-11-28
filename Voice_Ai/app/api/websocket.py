import asyncio
import json
import re
import threading
import unicodedata
import time

import numpy as np
from fastapi import APIRouter, WebSocket

from app.services import music_service
from app.services.whisper_service import transcribe
from app.services.llm_service import ask_llm
from app.services.tts_service import text_to_speech_stream


router = APIRouter()

SAMPLE_RATE       = 16000
BYTES_PER_SAMPLE  = 2
SILENCE_TIMEOUT_S = 0.8
MIN_AUDIO_S       = 0.3
MAX_UTTERANCE_S   = 20
VAD_RMS_THRESHOLD = 0.002
AUDIO_CHUNK_SIZE  = 4096
CHUNK_DURATION_MS = (AUDIO_CHUNK_SIZE / BYTES_PER_SAMPLE / SAMPLE_RATE) * 1000
MAX_PENDING_JOBS  = 4
HISTORY_LIMIT     = 20      # ~10 lượt hội thoại
TARGET_LEVEL = 0.9    # đỉnh mục tiêu
MAX_GAIN     = 15.0   # trần ~23 dB, tránh phóng đại nhiễu của câu gần như im lặng


# Dùng threading.Lock vì transcribe chạy trong thread (không phụ thuộc event loop).
_stt_lock = threading.Lock()

def _transcribe_locked(audio_float, force):
    with _stt_lock:
        return transcribe(audio_float, force)


# ── Intent detection ──────────────────────────────────────────────
def _strip_accents(s: str) -> str:
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")

def _normalize(audio_float):
    if audio_float.size == 0:
        return audio_float
    # dùng percentile 99 thay cho max → không bị một tiếng "tách" làm lệch
    ref = float(np.percentile(np.abs(audio_float), 99))
    if ref < 1e-4:
        return audio_float
    gain = min(TARGET_LEVEL / ref, MAX_GAIN)
    if gain <= 1.0:
        return audio_float
    return np.clip(audio_float * gain, -1.0, 1.0)

# So khớp trên chuỗi đã bỏ dấu + lowercase → Whisper sai dấu vẫn nhận được
EN_CONV_PATTERNS = [re.compile(p) for p in (
    r"\b(noi chuyen|tro chuyen|luyen noi|luyen|hoi thoai)\b.*\btieng\s*anh\b",
    r"\b(bang|ban)\s+tieng\s*anh\b",
    r"\btieng\s*anh\s+ve\b",
    r"\b(speak|practice|chat|talk|conversation)\b.*\benglish\b",
    r"\blet'?s talk in english\b",
)]

STOP_PATTERNS = [re.compile(p) for p in (
    r"\b(stop|exit|bye|goodbye|that'?s all|end (the )?conversation)\b",
    r"\b(dung lai|tam biet|ket thuc|thoi roi)\b",
)]
STOP_MAX_WORDS = 4   # chỉ coi là lệnh dừng nếu câu ngắn ("bus stop ahead" thì không)

TOPIC_RE = re.compile(r"(?:về chủ đề|chủ đề|về|about|on the topic of)\s+(.+)")


def _detect_intent(text: str, mode: str) -> dict:
    t     = text.lower().strip()
    plain = _strip_accents(t)

    # Stop chỉ có nghĩa khi đang trong conversation, và phải là câu ngắn
    if mode != "normal" and len(plain.split()) <= STOP_MAX_WORDS:
        if any(p.search(plain) for p in STOP_PATTERNS):
            return {"intent": "stop"}

    if any(p.search(plain) for p in EN_CONV_PATTERNS):
        topic = None
        m = TOPIC_RE.search(t)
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


async def _send_json(ws, lock, payload: dict):
    async with lock:
        await ws.send_text(json.dumps(payload, ensure_ascii=False))


async def _send_mode_change(ws, lock, mode: str):
    """Thông báo client biết mode hiện tại (hiển thị LCD / UI)."""
    try:
        await _send_json(ws, lock, {"type": "mode_change", "mode": mode})
    except Exception:
        pass


async def _stream_pcm(ws, lock, pcm_bytes: bytes) -> None:
    chunks_sent = 0
    for i in range(0, len(pcm_bytes), AUDIO_CHUNK_SIZE):
        chunk = pcm_bytes[i:i + AUDIO_CHUNK_SIZE]
        async with lock:
            await ws.send_bytes(chunk)
        chunks_sent += 1
        await asyncio.sleep(CHUNK_DURATION_MS * 0.8 / 1000)
    print(f"[WS] Stream done ({chunks_sent} chunks)")


async def _speak(ws, lock, text: str, lang: str) -> None:
    """Gửi tts_text, rồi stream PCM theo từng câu. KHÔNG gửi end marker."""
    await _send_json(ws, lock, {"type": "tts_text", "data": text})
    async for pcm in text_to_speech_stream(text, lang):
        await _stream_pcm(ws, lock, pcm)


async def _process_utterance(ws, lock, pcm_int16, session: dict) -> None:
    """Không tự gửi end marker — _process_utterance_safe gửi đúng 1 lần."""
    duration_s = len(pcm_int16) / SAMPLE_RATE
    rms        = _rms(pcm_int16)
    print(f"[WS] Utterance: {duration_s:.2f}s RMS={rms:.4f}")

    if duration_s < MIN_AUDIO_S or rms < VAD_RMS_THRESHOLD:
        print("[WS] Skip (too short/silent)")
        return

    # ── STT ──────────────────────────────────────────────────────
    audio_float = _normalize(_to_float(pcm_int16))
    force = (session["mode"] == "conversation_en")   # ép tiếng Anh khi đang luyện
    t0 = time.perf_counter()
    text, lang = await asyncio.to_thread(_transcribe_locked, audio_float, force)
    print(f"[WS] STT {time.perf_counter() - t0:.2f}s: '{text}' | lang={lang}")


    if not text or not text.strip():
        return

    # Cho UI hiện câu người dùng nói
    try:
        await _send_json(ws, lock, {"type": "stt_text", "data": text.strip()})
    except Exception:
        pass

    # ── Intent ───────────────────────────────────────────────────
    intent_result = _detect_intent(text, session["mode"])
    intent        = intent_result["intent"]

    if intent == "start_conversation_en":
        topic = intent_result.get("topic")
        session["mode"]  = "conversation_en"
        session["topic"] = topic

        topic_str = topic if topic else "general conversation"
        session["history"] = [{
            "role": "assistant",
            "content": (
                f"Great! Let's practice English together. "
                f"Our topic today is: {topic_str}. "
                f"I'll help correct any mistakes you make. Let's begin!"
            ),
        }]

        confirm_vi = (f"Được rồi, bắt đầu trò chuyện tiếng Anh về chủ đề '{topic}' nhé!"
                      if topic else "Được rồi, bắt đầu trò chuyện tiếng Anh nhé!")
        print(f"[WS] → conversation_en mode | topic={topic}")

        await _send_mode_change(ws, lock, "conversation_en")
        await _speak(ws, lock, confirm_vi, "vi")
        return

    if intent == "stop":
        session["mode"]    = "normal"
        session["topic"]   = None
        session["history"] = []
        print("[WS] → normal mode")

        await _send_mode_change(ws, lock, "normal")
        await _speak(ws, lock, "Okay, đã dừng. Gọi tôi khi cần nhé!", "vi")
        return

    # ── Trả lời theo mode ────────────────────────────────────────
    mode = session["mode"]
    t1 = time.perf_counter()

    if mode == "conversation_en":
        reply = await asyncio.to_thread(
            ask_llm, text, "en",
            history=session["history"],
            topic=session["topic"],
        )
        if reply and reply.strip():
            session["history"].append({"role": "user",      "content": text})
            session["history"].append({"role": "assistant", "content": reply})
            if len(session["history"]) > HISTORY_LIMIT:
                session["history"] = session["history"][-HISTORY_LIMIT:]
        reply_lang = "en"
    else:
        reply = await asyncio.to_thread(ask_llm, text, lang)
        reply_lang = lang

    print(f"[WS] LLM {time.perf_counter() - t1:.2f}s")

    if not reply or not reply.strip():
        print("[WS] Empty reply from LLM")
        return

    print(f"[WS] Reply ({mode}): '{reply}'")
    await _speak(ws, lock, reply, reply_lang)


async def _process_utterance_safe(ws, lock, pcm_int16, session: dict) -> None:
    """Dù thành công, bị skip hay lỗi: luôn gửi ĐÚNG MỘT end marker."""
    try:
        await _process_utterance(ws, lock, pcm_int16, session)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        print(f"[WS] Process error: {e!r}")
    await _send_end(ws, lock)


# ── WebSocket endpoint ────────────────────────────────────────────
@router.websocket("/ws/audio")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()

    music_service.bind(ws, asyncio.get_running_loop())
    
    lock    = asyncio.Lock()
    session = {"mode": "normal", "topic": None, "history": []}
    print("[WS] Client connected")

    jobs: asyncio.Queue = asyncio.Queue(maxsize=MAX_PENDING_JOBS)
    frames: list = []
    total_samples = 0
    max_samples   = MAX_UTTERANCE_S * SAMPLE_RATE

    async def worker():
        # Xử lý tuần tự từng câu, vòng nhận không bị chặn
        while True:
            pcm = await jobs.get()
            await _process_utterance_safe(ws, lock, pcm, session)

    def flush():
        nonlocal frames, total_samples
        if not frames:
            return
        pcm = np.concatenate(frames, axis=0)
        frames, total_samples = [], 0
        try:
            jobs.put_nowait(pcm)
        except asyncio.QueueFull:
            print("[WS] Busy, drop utterance")

    worker_task = asyncio.create_task(worker())
    recv_task   = None

    try:
        while True:
            # Có frame đang chờ → 0.8 s không có frame mới thì chốt câu.
            # Giữ recv_task xuyên suốt các vòng (asyncio.wait không huỷ khi timeout)
            # nên không bao giờ mất frame.
            timeout = SILENCE_TIMEOUT_S if frames else None
            if recv_task is None:
                recv_task = asyncio.create_task(ws.receive())

            done, _ = await asyncio.wait({recv_task}, timeout=timeout)
            if not done:
                flush()
                continue

            msg, recv_task = recv_task.result(), None

            if msg["type"] == "websocket.disconnect":
                print("[WS] Disconnected")
                break

            data = msg.get("bytes")
            if not data or len(data) % 2 != 0:   # bỏ text frame / frame lẻ / rỗng
                continue

            frame = np.frombuffer(data, dtype=np.int16).copy()
            frames.append(frame)
            total_samples += len(frame)
            if total_samples >= max_samples:     # trần buffer
                flush()

    except Exception as e:
        print(f"[WS] Error: {e!r}")
    finally:
        if recv_task and not recv_task.done():
            recv_task.cancel()
        worker_task.cancel()
        music_service.unbind()
        print("[WS] Session ended")