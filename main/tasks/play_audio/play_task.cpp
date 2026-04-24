#include "play_task.h"
#include "../../app/app_state.h"
#include "../../driver/i2s_driver.h"

#include <driver/gpio.h>
#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <stdlib.h>

static const char* TAG = "PlayTask";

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

            vTaskDelay(pdMS_TO_TICKS(200));

            gpio_set_level((gpio_num_t)PIN_SPK_SD_EN, 0);
            ampOn = false;


            i2s_channel_disable(tx_chan);
            i2s_channel_enable(tx_chan);

            setState(EV_IDLE);
            continue;
        }

        // ================= AMP ON =================
        if (!ampOn) {
            gpio_set_level((gpio_num_t)PIN_SPK_SD_EN, 1);
            vTaskDelay(pdMS_TO_TICKS(10));
            ampOn = true;
        }

        // ================= WRITE =================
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