# Xiaozhi Bot — Python Voice AI Server

> WebSocket server handling STT → LLM → TTS pipeline for the Xiaozhi Bot ESP32-S3 client.  
> Framework: **FastAPI** · STT: **faster-whisper** · LLM: **Gemini / Ollama** · TTS: **Edge TTS**

---

## Table of Contents

- [Overview](#overview)
- [System Flow](#system-flow)
- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Project Structure](#project-structure)
- [Configuration](#configuration)
- [Running the Server](#running-the-server)
- [Services](#services)
- [Troubleshooting](#troubleshooting)

---

## Overview

The Xiaozhi Bot server acts as the AI brain for the ESP32-S3 hardware client. It receives raw PCM audio over WebSocket, processes it through a full STT → LLM → TTS pipeline, and streams PCM audio responses back to the device.

```mermaid
graph LR
    ESP[ESP32-S3] -->|PCM 16kHz WebSocket| WS[WebSocket Endpoint\n/ws/audio]
    WS --> STT[faster-whisper\nSTT]
    STT --> INTENT[Intent Detection]
    INTENT -->|light on/off| FB[Firebase RTDB\nIoT Control]
    INTENT -->|conversation EN| CONV[Conversation Mode\nhistory context]
    INTENT -->|normal| LLM[LLM Service\nGemini / Ollama]
    CONV --> LLM
    LLM --> TTS[Edge TTS\nVI / EN voice]
    TTS -->|PCM 16kHz| ESP
```

---

## System Flow

![Server Flow](images/Flow_server.png)

```mermaid
sequenceDiagram
    participant ESP as ESP32-S3
    participant WS as WebSocket /ws/audio
    participant STT as faster-whisper
    participant LLM as LLM Service
    participant TTS as Edge TTS
    participant FB as Firebase RTDB

    ESP->>WS: PCM frames (320 samples / 20ms)
    WS->>WS: VAD + silence detection (0.8s)
    WS->>STT: audio float32
    STT-->>WS: text + lang (vi/en)
    WS->>WS: Intent detection
    alt Light control intent
        WS->>FB: SET /devices/light/state
        WS->>TTS: confirmation text
    else Normal / Conversation EN
        WS->>LLM: ask_llm(text, lang, history)
        LLM-->>WS: reply text
        WS->>TTS: reply text + lang
    end
    TTS-->>WS: MP3 → ffmpeg → PCM
    WS->>ESP: PCM chunks (4096 bytes)
    WS->>ESP: b"" end signal
```

---

## Features

- **Real-time WebSocket audio streaming** — receives raw PCM from ESP32-S3, streams PCM responses back
- **Speech-to-Text** — faster-whisper (medium model, CPU int8) with VAD filtering and hallucination detection
- **Bilingual support** — Vietnamese and English detection, auto voice selection
- **Dual LLM backend** — switch between Gemini (cloud) and Ollama/Qwen (local) via single config flag
- **English conversation mode** — maintains session history, topic context, grammar correction
- **Edge TTS** — neural voices: `vi-VN-HoaiMyNeural` / `en-US-JennyNeural`
- **Intent detection** — fuzzy regex matching for light control and conversation mode triggers
- **Firebase IoT control** — turn lights on/off via voice command, query device state
- **Time-aware responses** — Vietnam timezone injection for time-related queries
- **Google Search grounding** — Gemini can search the web for real-time info

---

## Requirements

Python 3.10+

```text
fastapi
uvicorn
websockets
edge-tts
beautifulsoup4
requests
pytz
ddgs
faster-whisper
ollama
firebase-admin
```

Install all Python dependencies:

```bash
pip install -r requirements.txt
```

---

## Installation

### 1. Clone the project

```bash
git clone https://github.com/vthanhsang/xiaozhi.git
git checkout feature/server
cd xiaozhi-bot
```

### 2. Create and activate virtual environment

```bash
python -m venv venv
source venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Add Firebase service account

Place your Firebase service account JSON file at the project root:

```bash
cp /path/to/serviceAccountKey.json ./serviceAccountKey.json
```

### 5. Install and start Ollama (optional, for local LLM)

```bash
# Install Ollama
curl -fsSL https://ollama.com/install.sh | sh

# Pull Qwen model
ollama pull qwen2.5:1.5b
```

---

## Project Structure

```text
xiaozhi-bot-server/
├── main.py                        # FastAPI app entry point
├── requirements.txt
├── serviceAccountKey.json         # Firebase credentials (not committed)
│
├── app/
│   └── api/
│       └── websocket.py           # WebSocket endpoint /ws/audio
│
├── app/services/
│   ├── whisper_service.py         # STT — faster-whisper
│   ├── llm_service.py             # LLM — Gemini / Ollama
│   ├── tts_service.py             # TTS — Edge TTS + ffmpeg
│   ├── firebase_service.py        # Firebase Realtime DB client
│   └── light_service.py           # Light control logic
│
└── images/
    └── Flow_server.png
```

---

## Configuration

All configuration is done directly in the service files.

### Switch LLM backend

In `app/services/llm_service.py`:

```python
LLM_BACKEND = "gemini"   # "gemini" or "ollama"
```

### Gemini config

```python
GEMINI_API_KEY = "your_api_key"
GEMINI_MODEL   = "gemini-2.5-flash"
```

### Ollama config

```python
OLLAMA_URL     = "http://localhost:11434/api/chat"
OLLAMA_MODEL   = "qwen2.5:1.5b"
OLLAMA_TIMEOUT = 15
```

### Firebase config

In `app/services/firebase_service.py`:

```python
SERVICE_ACCOUNT_PATH = "serviceAccountKey.json"
DATABASE_URL         = "https://your-project-default-rtdb.firebaseio.com"
```

---

## Running the Server

```bash
source venv/bin/activate
python3 run.py
```

---

## Services

### whisper_service.py

Transcribes audio using faster-whisper medium model.

```text
Model    : medium
Device   : cpu
Compute  : int8
VAD      : enabled (min_silence=300ms)
Languages: vi, en (auto-detect)
```

- Filters hallucinations (short/noise-only outputs)
- `force_accept_lang=True` in conversation EN mode to bypass lang filter
- Fallback lang detection from Vietnamese character set when Whisper is uncertain

---

### llm_service.py

Single entry point `ask_llm(text, lang, history, topic)` routing to three modes:

```mermaid
graph TD
    IN[ask_llm] --> LC{light intent?}
    LC -->|on/off| LIGHT[Firebase\nlight control]
    LC -->|status| STATUS[get device state]
    LC -->|none| CONV{lang==en\n+ history?}
    CONV -->|yes| ENMODE[Conversation EN\nwith history]
    CONV -->|no| NORMAL[Direct mode\nvi/en]
    ENMODE & NORMAL --> BACK{LLM_BACKEND}
    BACK -->|gemini| GEM[Gemini API]
    BACK -->|ollama| OLL[Ollama local]
```

**Intent triggers:**

| Voice command | Action |
|---|---|
| "bật đèn" / "turn on the light" | `publish_light("on")` |
| "tắt đèn" / "turn off the light" | `publish_light("off")` |
| "đèn đang bật hay tắt" | query Firebase state |
| "nói chuyện tiếng anh về X" | start conversation EN mode |
| "stop" / "tạm biệt" | exit conversation mode |

---

### tts_service.py

Converts text to PCM audio using Edge TTS + ffmpeg.

```text
Vietnamese : vi-VN-HoaiMyNeural
English    : en-US-JennyNeural
Pipeline   : Edge TTS → MP3 → ffmpeg → PCM s16le 16kHz mono
```

Auto-detects reply language from Vietnamese character presence to select the correct voice.

---

### firebase_service.py

Manages device state in Firebase Realtime Database.

```text
/devices/light/state      → "on" / "off"
/devices/light/updated_at → ISO timestamp
/devices/light/logs/      → history entries
```

---

## Troubleshooting

| Error | Cause | Fix |
|---|---|---|
| `faster-whisper` OOM | Model too large for RAM | Use `small` model or reduce `beam_size` |
| Whisper detects wrong language | Short utterance or accent | `force_accept_lang=True` in conv EN mode |
| Edge TTS timeout | Network issue | Check internet connection, retry |
| Ollama timeout | Model too slow | Increase `OLLAMA_TIMEOUT` or use smaller model |
| Gemini API error | Invalid key or quota exceeded | Check `GEMINI_API_KEY`, verify quota |
| Firebase init error | Missing or invalid service account | Check `serviceAccountKey.json` path |
| ffmpeg not found | ffmpeg not installed | `sudo apt install ffmpeg` |
| WebSocket disconnect | ESP32 reconnecting | Normal behavior — server handles reconnect |





## Use Cuda NVIDIA
library: python -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"

run: export LD_LIBRARY_PATH="$(python3 -c 'import os, nvidia.cublas, nvidia.cudnn; print(os.path.dirname(nvidia.cublas.__path__[0]) + "/cublas/lib:" + os.path.dirname(nvidia.cudnn.__path__[0]) + "/cudnn/lib")'):${LD_LIBRARY_PATH}"


sudo modprobe -r nvidia_uvm && sudo modprobe nvidia_uvm


pip install -U edge-tts