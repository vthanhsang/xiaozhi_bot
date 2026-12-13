"""nav_intent.py — lệnh dẫn đường bằng giọng nói (regex + LLM fallback)."""
from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Optional


def _fold(text: str) -> str:
    """Lowercase + bỏ dấu, GIỮ NGUYÊN độ dài (1 ký tự → 1 ký tự) để cắt lại chuỗi gốc."""
    out = []
    for ch in unicodedata.normalize("NFC", text):
        if ch in "đĐ":
            out.append("d")
            continue
        out.append(unicodedata.normalize("NFD", ch)[0].lower()[:1])
    return "".join(out)


_NAV_VERBS = [
    # tiếng Việt
    "dan duong den", "dan duong toi", "dan duong ve", "dan duong",
    "huong dan den", "huong dan toi", "huong dan duong den", "huong dan duong toi",
    "chi duong den", "chi duong toi", "chi duong",
    "dieu huong den", "dieu huong toi", "dieu huong",
    "tim duong den", "tim duong toi", "tim duong",
    "dua toi den", "dua toi", "dua minh den", "dua minh",
    "muon di den", "muon di toi", "muon di ve", "muon di",
    "muon den", "muon toi", "muon ve",
    "di den", "di toi", "di ve", "di qua",
    # tiếng Anh (Whisper hay nghe lệnh tiếng Việt thành tiếng Anh)
    "direction to", "directions to", "route to", "navigate to", "navigate",
    "navigation to", "take me to", "get me to", "bring me to", "drive to",
    "head to", "go to", "i want to go to", "i wanna go to",
    "how to get to", "how do i get to",
]
_VERB = "|".join(sorted(map(re.escape, _NAV_VERBS), key=len, reverse=True))
_NAV_RE = re.compile(rf"(?<![a-z])(?:{_VERB})\s+(?P<dest>.+)$")
_START_DI = re.compile(r"^(?:toi |minh )?di\s+(?P<dest>.+)$")

_TAIL_WORD = re.compile(
    r"(?:[\s,.!?;]+|^)(?:nhe|nha|nhen|di|giup toi|giup minh|voi|duoc khong|nao|a|ah|please|for me)[\s,.!?;]*$"
)
_TAIL_PUNCT = re.compile(r"[\s,.!?;]+$")
_HEAD_PUNCT = re.compile(r"^[\s,.!?;]+")
_GENERIC_PREFIX = re.compile(r"^(?:truong\s+)?(?:dai hoc\s+|cao dang\s+)?", re.IGNORECASE)

_CONFIRM = re.compile(
    r"^(?:vang|da|uh|ok|okay|oke|duoc|dung|dung roi|chinh xac|xac nhan|dong y|bat dau|"
    r"di thoi|di nao|di di|chot|yes|yeah|yep|sure|start|confirm|go|lets go|let's go)\b"
)
_CANCEL = re.compile(r"^(?:huy|thoi|khong|ko|dung lai|bo qua|no|nope|cancel|stop)\b")
_STOP_NAV = re.compile(
    r"(?:dung|huy|ket thuc|tat|stop|cancel)\s+(?:viec\s+)?"
    r"(?:dan duong|dieu huong|chi duong|chuyen di|navigation)"
)

# Tên thông tục Photon không hiểu: (regex trên chuỗi đã bỏ dấu, [query...], tên hiển thị)
_ALIASES = [
    (
        re.compile(r"\bviet\s*-?\s*han[gm]?\b|\bvku\b"),
        [
            "Đại học Công nghệ Thông tin và Truyền thông Việt - Hàn",
            "Vietnam - Korea University of Information and Communication Technology",
            "VKU Đà Nẵng",
        ],
        "Đại học Việt Hàn (VKU)",
    ),
]

# ── LLM fallback: chỉ gọi khi câu có dấu hiệu hỏi địa điểm ──
_LLM_GATE = re.compile(
    r"o dau|gan day|gan nhat|quanh day|xung quanh|tim (?:cho|quan|tiem|tram|benh vien|nha hang|cay xang)|"
    r"duong (?:den|toi|di)|ban cho|quan an|quan cafe|quan ca phe|nha hang|benh vien|tram xang|cay xang|"
    r"atm|sieu thi|ca phe|cafe|nearest|nearby|closest|where(?:'s| is)|find (?:me )?(?:a|the)|how do i get"
)
_LLM_PROMPT = (
    "Bạn là bộ phân loại lệnh cho hệ thống dẫn đường trên xe. "
    "Chỉ trả về DUY NHẤT một JSON, không giải thích, không markdown.\n"
    "Nếu người dùng muốn đi tới / tìm đường tới / tìm một địa điểm hoặc loại địa điểm "
    "(quán ăn, trạm xăng, bệnh viện...):\n"
    '{"intent":"navigate","query":"<tên địa điểm hoặc loại địa điểm, ngắn gọn, bỏ từ thừa>",'
    '"nearest":<true nếu họ muốn chỗ gần nhất/gần đây, ngược lại false>}\n'
    'Ngược lại: {"intent":"other"}\n'
    "Câu của người dùng: "
)


