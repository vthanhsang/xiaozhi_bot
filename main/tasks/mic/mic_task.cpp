// mic_task.cpp
// Pipeline: I2S 48kHz/32-bit → downsample 3× → NS → Opus → WebSocket stream
#include "../../driver/i2s_driver.h"   // rx_chan, HW_CHUNK, HW_SAMPLE_RATE, MIC_GAIN
#include "../../wake_words/wk.h"
#include "../../tasks/websocket/ws_task.h"
#include "../../app/app_state.h"
#include <esp_log.h>
#include <esp_heap_caps.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <math.h>
#include <string.h>


static const char* TAG = "MicTask";

// ─── Target audio ─────────────────────────────────────────────────
#define TARGET_RATE          16000
#define DOWNSAMPLE_RATIO     3
#define FRAME_SAMPLES        (HW_CHUNK / DOWNSAMPLE_RATIO)   // 320 samples
#define FRAME_BYTES          (FRAME_SAMPLES * sizeof(int16_t)) // 640 bytes

// ─── VAD params ───────────────────────────────────────────────────
#define PRE_ROLL_MS           300
#define ONSET_TIMEOUT_MS     3000
#define TRAILING_SILENCE_MS   700
#define MAX_FRAMES           (8000 / 20)   // 400 frames = 8s @ 20ms/frame

#define VAD_RMS_THRESHOLD    0.018f

// ─── Helpers ─────────────────────────────────────────────────────
static inline uint32_t now_ms(void) {
    return (uint32_t)(xTaskGetTickCount() * portTICK_PERIOD_MS);
}

static float calc_rms(const int16_t* buf, size_t n) {
    if (!n) return 0.0f;
    int64_t sum = 0;
    for (size_t i = 0; i < n; i++) sum += (int32_t)buf[i] * buf[i];
    return sqrtf((float)sum / n) / 32768.0f;
}

// ─── Anti-aliasing FIR 5-tap (cutoff ~7kHz) ──────────────────────
static const float AA_FIR[5] = {
    0.054489f, 0.244201f, 0.402620f, 0.244201f, 0.054489f
};
static float aa_history[4] = {};

static void downsample_3x(const int32_t* in, int16_t* out, int gain) {
    float tmp[HW_CHUNK];
    for (int i = 0; i < HW_CHUNK; i++) {
        float s = (float)(in[i] >> 8) / 8388608.0f * gain;
        tmp[i] = (s > 1.f) ? 1.f : (s < -1.f) ? -1.f : s;
    }
    for (int i = 0; i < FRAME_SAMPLES; i++) {
        int src = i * 3;
        float acc = 0.f;
        for (int t = 0; t < 5; t++) {
            int si = src - 2 + t;
            float s = (si < 0) ? aa_history[4 + si] : tmp[si];
            acc += AA_FIR[t] * s;
        }
        acc = (acc > 1.f) ? 1.f : (acc < -1.f) ? -1.f : acc;
        out[i] = (int16_t)(acc * 32767.f);
    }
    for (int i = 0; i < 4; i++) aa_history[i] = tmp[HW_CHUNK - 4 + i];
}

// ─── Noise Suppression ────────────────────────────────────────────
static float ns_floor  = 0.02f;
static float ns_smooth = 0.02f;

static void ns_process(int16_t* buf, size_t n) {
    float rms = calc_rms(buf, n);

    if (rms < VAD_RMS_THRESHOLD * 0.8f)   // ← thay vì ns_smooth * 1.5f
        ns_floor = 0.98f * ns_floor + 0.02f * rms;  // slower adapt
    
    ns_smooth = 0.9f * ns_smooth + 0.1f * rms;

    float signal = rms - 1.2f * ns_floor;  // ← giảm từ 1.5 xuống 1.2
    if (signal < 0.1f * rms) signal = 0.1f * rms;  // ← floor gain cao hơn (0.05→0.1)

    float gain = (rms > 1e-6f) ? (signal / rms) : 1.f;
    if (gain > 1.f) gain = 1.f;
    
    for (size_t i = 0; i < n; i++) {
        int32_t v = (int32_t)((float)buf[i] * gain);
        buf[i] = (int16_t)((v > 32767) ? 32767 : (v < -32768) ? -32768 : v);
    }
}

// ─── WebSocket helpers ────────────────────────────────────────────
// Xiaozhi: gửi raw PCM 16kHz 16-bit, server tự nhận dạng
static inline void ws_send_pcm(const int16_t* pcm, size_t samples) {
    ws_send_binary((const uint8_t*)pcm, samples * sizeof(int16_t));
}

// ─── VAD state ────────────────────────────────────────────────────
typedef enum { WAIT_ONSET, RECORDING, TRAILING } ListenPhase_t;

