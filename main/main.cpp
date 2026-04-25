/**
 * main.cpp — Xiaozhi Bot (ESP-IDF)
 *
 * Task layout:
 *   Core 0: MicTask (priority 3), WSTask (priority 4)
 *   Core 1: PlayTask (priority 5)
 *
 * State machine:
 *   IDLE → (wake word) → LISTENING → (gửi audio) → WAITING
 *        → (nhận chunk đầu) → PLAYING → (END) → IDLE
 */

#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <driver/gpio.h>

#include "app/app_state.h"
#include "driver/i2s_driver.h"
#include "network/wifi.h"
#include "tasks/mic/mic_task.h"
#include "tasks/websocket/ws_task.h"
#include "tasks/play_audio/play_task.h"
#include "display/display_TFT.h"

static const char* TAG = "Main";

extern "C" void app_main(void) {
    ESP_LOGI(TAG, "Xiaozhi Bot starting...");

    // ── 1. Khởi tạo RTOS objects ────────────────────────────────
    stateEvent = xEventGroupCreate();
    playQueue  = xQueueCreate(20, sizeof(AudioChunk));
    displayQueue = xQueueCreate(10, sizeof(DisplayEvent)); 
    // Bắt đầu ở IDLE — chờ wake word
    xEventGroupSetBits(stateEvent, EV_IDLE);

    // ── 2. I2S (mic + speaker) ──────────────────────────────────
    i2s_setup_all();

    // ── 3. WiFi ─────────────────────────────────────────────────
    wifi_init_sta();   // blocking cho đến khi có IP

    // Báo display WiFi OK
    display_init();
    DisplayEvent wifiEv = {};
    wifiEv.type   = DISP_EV_WIFI_CHANGE;
    wifiEv.wifiOk = true;
    xQueueSend(displayQueue, &wifiEv, 0);

    // ── 4. Tasks ─────────────────────────────────────────────────
    //  MicTask: Core 0, priority 3, stack 8KB
    xTaskCreatePinnedToCore(mic_task,  "MicTask",  8 * 1024,
                            NULL, 3, NULL, 0);
    //  WSTask:  Core 0, priority 4, stack 8KB
    xTaskCreatePinnedToCore(ws_task,   "WSTask",   8 * 1024,
                            NULL, 4, NULL, 0);
     // PlayTask sẽ preempt DisplayTask khi cần phát audio real-time
    xTaskCreatePinnedToCore(display_task, "DisplayTask", 6 * 1024,
                            NULL, 2, NULL, 1);

    //  PlayTask: Core 1, priority 5, stack 4KB
    xTaskCreatePinnedToCore(play_task, "PlayTask", 4 * 1024,
                            NULL, 5, NULL, 1);

    ESP_LOGI(TAG, "All tasks started. Waiting for wake word...");

    // app_main có thể kết thúc — các task tiếp tục chạy
}