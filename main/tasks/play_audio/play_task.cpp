#include "play_task.h"
#include "../../app/app_state.h"
#include "../../driver/i2s_driver.h"

#include <driver/gpio.h>
#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <stdlib.h>

static const char* TAG = "PlayTask";
// Áp dụng volume 
static void apply_volume(uint8_t* data, size_t len, uint8_t vol) {
    if (vol >= 100) return;
    int16_t* samples = (int16_t*)data;
    size_t   count   = len / 2;
    for (size_t i = 0; i < count; i++) {
        int32_t s = (int32_t)samples[i] * vol / 100;
        // clamp
        if (s >  32767) s =  32767;
        if (s < -32768) s = -32768;
        samples[i] = (int16_t)s;
    }
}

void play_task(void* arg) {
    ESP_LOGI(TAG, "started");

    gpio_config_t io = {};
    io.pin_bit_mask = (1ULL << PIN_SPK_SD_EN);
    io.mode         = GPIO_MODE_OUTPUT;
    gpio_config(&io);

    gpio_set_level((gpio_num_t)PIN_SPK_SD_EN, 0); // amp off

    bool ampOn = false;

    while (true) {
        AudioChunk chunk;

        if (xQueueReceive(playQueue, &chunk, portMAX_DELAY) != pdTRUE)
            continue;

        // ================= END =================
        if (chunk.isEnd) {
            ESP_LOGI(TAG, "END");

            vTaskDelay(pdMS_TO_TICKS(300));

            gpio_set_level((gpio_num_t)PIN_SPK_SD_EN, 0);
            ampOn = false;


            // i2s_channel_disable(tx_chan);
            // i2s_channel_enable(tx_chan);

            setState(EV_IDLE);
            continue;
        }

        // ================= AMP ON =================
        if (!ampOn) {
            // Ghi vài frame silence để amp ổn định trước
            int16_t silence[64] = {};
            size_t w = 0;
            i2s_channel_write(tx_chan, silence, sizeof(silence), &w, pdMS_TO_TICKS(100));

            gpio_set_level((gpio_num_t)PIN_SPK_SD_EN, 1);
            vTaskDelay(pdMS_TO_TICKS(50));
            ampOn = true;
        }

        // ================= WRITE =================
        apply_volume(chunk.data, chunk.len, VOLUME_SCALE);

        size_t written = 0;

        esp_err_t err = i2s_channel_write(
            tx_chan,
            chunk.data,
            chunk.len,
            &written,
            portMAX_DELAY
        );

        if (err != ESP_OK) {
            ESP_LOGE(TAG, "write err=%d", err);
        }

        free(chunk.data);
    }
}