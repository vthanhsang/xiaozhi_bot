# app/services/llm_service.py
"""
LLM Service — Gemini (chính, online) + Ollama (dự phòng, offline) + Bilingual
Luồng:
  ask_llm(text, lang)
    ├── light intent  → điều khiển đèn
    ├── music         → phát nhạc
    └── còn lại       → Direct: thử Gemini → lỗi thì Ollama (offline)
"""
import time
import unicodedata
import requests
import pytz
from datetime import datetime

from google import genai
from google.genai import types

from app.core import config as cfg
from app.services.light_service import (
    turn_on, turn_off, get_status, reply_on, reply_off,
)
from app.services import music_service
# ── Singletons / state ────────────────────────────────────────────
_gemini_client    = None
_model_down_until: dict[str, float] = {}


ASSISTANT_NAME = getattr(cfg, "ASSISTANT_NAME", "Sory")


def _strip_accents(s: str) -> str:
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")


# So khớp trên chuỗi đã bỏ dấu + lowercase → Whisper sai dấu vẫn nhận được
_NAME_PATTERNS = (
    "ten gi", "ten la gi", "ten ban la", "ban ten", "ban la ai",
    "cho toi biet ten", "your name", "who are you", "what are you called",
    "what's your name", "whats your name", "introduce yourself",
)


def _is_name_question(text: str) -> bool:
    plain = _strip_accents(text.lower())
    return any(p in plain for p in _NAME_PATTERNS)


def _reply_name(lang: str) -> str:
    if lang == "en":
        return f"My name is {ASSISTANT_NAME}, your in-car AI assistant."
    return f"Mình là {ASSISTANT_NAME}, trợ lý AI trên xe của bạn."


def _lk(lang: str) -> str:
    return "en" if lang == "en" else "vi"


def _get_gemini_client():
    global _gemini_client
    if _gemini_client is None:
        if not cfg.GEMINI_API_KEY:
            raise RuntimeError("Thiếu GEMINI_API_KEY (đặt trong .env hoặc biến môi trường)")
        _gemini_client = genai.Client(
            api_key=cfg.GEMINI_API_KEY,
            http_options=types.HttpOptions(timeout=int(max(cfg.GEMINI_TIMEOUT_S, 10) * 1000)),  # ms
        )
    return _gemini_client

# ── Helpers ───────────────────────────────────────────────────────
def _detect_light_intent(text: str) -> str | None:
    t = text.lower()
    if any(k in t for k in cfg.LIGHT_ON_KEYWORDS):
        return "on"
    if any(k in t for k in cfg.LIGHT_OFF_KEYWORDS):
        return "off"
    if any(k in t for k in cfg.LIGHT_STATUS_KEYWORDS):
        return "status"
    return None


def _get_vietnam_time() -> str:
    now = datetime.now(pytz.timezone(cfg.TIMEZONE))
    return now.strftime("Hiện tại là %H:%M ngày %d/%m/%Y giờ Việt Nam")


def _need_time(text: str) -> bool:
    return any(k in text.lower() for k in cfg.TIME_KEYWORDS)


def _need_search(text: str) -> bool:
    return any(k in text.lower() for k in cfg.SEARCH_KEYWORDS)


# ── System prompts ────────────────────────────────────────────────
def _system_direct(lang: str) -> str:
    if lang == "en":
        return (
            f"You are {ASSISTANT_NAME}, a smart AI assistant. Your name is {ASSISTANT_NAME}. Reply in English only.\n"
            "Keep it short, max 2 sentences, under 50 words.\n"
            "Always end with a complete sentence (. ! ?)\n"
            "Never cut a sentence mid-way."
        )
    return (
        f"Bạn là {ASSISTANT_NAME}, trợ lý AI thông minh. Tên của bạn là {ASSISTANT_NAME}. Trả lời bằng tiếng Việt.\n"
        "Trả lời ngắn gọn, tối đa 2 câu, dưới 80 từ.\n"
        "Luôn kết thúc bằng dấu câu hoàn chỉnh (. ! ?)\n"
        "Không được cắt ngang câu."
    )

# ════════════════════════════════════════════════════════════════════
# GEMINI (online) — lỗi thì RAISE để tầng trên chuyển sang Ollama
# ════════════════════════════════════════════════════════════════════
def _gemini_call(system_prompt: str, contents: str, model: str,
                 use_search: bool = False, max_tokens: int = 150) -> str:
    client      = _get_gemini_client()
    extra_tools = [types.Tool(google_search=types.GoogleSearch())] if use_search else None

    # GEMINI_THINKING_BUDGET (config.py): None = không gửi thinking_config
    # (dùng khi model báo 400 INVALID_ARGUMENT), 0 = tắt thinking.
    budget   = getattr(cfg, "GEMINI_THINKING_BUDGET", None)
    thinking = types.ThinkingConfig(thinking_budget=budget) if budget is not None else None

    resp = client.models.generate_content(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=extra_tools,
            temperature=cfg.GEMINI_TEMPERATURE,
            max_output_tokens=max_tokens,
            thinking_config=thinking,
        ),
    )
    result = (resp.text or "").strip()
    if not result:
        raise RuntimeError("Gemini trả về rỗng")
    print(f"[Gemini:{model}] OK: '{result[:80]}'")
    return result


