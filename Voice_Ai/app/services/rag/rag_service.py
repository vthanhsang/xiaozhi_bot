"""
RAG Service
- Query ChromaDB để tìm đoạn văn liên quan
- Gộp context rồi hỏi Gemini
"""

from langchain_community.vectorstores import Chroma

from core.config import CHROMA_PATH, TOP_K_RESULTS, SIMILARITY_THRESHOLD
from services.rag.embedding_service import get_embedding_function
from app.services.llm_service import ask_llm, ask_llm_with_context


# ─────────────────────────────────────────────
# Load ChromaDB (singleton)
# ─────────────────────────────────────────────

_db = None


def get_db() -> Chroma:
    global _db
    if _db is None:
        print(f"[RAG] Đang load ChromaDB từ: {CHROMA_PATH}")
        _db = Chroma(
            persist_directory=CHROMA_PATH,
            embedding_function=get_embedding_function(),
        )
        count = _db._collection.count()
        print(f"[RAG] ChromaDB sẵn sàng — {count} đoạn văn bản trong DB")
    return _db


# ─────────────────────────────────────────────
# Query
# ─────────────────────────────────────────────

def query_rag(question: str) -> str:
    """
    Luồng chính:
    1. Tìm các đoạn văn liên quan trong ChromaDB
    2. Nếu có → gộp context → hỏi Gemini (RAG mode)
    3. Nếu không có → hỏi Gemini thường
    """
    db = get_db()

    # Similarity search với score
    results = db.similarity_search_with_relevance_scores(question, k=TOP_K_RESULTS)

    # Lọc theo ngưỡng similarity
    relevant = [(doc, score) for doc, score in results if score >= SIMILARITY_THRESHOLD]

    if not relevant:
        print(f"[RAG] Không tìm thấy context liên quan (best score: "
              f"{results[0][1]:.3f} < {SIMILARITY_THRESHOLD}). Dùng LLM thường.")
        return ask_llm(question)

    # Log nguồn tài liệu
    print(f"[RAG] Tìm thấy {len(relevant)} đoạn liên quan:")
    for doc, score in relevant:
        src = doc.metadata.get("source", "unknown")
        page = doc.metadata.get("page", "?")
        print(f"  score={score:.3f} | {src} | trang {page}")

    # Gộp context
    context_parts = []
    for i, (doc, score) in enumerate(relevant, 1):
        src = doc.metadata.get("source", "unknown")
        page = doc.metadata.get("page", "?")
        context_parts.append(
            f"[Đoạn {i} | {src} | trang {page}]\n{doc.page_content}"
        )
    context = "\n\n".join(context_parts)

    return ask_llm_with_context(question, context)


def get_db_info() -> dict:
    """Trả về thông tin ChromaDB (dùng cho debug/health check)."""
    try:
        db = get_db()
        count = db._collection.count()
        return {"status": "ok", "chunks": count, "path": CHROMA_PATH}
    except Exception as e:
        return {"status": "error", "error": str(e)}