# app/services/llm_service.py
"""
LLM Service — Gemini (chính, online) + Ollama (dự phòng, offline) + Bilingual + Conversation
Luồng:
  ask_llm(text, lang, history, topic)
    ├── light intent          → điều khiển đèn
    ├── lang=="en" + history  → Conversation EN
    └── còn lại               → Direct
  Mỗi nhánh: thử Gemini → lỗi thì Ollama (offline)
"""
import time
import requests
import pytz
from datetime import datetime

from google import genai
from google.genai import types
from langchain_community.vectorstores import Chroma
from langchain_huggingface import HuggingFaceEmbeddings

from app.core import config as cfg
from app.services.light_service import (
    turn_on, turn_off, get_status, reply_on, reply_off,
)
from app.services import music_service
# ── Singletons / state ────────────────────────────────────────────
_gemini_client    = None
_embedder         = None
_db               = None
_model_down_until: dict[str, float] = {} 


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


def _get_db() -> Chroma:
    global _embedder, _db
    if _db is None:
        print("[LLM] Load embedding model...")
        _embedder = HuggingFaceEmbeddings(
            model_name=cfg.EMBEDDING_MODEL,
            model_kwargs={"device": cfg.EMBEDDING_DEVICE},
            encode_kwargs={"normalize_embeddings": True},
        )
        print("[LLM] Load ChromaDB...")
        _db = Chroma(persist_directory=cfg.CHROMA_PATH, embedding_function=_embedder)
        print(f"[LLM] ChromaDB sẵn sàng — {_db._collection.count()} chunks")
    return _db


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
            "You are a smart AI assistant. Reply in English only.\n"
            "Keep it short, max 2 sentences, under 50 words.\n"
            "Always end with a complete sentence (. ! ?)\n"
            "Never cut a sentence mid-way."
        )
    return (
        "Bạn là trợ lý AI thông minh, trả lời bằng tiếng Việt.\n"
        "Trả lời ngắn gọn, tối đa 2 câu, dưới 80 từ.\n"
        "Luôn kết thúc bằng dấu câu hoàn chỉnh (. ! ?)\n"
        "Không được cắt ngang câu."
    )


def _system_rag(lang: str) -> str:
    if lang == "en":
        return (
            "You are an AI assistant that reads documents. Reply in English only.\n"
            "Only use information from <context> to answer.\n"
            "If not enough info, say: 'I could not find this in the document.'\n"
            "Be concise and clear. End with a complete sentence (. ! ?)"
        )
    return (
        "Bạn là trợ lý AI chuyên đọc tài liệu, trả lời bằng tiếng Việt.\n"
        "Chỉ dựa vào thông tin trong <context> để trả lời.\n"
        "Nếu không đủ thông tin hãy nói: 'Tôi không tìm thấy thông tin này trong tài liệu.'\n"
        "Trả lời ngắn gọn, rõ ràng. Kết thúc bằng dấu câu hoàn chỉnh (. ! ?)\n"
        "Không được cắt ngang câu."
    )


def _system_conversation_en(topic: str | None) -> str:
    topic_line = f"The conversation topic is: **{topic}**." if topic else ""
    return (
        "You are a friendly English conversation partner helping a Vietnamese learner practice speaking. "
        f"{topic_line}\n"
        "Rules:\n"
        "- Reply in English only, natural and encouraging.\n"
        "- Keep replies short: 1-3 sentences, max 60 words.\n"
        "- If the user makes a grammar or vocabulary mistake, gently correct it in parentheses.\n"
        "  Example: (You could say: 'I go to work by motorbike')\n"
        "- Always end with a follow-up question to keep the conversation going.\n"
        "- Never switch to Vietnamese, even if the user writes in Vietnamese.\n"
        "- Always end with a complete sentence (. ! ?)"
    )


# ── RAG ───────────────────────────────────────────────────────────
def _retrieve_context(question: str) -> str | None:
    try:
        db       = _get_db()
        results  = db.similarity_search_with_relevance_scores(question, k=cfg.RAG_TOP_K)
        relevant = [(d, s) for d, s in results if s >= cfg.RAG_SIMILARITY_THRESHOLD]

        if not relevant:
            best = results[0][1] if results else 0
            print(f"[RAG] Không có context liên quan "
                  f"(best={best:.3f} < {cfg.RAG_SIMILARITY_THRESHOLD})")
            return None

        print(f"[RAG] Tìm thấy {len(relevant)} đoạn liên quan:")
        parts = []
        for i, (doc, score) in enumerate(relevant, 1):
            src  = doc.metadata.get("source", "unknown")
            page = doc.metadata.get("page", "?")
            print(f"  [{i}] score={score:.3f} | {src} | trang {page}")
            parts.append(f"[Đoạn {i} | {src} | trang {page}]\n{doc.page_content}")
        return "\n\n".join(parts)

    except Exception as e:
        print(f"[RAG] Lỗi ChromaDB: {e}")
        return None


