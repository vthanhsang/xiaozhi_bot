# app/services/firebase_service.py
from datetime import datetime

import firebase_admin
from firebase_admin import credentials, db

from app.core import config as cfg

_initialized = False


def _init():
    global _initialized
    if not _initialized:
        print("[Firebase] INIT START")
        cred = credentials.Certificate(cfg.FIREBASE_SERVICE_ACCOUNT)
        firebase_admin.initialize_app(cred, {"databaseURL": cfg.FIREBASE_DATABASE_URL})
        _initialized = True
        print("[Firebase] Initialized")


def _device_ref(name: str):
    _init()
    return db.reference(f"{cfg.FIREBASE_DEVICES_PATH}/{name}")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def set_device_state(name: str, state: str) -> None:
    """Cập nhật state + ghi log."""
    ref = _device_ref(name)
    ref.update({"state": state, "updated_at": _now()})
    ref.child("logs").push({"state": state, "created_at": _now()})
    print(f"[Firebase] {name} → {state}")


def get_device_state(name: str) -> str | None:
    return _device_ref(name).child("state").get()


def get_device_logs(name: str, limit: int = 5) -> list:
    logs = (_device_ref(name).child("logs")
            .order_by_child("created_at").limit_to_last(limit).get())
    return list(logs.values()) if logs else []