// ─── mic_task ─────────────────────────────────────────────────────
void mic_task(void* arg) {
    ESP_LOGI(TAG, "start — %dHz/32-bit → %dHz PCM stream", HW_SAMPLE_RATE, TARGET_RATE);

    if (!wakeword_init()) {
        ESP_LOGE(TAG, "WakeNet init failed");
        vTaskDelete(NULL); return;
    }

    static int32_t hwBuf[HW_CHUNK];       // raw I2S: 960 × 32-bit = 3840 bytes
    static int16_t pcm[FRAME_SAMPLES];    // sau downsample: 320 × 16-bit = 640 bytes

    ListenPhase_t phase       = WAIT_ONSET;
    uint32_t      listenStart = 0;
    uint32_t      trailStart  = 0;
    uint32_t      preRollEnd  = 0;
    uint32_t      frameCnt    = 0;

    while (true) {
        EventBits_t bits = xEventGroupGetBits(stateEvent);

        // ── Không làm gì khi đang chờ response hoặc đang phát ────
        if (bits & (EV_WAITING | EV_PLAYING)) {
            phase = WAIT_ONSET; frameCnt = 0;
            vTaskDelay(pdMS_TO_TICKS(50));
            continue;
        }

        // ── Đọc I2S ───────────────────────────────────────────────
        size_t got = 0;
        if (i2s_channel_read(rx_chan, hwBuf, sizeof(hwBuf),
                             &got, pdMS_TO_TICKS(200)) != ESP_OK
            || got < sizeof(hwBuf)) continue;

        // ── IDLE: feed WakeNet (gain=1, no NS) ────────────────────
        if (bits & EV_IDLE) {
            downsample_3x(hwBuf, pcm, 1);
            if (wakeword_feed(pcm, FRAME_SAMPLES)) {
                ESP_LOGI(TAG, "Wake word → LISTENING");
                phase       = WAIT_ONSET;
                frameCnt    = 0;
                listenStart = now_ms();
                preRollEnd  = now_ms() + PRE_ROLL_MS;
                trailStart  = 0;
                ns_floor  = 0.005f;  // ← thấp hơn, không aggressive
                ns_smooth = 0.02f;
                setState(EV_LISTENING);
            }
            continue;
        }

        // ── LISTENING ─────────────────────────────────────────────
        if (!(bits & EV_LISTENING)) continue;

        // 1. Downsample + gain
        downsample_3x(hwBuf, pcm, MIC_GAIN);

        // 2. Noise suppression
        ns_process(pcm, FRAME_SAMPLES);

        // 3. VAD
        float    rms     = calc_rms(pcm, FRAME_SAMPLES);
        bool     voice   = (rms >= VAD_RMS_THRESHOLD);
        uint32_t elapsed = now_ms() - listenStart;

        // ── Pha 1: pre-roll + chờ giọng ──────────────────────────
        if (phase == WAIT_ONSET) {
            if (now_ms() < preRollEnd) continue;
            if (voice) {
                ESP_LOGI(TAG, "Onset RMS=%.4f", rms);
                phase = RECORDING; frameCnt = 0;
            } else if (elapsed >= ONSET_TIMEOUT_MS) {
                ESP_LOGI(TAG, "Timeout → IDLE");
                setState(EV_IDLE);
                phase = WAIT_ONSET;
            }
            continue;
        }

        // 4. Stream PCM frame ngay (cả RECORDING lẫn TRAILING)
        if (wsConnected) {
            ws_send_pcm(pcm, FRAME_SAMPLES);
            frameCnt++;
            ESP_LOGV(TAG, "frame %lu RMS=%.4f", (unsigned long)frameCnt, rms);
        }

        // ── Pha 2: đang ghi ───────────────────────────────────────
        if (phase == RECORDING) {
            if (!voice) { phase = TRAILING; trailStart = now_ms(); }
            if (frameCnt >= MAX_FRAMES) goto eos;
            continue;
        }

        // ── Pha 3: trailing silence ───────────────────────────────
        if (phase == TRAILING) {
            if (voice) {
                phase = RECORDING; trailStart = 0;
            } else if (now_ms() - trailStart >= TRAILING_SILENCE_MS
                       || frameCnt >= MAX_FRAMES) {
                goto eos;
            }
            continue;
        }

        // ── EOS ───────────────────────────────────────────────────
        eos:
        ESP_LOGI(TAG, "EOS — %lu frames / %lu ms",
                 (unsigned long)frameCnt,
                 (unsigned long)(frameCnt * 20));

        if (wsConnected) setState(EV_WAITING);
        else             setState(EV_IDLE);

        // Reset
        phase     = WAIT_ONSET;
        frameCnt  = 0;
        listenStart = trailStart = preRollEnd = 0;
        memset(aa_history, 0, sizeof(aa_history));
        ns_floor = ns_smooth = 0.02f;
    }

    vTaskDelete(NULL);
}