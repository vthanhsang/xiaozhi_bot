"""
LLM Service — Gemini + Ollama + RAG + Bilingual (vi/en) + Conversation mode
Luồng:
  ask_llm(text, lang, history, topic)
    ├── lang=="en" + history  → Conversation EN mode (giữ context)
    ├── có context ChromaDB   → RAG mode
    └── không có context      → Direct mode

LLM_BACKEND = "gemini" hoặc "ollama"
"""

import requests
from google import genai
from google.genai import types
from datetime import datetime
import pytz

from langchain_community.vectorstores import Chroma
from langchain_huggingface import HuggingFaceEmbeddings
from app.services.light_service import turn_on, turn_off, get_status

# ════════════════════════════════════════════════════════════════════
#  ★ ĐỔI Ở ĐÂY ĐỂ SWITCH LLM ★
# LLM_BACKEND = "gemini"   # "gemini" hoặc "ollama"
LLM_BACKEND = "ollama" 
# ════════════════════════════════════════════════════════════════════

# ── Gemini config ─────────────────────────────────────────────────
GEMINI_API_KEY = "AIzaSyBU8kw4VfZDP0Ji4htfrUM2o3s6-FgDKTA"
# GEMINI_MODEL   = "gemini-2.5-flash"
GEMINI_MODEL   = "gemini-3.1-flash-lite"
# GEMINI_MODEL   = "gemini-3.1-flash-lite"

# ── Ollama config ─────────────────────────────────────────────────
OLLAMA_URL     = "http://localhost:11434/api/chat"
OLLAMA_MODEL   = "qwen2.5:1.5b"
OLLAMA_OPTIONS = {"temperature": 0.7, "num_predict": 100, "num_ctx": 1024}
OLLAMA_TIMEOUT = 15

# ── RAG config ────────────────────────────────────────────────────
CHROMA_PATH          = "data/chroma"
EMBEDDING_MODEL      = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
TOP_K                = 5
SIMILARITY_THRESHOLD = 0.4

# ── Singletons ────────────────────────────────────────────────────
_gemini_client = None
_embedder      = None
_db            = None


def _get_gemini_client():
    global _gemini_client
    if _gemini_client is None:
        _gemini_client = genai.Client(api_key=GEMINI_API_KEY)
    return _gemini_client


def _get_db() -> Chroma:
    global _embedder, _db
    if _db is None:
        print("[LLM] Load embedding model...")
        _embedder = HuggingFaceEmbeddings(
            model_name=EMBEDDING_MODEL,
            model_kwargs={"device": "cpu"},
            encode_kwargs={"normalize_embeddings": True},
        )
        print("[LLM] Load ChromaDB...")
        _db = Chroma(persist_directory=CHROMA_PATH, embedding_function=_embedder)
        print(f"[LLM] ChromaDB sẵn sàng — {_db._collection.count()} chunks")
    return _db

def _detect_light_intent(text: str) -> str | None:
    t = text.lower()
    ON_KEYWORDS  = ["bật đèn", "mở đèn", "turn on the light", "bật điện", "sáng lên"]
    OFF_KEYWORDS = ["tắt đèn", "tắt điện", "turn off the light", "tối đi"]
    STATUS_KEYWORDS = ["đèn đang", "trạng thái đèn", "đèn có bật", "light status", "is the light"]
    if any(k in t for k in ON_KEYWORDS):
        return "on"
    if any(k in t for k in OFF_KEYWORDS):
        return "off"
    if any(k in t for k in STATUS_KEYWORDS):
        return "status"
    return None
# ── Helpers ───────────────────────────────────────────────────────
def _get_vietnam_time() -> str:
    tz  = pytz.timezone("Asia/Ho_Chi_Minh")
    now = datetime.now(tz)
    return now.strftime("Hiện tại là %H:%M ngày %d/%m/%Y giờ Việt Nam")

def _need_time(text: str) -> bool:
    return any(k in text.lower() for k in
               ["mấy giờ", "bây giờ", "giờ", "what time", "current time"])

def _need_search(text: str) -> bool:
    keywords = [
        "thời tiết", "nhiệt độ", "mưa", "nắng", "giá vàng",
        "tỷ giá", "chứng khoán", "tin tức", "mới nhất", "hôm nay",
        "kết quả", "tỉ số", "bóng đá",
        "weather", "temperature", "news", "latest", "today",
        "stock", "exchange rate",
    ]
    return any(k in text.lower() for k in keywords)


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
        f"You are a friendly English conversation partner helping a Vietnamese learner practice speaking. "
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


# ── RAG: tìm context từ ChromaDB ─────────────────────────────────
def _retrieve_context(question: str) -> str | None:
    try:
        db       = _get_db()
        results  = db.similarity_search_with_relevance_scores(question, k=TOP_K)
        relevant = [(doc, score) for doc, score in results if score >= SIMILARITY_THRESHOLD]

        if not relevant:
            best = results[0][1] if results else 0
            print(f"[RAG] Không có context liên quan (best={best:.3f} < {SIMILARITY_THRESHOLD})")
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
# GEMINI
# ════════════════════════════════════════════════════════════════════
def _gemini_call(system_prompt: str, contents: str,
                 use_search: bool = False, max_tokens: int = 150) -> str:
    client      = _get_gemini_client()
    extra_tools = [types.Tool(google_search=types.GoogleSearch())] if use_search else None
    try:
        resp = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                tools=extra_tools,
                temperature=0.7,
                max_output_tokens=max_tokens,
            ),
        )
        result = resp.text.strip()
        print(f"[Gemini] OK: '{result[:80]}'")
        return result
    except Exception as e:
        print(f"[Gemini] Error: {e}")
        return "Sorry, I cannot respond right now."


