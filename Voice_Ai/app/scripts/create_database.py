"""
Script tạo ChromaDB từ file PDF trong thư mục data/pdf/

Chạy:
    cd app
    python scripts/create_database.py

Mỗi lần chạy sẽ XÓA DB cũ và tạo lại từ đầu.
Dùng --append để thêm file mới mà không xóa DB cũ.
"""

import argparse
import os
import shutil
import sys

# Đảm bảo import từ thư mục app/
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from langchain_community.document_loaders import PyPDFDirectoryLoader
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain_community.vectorstores import Chroma

from core.config import CHROMA_PATH, DATA_PATH, CHUNK_SIZE, CHUNK_OVERLAP
from services.rag.embedding_service import get_embedding_function


# ─────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────

def load_documents():
    """Load tất cả PDF từ DATA_PATH."""
    print(f"[DB] Đang load PDF từ: {DATA_PATH}")
    if not os.path.exists(DATA_PATH):
        print(f"[DB] Thư mục '{DATA_PATH}' không tồn tại!")
        sys.exit(1)

    pdf_files = [f for f in os.listdir(DATA_PATH) if f.endswith(".pdf")]
    if not pdf_files:
        print(f"[DB] Không có file PDF nào trong '{DATA_PATH}'!")
        sys.exit(1)

    print(f"[DB] Tìm thấy {len(pdf_files)} file: {pdf_files}")
    loader = PyPDFDirectoryLoader(DATA_PATH)
    docs = loader.load()
    print(f"[DB] Loaded {len(docs)} trang từ {len(pdf_files)} file PDF")
    return docs


def split_documents(docs):
    """Chia tài liệu thành chunks."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
        length_function=len,
        separators=["\n\n", "\n", ".", " ", ""],
    )
    chunks = splitter.split_documents(docs)
    print(f"[DB] Chia thành {len(chunks)} chunks "
          f"(size={CHUNK_SIZE}, overlap={CHUNK_OVERLAP})")
    return chunks


def add_chunk_ids(chunks):
    """
    Tạo ID duy nhất cho mỗi chunk theo format:
        <tên_file>:<số_trang>:<thứ_tự_chunk_trong_trang>
    Dùng để tránh duplicate khi --append.
    """
    last_page_id = None
    current_index = 0

    for chunk in chunks:
        source = chunk.metadata.get("source", "unknown")
        page = chunk.metadata.get("page", 0)
        current_page_id = f"{source}:{page}"

        if current_page_id == last_page_id:
            current_index += 1
        else:
            current_index = 0
        last_page_id = current_page_id

        chunk.metadata["id"] = f"{current_page_id}:{current_index}"

    return chunks


def save_to_chroma(chunks, reset: bool):
    """Lưu chunks vào ChromaDB."""
    embedding_fn = get_embedding_function()

    if reset and os.path.exists(CHROMA_PATH):
        print(f"[DB] Xóa DB cũ tại: {CHROMA_PATH}")
        shutil.rmtree(CHROMA_PATH)

    if reset or not os.path.exists(CHROMA_PATH):
        # Tạo mới
        print(f"[DB] Đang tạo ChromaDB mới...")
        db = Chroma.from_documents(
            documents=chunks,
            embedding=embedding_fn,
            persist_directory=CHROMA_PATH,
        )
        print(f"[DB] Đã lưu {len(chunks)} chunks vào ChromaDB")
    else:
        # Append — chỉ thêm chunk chưa có
        print(f"[DB] Đang mở ChromaDB hiện có để thêm dữ liệu...")
        db = Chroma(persist_directory=CHROMA_PATH, embedding_function=embedding_fn)

        existing_ids = set(db._collection.get()["ids"])
        new_chunks = [c for c in chunks if c.metadata["id"] not in existing_ids]

        if not new_chunks:
            print("[DB] Không có chunk mới, bỏ qua.")
        else:
            print(f"[DB] Thêm {len(new_chunks)} chunk mới (bỏ qua {len(chunks) - len(new_chunks)} đã có)")
            db.add_documents(new_chunks, ids=[c.metadata["id"] for c in new_chunks])
            print(f"[DB] Đã thêm {len(new_chunks)} chunks")

    total = db._collection.count()
    print(f"[DB] Tổng số chunks trong DB: {total}")


# ─────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Tạo ChromaDB từ PDF")
    parser.add_argument(
        "--append",
        action="store_true",
        help="Thêm dữ liệu mới thay vì xóa DB cũ (mặc định: xóa và tạo lại)",
    )
    args = parser.parse_args()

    reset = not args.append
    if reset:
        print("=" * 50)
        print("Chế độ: TẠO MỚI (xóa DB cũ)")
        print("=" * 50)
    else:
        print("=" * 50)
        print("Chế độ: THÊM VÀO (giữ DB cũ)")
        print("=" * 50)

    docs = load_documents()
    chunks = split_documents(docs)
    chunks = add_chunk_ids(chunks)
    save_to_chroma(chunks, reset=reset)

    print("\nHoàn tất! ChromaDB đã sẵn sàng.")


if __name__ == "__main__":
    main()