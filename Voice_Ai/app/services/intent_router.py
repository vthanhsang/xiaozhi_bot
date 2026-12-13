"""intent_router.py — tầng LLM phân loại lệnh, chỉ dùng khi các luật regex không khớp.

LLM KHÔNG điều khiển gì trực tiếp. Nó chỉ chọn (intent, action) trong danh sách cho phép;
code kiểm tra rồi đổi thành một câu lệnh chuẩn và đưa cho handler sẵn có
(DoorVoiceSession / VehicleVoiceSession / music_service) xử lý như khi người dùng nói thẳng,
nên ack, timeout, kiểm tra "xe đang chạy"... đều giữ nguyên.

Module này không import gì từ app.* nên test độc lập được.
"""
import re
import unicodedata
from typing import Optional

MAX_COMMAND_WORDS = 15      # câu dài hơn là hội thoại, không phải lệnh


def _plain(s: str) -> str:
    s = s.lower().replace("đ", "d")
    s = "".join(c for c in unicodedata.normalize("NFD", s)
                if unicodedata.category(c) != "Mn")
    return re.sub(r"[^\w\s]", " ", s)


# Cổng rộng (trên chuỗi đã bỏ dấu): chỉ để quyết định có đáng gọi LLM phân loại hay không.
# Trượt cổng này thì câu đi thẳng xuống hội thoại, trúng nhầm chỉ tốn thêm một lượt gọi LLM.
_GATE = re.compile(
    r"\b(den|cua|nhac|nhoc|nhat|bai|am luong|tieng|loa|"
    r"light|lights|lamp|door|music|song|track|play|pause|skip|volume)\b"
)


def looks_like_command(text: str) -> bool:
    plain = _plain(text or "")
    n = len(plain.split())
    return 0 < n <= MAX_COMMAND_WORDS and bool(_GATE.search(plain))


# (intent, action) → câu lệnh chuẩn, đúng dạng mà luật regex của từng handler nhận ra.
CANON: dict[tuple[str, str], dict[str, str]] = {
    ("light", "on"):     {"vi": "bật đèn",             "en": "turn on the lights"},
    ("light", "off"):    {"vi": "tắt đèn",             "en": "turn off the lights"},
    ("light", "status"): {"vi": "đèn đang bật không",  "en": "are the lights on"},

    ("door", "open"):    {"vi": "mở cửa",              "en": "open the door"},
    ("door", "close"):   {"vi": "đóng cửa",            "en": "close the door"},
    ("door", "status"):  {"vi": "cửa đang mở không",   "en": "is the door open"},

    ("music", "play"):        {"vi": "phát nhạc",          "en": "play music"},
    ("music", "pause"):       {"vi": "dừng nhạc",          "en": "pause the music"},
    ("music", "next"):        {"vi": "bài tiếp theo",      "en": "next song"},
    ("music", "previous"):    {"vi": "bài trước",          "en": "previous song"},
    ("music", "replay"):      {"vi": "phát lại bài này",   "en": "play it again"},
    ("music", "volume_up"):   {"vi": "tăng âm lượng",      "en": "volume up"},
    ("music", "volume_down"): {"vi": "giảm âm lượng",      "en": "volume down"},
    ("music", "play_random"): {"vi": "mở bài hát gì đi",   "en": "play something"},
}


def _clean_query(q) -> Optional[str]:
    if not isinstance(q, str):
        return None
    q = re.sub(r"[^\w\s'&.-]", " ", q)
    q = re.sub(r"\s+", " ", q).strip()
    return q if 2 <= len(q) <= 60 else None


def to_command_text(data: Optional[dict], lang: str) -> Optional[tuple[str, str]]:
    """Kiểm tra kết quả phân loại của LLM.

    Trả về (domain, câu lệnh chuẩn) với domain ∈ {"light", "door", "music"},
    hoặc None nếu intent không hợp lệ / không phải lệnh. Intent "navigate" xử lý riêng.
    """
    if not isinstance(data, dict):
        return None
    vi = lang != "en"
    intent, action = data.get("intent"), data.get("action")

    if intent in ("light", "door"):
        c = CANON.get((intent, action))
        return (intent, c["vi" if vi else "en"]) if c else None

    if intent == "music":
        if action == "volume_set":
            try:
                v = int(data.get("value"))
            except (TypeError, ValueError):
                return None
            if not 0 <= v <= 100:
                return None
            return ("music", f"âm lượng {v}" if vi else f"volume {v}")
        if action == "play_track":
            q = _clean_query(data.get("query"))
            if not q:
                return None
            return ("music", f"phát bài {q}" if vi else f"play {q}")
        c = CANON.get(("music", action))
        return ("music", c["vi" if vi else "en"]) if c else None

    return None