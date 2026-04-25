from faster_whisper import WhisperModel

model = WhisperModel("small", device="cpu", compute_type="int8")  

def transcribe(audio_np) -> str:
    if len(audio_np) < 16000:
        return ""
    segments, info = model.transcribe(
        audio_np,
        language="vi",
        beam_size=1,           # beam_size=1 nhanh nhất
        no_speech_threshold=0.6,
        condition_on_previous_text=False,
    )
    text = " ".join(s.text for s in segments).strip()
    print(f"  Whisper result: '{text}'")
    return text