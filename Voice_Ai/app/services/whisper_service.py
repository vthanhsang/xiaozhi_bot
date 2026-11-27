# app/services/whisper_service.py
import re
from faster_whisper import WhisperModel

from app.core import config as cfg

try:
    model = WhisperModel(
        cfg.WHISPER_MODEL_SIZE,
        device="cuda",
        compute_type="float16",
    )
    print("[Whisper] Initialized on NVIDIA GPU (CUDA)")

except Exception as e:
    print(f"[Whisper] CUDA initialization failed: {e}")
    print("[Whisper] Falling back to CPU...")

    model = WhisperModel(
        cfg.WHISPER_MODEL_SIZE,
        device="cpu",
        compute_type="int8",
    )
    print("[Whisper] Initialized on CPU (INT8)")


def _is_hallucination(text: str) -> bool:
    t = text.strip().lower()
    if len(t) < 3:
        return True
    return any(re.search(p, t, re.IGNORECASE) for p in cfg.WHISPER_NOISE_PATTERNS)


def _detect_lang_from_text(text: str) -> str:
    """Detect lang từ ký tự — fallback khi Whisper nhầm."""
    has_vi = any(c in cfg.VIETNAMESE_CHARS for c in text.lower())
    return "vi" if has_vi else "en"


def transcribe(audio_np, force_accept_lang: bool = False) -> tuple[str, str]:
    """
    Args:
        force_accept_lang: True khi đang conversation_en
                           → không filter lang, cứ lấy text
    """
    if len(audio_np) < cfg.WHISPER_MIN_SAMPLES:
        return "", "vi"

    segments, info = model.transcribe(
        audio_np,
        language=None,
        beam_size=cfg.WHISPER_BEAM_SIZE,
        no_speech_threshold=cfg.WHISPER_NO_SPEECH_THRESHOLD,
        condition_on_previous_text=False,
        vad_filter=True,
        vad_parameters=cfg.WHISPER_VAD_PARAMS,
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

    if force_accept_lang:
        lang = _detect_lang_from_text(text)
        print(f"  Whisper forced accept → lang={lang}")
        return text, lang

    if detected_lang not in cfg.WHISPER_SUPPORTED_LANGS:
        if lang_prob < cfg.WHISPER_LANG_CONFIDENCE_MIN:
            lang = _detect_lang_from_text(text)
            print(f"  Whisper uncertain ({detected_lang} {lang_prob:.2f}) → fallback lang={lang}")
            return text, lang
        print(f"  Whisper filtered (unsupported lang: {detected_lang})")
        return "", "vi"

    return text, detected_lang