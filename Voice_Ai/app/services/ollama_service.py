import ollama
import requests
from bs4 import BeautifulSoup
from datetime import datetime
from ddgs import DDGS
import pytz


def get_vietnam_time():
    tz = pytz.timezone("Asia/Ho_Chi_Minh")
    now = datetime.now(tz)
    return now.strftime("Hiện tại là %H:%M ngày %d/%m/%Y giờ Việt Nam")


def need_time(text):
    return any(k in text.lower() for k in ["mấy giờ", "bây giờ", "hiện tại", "giờ nào"])


def need_search(text: str) -> bool:
    # Chặt hơn: chỉ search khi thực sự cần data realtime
    SEARCH_KEYWORDS = [
        "thời tiết", "nhiệt độ", "mưa", "nắng", "bão",   # weather
        "giá vàng", "giá", "tỷ giá", "chứng khoán",  # finance
        "tin tức", "mới nhất", "hôm nay",                   # news
        "kết quả", "tỉ số", "bóng đá",                    # sports
    ]
    t = text.lower()
    return any(k in t for k in SEARCH_KEYWORDS)




def fetch_page_content(url: str, max_chars=600) -> str:
    """Fetch nội dung thực của trang, ưu tiên thẻ article/main trước"""
    try:
        res = requests.get(url, timeout=5, headers={"User-Agent": "Mozilla/5.0"})
        res.encoding = res.apparent_encoding
        soup = BeautifulSoup(res.text, "html.parser")

        # Ưu tiên lấy nội dung chính
        for tag in ["article", "main", ".content", "#content"]:
            block = soup.select_one(tag)
            if block:
                text = block.get_text(separator=" ", strip=True)
                if len(text) > 100:
                    return text[:max_chars]

        # Fallback: lấy các đoạn <p>
        paragraphs = soup.find_all("p")
        text = " ".join(p.get_text() for p in paragraphs[:6])
        return text[:max_chars].strip()
    except Exception as e:
        print(f"[Fetch] {url} → {e}")
        return ""


def ddg_search(query: str) -> str:
    """Search bằng DuckDuckGo, fetch nội dung thực của top 3 kết quả"""
    search_query = query
    if any(k in query.lower() for k in ["thời tiết", "nhiệt độ", "mưa", "nắng"]):
        # Mặc định Đà Nẵng — sửa theo vị trí thực tế
        if not any(city in query.lower() for city in ["hà nội", "hcm", "đà nẵng", "huế"]):
            search_query = f"thời tiết Đà Nẵng hôm nay"

    print(f"[DDG] query: '{search_query}'")
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(query, region="vn-vi", max_results=3))

        print(f"[DDG] {len(results)} results for: {query}")

        snippets = []
        for r in results:
            url = r.get("href", "")
            title = r.get("title", "")
            body = r.get("body", "")  # DDG đã có snippet sẵn

            # Dùng snippet của DDG trước (nhanh hơn fetch)
            if body and len(body) > 50:
                snippets.append(f"{title}: {body[:300]}")
                print(f"[DDG] snippet from: {url}")
            else:
                # Nếu snippet ngắn → fetch trang thực
                content = fetch_page_content(url)
                if content:
                    snippets.append(f"{title}: {content}")
                    print(f"[DDG] fetched: {url}")

        return "\n---\n".join(snippets) if snippets else ""

    except Exception as e:
        print(f"[DDG] Error: {e}")
        return ""


def ask_llm(text: str) -> str:
    context_parts = []

    if need_time(text):
        context_parts.append(get_vietnam_time())

    if need_search(text):
        print("[Search triggered]")
        data = ddg_search(text)
        if data:
            context_parts.append(f"Kết quả tìm kiếm:\n{data}")
        else:
            context_parts.append("Không tìm được thông tin trên web lúc này.")

    system_prompt = "Trả lời NGẮN GỌN bằng tiếng Việt, tối đa 2-3 câu."

    if context_parts:
        user_content = (
            "Dữ liệu thực tế:\n"
            + "\n\n".join(context_parts)
            + f"\n\nCâu hỏi: {text}"
        )
    else:
        user_content = text

    print(f"[LLM Input preview]\n{user_content[:200]}\n")

    try:
        resp = requests.post(
            "http://localhost:11434/api/chat",
            json={
                "model": "qwen2.5:1.5b",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user",   "content": user_content},
                ],
                "stream": False,
                "options": {"temperature": 0.2, "num_predict": 80,"num_ctx": 512},
            },
            timeout=10,   # 10s hard timeout
        )
        resp.raise_for_status()
        result = resp.json()["message"]["content"].strip()
        print(f"[LLM] OK: '{result[:80]}'")
        return result

    except requests.Timeout:
        print("[LLM] Timeout sau 20s")
        return "Xin lỗi, tôi không trả lời kịp lúc này."
    except Exception as e:
        print(f"[LLM] Error: {e}")
        return ""