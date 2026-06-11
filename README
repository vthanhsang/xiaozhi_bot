# Xiaozhi Bot — ESP32-S3 Embedded Firmware

> Voice AI bot running on ESP32-S3, communicating with a Python server via WebSocket.  
> Language: **C++** · Framework: **ESP-IDF** · RTOS: **FreeRTOS**

---

## Table of Contents

- [Overview](#overview)
- [Hardware](#hardware)
- [Software Architecture](#software-architecture)
- [Partition Table](#partition-table)
- [Environment Setup](#environment-setup)
- [Project Configuration (menuconfig)](#project-configuration-menuconfig)
- [Build & Flash](#build--flash)
- [Protocols & Data Flow](#protocols--data-flow)
- [FreeRTOS Tasks](#freertos-tasks)
- [Project Structure](#project-structure)
- [Troubleshooting](#troubleshooting)

---

## Overview

Xiaozhi Bot is an embedded voice AI device capable of:

- Capturing voice input via I2S microphone
- Streaming raw audio to a Python server over **WebSocket**
- Receiving audio responses (TTS PCM) from the server and playing them via MAX98357 speaker
- Displaying bot status on screen using **LVGL**
- Controlling IoT devices (lights) via **Firebase Realtime Database**
- Activation via **Wake Word** (e.g. "Hey Xiaozhi")

```mermaid
graph LR
    MIC[INMP441 Mic] -->|I2S| ESP[ESP32-S3]
    ESP -->|WebSocket PCM TX| SRV[Python Server\nSTT → LLM → TTS]
    SRV -->|WebSocket PCM RX| ESP
    ESP -->|I2S| SPK[MAX98357 Speaker]
    ESP -->|SPI| DSP[LCD Display\nLVGL]
    ESP -->|Firebase Poll| FB[(Firebase RTDB)]
    FB -->|state| LED[LED / Relay]
```

---

## Hardware

| Component | Chip / Module | Interface |
|---|---|---|
| Main MCU | ESP32-S3 (16MB Flash, 8MB PSRAM) | — |
| Microphone | INMP441 | I2S |
| Amplifier + Speaker | MAX98357A | I2S |
| Display | SPI LCD (ST7789 / ILI9341) | SPI + LVGL |
| Button | GPIO boot button | GPIO |
| LED / Relay | — | GPIO |

### I2S Microphone Pinout (INMP441)

| INMP441 | ESP32-S3 GPIO |
|---|---|
| SCK (BCLK) | GPIO 12 |
| WS (LRC) | GPIO 11 |
| SD (DOUT) | GPIO 10 |
| L/R | GND (mono left) |

### I2S Speaker Pinout (MAX98357)

| MAX98357 | ESP32-S3 GPIO |
|---|---|
| BCLK | GPIO 15 |
| LRC | GPIO 16 |
| DIN | GPIO 7 |
| SD\_MODE | GPIO 46 |

---

## Software Architecture

```mermaid
graph TD
    subgraph APP["Application Layer"]
        MAIN[main.cpp\nInit tasks & peripherals]
    end

    subgraph TASKS["FreeRTOS Tasks"]
        MIC[mic_task\nCore 0 · P3]
        WS[ws_task\nCore 0 · P4]
        PLAY[play_task\nCore 1 · P2]
        DISP[display_task\nCore 1 · P5]
    end

    subgraph DRV["Driver / Service Layer"]
        I2S[i2s_driver]
        WIFI[wifi]
        WK[wake_words]
        DTFT[display_TFT]
        APPST[app_state]
    end

    subgraph IDF["ESP-IDF Components"]
        EIDF[driver/i2s · esp_websocket_client\nnvs_flash · spiffs · fatfs · lvgl]
    end

    MAIN --> MIC & WS & PLAY & DISP
    MIC --> I2S & WK
    WS --> WIFI
    PLAY --> I2S
    DISP --> DTFT
    MIC & WS & PLAY & DISP --> APPST
    I2S & WIFI & WK & DTFT --> EIDF
```

---

## Partition Table

File: `partitions.csv`

```text
# Name,      Type, SubType,  Offset,    Size
nvs,          data, nvs,      0x9000,    0x6000
phy_init,     data, phy,      0xf000,    0x1000
factory,      app,  factory,  0x10000,   0x300000
model,        data, spiffs,   0x310000,  0x400000
storage,      data, fat,      0x710000,  0x0F0000
```

| Partition | Purpose |
|---|---|
| `nvs` | Stores WiFi credentials and configuration |
| `phy_init` | RF calibration data |
| `factory` | Main firmware (3MB) |
| `model` | Wake word model files (SPIFFS, 4MB) |
| `storage` | Audio cache and logs (FAT, ~1MB) |

> Total: 16MB Flash — configure in `menuconfig` under `Serial flasher config → Flash size → 16MB`

---

## Environment Setup

### 1. Install ESP-IDF

```bash
# Clone ESP-IDF v5.x
git clone --recursive https://github.com/espressif/esp-idf.git ~/esp/esp-idf
cd ~/esp/esp-idf
./install.sh esp32s3

# Or if already available at /home/workspace/esp-idf
source /home/workspace/esp-idf/export.sh
```

### 2. Clone the project

```bash
git clone https://github.com/vthanhsang/xiaozhi.git
git checkout feature/app_esp32
cd xiaozhi-bot
```

### 3. Update dependencies

```bash
idf.py update-dependencies
```

### 4. Set target

```bash
idf.py set-target esp32s3
```

---

## Project Configuration (menuconfig)

```bash
idf.py menuconfig
```

### Flash & Memory

```text
Serial flasher config
  └── Flash size → 16MB

Component config → ESP32S3-Specific
  └── Support for external, SPI-connected RAM → Enable
      └── SPI RAM config → 8MB PSRAM
```

### Partition Table

```text
Partition Table
  └── Partition Table → Custom partition table CSV
  └── Custom partition CSV file → partitions.csv
```

### WiFi & Network

```text
Component config → Wi-Fi
  └── WiFi static RX buffer number → 16
  └── WiFi dynamic RX buffer number → 32

Component config → LWIP
  └── Enable SO_REUSEADDR → ON
```

### WebSocket

```text
Component config → ESP Websocket Client
  └── Enable WebSocket Client → ON
  └── WebSocket buffer size → 8192
```

### I2S Audio

```text
Component config → Driver Configurations
  └── I2S Configuration
      └── Enable I2S → ON
```

### LVGL Display

```text
Component config → LVGL configuration
  └── Enable LVGL → ON
  └── Color depth → 16 (RGB565)
  └── Horizontal resolution → 240
  └── Vertical resolution → 240
  └── Memory size (kB) → 64
```

### Wake Word (ESP-SR)

```text
Component config → ESP Speech Recognition
  └── Wake Word Engine → WakeNet
  └── Wake Word Model → wn9_hilexin (or custom trained model)
  └── Enable AFE (Audio Front End) → ON
```

### FreeRTOS

```text
Component config → FreeRTOS
  └── Tick rate (Hz) → 1000
  └── Enable FreeRTOS trace → OFF (production)

Component config → ESP System Settings
  └── Task Watchdog timeout (s) → 30
  └── Main task stack size → 8192
```

### NVS Encryption (optional)

```text
Component config → NVS
  └── Enable NVS encryption → ON (production)
```

---

## Build & Flash

### Source environment (required once per terminal session)

```bash
source /home/workspace/esp-idf/export.sh
```

### Build

```bash
idf.py build
```

### Flash and monitor

```bash
idf.py -p /dev/ttyACM0 flash monitor
```

### Monitor only (no flash)

```bash
idf.py -p /dev/ttyACM0 monitor
```

### Flash individual partitions

```bash
# Flash firmware only
idf.py -p /dev/ttyACM0 app-flash

# Flash wake word model into 'model' partition
parttool.py -p /dev/ttyACM0 write_partition \
  --partition-name model \
  --input model/wakeword.bin

# Erase storage partition
parttool.py -p /dev/ttyACM0 erase_partition \
  --partition-name storage
```

### Erase entire flash (full reset)

```bash
idf.py -p /dev/ttyACM0 erase-flash
idf.py -p /dev/ttyACM0 flash monitor
```

---

## Protocols & Data Flow

### WebSocket Audio Flow

```mermaid
sequenceDiagram
    participant ESP as ESP32-S3
    participant SRV as Python Server

    ESP->>SRV: Connect ws://server_ip:8000/ws/audio
    loop Voice session
        ESP->>SRV: PCM frames (320 samples / 20ms)
        SRV->>SRV: STT → LLM → TTS
        SRV->>ESP: PCM chunks (4096 bytes each)
        SRV->>ESP: b"" (end signal)
    end
```

> TX format: raw PCM 16kHz mono s16le, 320 samples per frame  
> RX format: raw PCM chunks + empty bytes as end-of-stream signal

### Firebase IoT Control Flow

```mermaid
sequenceDiagram
    participant SRV as Python Server
    participant FB as Firebase RTDB
    participant ESP as ESP32-S3 (light)

    SRV->>FB: SET /devices/light/state = "on"
    loop Poll every 500ms
        ESP->>FB: GET /devices/light/state
        FB-->>ESP: "on"
        ESP->>ESP: digitalWrite(LED, HIGH)
    end
```

### I2C (additional sensors)

```text
ESP32-S3 GPIO 8  → SDA
ESP32-S3 GPIO 9  → SCL
Speed: 400kHz (Fast mode)
```

---

## FreeRTOS Tasks

```mermaid
graph TD
    MAIN[main.cpp] --> MIC & WS & PLAY & DISP

    MIC["mic_task\nCore 0 · Priority 3 · Stack 8192\nI2S capture + wake word detection"]
    WS["ws_task\nCore 0 · Priority 4 · Stack 8192\nWebSocket send & receive PCM"]
    PLAY["play_task\nCore 1 · Priority 2 · Stack 6144\nI2S playback via MAX98357"]
    DISP["display_task\nCore 1 · Priority 5 · Stack 4096\nLVGL UI update"]

    MIC -->|audio_queue| WS
    WS -->|pcm_queue| PLAY
    MIC & WS & PLAY & DISP -->|EventGroup| APPST[app_state]
```

| Task | Stack | Priority | Core | Description |
|---|---|---|---|---|
| `mic_task` | 8192 | 3 | Core 0 | I2S audio capture, wake word detection |
| `ws_task` | 8192 | 4 | Core 0 | Send and receive PCM via WebSocket |
| `play_task` | 6144 | 2 | Core 1 | Play audio via I2S MAX98357 |
| `display_task` | 4096 | 5 | Core 1 | Update LVGL UI |

---

## Project Structure

```text
xiaozhi_bot/
├── CMakeLists.txt
├── partitions.csv
├── sdkconfig
├── idf_component.yml
│
├── main.cpp                    # Entry point
│
├── app/
│   ├── app_state.cpp
│   └── app_state.h
│
├── driver/
│   ├── i2s_driver.cpp
│   └── i2s_driver.h
│
├── network/
│   ├── wifi.cpp
│   └── wifi.h
│
├── display/
│   ├── display_TFT.cpp
│   └── display_TFT.h
│
├── tasks/
│   ├── mic/
│   │   ├── mic_task.cpp
│   │   └── mic_task.h
│   ├── play_audio/
│   │   ├── play_task.cpp
│   │   └── play_task.h
│   └── websocket/
│       ├── ws_task.cpp
│       └── ws_task.h
│
├── wake_words/
│   ├── wk.cpp
│   └── wk.h
│
└── images/
    ├── Flow_Audio.png
    ├── Flow_Display.png
    ├── Flow_Mic.png
    ├── Flow_WS.png
    └── task_RTOS.png
```

---

## Troubleshooting

| Error | Cause | Fix |
|---|---|---|
| SPIFFS mount hangs at boot | Flash dirty from previous format | Run `idf.py erase-flash` then reflash |
| No audio / distorted sound | Wrong `bit_shift` or `ws_pol` config | Check I2S config, try `bit_shift=true` |
| WebSocket fails to connect | Server not running or wrong IP | Verify server URI in `app_config.h` |
| Wake word not detected | Model not flashed to `model` partition | Reflash `wakeword.bin` |
| Task WDT triggered | Task blocking too long | Increase WDT timeout or disable during mount |
| Firebase poll fails | Wrong API key or DB rules blocking | Check key and set rules `".read": true` |