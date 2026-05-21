# whisper_service.py
from faster_whisper import WhisperModel
import re

model = WhisperModel("medium", device="cpu", compute_type="int8")

_NOISE_PATTERNS = [
    r"^[.,!?\s]+$",
    r"^(ừ+|ờ+|à+|uh+|hm+)$",
]

def _is_hallucination(text: str) -> bool:
    t = text.strip().lower()
    if len(t) < 3:
        return True
    for p in _NOISE_PATTERNS:
        if re.search(p, t, re.IGNORECASE):
            return True
    return False

def _detect_lang_from_text(text: str) -> str:
    """Detect lang từ ký tự — fallback khi Whisper nhầm."""
    vietnamese_chars = set("àáâãèéêìíòóôõùúýăđơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ")
    vi_count = sum(1 for c in text.lower() if c in vietnamese_chars)
    return "vi" if vi_count > 0 else "en"

def transcribe(audio_np, force_accept_lang: bool = False) -> tuple[str, str]:
    """
    Args:
        force_accept_lang: True khi đang conversation_en
                           → không filter lang, cứ lấy text
    """
    if len(audio_np) < 16000:
        return "", "vi"

    segments, info = model.transcribe(
        audio_np,
        language=None,
        beam_size=5,
        no_speech_threshold=0.5,
        condition_on_previous_text=False,
        vad_filter=True,
        vad_parameters=dict(
            min_silence_duration_ms=300,
            speech_pad_ms=100,
        ),
        temperature=0.0,
    )

    detected_lang = info.language
    lang_prob     = info.language_probability
    print(f"  Whisper detected: '{detected_lang}' (prob={lang_prob:.2f})")

    text = " ".join(s.text for s in segments).strip()
    print(f"  Whisper raw: '{text}'")

    if _is_hallucination(text):
        print("  Whisper filtered (hallucination)")
        return "", "vi"

    # Conversation EN mode → không filter, detect lang từ text
    if force_accept_lang:
        lang = _detect_lang_from_text(text)
        print(f"  Whisper forced accept → lang={lang}")
        return text, lang

    # Normal mode → chỉ chấp nhận vi/en
    if detected_lang not in ("vi", "en"):
        # Prob thấp → uncertain, thử detect từ text
        if lang_prob < 0.6:
            lang = _detect_lang_from_text(text)
            print(f"  Whisper uncertain ({detected_lang} {lang_prob:.2f}) → fallback lang={lang}")
            return text, lang
        print(f"  Whisper filtered (unsupported lang: {detected_lang})")
        return "", "vi"

    return text, detected_lang