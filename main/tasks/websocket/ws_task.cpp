/**
 * ws_task.cpp
 *
 * Dùng esp_websocket_client (ESP-IDF native) thay cho thư viện Arduino.
 * Nhận binary audio từ server → đẩy vào playQueue.
 * Nhận 0-byte binary → gửi END signal vào playQueue.
 *
 * ws_send_binary() có thể gọi từ bất kỳ task nào (mutex-protected).
 */

#include "ws_task.h"
#include "../../app/app_state.h"

#include <esp_websocket_client.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/semphr.h>
#include <string.h>
#include <stdlib.h>

static const char* TAG = "WSTask";

static esp_websocket_client_handle_t s_client = nullptr;
static SemaphoreHandle_t             s_ws_mutex = nullptr;

// Timeout chờ server reply (ms)
#define WAIT_TIMEOUT_MS  15000

// ─── WebSocket event handler ─────────────────────────────────────
static void ws_event_handler(void* arg, esp_event_base_t base,
                              int32_t event_id, void* event_data) {
    esp_websocket_event_data_t* d =
        (esp_websocket_event_data_t*)event_data;

    switch (event_id) {

    case WEBSOCKET_EVENT_CONNECTED:
        ESP_LOGI(TAG, "Connected");
        wsConnected = true;
        setState(EV_IDLE);
        break;

    case WEBSOCKET_EVENT_DISCONNECTED:
        ESP_LOGW(TAG, "Disconnected");
        wsConnected = false;
        setState(EV_IDLE);
        break;

    case WEBSOCKET_EVENT_DATA:
        if (d->op_code == 0x02) {   // Binary frame
            if (d->data_len == 0) {
                // Server gửi empty binary = báo hiệu END stream
                AudioChunk end = { nullptr, 0, true };
                xQueueSend(playQueue, &end, portMAX_DELAY);
                ESP_LOGI(TAG, "Audio END signal");
            } else {
                uint8_t* buf = (uint8_t*)malloc(d->data_len);
                if (!buf) {
                    ESP_LOGE(TAG, "malloc fail for chunk!");
                    break;
                }
                memcpy(buf, d->data_ptr, d->data_len);
                AudioChunk chunk = { buf, (size_t)d->data_len, false };

                if (xQueueSend(playQueue, &chunk, pdMS_TO_TICKS(500))
                    != pdTRUE) {
                    ESP_LOGW(TAG, "Queue full, drop chunk");
                    free(buf);
                } else {
                    // Chuyển sang PLAYING khi nhận chunk đầu tiên
                    EventBits_t bits = xEventGroupGetBits(stateEvent);
                    if (!(bits & EV_PLAYING)) {
                        setState(EV_PLAYING);
                        ESP_LOGI(TAG, "→ PLAYING");
                    }
                }
            }
        }else if (d->op_code == 0x01 && d->data_len > 0) {
            // Text frame = JSON từ server
            // Format: {"type":"tts_text","data":"Xin chào..."}
            // Dùng parse thủ công nhẹ, không cần cJSON
            char tmp[DISPLAY_TEXT_MAX] = {};
            // Tìm "data":"..."
            const char* key = "\"data\":\"";
            const char* p   = (const char*)memmem(d->data_ptr, d->data_len,
                                                   key, strlen(key));
            if (p) {
                p += strlen(key);
                const char* end = (const char*)memchr(p, '"',
                    d->data_len - (p - (const char*)d->data_ptr));
                if (end) {
                    size_t len = (size_t)(end - p);
                    if (len >= DISPLAY_TEXT_MAX) len = DISPLAY_TEXT_MAX - 1;
                    memcpy(tmp, p, len);
                    tmp[len] = '\0';
                    ESP_LOGI(TAG, "Response text: %s", tmp);
 
                    DisplayEvent ev = {};
                    ev.type = DISP_EV_RESPONSE_TEXT;
                    strncpy(ev.text, tmp, DISPLAY_TEXT_MAX - 1);
                    if (displayQueue) xQueueSend(displayQueue, &ev, 0);
                }
            }
        }

        break;

    case WEBSOCKET_EVENT_ERROR:
        ESP_LOGE(TAG, "WebSocket error");
        break;

    default:
        break;
    }
}

// ─── Public: gửi binary (có thể gọi từ MicTask) ─────────────────
void ws_send_binary(const uint8_t* data, size_t len) {
    if (!s_client || !wsConnected) {
        ESP_LOGW(TAG, "ws_send_binary: not connected");
        return;
    }
    if (xSemaphoreTake(s_ws_mutex, pdMS_TO_TICKS(1000)) == pdTRUE) {
        int sent = esp_websocket_client_send_bin(
            s_client, (const char*)data, len, pdMS_TO_TICKS(5000));
        if (sent < 0) {
            ESP_LOGE(TAG, "send_bin failed: %d", sent);
        } else {
            ESP_LOGI(TAG, "Sent %u bytes", (unsigned)len);
        }
        xSemaphoreGive(s_ws_mutex);
    } else {
        ESP_LOGE(TAG, "ws_send_binary: mutex timeout");
    }
}

// ─── WSTask ──────────────────────────────────────────────────────
void ws_task(void* arg) {
    ESP_LOGI(TAG, "started");

    s_ws_mutex = xSemaphoreCreateMutex();

    char uri[64];
    snprintf(uri, sizeof(uri), "ws://%s:%d%s", WS_HOST, WS_PORT, WS_PATH);

    esp_websocket_client_config_t cfg = {};
    cfg.uri              = uri;
    cfg.reconnect_timeout_ms  = 3000;
    cfg.network_timeout_ms    = 10000;
    // Tăng buffer để nhận chunk audio lớn (tối đa 4KB/frame)
    cfg.buffer_size           = 4096;

    s_client = esp_websocket_client_init(&cfg);
    esp_websocket_register_events(s_client, WEBSOCKET_EVENT_ANY,
                                  ws_event_handler, NULL);
    esp_websocket_client_start(s_client);

    // ─── Timeout WAITING ─────────────────────────────────────────
    uint32_t waitStart = 0;

    while (true) {
        EventBits_t bits = xEventGroupGetBits(stateEvent);

        if (bits & EV_WAITING) {
            if (waitStart == 0)
                waitStart = (uint32_t)(esp_timer_get_time() / 1000);
            uint32_t elapsed =
                (uint32_t)(esp_timer_get_time() / 1000) - waitStart;
            if (elapsed > WAIT_TIMEOUT_MS) {
                ESP_LOGW(TAG, "Server timeout → IDLE");
                setState(EV_IDLE);
                waitStart = 0;
            }
        } else {
            waitStart = 0;
        }

        vTaskDelay(pdMS_TO_TICKS(50));
    }
}