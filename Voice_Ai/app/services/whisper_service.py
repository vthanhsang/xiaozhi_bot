# whisper_service.py
from faster_whisper import WhisperModel
import re

model = WhisperModel("small", device="cpu", compute_type="int8")

# Các pattern Whisper hay hallucinate khi gặp noise
_NOISE_PATTERNS = [
    r"^[.,!?\s]+$",           # chỉ punctuation
    r"^(ừ+|ờ+|à+|uh+|hm+)$", # filler sounds
]

def _is_hallucination(text: str) -> bool:
    t = text.strip().lower()
    if len(t) < 3:
        return True
    for p in _NOISE_PATTERNS:
        if re.search(p, t, re.IGNORECASE):
            return True
    return False

def transcribe(audio_np) -> str:
    if len(audio_np) < 16000:  # < 1s
        return ""

    segments, info = model.transcribe(
        audio_np,
        language="vi",
        beam_size=5,              # tăng từ 3 → 5, chính xác hơn
        no_speech_threshold=0.5,  # chặt hơn một chút
        condition_on_previous_text=False,
        vad_filter=True,          # BẬT VAD của Whisper — lọc noise trước khi decode
        vad_parameters=dict(
            min_silence_duration_ms=300,
            speech_pad_ms=100,
        ),
        temperature=0.0,          # deterministic, ít hallucinate hơn
    )

    text = " ".join(s.text for s in segments).strip()
    print(f"  Whisper raw: '{text}'")

    if _is_hallucination(text):
        print(f"  Whisper filtered (hallucination)")
        return ""

    return text