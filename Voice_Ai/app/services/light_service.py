# app/services/light_service.py
from app.services.firebase_service import set_device_state, get_device_state, get_device_logs

def turn_on() -> str:
    set_device_state("light", "on")
    return "on"

def turn_off() -> str:
    set_device_state("light", "off")
    return "off"

def get_status(lang: str = "vi") -> str:
    state      = get_device_state("light") or "off"
    logs       = get_device_logs("light", limit=1)
    state_str  = "đang bật" if state == "on" else "đang tắt"
    last_time  = logs[0]["created_at"] if logs else "chưa rõ"

    if lang == "en":
        state_en = "on" if state == "on" else "off"
        return f"The light is {state_en}. Last changed at {last_time}."
    return f"Đèn {state_str}. Lần cuối thay đổi lúc {last_time}."