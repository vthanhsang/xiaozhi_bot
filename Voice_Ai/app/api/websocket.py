import asyncio
import json
import threading
import time
from collections import deque

import numpy as np
from fastapi import APIRouter, WebSocket
from app.services.nav_intent import NavVoiceSession
from app.services.vehicle_intent import VehicleVoiceSession
from app.services.door_intent import DoorVoiceSession
from app.services import music_service
from app.services.whisper_service import transcribe
from app.services.llm_service import ask_llm, classify_intent
from app.services.intent_router import looks_like_command, to_command_text
from app.services.tts_service import text_to_speech_stream
from app.services.alert_text import alert_text
router = APIRouter()

SAMPLE_RATE       = 16000
BYTES_PER_SAMPLE  = 2
SILENCE_TIMEOUT_S = 0.8         # dự phòng: không có frame nào đến trong 0.8s thì chốt câu
MIN_AUDIO_S       = 0.3
MAX_UTTERANCE_S   = 20
VAD_RMS_THRESHOLD = 0.002       # RMS cả câu: dưới ngưỡng này bỏ qua
AUDIO_CHUNK_SIZE  = 4096
CHUNK_DURATION_MS = (AUDIO_CHUNK_SIZE / BYTES_PER_SAMPLE / SAMPLE_RATE) * 1000
MAX_PENDING_JOBS  = 4
INTENT_TIMEOUT_S  = 4.0         # LLM phân loại quá lâu thì bỏ, đi tiếp xuống hội thoại
TARGET_LEVEL = 0.9    # đỉnh mục tiêu
MAX_GAIN     = 15.0   # trần ~23 dB, tránh phóng đại nhiễu của câu gần như im lặng

# ── VAD theo năng lượng từng frame (chốt câu dù client gửi liên tục) ──
FRAME_SPEECH_RMS = 0.01   # frame có RMS >= ngưỡng này là có tiếng nói; chỉnh theo độ ồn của mic
END_SILENCE_S    = 0.8    # im lặng liên tục bấy lâu sau khi nói → chốt câu
PREROLL_FRAMES   = 3      # giữ vài frame trước lúc bắt đầu nói để không mất âm đầu

# Whisper hay "nghe" ra các từ này từ tiếng ồn/im lặng
HALLUCINATIONS = {
    "you", "thank you", "thanks", "bye", "thanks for watching",
    "thank you for watching", "okay", "ok", "yeah", "uh", "um", "hmm",
}


# Dùng threading.Lock vì transcribe chạy trong thread (không phụ thuộc event loop).
_stt_lock = threading.Lock()

def _transcribe_locked(audio_float, force):
    with _stt_lock:
        return transcribe(audio_float, force)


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
    t0, first = time.perf_counter(), True
    async for pcm in text_to_speech_stream(text, lang):
        if first:
            print(f"[WS] TTS first audio sau {time.perf_counter() - t0:.2f}s")
            first = False
        await _stream_pcm(ws, lock, pcm)


async def _emit_nav(ws, lock, nav_result, lang: str) -> bool:
    if not nav_result:
        return False
    print(f"[WS] → nav: {nav_result.messages}")
    for m in nav_result.messages:
        await _send_json(ws, lock, m)
    if nav_result.reply:
        await _speak(ws, lock, nav_result.reply, lang)
    return True


async def _try_music(ws, lock, text: str, lang: str) -> bool:
    """Lệnh nhạc bằng luật. Trả '' = đã thực thi im lặng (không đọc TTS)."""
    reply = await asyncio.to_thread(music_service.try_handle, text, lang)
    if reply is None:
        return False
    print(f"[WS] → music: '{reply}'")
    if reply:
        await _speak(ws, lock, reply, lang)
    return True