# ════════════════════════════════════════════════════════════════════
# GEMINI (online) — lỗi thì RAISE để tầng trên chuyển sang Ollama
# ════════════════════════════════════════════════════════════════════
def _gemini_call(system_prompt: str, contents: str, model: str,
                 use_search: bool = False, max_tokens: int = 150) -> str:
    client      = _get_gemini_client()
    extra_tools = [types.Tool(google_search=types.GoogleSearch())] if use_search else None
    resp = client.models.generate_content(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=extra_tools,
            temperature=cfg.GEMINI_TEMPERATURE,
            max_output_tokens=max_tokens,
            thinking_config=types.ThinkingConfig(thinking_budget=0),  # bỏ nếu model báo lỗi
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


def _gemini_rag(text: str, context: str, lang: str = "vi", *, model: str) -> str:
    contents = f"<context>\n{context}\n</context>\n\nQuestion: {text}"
    return _gemini_call(_system_rag(lang), contents, model,
                        use_search=False, max_tokens=cfg.GEMINI_MAX_TOKENS_RAG)


def _gemini_conversation(system: str, history: list, new_text: str, *, model: str) -> str:
    conv = ""
    for msg in history:
        role = "User" if msg["role"] == "user" else "Assistant"
        conv += f"{role}: {msg['content']}\n"
    conv += f"User: {new_text}"
    return _gemini_call(system, conv, model, use_search=False,
                        max_tokens=cfg.GEMINI_MAX_TOKENS_CONV)


# ════════════════════════════════════════════════════════════════════
# OLLAMA (offline, dự phòng) — không time, không search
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
    try:
        result = _ollama_post(
            [{"role": "system", "content": _system_direct(lang)},
             {"role": "user",   "content": text}],
            cfg.OLLAMA_OPTIONS,
        )
        print(f"[Ollama] OK: '{result[:80]}'")
        return result
    except Exception as e:
        print(f"[Ollama] Error: {e!r}")
        return cfg.OLLAMA_ERROR[_lk(lang)]


def _ollama_conversation(system: str, history: list, new_text: str) -> str:
    messages = [{"role": "system", "content": system}, *history,
                {"role": "user", "content": new_text}]
    try:
        result = _ollama_post(messages, {**cfg.OLLAMA_OPTIONS, **cfg.OLLAMA_CONV_OPTIONS})
        print(f"[Ollama] Conv EN: '{result[:80]}'")
        return result
    except Exception as e:
        print(f"[Ollama] Conversation error: {e!r}")
        return cfg.OLLAMA_ERROR["en"]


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
def ask_llm(text: str, lang: str = "vi",
            history: list = None, topic: str = None) -> str:
    print(f"[LLM] ask_llm called | text='{text}' | lang={lang}")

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

    # ── Conversation EN mode ──────────────────────────────────────
    if lang == "en" and history is not None:
        print(f"[LLM] Conversation EN | topic={topic} | history={len(history)} msgs")
        system = _system_conversation_en(topic)

        if _gemini_available():
            result = _try_gemini(_gemini_conversation, system, history, text)
            if result:
                return result
            if not cfg.LLM_FALLBACK_OLLAMA:
                return cfg.OLLAMA_ERROR["en"]
        return _ollama_conversation(system, history, text)

    # ── Music (không cần LLM) ─────────────────────────────────────
    music_reply = music_service.try_handle(text, lang)
    if music_reply:
        return music_reply

    # ── Direct mode ───────────────────────────────────────────────
    if _gemini_available():
        print(f"[LLM] Direct Gemini | lang={lang}")
        result = _try_gemini(_gemini_direct, text, lang)
        if result:
            return result
        if not cfg.LLM_FALLBACK_OLLAMA:
            return cfg.OLLAMA_ERROR[_lk(lang)]

    # Tới đây là đang offline (Ollama): câu cần internet thì báo thẳng
    if _need_time(text) is False and _need_search(text):
        return cfg.OFFLINE_NEEDS_INTERNET[_lk(lang)]

    print(f"[LLM] Direct Ollama (offline) | lang={lang}")
    return _ollama_direct(text, lang)