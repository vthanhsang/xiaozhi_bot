"""Điều khiển đèn bằng giọng nói qua IVI → CAN (thay cho Firebase)."""
import asyncio
import re
import unicodedata

from app.core import config as cfg

ACK_TIMEOUT_S = 2.0


def _plain(s: str) -> str:
    s = s.lower().replace("đ", "d")
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")


# Chạy trên chuỗi đã bỏ dấu. STATUS kiểm tra trước vì "đèn có bật không"
# không được nhầm với lệnh bật.
_STATUS = [re.compile(p) for p in (
    r"\bden\s+(dang|co)\s+(bat|tat|sang)\b",
    r"\btrang thai den\b",
    r"\b(is|are)\s+the\s+lights?\s+(on|off)\b",
    r"\blights?\s+status\b",
)]
_ON = [re.compile(p) for p in (
    r"\b(bat|mo)\s+den\b",
    r"\bturn\s+on\s+the\s+lights?\b",
    r"\blights?\s+on\b",
)]
_OFF = [re.compile(p) for p in (
    r"\btat\s+den\b",
    r"\bturn\s+off\s+the\s+lights?\b",
    r"\blights?\s+off\b",
)]


def detect_light_action(text: str):
    p = _plain(text)
    if any(r.search(p) for r in _STATUS):
        return "status"
    if any(r.search(p) for r in _OFF):
        return "off"
    if any(r.search(p) for r in _ON):
        return "on"
    return None


class VehicleVoiceSession:
    """Một session / một kết nối WS."""

    def __init__(self):
        self.led = None          # None = chưa biết
        self.online = False      # CAN/ECU có đang online không
        self._seq = 0
        self._pending: dict[int, asyncio.Future] = {}

    # ── Từ client (Qt) gửi lên ──────────────────────────────────
    def on_client_msg(self, obj: dict) -> None:
        t = obj.get("type")
        if t == "vehicle_state":
            self.led = bool(obj.get("led"))
            self.online = bool(obj.get("online"))
        elif t == "vehicle_ack":
            fut = self._pending.get(obj.get("id"))
            if fut and not fut.done():
                fut.set_result(bool(obj.get("ok")))

    # ── Xử lý câu nói; trả về câu trả lời hoặc None nếu không phải lệnh đèn
    async def handle(self, text: str, lang: str, send_json) -> str | None:
        action = detect_light_action(text)
        if action is None:
            return None
        m = cfg.LIGHT_MESSAGES["en" if lang == "en" else "vi"]

        if action == "status":
            if not self.online or self.led is None:
                return m["unknown"]
            return m["status"].format(state=m["state_on"] if self.led else m["state_off"])

        self._seq += 1
        cid = self._seq
        fut = asyncio.get_running_loop().create_future()
        self._pending[cid] = fut
        try:
            await send_json({"type": "vehicle_cmd", "id": cid,
                             "device": cfg.LIGHT_DEVICE_NAME, "state": action})
            ok = await asyncio.wait_for(fut, ACK_TIMEOUT_S)
        except (asyncio.TimeoutError, Exception):
            ok = False
        finally:
            self._pending.pop(cid, None)

        if not ok:
            return m["fail"]
        self.led = (action == "on")
        return m[action]