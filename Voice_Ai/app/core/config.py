# app/core/config.py
"""Cấu hình tập trung cho toàn bộ Voice_Ai server."""
import os
from pathlib import Path

# Nạp .env nếu có python-dotenv (pip install python-dotenv), không có cũng chạy
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# ── Paths ─────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parents[2]          # = Voice_Ai/
DATA_DIR = BASE_DIR / "data"

# ── Timezone ──────────────────────────────────────────────────────
TIMEZONE = "Asia/Ho_Chi_Minh"

# ══════════════════════════════════════════════════════════════════
#  LLM
# ══════════════════════════════════════════════════════════════════
# "gemini": Gemini là chính, lỗi thì rơi sang Ollama (nếu bật fallback)
# "ollama": ép chạy offline hoàn toàn (để test)
LLM_BACKEND         = os.getenv("LLM_BACKEND", "gemini")
LLM_FALLBACK_OLLAMA = True

# Gemini (online: có time context + Google Search)
GEMINI_API_KEY    = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODELS = [
    m.strip() for m in os.getenv(
        "GEMINI_MODELS", "gemini-2.5-flash-lite,gemini-3.1-flash-lite"
    ).split(",") if m.strip()
]
GEMINI_TIMEOUT_S   = 10
GEMINI_TEMPERATURE = 0.7
GEMINI_MAX_TOKENS_DIRECT = 150
GEMINI_MAX_TOKENS_RAG    = 300
GEMINI_MAX_TOKENS_CONV   = 150
GEMINI_COOLDOWN_S = 60      # Gemini lỗi → dùng Ollama trong 60 s, khỏi chờ lỗi mỗi câu

# Ollama (offline, chỉ dự phòng: không time, không search)
OLLAMA_URL     = os.getenv("OLLAMA_URL", "http://localhost:11434/api/chat")
OLLAMA_MODEL   = os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b")
OLLAMA_OPTIONS = {"temperature": 0.7, "num_predict": 100, "num_ctx": 1024}
OLLAMA_CONV_OPTIONS = {"num_predict": 100, "num_ctx": 2048}
OLLAMA_TIMEOUT = 30         # model nhỏ load lần đầu có thể chậm hơn 15 s

OFFLINE_NEEDS_INTERNET = {
    "vi": "Hiện tôi đang offline nên không tra cứu được thông tin này.",
    "en": "I'm offline right now, so I can't look that up.",
}
OLLAMA_ERROR = {
    "vi": "Xin lỗi, tôi không trả lời được lúc này.",
    "en": "Sorry, I can't respond right now.",
}

# Từ khóa intent / tiện ích
LIGHT_ON_KEYWORDS     = ("bật đèn", "mở đèn", "turn on the light", "bật điện", "sáng lên")
LIGHT_OFF_KEYWORDS    = ("tắt đèn", "tắt điện", "turn off the light", "tối đi")
LIGHT_STATUS_KEYWORDS = ("đèn đang", "trạng thái đèn", "đèn có bật", "light status", "is the light")

# Chỉ dùng cho Gemini (và để báo "đang offline" khi rơi sang Ollama)
TIME_KEYWORDS = ("mấy giờ", "bây giờ", "giờ", "what time", "current time")
SEARCH_KEYWORDS = (
    "thời tiết", "nhiệt độ", "mưa", "nắng", "giá vàng",
    "tỷ giá", "chứng khoán", "tin tức", "mới nhất", "hôm nay",
    "kết quả", "tỉ số", "bóng đá",
    "weather", "temperature", "news", "latest", "today",
    "stock", "exchange rate",
)

# ══════════════════════════════════════════════════════════════════
#  Light (thiết bị đèn)
# ══════════════════════════════════════════════════════════════════
LIGHT_DEVICE_NAME  = "light"     # key trong Firebase: /devices/light
LIGHT_STATE_ON     = "on"
LIGHT_STATE_OFF    = "off"
LIGHT_LOG_LIMIT    = 1
LIGHT_UNKNOWN_TIME = {"vi": "chưa rõ", "en": "unknown"}

LIGHT_MESSAGES = {
    "vi": {
        "on":     "Đã bật đèn rồi nhé!",
        "off":    "Đã tắt đèn rồi nhé!",
        "status": "Đèn {state}. Lần cuối thay đổi lúc {time}.",
        "state_on":  "đang bật",
        "state_off": "đang tắt",
    },
    "en": {
        "on":     "Light is on!",
        "off":    "Light is off!",
        "status": "The light is {state}. Last changed at {time}.",
        "state_on":  "on",
        "state_off": "off",
    },
}


# ══════════════════════════════════════════════════════════════════
#  RAG
# ══════════════════════════════════════════════════════════════════
CHROMA_PATH          = str(DATA_DIR / "chroma")
EMBEDDING_MODEL      = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
EMBEDDING_DEVICE     = "cpu"
RAG_TOP_K            = 5
RAG_SIMILARITY_THRESHOLD = 0.4

# ══════════════════════════════════════════════════════════════════
#  TTS
# ══════════════════════════════════════════════════════════════════
VOICE_VI = "vi-VN-HoaiMyNeural"
VOICE_EN = "en-US-JennyNeural"

TTS_EDGE_TIMEOUT_S  = 10
TTS_EDGE_RETRIES    = 3
TTS_EDGE_RETRY_DELAY_S = 0.15
TTS_EDGE_COOLDOWN_S = 60       # Edge fail hết retry → dùng gTTS trong 60 s
TTS_GTTS_TIMEOUT_S  = 15
TTS_MAX_PARALLEL    = 2        # tránh bị Edge throttle
TTS_MIN_CHARS       = 30       # gộp câu quá ngắn
TTS_SAMPLE_RATE     = 16000

# ══════════════════════════════════════════════════════════════════
#  Whisper (STT)
# ══════════════════════════════════════════════════════════════════
WHISPER_MODEL_SIZE   = "small"
WHISPER_DEVICE       = "cuda"
WHISPER_COMPUTE_TYPE = "float16"
WHISPER_MIN_SAMPLES  = 16000                 # < 1s audio → bỏ
WHISPER_BEAM_SIZE    = 5
WHISPER_NO_SPEECH_THRESHOLD = 0.5
WHISPER_VAD_PARAMS   = dict(min_silence_duration_ms=300, speech_pad_ms=100)
WHISPER_LANG_CONFIDENCE_MIN = 0.6
WHISPER_SUPPORTED_LANGS = ("vi", "en")

WHISPER_NOISE_PATTERNS = (
    r"^[.,!?\s]+$",
    r"^(ừ+|ờ+|à+|uh+|hm+)$",
)
VIETNAMESE_CHARS = frozenset(
    "àáâãèéêìíòóôõùúýăđơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ"
)

# ══════════════════════════════════════════════════════════════════
#  Firebase
# ══════════════════════════════════════════════════════════════════
FIREBASE_SERVICE_ACCOUNT = os.getenv(
    "FIREBASE_SERVICE_ACCOUNT", str(BASE_DIR / "serviceAccountKey.json")
)
FIREBASE_DATABASE_URL = os.getenv(
    "FIREBASE_DATABASE_URL", "https://iot-40330-default-rtdb.firebaseio.com"
)
FIREBASE_DEVICES_PATH = "/devices"