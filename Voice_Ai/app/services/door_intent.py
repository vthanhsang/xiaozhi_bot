import asyncio
import itertools
import re
import unicodedata
from typing import Awaitable, Callable, Optional

ACK_TIMEOUT_S = 3.0


def _plain(s: str) -> str:
    s = s.lower().replace("đ", "d")
    s = "".join(c for c in unicodedata.normalize("NFD", s)
                if unicodedata.category(c) != "Mn")
    return re.sub(r"[^\w\s]", " ", s)


# "cửa sổ / cửa hàng / cửa kính / cửa nhà" không phải cửa xe
_DOOR_VI = r"\bcua\b(?!\s+(so|hang|kinh|nha|khau))"

_OPEN = [re.compile(p) for p in (
    r"\bmo\b.{0,15}" + _DOOR_VI,
    r"\bopen\b.{0,15}\bdoor\b",
)]
_CLOSE = [re.compile(p) for p in (
    r"\b(dong|khep)\b.{0,15}" + _DOOR_VI,
    r"\b(close|shut)\b.{0,15}\bdoor\b",
)]
_QUERY = [re.compile(p) for p in (
    r"\b(trang thai|tinh trang)\s+cua\b(?!\s+(so|hang|kinh|nha))",
    r"\bcua\b(?!\s+(so|hang|kinh|nha)).{0,12}\b(dang|co)\b.{0,12}\b(mo|dong)\b",
    r"\bis the door (open|closed|shut)\b",
    r"\bdoor (status|state)\b",
)]

_REPLY = {
    "vi": {
        "opening":   "Đang mở cửa.",
        "closing":   "Đang đóng cửa.",
        "timeout":   "Không nhận được phản hồi từ xe, tôi chưa mở hoặc đóng được cửa.",
        "offline":   "Bộ điều khiển thân xe đang mất kết nối nên tôi không điều khiển được cửa.",
        "moving":    "Xe đang chạy nên tôi không mở cửa được.",
        "failed":    "Gửi lệnh điều khiển cửa không thành công.",
        "is_open":   "Cửa đang mở.",
        "is_closed": "Cửa đang đóng.",
        "unknown":   "Tôi chưa có thông tin trạng thái cửa.",
        "q_offline": "Bộ điều khiển thân xe đang mất kết nối.",
    },
    "en": {
        "opening":   "Opening the door.",
        "closing":   "Closing the door.",
        "timeout":   "No response from the vehicle, so I could not move the door.",
        "offline":   "The body controller is offline, so I can't control the door.",
        "moving":    "The vehicle is moving, so I can't open the door.",
        "failed":    "Sending the door command failed.",
        "is_open":   "The door is open.",
        "is_closed": "The door is closed.",
        "unknown":   "I don't have the door status yet.",
        "q_offline": "The body controller is offline.",
    },
}

SendFn = Callable[[dict], Awaitable[None]]


class DoorVoiceSession:
    """Một session / một kết nối WS."""

    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self.is_open: Optional[bool] = None   # None = chưa biết
        self.online: Optional[bool] = None

    # ── Từ client (Qt) gửi lên ──────────────────────────────────
    def on_client_msg(self, obj: dict) -> None:
        t = obj.get("type")
        if t == "door_state":
            self.is_open = bool(obj.get("open"))
            self.online = bool(obj.get("online"))
        elif t == "door_ack":
            if obj.get("ok") and "open" in obj:
                self.is_open = bool(obj["open"])
            fut = self._pending.get(obj.get("id"))
            if fut and not fut.done():
                fut.set_result(obj)

    # ── parsing ──────────────────────────────────────────────────
    @staticmethod
    def _parse(plain: str) -> Optional[str]:
        want_open = any(p.search(plain) for p in _OPEN)
        want_close = any(p.search(plain) for p in _CLOSE)
        if want_open == want_close:        # không khớp, hoặc câu mâu thuẫn
            return None
        return "open" if want_open else "close"

    def _status_reply(self, lang: str) -> str:
        r = _REPLY[lang]
        if self.online is False:
            return r["q_offline"]
        if self.is_open is None:
            return r["unknown"]
        return r["is_open"] if self.is_open else r["is_closed"]

    # ── Trả về câu nói, hoặc None nếu không phải lệnh cửa ───────
    async def handle(self, text: str, lang: str, send: SendFn) -> Optional[str]:
        lang = "en" if lang == "en" else "vi"
        r = _REPLY[lang]
        plain = _plain(text)

        if any(p.search(plain) for p in _QUERY):
            return self._status_reply(lang)

        action = self._parse(plain)
        if action is None:
            return None
        want_open = action == "open"

        cmd_id = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[cmd_id] = fut
        try:
            await send({"type": "door_cmd", "id": cmd_id, "open": want_open})
            ack = await asyncio.wait_for(fut, ACK_TIMEOUT_S)
        except asyncio.TimeoutError:
            return r["timeout"]
        except Exception as e:             # socket đóng khi đang gửi
            print(f"[DOOR] send error: {e!r}")
            return r["timeout"]
        finally:
            self._pending.pop(cmd_id, None)

        if ack.get("ok"):
            return r["opening"] if want_open else r["closing"]
        reason = ack.get("reason")
        if reason == "offline":
            return r["offline"]
        if reason == "moving":
            return r["moving"]
        return r["failed"]