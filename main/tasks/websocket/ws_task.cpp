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

static esp_websocket_client_handle_t s_client  = nullptr;
static SemaphoreHandle_t             s_ws_mutex = nullptr;

#define WAIT_TIMEOUT_MS      15000

// ─── Reconnect config ────────────────────────────────────────────
#define RECONNECT_DELAY_MIN_MS   3000   // lần đầu chờ 3s
#define RECONNECT_DELAY_MAX_MS  30000   // tối đa 30s
#define RECONNECT_BACKOFF_MULT      2   // mỗi lần x2

static uint32_t s_reconnect_delay_ms = RECONNECT_DELAY_MIN_MS;
static uint32_t s_last_disconnect_ms = 0;
static bool     s_reconnecting       = false;
static char     s_uri[64]            = {};

static uint8_t* s_frag_buf    = nullptr;
static size_t   s_frag_total  = 0;
static size_t   s_frag_filled = 0;

// ─── Forward declare ─────────────────────────────────────────────
static void do_connect(void);

// ─── WebSocket event handler ─────────────────────────────────────
static void ws_event_handler(void* arg, esp_event_base_t base,
                              int32_t event_id, void* event_data)
{
    esp_websocket_event_data_t* d = (esp_websocket_event_data_t*)event_data;

    switch (event_id) {

    case WEBSOCKET_EVENT_CONNECTED:
        ESP_LOGI(TAG, "Connected");
        wsConnected          = true;
        s_reconnecting       = false;
        s_reconnect_delay_ms = RECONNECT_DELAY_MIN_MS;  // reset backoff
        s_last_disconnect_ms = 0;
        setState(EV_IDLE);
        break;

    case WEBSOCKET_EVENT_DISCONNECTED:
        ESP_LOGW(TAG, "Disconnected");
        wsConnected          = false;
        s_reconnecting       = true;
        s_last_disconnect_ms = (uint32_t)(esp_timer_get_time() / 1000);
        setState(EV_IDLE);
        break;

    case WEBSOCKET_EVENT_DATA:
        if (d->op_code == 0x02) {
            ESP_LOGI(TAG, "data_len=%d payload_len=%d payload_offset=%d",
                 d->data_len, d->payload_len, d->payload_offset);

        // ── END signal ────────────────────────────────────────────
        if (d->payload_len == 0) {
            AudioChunk end = { nullptr, 0, true };
            xQueueSend(playQueue, &end, portMAX_DELAY);
            ESP_LOGI(TAG, "Audio END signal");
            break;
        }

        // ── Fragment đầu: alloc buffer tổng ──────────────────────
        if (d->payload_offset == 0) {
            if (s_frag_buf) {
                ESP_LOGW(TAG, "Discard incomplete fragment %d/%d",
                        s_frag_filled, s_frag_total);
                free(s_frag_buf);
            }
            s_frag_buf    = (uint8_t*)malloc(d->payload_len);
            s_frag_total  = d->payload_len;
            s_frag_filled = 0;
            if (!s_frag_buf) {
                ESP_LOGE(TAG, "malloc fail %d bytes", d->payload_len);
                s_frag_total = 0;
                break;
            }
        }

        // ── Copy fragment vào buffer ──────────────────────────────
        if (!s_frag_buf) break;  // alloc đã fail trước đó

        if (s_frag_filled + d->data_len > s_frag_total) {
            ESP_LOGE(TAG, "Fragment overflow! filled=%d+%d > total=%d",
                    s_frag_filled, d->data_len, s_frag_total);
            free(s_frag_buf);
            s_frag_buf = nullptr;
            s_frag_total = s_frag_filled = 0;
            break;
        }
        memcpy(s_frag_buf + s_frag_filled, d->data_ptr, d->data_len);
        s_frag_filled += d->data_len;

        // ── Chưa đủ → chờ tiếp ───────────────────────────────────
        if (s_frag_filled < s_frag_total) break;

        // ── Đủ rồi → push 1 chunk hoàn chỉnh ────────────────────
        AudioChunk chunk = { s_frag_buf, s_frag_total, false };
        if (xQueueSend(playQueue, &chunk, pdMS_TO_TICKS(500)) != pdTRUE) {
            ESP_LOGW(TAG, "Queue full, drop chunk %d bytes", s_frag_total);
            free(s_frag_buf);
        } else {
            EventBits_t evbits = xEventGroupGetBits(stateEvent);
            if (!(evbits & EV_PLAYING)) {
                setState(EV_PLAYING);
                ESP_LOGI(TAG, "→ PLAYING");
            }
        }
        // KHÔNG free s_frag_buf — play_task sẽ free
        s_frag_buf    = nullptr;
        s_frag_total  = 0;
        s_frag_filled = 0;
        } else if (d->op_code == 0x01 && d->data_len > 0) {
            char tmp[DISPLAY_TEXT_MAX] = {};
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
        // Trigger reconnect nếu chưa đang reconnect
        if (!s_reconnecting) {
            wsConnected          = false;
            s_reconnecting       = true;
            s_last_disconnect_ms = (uint32_t)(esp_timer_get_time() / 1000);
        }
        break;

    default:
        break;
    }
}

// ─── Tạo mới client và connect ───────────────────────────────────
static void do_connect(void) {
    // Dừng + destroy client cũ nếu còn
    if (s_client) {
        esp_websocket_client_stop(s_client);
        esp_websocket_client_destroy(s_client);
        s_client = nullptr;
    }

    ESP_LOGI(TAG, "Connecting to %s (retry delay was %lums)",
             s_uri, (unsigned long)s_reconnect_delay_ms);

    esp_websocket_client_config_t cfg = {};
    cfg.uri                    = s_uri;
    cfg.reconnect_timeout_ms   = 0;      // tắt auto-reconnect của SDK
    cfg.network_timeout_ms     = 8000;
    cfg.buffer_size            = 8192;

    s_client = esp_websocket_client_init(&cfg);
    esp_websocket_register_events(s_client, WEBSOCKET_EVENT_ANY,
                                  ws_event_handler, NULL);
    esp_websocket_client_start(s_client);
}

// ─── Public: gửi binary ──────────────────────────────────────────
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
    snprintf(s_uri, sizeof(s_uri), "ws://%s:%d%s", WS_HOST, WS_PORT, WS_PATH);

    // Kết nối lần đầu
    do_connect();

    uint32_t waitStart = 0;

    while (true) {
        uint32_t now_ms = (uint32_t)(esp_timer_get_time() / 1000);
        EventBits_t bits = xEventGroupGetBits(stateEvent);
        // ── Check connection ───────────────────────────────────────────
        if (!esp_websocket_client_is_connected(s_client)) {
            if (!s_reconnecting) {
                ESP_LOGW(TAG, "WS dead → reconnect");

                wsConnected = false;
                s_reconnecting = true;
                s_last_disconnect_ms = now_ms;
            }
        }
        // ── Reconnect logic ──────────────────────────────────────
        if (s_reconnecting && s_last_disconnect_ms > 0) {
            uint32_t elapsed = now_ms - s_last_disconnect_ms;
            if (elapsed >= s_reconnect_delay_ms) {
                ESP_LOGI(TAG, "Reconnecting after %lums...",
                         (unsigned long)elapsed);

                do_connect();

                // Exponential backoff
                s_reconnect_delay_ms *= RECONNECT_BACKOFF_MULT;
                if (s_reconnect_delay_ms > RECONNECT_DELAY_MAX_MS)
                    s_reconnect_delay_ms = RECONNECT_DELAY_MAX_MS;

                // Reset timer để đếm từ lần thử này
                s_last_disconnect_ms = now_ms;
            }
        }

        // ── Timeout WAITING ──────────────────────────────────────
        if (bits & EV_WAITING) {
            if (waitStart == 0) waitStart = now_ms;
            if ((now_ms - waitStart) > WAIT_TIMEOUT_MS) {
                ESP_LOGW(TAG, "Server timeout → IDLE");
                setState(EV_IDLE);
                waitStart = 0;
            }
        } else {
            waitStart = 0;
        }

        vTaskDelay(pdMS_TO_TICKS(500));  // check mỗi 500ms, không spam
    }
}