def _gemini_direct(text: str, lang: str = "vi", *, model: str) -> str:
    time_context = f"{_get_vietnam_time()}\n\n" if _need_time(text) else ""
    return _gemini_call(_system_direct(lang), f"{time_context}{text}", model,
                        use_search=_need_search(text),
                        max_tokens=cfg.GEMINI_MAX_TOKENS_DIRECT)

# ════════════════════════════════════════════════════════════════════
# OLLAMA (offline, dự phòng) — có time, không search
# ════════════════════════════════════════════════════════════════════
def _ollama_post(messages: list, options: dict) -> str:
    resp = requests.post(
        cfg.OLLAMA_URL,
        json={
            "model": cfg.OLLAMA_MODEL,
            "messages": messages,
            "stream": False,
            "options": options,
        },
        timeout=cfg.OLLAMA_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()["message"]["content"].strip()


def _ollama_direct(text: str, lang: str = "vi") -> str:
    # Chèn giờ để model không trả "[insert current time]"
    time_context = f"{_get_vietnam_time()}\n\n" if _need_time(text) else ""
    try:
        result = _ollama_post(
            [{"role": "system", "content": _system_direct(lang)},
             {"role": "user",   "content": f"{time_context}{text}"}],
            cfg.OLLAMA_OPTIONS,
        )
        print(f"[Ollama] OK: '{result[:80]}'")
        return result
    except Exception as e:
        print(f"[Ollama] Error: {e!r}")
        return cfg.OLLAMA_ERROR[_lk(lang)]


# ════════════════════════════════════════════════════════════════════
# ROUTER: Gemini → (lỗi) → Ollama
# ════════════════════════════════════════════════════════════════════
def _gemini_available() -> bool:
    return cfg.LLM_BACKEND == "gemini" and any(
        time.monotonic() >= _model_down_until.get(m, 0.0) for m in cfg.GEMINI_MODELS
    )


def _try_gemini(fn, *args):
    """Thử lần lượt từng model; lỗi thì khóa model đó rồi thử model kế. Hết model → None."""
    for model in cfg.GEMINI_MODELS:
        if time.monotonic() < _model_down_until.get(model, 0.0):
            continue
        try:
            return fn(*args, model=model)
        except Exception as e:
            _model_down_until[model] = time.monotonic() + cfg.GEMINI_COOLDOWN_S
            print(f"[LLM] {model} lỗi, khóa {cfg.GEMINI_COOLDOWN_S}s: {e!r}")
    return None


# ════════════════════════════════════════════════════════════════════
# PUBLIC API
# ════════════════════════════════════════════════════════════════════
def ask_llm(text: str, lang: str = "vi", history=None, topic=None) -> str:
    # history/topic giữ lại chỉ để tương thích với nơi gọi cũ (nav_intent...), không còn dùng.
    lang = _lk(lang)
    print(f"[LLM] ask_llm | text='{text}' | lang={lang}")

    # ── Hỏi tên bot (trả lời cố định, không phụ thuộc LLM) ────────
    if _is_name_question(text):
        return _reply_name(lang)

    # ── Light control (không cần LLM) ─────────────────────────────
    light = _detect_light_intent(text)
    print(f"[LLM] light_intent={light}")

    if light == "on":
        turn_on()
        return reply_on(lang)
    if light == "off":
        turn_off()
        return reply_off(lang)
    if light == "status":
        return get_status(lang)

    # ── Music (không cần LLM) ─────────────────────────────────────
    music_reply = music_service.try_handle(text, lang)
    if music_reply is not None:          # "" = đã thực thi im lặng (không đọc TTS)
        return music_reply

    # Đang phát nhạc mà câu không phải lệnh → nhiều khả năng là lời bài hát lọt vào mic
    if cfg.MUSIC_ONLY_WHILE_PLAYING and music_service.is_playing():
        print(f"[LLM] Đang phát nhạc, bỏ qua câu không phải lệnh: '{text}'")
        return ""

    # ── Direct: Gemini → Ollama ───────────────────────────────────
    if _gemini_available():
        print(f"[LLM] Direct Gemini | lang={lang}")
        result = _try_gemini(_gemini_direct, text, lang)
        if result:
            return result
        if not cfg.LLM_FALLBACK_OLLAMA:
            return cfg.OLLAMA_ERROR[lang]

    # Tới đây là đang offline (Ollama): câu cần internet thì báo thẳng
    if _need_time(text) is False and _need_search(text):
        return cfg.OFFLINE_NEEDS_INTERNET[lang]

    print(f"[LLM] Direct Ollama (offline) | lang={lang}")
    return _ollama_direct(text, lang)