def _extract_json(raw: str) -> Optional[dict]:
    m = re.search(r"\{.*?\}", raw or "", re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


_REPLY = {
    "vi": {"search": "Để mình tìm {name}.", "cancel": "Đã hủy."},
    "en": {"search": "Looking for {name}.", "cancel": "Cancelled."},
}


@dataclass
class NavResult:
    reply: str                                            # TTS đọc ("" = không đọc)
    messages: list[dict] = field(default_factory=list)    # JSON gửi xuống IVI


class NavVoiceSession:
    """Một instance cho mỗi kết nối WebSocket."""

    PENDING_TTL = 180.0     # người dùng cần thời gian chạm chọn trước khi nói xác nhận
    LLM_TIMEOUT = 5.0

    def __init__(self) -> None:
        self._pending_until = 0.0
        self.lang = "vi"

    @property
    def pending(self) -> bool:
        return time.monotonic() < self._pending_until

    def _arm(self) -> None:
        self._pending_until = time.monotonic() + self.PENDING_TTL

    def clear(self) -> None:
        self._pending_until = 0.0

    def _destination(self, dest: str, nearest: bool) -> NavResult:
        dest = unicodedata.normalize("NFC", dest).strip()
        folded = _fold(dest)
        name = dest[:1].upper() + dest[1:]
        queries: list[str] = []

        for pattern, alias_queries, display in _ALIASES:
            if pattern.search(folded):
                queries.extend(alias_queries)
                name = display
                break

        queries.append(dest)
        short = dest[_GENERIC_PREFIX.match(folded).end():].strip()
        if short and short.lower() != dest.lower():
            queries.append(short)

        seen, uniq = set(), []
        for q in queries:
            if q.lower() not in seen:
                seen.add(q.lower())
                uniq.append(q)

        self._arm()
        r = _REPLY["en" if self.lang == "en" else "vi"]
        return NavResult(
            r["search"].format(name=name),
            [{"type": "nav_destination", "name": name, "queries": uniq, "nearest": nearest}],
        )

    def handle(self, text: str, lang: str = "vi") -> Optional[NavResult]:
        text = unicodedata.normalize("NFC", (text or "").strip())
        if not text:
            return None

        self.lang = lang
        folded = _fold(text)
        r = _REPLY["en" if lang == "en" else "vi"]

        if _STOP_NAV.search(folded):
            self.clear()
            return NavResult(r["cancel"], [{"type": "nav_cancel"}])

        if self.pending and len(folded.split()) <= 7:
            if _CONFIRM.match(folded):
                # Không đọc ngay: IVI sẽ báo started / needpick rồi server mới đọc
                return NavResult("", [{"type": "nav_confirm"}])
            if _CANCEL.match(folded):
                self.clear()
                return NavResult(r["cancel"], [{"type": "nav_cancel"}])

        m = _NAV_RE.search(folded) or _START_DI.match(folded)
        if not m:
            return None

        start, end = m.start("dest"), m.end("dest")
        while True:
            seg = folded[start:end]
            if (h := _HEAD_PUNCT.match(seg)):
                start += h.end()
            elif (t := _TAIL_WORD.search(seg)) or (t := _TAIL_PUNCT.search(seg)):
                end = start + t.start()
            else:
                break

        dest = text[start:end].strip()
        if len(dest) < 2:
            return None
        return self._destination(dest, nearest=False)

    def should_try_llm(self, text: str) -> bool:
        return bool(_LLM_GATE.search(_fold(text or "")))

    async def handle_llm(self, text: str, lang: str, ask_fn: Callable) -> Optional[NavResult]:
        self.lang = lang
        try:
            raw = await asyncio.wait_for(
                asyncio.to_thread(ask_fn, _LLM_PROMPT + text, lang),
                timeout=self.LLM_TIMEOUT,
            )
        except Exception as e:
            print(f"[NAV] LLM fallback lỗi: {e!r}")
            return None

        data = _extract_json(raw if isinstance(raw, str) else str(raw or ""))
        print(f"[NAV] LLM → {data}")
        if not data or data.get("intent") != "navigate":
            return None

        query = str(data.get("query") or "").strip()
        if not (2 <= len(query) <= 80):
            return None
        return self._destination(query, nearest=bool(data.get("nearest")))

    def report_text(self, info: dict) -> Optional[str]:
        """IVI báo kết quả → câu TTS."""
        en = self.lang == "en"

        if info.get("started"):
            self.clear()
            return "Starting navigation." if en else "Bắt đầu dẫn đường."

        if info.get("needpick"):
            self._arm()
            return ("Please pick a place on the screen first." if en
                    else "Bạn chọn một địa điểm trên màn hình trước nhé.")

        if not info.get("found"):
            self.clear()
            return "I couldn't find that location." if en else "Không tìm thấy vị trí."

        self._arm()
        n = int(info.get("count") or 0)
        if en:
            return f"Found {n} result{'s' if n != 1 else ''}. Pick one on the screen, then say confirm."
        return f"Mình tìm được {n} kết quả. Bạn chọn một địa điểm trên màn hình rồi nói xác nhận nhé."