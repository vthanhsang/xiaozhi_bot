"""
Embedding Service
- Dùng sentence-transformers chạy LOCAL (không cần API key)
- Model đa ngôn ngữ hỗ trợ tiếng Việt tốt
"""

from langchain_community.embeddings import HuggingFaceEmbeddings
from core.config import EMBEDDING_MODEL

_embedding_model = None


def get_embedding_function():
    """
    Trả về embedding function dùng chung (singleton).
    Lần đầu gọi sẽ download model (~120MB), các lần sau dùng cache.
    """
    global _embedding_model
    if _embedding_model is None:
        print(f"[Embedding] Đang load model: {EMBEDDING_MODEL}")
        _embedding_model = HuggingFaceEmbeddings(
            model_name=EMBEDDING_MODEL,
            model_kwargs={"device": "cpu"},
            encode_kwargs={"normalize_embeddings": True},
        )
        print("[Embedding] Load model xong!")
    return _embedding_model