# app/services/firebase_service.py
import firebase_admin
from firebase_admin import credentials, db
from datetime import datetime
import os

# ── Config ────────────────────────────────────────────────────────
SERVICE_ACCOUNT_PATH = "serviceAccountKey.json"  # để ở root project
DATABASE_URL         = "https://iot-40330-default-rtdb.firebaseio.com"
  # đổi URL của bạn

# ── Init ──────────────────────────────────────────────────────────
_initialized = False

def _init():
    global _initialized
    if not _initialized:
        print("[Firebase] INIT START")
        cred = credentials.Certificate(SERVICE_ACCOUNT_PATH)
        firebase_admin.initialize_app(cred, {
            "databaseURL": DATABASE_URL
        })
        _initialized = True
        print("[Firebase] Initialized")

# ── Helpers ───────────────────────────────────────────────────────
def _device_ref(name: str):
    _init()
    return db.reference(f"/devices/{name}")

def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

# ── Public API ────────────────────────────────────────────────────
def set_device_state(name: str, state: str) -> None:
    """Cập nhật state + ghi log."""
    ref = _device_ref(name)

    # Cập nhật state hiện tại
    ref.update({
        "state":      state,
        "updated_at": _now()
    })

    # Ghi log
    ref.child("logs").push({
        "state":      state,
        "created_at": _now()
    })

    print(f"[Firebase] {name} → {state}")

def get_device_state(name: str) -> str | None:
    """Lấy state hiện tại."""
    ref = _device_ref(name)
    data = ref.child("state").get()
    return data

def get_device_logs(name: str, limit: int = 5) -> list:
    """Lấy lịch sử gần nhất."""
    ref = _device_ref(name)
    logs = ref.child("logs").order_by_child("created_at").limit_to_last(limit).get()
    if not logs:
        return []
    return list(logs.values())