async def _route_by_llm(ws, lock, text: str, lang: str, session: dict) -> bool:
    """Tầng 2: luật không khớp → để Gemini phân loại. True nếu câu đã được xử lý như một lệnh."""
    nav = session["nav"]

    # Đang phát nhạc: mic hay thu lời bài hát, không gọi LLM phân loại (luật regex vẫn chạy ở tầng 1)
    if music_service.is_playing():
        return False
    if not (looks_like_command(text) or nav.should_try_llm(text)):
        return False

    t0 = time.perf_counter()
    try:
        data = await asyncio.wait_for(
            asyncio.to_thread(classify_intent, text), timeout=INTENT_TIMEOUT_S)
    except Exception as e:
        print(f"[WS] Intent LLM lỗi/timeout: {e!r}")
        return False
    print(f"[WS] Intent LLM {time.perf_counter() - t0:.2f}s → {data}")
    if not data:
        return False

    send = lambda p: _send_json(ws, lock, p)

    if data.get("intent") == "navigate":
        # nav.handle_llm tự kiểm tra query; đưa nó kết quả đã phân loại thay vì gọi LLM lần nữa
        result = await nav.handle_llm(
            text, lang, lambda _prompt, _lang: json.dumps(data, ensure_ascii=False))
        return await _emit_nav(ws, lock, result, lang)

    cmd = to_command_text(data, lang)
    if not cmd:
        return False
    domain, canon = cmd
    print(f"[WS] Intent LLM → {domain}: '{canon}'")

    if domain == "music":
        reply = await asyncio.to_thread(music_service.try_handle, canon, lang)
        if reply is None:
            return False
    else:
        handler = session["vehicle"] if domain == "light" else session["door"]
        reply = await handler.handle(canon, lang, send)
        if not reply:
            return False

    if reply:
        await _speak(ws, lock, reply, lang)
    return True


