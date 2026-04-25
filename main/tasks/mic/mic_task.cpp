/**
 * mic_task.cpp
 *
 * Luồng hoạt động:
 *  1. IDLE   → đọc mic liên tục → feed vào WakeNet
 *              Khi wake word detected → setState(EV_LISTENING)
 *
 *  2. LISTENING → ghi âm RECORD_SECONDS giây vào sendBuf
 *                 Nếu có giọng nói → ws.sendBIN() → setState(EV_WAITING)
 *                 Nếu im lặng → quay về EV_IDLE
 *
 *  3. WAITING / PLAYING → dừng mic, clear buffer, chờ
 */

#include "mic_task.h"
#include "../../app/app_state.h"
#include "../../driver/i2s_driver.h"   // rx_chan, SAMPLE_RATE, MIC_CHUNK
#include "../../wake_words/wk.h"
#include "../../tasks/websocket/ws_task.h"

// IDF v5.x: dùng i2s_channel_read() qua handle rx_chan
// KHÔNG include <driver/i2s.h> (đã bị xóa)
#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <esp_heap_caps.h>
#include <string.h>
#include <stdlib.h>

static const char* TAG = "MicTask";

// Send buffer: 3 giây audio @ 16kHz 16-bit = 96,000 bytes
#define SEND_BUF_SIZE  (SAMPLE_RATE * 2 * RECORD_SECONDS)

// ─── Voice Activity Detection (VAD đơn giản) ────────────────────
static bool has_voice(const int16_t* buf, size_t samples,
                      int16_t threshold) {
    for (size_t i = 0; i < samples; i++) {
        if (buf[i] > threshold || buf[i] < -threshold)
            return true;
    }
    return false;
}

// ─── MicTask ────────────────────────────────────────────────────
void mic_task(void* arg) {
    ESP_LOGI(TAG, "started");

    // Khởi tạo WakeNet (cần PSRAM trên S3)
    if (!wakeword_init()) {
        ESP_LOGE(TAG, "WakeNet init failed! Task will not run.");
        vTaskDelete(NULL);
        return;
    }

    // Allocate send buffer trong PSRAM nếu có
    uint8_t* sendBuf = (uint8_t*)heap_caps_malloc(
        SEND_BUF_SIZE, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!sendBuf) {
        // Fallback về internal RAM
        sendBuf = (uint8_t*)malloc(SEND_BUF_SIZE);
    }
    if (!sendBuf) {
        ESP_LOGE(TAG, "Cannot allocate sendBuf (%d bytes)!", SEND_BUF_SIZE);
        vTaskDelete(NULL);
        return;
    }

    static int16_t chunkBuf[MIC_CHUNK];
    uint32_t sendBufPos = 0;
    uint32_t lastSendMs = 0;

    while (true) {
        EventBits_t bits = xEventGroupGetBits(stateEvent);

        // ── WAITING hoặc PLAYING: nhường CPU hoàn toàn ────────
        if (bits & (EV_WAITING | EV_PLAYING)) {
            sendBufPos = 0;
            lastSendMs = 0;
            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }

        // ── Đọc mic ───────────────────────────────────────────
        // Timeout = 100ms: đủ dài để FreeRTOS scheduler chạy IDLE task
        // Trong 100ms @ 16kHz: 1600 samples = đủ cho WakeNet feed nhiều lần
        size_t bytesRead = 0;
        esp_err_t err = i2s_channel_read(rx_chan, chunkBuf, sizeof(chunkBuf),
                                         &bytesRead, pdMS_TO_TICKS(100));

        // i2s_channel_read với timeout dài sẽ tự yield — không cần delay thêm
        // nhưng nếu read lỗi hoặc 0 bytes thì yield ngắn để tránh busy loop
        if (err != ESP_OK || bytesRead == 0) {
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }

        size_t samplesRead = bytesRead / sizeof(int16_t);

        // ── IDLE: chạy WakeNet ────────────────────────────────
        if (bits & EV_IDLE) {
            if (wakeword_feed(chunkBuf, samplesRead)) {
                ESP_LOGI(TAG, "Wake word! → LISTENING");
                sendBufPos = 0;
                lastSendMs = xTaskGetTickCount() * portTICK_PERIOD_MS;
                setState(EV_LISTENING);
            }
            // KHÔNG delay thêm — i2s_channel_read đã yield đủ
            continue;
        }

        // ── LISTENING: ghi âm vào sendBuf ────────────────────
        if (bits & EV_LISTENING) {
            if (lastSendMs == 0)
                lastSendMs = xTaskGetTickCount() * portTICK_PERIOD_MS;

            size_t toCopy = bytesRead;
            if (sendBufPos + toCopy > SEND_BUF_SIZE)
                toCopy = SEND_BUF_SIZE - sendBufPos;
            memcpy(sendBuf + sendBufPos, chunkBuf, toCopy);
            sendBufPos += toCopy;

            uint32_t now  = xTaskGetTickCount() * portTICK_PERIOD_MS;
            bool timeUp   = (now - lastSendMs) >= (RECORD_SECONDS * 1000UL);
            bool bufFull  = (sendBufPos >= SEND_BUF_SIZE);

            if (wsConnected && (timeUp || bufFull)) {
                if (has_voice((int16_t*)sendBuf,
                              sendBufPos / sizeof(int16_t),
                              VOICE_THRESHOLD)) {
                    ESP_LOGI(TAG, "Sending %lu bytes", (unsigned long)sendBufPos);
                    ws_send_binary(sendBuf, sendBufPos);
                    setState(EV_WAITING);
                } else {
                    ESP_LOGI(TAG, "Silence after wake — back to IDLE");
                    setState(EV_IDLE);
                }
                sendBufPos = 0;
                lastSendMs = 0;
            }
        }
        // KHÔNG có vTaskDelay ở cuối — i2s_channel_read đã block đủ
    }

    // Không bao giờ đến đây nhưng để compiler vui
    free(sendBuf);
    vTaskDelete(NULL);
}