"""Điều khiển nhạc bằng giọng nói: parse câu nói → lệnh → gửi xuống Qt, trả câu đọc lại."""
import asyncio
import random
import re
import threading
import unicodedata
from difflib import SequenceMatcher
from fastapi import APIRouter, Request

_ws = None
_loop = None
_lock = threading.Lock()
_state = {"tracks": [], "index": -1, "playing": False}

router = APIRouter()


# ── Kết nối / trạng thái ─────────────────────────────────────────
def bind(ws, loop) -> None:
    global _ws, _loop
    _ws, _loop = ws, loop


def unbind() -> None:
    global _ws, _loop
    _ws = _loop = None


def update_state(msg: dict) -> None:
    with _lock:
        _state["tracks"] = list(msg.get("tracks") or [])
        _state["index"] = int(msg.get("index", -1))
        _state["playing"] = bool(msg.get("playing", False))
    print(f"[Music] state: {len(_state['tracks'])} bài, index={_state['index']}, playing={_state['playing']}")


def _send(payload: dict) -> bool:
    if _ws is None or _loop is None:
        return False
    try:
        asyncio.run_coroutine_threadsafe(
            _ws.send_json({"type": "music_cmd", **payload}), _loop)
        return True
    except Exception as e:
        print(f"[Music] send lỗi: {e!r}")
        return False