async def _process_utterance(ws, lock, pcm_int16, session: dict) -> None:
    """Không tự gửi end marker — _process_utterance_safe gửi đúng 1 lần."""
    duration_s = len(pcm_int16) / SAMPLE_RATE
    rms        = _rms(pcm_int16)
    print(f"[WS] Utterance: {duration_s:.2f}s RMS={rms:.4f}")

    if duration_s < MIN_AUDIO_S or rms < VAD_RMS_THRESHOLD:
        print("[WS] Skip (too short/silent)")
        return

    # ── STT ──────────────────────────────────────────────────────
    audio_float = _to_float(pcm_int16)
    t0 = time.perf_counter()
    text, lang = await asyncio.to_thread(_transcribe_locked, audio_float, False)
    print(f"[WS] STT {time.perf_counter() - t0:.2f}s: '{text}' | lang={lang}")

    # ── STT debug ─────────────────────────────────────────────────
    # audio_float = _normalize(_to_float(pcm_int16))
    # dbg = _debug_save(pcm_int16, audio_float)
    # t0 = time.perf_counter()
    # text, lang = await asyncio.to_thread(_transcribe_locked, audio_float, False)
    # print(f"[WS] STT {time.perf_counter() - t0:.2f}s: '{text}' | lang={lang}")
    # _debug_log(dbg, text, lang)

    if not text or not text.strip():
        return

    # Whisper nghe nhầm tiếng ồn/im lặng thành "You", "Thank you"... → bỏ
    if text.strip(" .!?,…").lower() in HALLUCINATIONS:
        print(f"[WS] Skip hallucination: '{text}'")
        return

    # Nghe tiếng nào thì trả lời tiếng đó (en → English, còn lại → Việt)
    reply_lang = "en" if lang == "en" else "vi"

    # Cho UI hiện câu người dùng nói
    try:
        await _send_json(ws, lock, {"type": "stt_text", "data": text.strip()})
    except Exception:
        pass

    # ── Tầng 1: luật regex (offline, nhanh) ──────────────────────
    send = lambda p: _send_json(ws, lock, p)

    if await _emit_nav(ws, lock, session["nav"].handle(text, lang=reply_lang), reply_lang):
        return

    # Cửa / đèn: server → IVI (door_cmd / vehicle_cmd) → CAN; có ack mới báo đã làm
    for key in ("door", "vehicle"):
        v_reply = await session[key].handle(text, reply_lang, send)
        if v_reply:
            print(f"[WS] → {key}: {v_reply}")
            await _speak(ws, lock, v_reply, reply_lang)
            return

    if await _try_music(ws, lock, text, reply_lang):
        return

    # ── Tầng 2: LLM phân loại (online, chỉ khi câu có vẻ là lệnh) ──
    if await _route_by_llm(ws, lock, text, reply_lang, session):
        return

    # ── Tầng 3: hội thoại ────────────────────────────────────────
    t1 = time.perf_counter()
    reply = await asyncio.to_thread(ask_llm, text, reply_lang)
    print(f"[WS] LLM {time.perf_counter() - t1:.2f}s")

    if not reply or not reply.strip():
        print("[WS] Empty reply from LLM")
        return

    print(f"[WS] Reply ({reply_lang}): '{reply}'")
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
    nav     = NavVoiceSession()
    vehicle = VehicleVoiceSession()
    door    = DoorVoiceSession()
    music_service.bind(ws, asyncio.get_running_loop())

    lock    = asyncio.Lock()
    session = {"nav": nav, "vehicle": vehicle, "door": door}
    print("[WS] Client connected")

    jobs: asyncio.Queue = asyncio.Queue(maxsize=MAX_PENDING_JOBS)
    frames: list = []
    total_samples   = 0
    max_samples     = MAX_UTTERANCE_S * SAMPLE_RATE
    speech_started  = False
    silence_samples = 0
    preroll: deque  = deque(maxlen=PREROLL_FRAMES)

    async def worker():
        # Xử lý tuần tự từng câu, vòng nhận không bị chặn
        # (cũng là lý do vehicle ack vẫn nhận được trong lúc worker đang chờ)
        while True:
            job = await jobs.get()
            if isinstance(job, tuple):                  # ("speak", text, lang)
                _, text, speak_lang = job
                try:
                    await _speak(ws, lock, text, speak_lang)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    print(f"[WS] Speak error: {e!r}")
                await _send_end(ws, lock)               # mỗi lượt đọc = đúng 1 end marker
            else:
                await _process_utterance_safe(ws, lock, job, session)

    def on_client_json(raw: str):
        try:
            obj = json.loads(raw)
        except ValueError:
            return
        t = obj.get("type")

        # IVI báo trạng thái đèn/CAN và ack của lệnh điều khiển
        if t in ("vehicle_state", "vehicle_ack"):
            vehicle.on_client_msg(obj)
            return

        if t in ("door_state", "door_ack"):
            door.on_client_msg(obj)
            return

        if t == "vehicle_alert":
            lang = "en" if str(obj.get("lang", "")).lower().startswith("en") else "vi"
            text = alert_text(obj, lang)
            if text:
                try:
                    jobs.put_nowait(("speak", text, lang))
                except asyncio.QueueFull:
                    print("[WS] Busy, drop vehicle alert")
            return
        if t == "nav_report":
            text = nav.report_text(obj)
            if text:
                try:
                    jobs.put_nowait(("speak", text, nav.lang))
                except asyncio.QueueFull:
                    print("[WS] Busy, drop nav report")

    def flush():
        nonlocal frames, total_samples, speech_started, silence_samples
        speech_started, silence_samples = False, 0
        preroll.clear()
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
            # Có frame đang chờ → 0.8 s không có frame mới thì chốt câu (dự phòng).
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

            text_msg = msg.get("text")
            if text_msg:
                on_client_json(text_msg)
                continue

            data = msg.get("bytes")
            if not data or len(data) % 2 != 0:   # bỏ text frame / frame lẻ / rỗng
                continue

            frame  = np.frombuffer(data, dtype=np.int16).copy()
            voiced = _rms(frame) >= FRAME_SPEECH_RMS

            # Chưa bắt đầu nói: chỉ giữ vài frame đệm, chưa gom vào câu
            if not speech_started:
                if not voiced:
                    preroll.append(frame)
                    continue
                speech_started = True
                frames.extend(preroll)
                preroll.clear()
                total_samples = sum(len(f) for f in frames)

            frames.append(frame)
            total_samples += len(frame)

            # Đang nói: im lặng đủ lâu thì chốt câu ngay, không chờ client ngừng gửi
            if voiced:
                silence_samples = 0
            else:
                silence_samples += len(frame)
                if silence_samples >= END_SILENCE_S * SAMPLE_RATE:
                    flush()
                    continue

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