def _gemini_direct(text: str, lang: str = "vi") -> str:
    time_context = f"{_get_vietnam_time()}\n\n" if _need_time(text) else ""
    return _gemini_call(
        _system_direct(lang),
        f"{time_context}{text}",
        use_search=_need_search(text),
        max_tokens=150,
    )

def _gemini_rag(text: str, context: str, lang: str = "vi") -> str:
    contents = f"<context>\n{context}\n</context>\n\nQuestion: {text}"
    return _gemini_call(_system_rag(lang), contents, use_search=False, max_tokens=300)

def _gemini_conversation(system: str, history: list, new_text: str) -> str:
    """Build conversation string từ history rồi gọi Gemini."""
    conv = ""
    for msg in history:
        role = "User" if msg["role"] == "user" else "Assistant"
        conv += f"{role}: {msg['content']}\n"
    conv += f"User: {new_text}"
    return _gemini_call(system, conv, use_search=False, max_tokens=150)


# ════════════════════════════════════════════════════════════════════
# OLLAMA
# ════════════════════════════════════════════════════════════════════
def _ollama_call(system_prompt: str, user_content: str) -> str:
    try:
        resp = requests.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user",   "content": user_content},
                ],
                "stream": False,
                "options": OLLAMA_OPTIONS,
            },
            timeout=OLLAMA_TIMEOUT,
        )
        result = resp.json()["message"]["content"].strip()
        print(f"[Ollama] OK: '{result[:80]}'")
        return result
    except requests.exceptions.Timeout:
        print("[Ollama] Timeout!")
        return "Xin lỗi, tôi không trả lời kịp lúc này."
    except Exception as e:
        print(f"[Ollama] Error: {e}")
        return "Xin lỗi, tôi không trả lời kịp lúc này."

def _ollama_direct(text: str, lang: str = "vi") -> str:
    time_context = f"{_get_vietnam_time()}\n\n" if _need_time(text) else ""
    return _ollama_call(_system_direct(lang), f"{time_context}{text}")

def _ollama_rag(text: str, context: str, lang: str = "vi") -> str:
    user_content = f"<context>\n{context}\n</context>\n\nQuestion: {text}"
    return _ollama_call(_system_rag(lang), user_content)

def _ollama_conversation(system: str, history: list, new_text: str) -> str:
    """Gửi full history + message mới cho Ollama."""
    messages = [{"role": "system", "content": system}]
    messages += history
    messages.append({"role": "user", "content": new_text})
    try:
        resp = requests.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "messages": messages,
                "stream": False,
                "options": {**OLLAMA_OPTIONS, "num_predict": 100, "num_ctx": 2048},
            },
            timeout=OLLAMA_TIMEOUT,
        )
        result = resp.json()["message"]["content"].strip()
        print(f"[Ollama] Conv EN: '{result[:80]}'")
        return result
    except requests.exceptions.Timeout:
        print("[Ollama] Conversation timeout!")
        return "Sorry, I could not respond in time. Could you repeat that?"
    except Exception as e:
        print(f"[Ollama] Conversation error: {e}")
        return "Sorry, something went wrong. Please try again."


# ════════════════════════════════════════════════════════════════════
# PUBLIC API
# ════════════════════════════════════════════════════════════════════
def ask_llm(text: str, lang: str = "vi",
            history: list = None, topic: str = None) -> str:
    """
    Điểm vào duy nhất.

    Args:
        text:    Câu user nói (đã qua STT)
        lang:    "vi" hoặc "en" — từ Whisper detect
        history: List {"role": "user/assistant", "content": "..."}
                 Chỉ có giá trị khi conversation_en mode
        topic:   Chủ đề conversation (nếu có), VD: "giao thông"

    Returns:
        str: Câu trả lời của LLM
    """
    print(f"[LLM] ask_llm called | text='{text}' | lang={lang}")

    # ── Light control ─────────────────────────────────────────────
    light = _detect_light_intent(text)
    print(f"[LLM] light_intent={light}")

    if light == "on":
        turn_on()
        return "Đã bật đèn rồi nhé!" if lang != "en" else "Light is on!"

    if light == "off":
        turn_off()
        return "Đã tắt đèn rồi nhé!" if lang != "en" else "Light is off!"

    if light == "status":
        return get_status(lang)
    # ── Conversation EN mode ──────────────────────────────────────
    if lang == "en" and history is not None:
        print(f"[LLM] Conversation EN | topic={topic} | history={len(history)} msgs")
        system = _system_conversation_en(topic)

        if LLM_BACKEND == "ollama":
            return _ollama_conversation(system, history, text)
        else:
            return _gemini_conversation(system, history, text)

    # ── Normal /─────────────────────────────────────────
    if LLM_BACKEND == "ollama":
        print(f"[LLM] Direct Ollama | lang={lang}")
        return _ollama_direct(text, lang)
    else:
        print(f"[LLM] Direct Gemini | lang={lang}")
        return _gemini_direct(text, lang)