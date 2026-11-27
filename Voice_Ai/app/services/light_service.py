# app/services/light_service.py
from app.core import config as cfg
from app.services.firebase_service import (
    set_device_state, get_device_state, get_device_logs,
)


def _msgs(lang: str) -> dict:
    return cfg.LIGHT_MESSAGES["en" if lang == "en" else "vi"]


def turn_on() -> str:
    set_device_state(cfg.LIGHT_DEVICE_NAME, cfg.LIGHT_STATE_ON)
    return cfg.LIGHT_STATE_ON


def turn_off() -> str:
    set_device_state(cfg.LIGHT_DEVICE_NAME, cfg.LIGHT_STATE_OFF)
    return cfg.LIGHT_STATE_OFF


def reply_on(lang: str = "vi") -> str:
    return _msgs(lang)["on"]


def reply_off(lang: str = "vi") -> str:
    return _msgs(lang)["off"]


def get_status(lang: str = "vi") -> str:
    m     = _msgs(lang)
    state = get_device_state(cfg.LIGHT_DEVICE_NAME) or cfg.LIGHT_STATE_OFF
    logs  = get_device_logs(cfg.LIGHT_DEVICE_NAME, limit=cfg.LIGHT_LOG_LIMIT)

    state_str = m["state_on"] if state == cfg.LIGHT_STATE_ON else m["state_off"]
    last_time = (logs[0].get("created_at") if logs else None) \
                or cfg.LIGHT_UNKNOWN_TIME["en" if lang == "en" else "vi"]

    return m["status"].format(state=state_str, time=last_time)