"""
LLM Service — Gemini + Ollama + RAG + Bilingual (vi/en)
Luồng:
  ask_llm(text, lang)
    ├── có context trong ChromaDB  → RAG mode   → LLM (bám tài liệu)
    └── không có context           → Direct mode → LLM (thông thường)

Để đổi LLM: chỉnh LLM_BACKEND bên dưới
  LLM_BACKEND = "gemini"   ← dùng Gemini API
  LLM_BACKEND = "ollama"   ← dùng Ollama local
"""

import requests
from google import genai
from google.genai import types
from datetime import datetime
import pytz

from langchain_community.vectorstores import Chroma
from langchain_huggingface import HuggingFaceEmbeddings

# ════════════════════════════════════════════════════════════════════
#  ★ ĐỔI Ở ĐÂY ĐỂ SWITCH LLM ★
LLM_BACKEND = "ollama"   # "gemini" hoặc "ollama"
# ════════════════════════════════════════════════════════════════════

# ── Gemini config ─────────────────────────────────────────────────
GEMINI_API_KEY = "AIzaSyBU8kw4VfZDP0Ji4htfrUM2o3s6-FgDKTA"
GEMINI_MODEL   = "gemini-2.5-flash"

# ── Ollama config ─────────────────────────────────────────────────
OLLAMA_URL     = "http://localhost:11434/api/chat"
OLLAMA_MODEL   = "qwen2.5:1.5b"
OLLAMA_OPTIONS = {"temperature": 0.0, "num_predict": 80, "num_ctx": 512}
OLLAMA_TIMEOUT = 10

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


# ── Helpers ───────────────────────────────────────────────────────
def _get_vietnam_time() -> str:
    tz  = pytz.timezone("Asia/Ho_Chi_Minh")
    now = datetime.now(tz)
    return now.strftime("Hiện tại là %H:%M ngày %d/%m/%Y giờ Việt Nam")

def _need_time(text: str) -> bool:
    return any(k in text.lower() for k in ["mấy giờ", "bây giờ", "giờ", "what time", "current time"])

def _need_search(text: str) -> bool:
    keywords = [
        "thời tiết", "nhiệt độ", "mưa", "nắng", "giá vàng",
        "tỷ giá", "chứng khoán", "tin tức", "mới nhất", "hôm nay",
        "kết quả", "tỉ số", "bóng đá",
        "weather", "temperature", "news", "latest", "today",
        "stock", "exchange rate",
    ]
    return any(k in text.lower() for k in keywords)


# ── System prompts theo ngôn ngữ ──────────────────────────────────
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
                temperature=0.0,
                max_output_tokens=max_tokens,
            ),
        )
        result = resp.text.strip()
        print(f"[Gemini] OK: '{result[:80]}'")
        return result
    except Exception as e:
        print(f"[Gemini] Error: {e}")
        return "Xin lỗi, tôi không trả lời kịp lúc này." if True else "Sorry, I cannot respond right now."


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


# ════════════════════════════════════════════════════════════════════
# PUBLIC API — websocket chỉ gọi hàm này
# ════════════════════════════════════════════════════════════════════
def ask_llm(text: str, lang: str = "vi") -> str:
    """
    Điểm vào duy nhất. Tự động chọn RAG hoặc direct.
    lang: "vi" hoặc "en" — từ Whisper detect, quyết định ngôn ngữ trả lời
    Backend được chọn bởi LLM_BACKEND ở đầu file.
    """
    context = _retrieve_context(text)

    if LLM_BACKEND == "ollama":
        print(f"[LLM] Backend: Ollama | lang={lang}")
        result = _ollama_rag(text, context, lang) if context else _ollama_direct(text, lang)
    else:
        print(f"[LLM] Backend: Gemini | lang={lang}")
        result = _gemini_rag(text, context, lang) if context else _gemini_direct(text, lang)

    print(f"[LLM] Mode: {'RAG' if context else 'Direct'} | Reply: '{result[:80]}'")
    return result