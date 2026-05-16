"""
LLM Service — Gemini + RAG
Luồng:
  ask_llm(text)
    ├── có context trong ChromaDB  → ask_with_rag()  → Gemini (bám tài liệu)
    └── không có context           → ask_direct()    → Gemini (thông thường)
"""

from google import genai
from google.genai import types
from datetime import datetime
import pytz

# ── ChromaDB / RAG ────────────────────────────────────────────────
from langchain_community.vectorstores import Chroma
from langchain_community.embeddings import HuggingFaceEmbeddings

# ── Config ────────────────────────────────────────────────────────
GEMINI_API_KEY     = "AIzaSyBU8kw4VfZDP0Ji4htfrUM2o3s6-FgDKTA"
CHROMA_PATH        = "data/chroma"
EMBEDDING_MODEL    = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
TOP_K              = 5
SIMILARITY_THRESHOLD = 0.4   # < threshold → không dùng RAG

# ── Gemini client ─────────────────────────────────────────────────
client = genai.Client(api_key=GEMINI_API_KEY)

# ── Singleton: embedding model + ChromaDB ────────────────────────
_embedder = None
_db       = None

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
    return any(k in text.lower() for k in ["mấy giờ", "bây giờ", "giờ"])

def _need_search(text: str) -> bool:
    keywords = [
        "thời tiết", "nhiệt độ", "mưa", "nắng", "giá vàng",
        "tỷ giá", "chứng khoán", "tin tức", "mới nhất", "hôm nay",
        "kết quả", "tỉ số", "bóng đá",
    ]
    return any(k in text.lower() for k in keywords)


# ── RAG: tìm context từ ChromaDB ─────────────────────────────────
def _retrieve_context(question: str) -> str | None:
    """Trả về context string nếu tìm được, None nếu không."""
    try:
        db      = _get_db()
        results = db.similarity_search_with_relevance_scores(question, k=TOP_K)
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


# ── Gemini call chính ─────────────────────────────────────────────
def _call_gemini(contents: str, system_prompt: str,
                 use_search: bool = False, max_tokens: int = 150) -> str:
    extra_tools = [types.Tool(google_search=types.GoogleSearch())] if use_search else None
    try:
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                tools=extra_tools,
                temperature=0.0,
                max_output_tokens=max_tokens,
            ),
        )
        return resp.text.strip()
    except Exception as e:
        print(f"[Gemini] Error: {e}")
        return "Xin lỗi, tôi không trả lời kịp lúc này."


# ── Public API — websocket chỉ gọi hàm này ───────────────────────
def ask_llm(text: str) -> str:
    """
    Điểm vào duy nhất. Tự động chọn RAG hoặc direct.
    """
    # 1. Thử tìm context trong tài liệu PDF
    context = _retrieve_context(text)

    if context:
        # ── RAG mode ──────────────────────────────────────────────
        print("[LLM] Dùng RAG mode")
        system_prompt = (
            "Bạn là trợ lý AI chuyên đọc tài liệu, trả lời bằng tiếng Việt.\n"
            "Chỉ dựa vào thông tin trong <context> để trả lời.\n"
            "Nếu không đủ thông tin hãy nói: 'Tôi không tìm thấy thông tin này trong tài liệu.'\n"
            "Trả lời ngắn gọn, rõ ràng. Kết thúc bằng dấu câu hoàn chỉnh (. ! ?)\n"
            "Không được cắt ngang câu."
        )
        contents = f"<context>\n{context}\n</context>\n\nCâu hỏi: {text}"
        result   = _call_gemini(contents, system_prompt, use_search=False, max_tokens=300)

    else:
        # ── Direct mode ───────────────────────────────────────────
        print("[LLM] Dùng Direct mode")
        time_context  = f"{_get_vietnam_time()}\n\n" if _need_time(text) else ""
        system_prompt = (
            "Bạn là trợ lý AI thông minh, trả lời bằng tiếng Việt.\n"
            "Trả lời ngắn gọn, tối đa 2 câu, dưới 150 từ.\n"
            "Luôn kết thúc bằng dấu câu hoàn chỉnh (. ! ?)\n"
            "Không được cắt ngang câu."
        )
        contents = f"{time_context}{text}"
        result   = _call_gemini(contents, system_prompt,
                                use_search=_need_search(text), max_tokens=150)

    print(f"[LLM] Reply: '{result[:80]}'")
    return result