# ── Chuẩn hóa text (bỏ dấu để chịu được lỗi nghe của Whisper) ────
def _norm(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower().replace("đ", "d"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_MUSIC = r"(?:bai hat|bai|nhac|nhoc|nhat|music|song|track)"
_RE = {
    "next":     re.compile(r"\b(bai (tiep|ke|sau)|chuyen bai|qua bai|sang bai|next|skip)\b"),
    "previous": re.compile(r"\b(bai truoc|quay lai bai|lui bai|previous|prev|go back|last song)\b"),
    "replay":   re.compile(r"\b(phat lai|choi lai|nghe lai|mo lai|replay|play (it |that |this )?again|lai tu dau)\b"),
    "pause":    re.compile(r"\b(dung (nhac|bai|phat|lai)|tam dung|ngung|tat nhac|pause|stop)\b"),
    "resume":   re.compile(r"\b(tiep tuc|phat tiep|resume|continue)\b"),
    "vol_up":   re.compile(r"\b((tang|to|lon) (am luong|tieng|len)|am luong (len|to)|louder|volume up|turn it up)\b"),
    "vol_down": re.compile(r"\b((giam|nho|be) (am luong|tieng|lai|di)|am luong (xuong|nho)|quieter|volume down|turn it down)\b"),
    "vol_set":  re.compile(r"\b(?:am luong|volume)\D{0,12}(\d{1,3})\b"),
    # Tiếng Việt cần có từ "nhạc/bài"; tiếng Anh "play X" thì không cần.
    "play":     re.compile(rf"\b(?:phat|mo|choi|bat|nghe|fly|play)\s+(?:cho (?:toi|minh|anh|em)\s+)?{_MUSIC}\b\s*(.*)$"),
    "play_en":  re.compile(r"\bplay\s+(?:me\s+)?(.+)$"),
}
_FILLER = {"di", "nhe", "nha", "nhi", "cho", "toi", "minh", "anh", "em", "duoc", "khong",
           "giup", "please", "for", "me", "a", "the", "one", "song", "cua", "by"}
_RANDOM = {"gi", "nao", "bat", "ky", "cu", "ngau", "nhien", "random", "any", "something", "do"}


def parse(text: str) -> dict | None:
    t = _norm(text)
    if not t or len(t.split()) > 12:        # câu dài là hội thoại, không phải lệnh
        return None

    for act in ("next", "previous", "replay", "pause", "resume"):
        if _RE[act].search(t):
            return {"action": "play" if act == "resume" else act}
    if _RE["vol_up"].search(t):
        return {"action": "volume", "delta": 0.1}
    if _RE["vol_down"].search(t):
        return {"action": "volume", "delta": -0.1}
    m = _RE["vol_set"].search(t)
    if m:
        return {"action": "volume", "value": max(0, min(100, int(m.group(1)))) / 100}

    m = _RE["play"].search(t) or _RE["play_en"].search(t)
    if m:
        tokens = [w for w in m.group(1).split() if w not in _FILLER]
        if not tokens:
            return {"action": "play"}                       # "phát nhạc"
        if all(w in _RANDOM for w in tokens):
            return {"action": "play_random"}                # "mở bài hát gì đi"
        return {"action": "play_track", "query": " ".join(tokens)}
    return None


# ── Khớp tên bài ─────────────────────────────────────────────────
def _find_track(query: str) -> int:
    q = _norm(query)
    if len(q) < 2:
        return -1
    qtok = set(q.split())
    best, best_i = 0.0, -1
    for i, tr in enumerate(_state["tracks"]):
        title, artist = _norm(tr.get("title", "")), _norm(tr.get("artist", ""))
        cover = len(qtok & set((title + " " + artist).split())) / len(qtok)
        score = max(
            SequenceMatcher(None, q, title).ratio(),
            SequenceMatcher(None, q, artist).ratio() if artist else 0.0,
            cover,
            1.0 if q in title else 0.0,
        )
        if score > best:
            best, best_i = score, i
    print(f"[Music] match '{query}' → index={best_i} score={best:.2f}")
    return best_i if best >= 0.6 else -1


# ── Câu trả lời (đọc qua TTS) ────────────────────────────────────
_R = {
    "vi": {
        "playing": "Đang phát bài {t}{by}.", "by": " của {a}", "play": "Đang phát nhạc.",
        "pause": "Đã dừng nhạc.", "next": "Chuyển sang bài {t}.", "prev": "Quay lại bài {t}.",
        "next0": "Đã chuyển bài tiếp theo.", "prev0": "Đã quay lại bài trước.",
        "replay": "Phát lại bài {t}.", "replay0": "Phát lại bài này.",
        "vol": "Đã chỉnh âm lượng.", "none": "Mình chưa thấy bài nào trong danh sách nhạc.",
        "nf": "Mình không tìm thấy bài {q} trong danh sách.", "err": "Mình chưa kết nối được với trình phát nhạc.",
    },
    "en": {
        "playing": "Playing {t}{by}.", "by": " by {a}", "play": "Playing music.",
        "pause": "Music paused.", "next": "Next song: {t}.", "prev": "Going back to {t}.",
        "next0": "Skipped to the next song.", "prev0": "Back to the previous song.",
        "replay": "Replaying {t}.", "replay0": "Replaying this song.",
        "vol": "Volume adjusted.", "none": "I don't see any songs in the playlist.",
        "nf": "I couldn't find {q} in the playlist.", "err": "I can't reach the music player.",
    },
}


def _name(i: int) -> tuple[str, str]:
    tr = _state["tracks"][i]
    return tr.get("title", ""), tr.get("artist", "")

SILENT_WHEN_PLAYING = True      # đang phát nhạc thì thực thi lệnh mà không đọc TTS


def is_playing() -> bool:
    return bool(_state["playing"])


def try_handle(text: str, lang: str = "vi") -> str | None:
    cmd = parse(text)
    if not cmd:
        return None
    r = _R["en" if lang == "en" else "vi"]
    act = cmd["action"]
    print(f"[Music] cmd={cmd}")

    with _lock:
        n, idx = len(_state["tracks"]), _state["index"]
        silent = bool(_state["playing"]) and SILENT_WHEN_PLAYING

        def done(msg: str) -> str:
            return "" if silent else msg

        def send(payload: dict) -> bool:
            return _send({**payload, "now": silent})   # now=True: Qt chạy ngay, không chờ TTS

        if act in ("play_track", "play_random"):
            if n == 0:
                return r["none"]
            if act == "play_track":
                i = _find_track(cmd["query"])
                if i < 0:
                    return r["nf"].format(q=cmd["query"])      # lỗi vẫn báo bằng giọng
            else:
                i = random.choice([k for k in range(n) if k != idx] or [0])
            if not send({"action": "play_track", "index": i}):
                return r["err"]
            _state["index"], _state["playing"] = i, True
            t, a = _name(i)
            return done(r["playing"].format(t=t, by=r["by"].format(a=a) if a else ""))

        if act in ("next", "previous"):
            if not send({"action": act}):
                return r["err"]
            if n == 0:
                return done(r["next0" if act == "next" else "prev0"])
            i = (idx + (1 if act == "next" else -1)) % n
            _state["index"], _state["playing"] = i, True
            return done(r["next" if act == "next" else "prev"].format(t=_name(i)[0]))

        if act == "replay":
            if not send({"action": "replay"}):
                return r["err"]
            _state["playing"] = True
            return done(r["replay"].format(t=_name(idx)[0]) if 0 <= idx < n else r["replay0"])

        if act == "play":
            if not send({"action": "play"}):
                return r["err"]
            _state["playing"] = True
            return done(r["playing"].format(t=_name(idx)[0], by="") if 0 <= idx < n else r["play"])

        if act == "pause":
            if not send({"action": "pause"}):
                return r["err"]
            _state["playing"] = False
            return done(r["pause"])

        if act == "volume":
            return done(r["vol"]) if send(cmd) else r["err"]
    return None

@router.post("/music/state")
async def post_music_state(request: Request):
    update_state(await request.json())
    return {"ok": True}
