/**
 * i2s_driver.cpp — IDF v5.x New I2S Driver (i2s_std)
 *
 * Legacy API (i2s_driver_install / i2s_set_pin) đã bị xóa khỏi IDF v5.x.
 * New API dùng i2s_new_channel() + i2s_channel_init_std_mode() + handle.
 *
 * RX: mic INMP441/SPH0645  (I2S_NUM_0, Philips standard, 16kHz 16-bit mono)
 * TX: amp MAX98357/NS4168  (I2S_NUM_1, Philips standard, 16kHz 16-bit mono)
 */

#include "i2s_driver.h"
#include <esp_log.h>

static const char* TAG = "I2S";

// ─── Channel handles ─────────────────────────────────────────────
i2s_chan_handle_t rx_chan = nullptr;
i2s_chan_handle_t tx_chan = nullptr;

// ─── RX (mic) ────────────────────────────────────────────────────
void i2s_setup_rx(void) {
    // 1. Tạo channel RX trên I2S_NUM_0
    i2s_chan_config_t chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(
        I2S_NUM_0, I2S_ROLE_MASTER);
    chan_cfg.dma_desc_num  = 8;
    chan_cfg.dma_frame_num = MIC_CHUNK;
    ESP_ERROR_CHECK(i2s_new_channel(&chan_cfg, NULL, &rx_chan));

    // 2. Cấu hình Standard I2S mode (Philips)
    i2s_std_config_t std_cfg = {
        .clk_cfg  = I2S_STD_CLK_DEFAULT_CONFIG(SAMPLE_RATE),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(
                        I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO),
        .gpio_cfg = {
            .mclk = I2S_GPIO_UNUSED,
            .bclk = (gpio_num_t)PIN_MIC_SCK,
            .ws   = (gpio_num_t)PIN_MIC_WS,
            .dout = I2S_GPIO_UNUSED,
            .din  = (gpio_num_t)PIN_MIC_SD,
            .invert_flags = {
                .mclk_inv = false,
                .bclk_inv = false,
                .ws_inv   = false,
            },
        },
    };
    // INMP441 gửi data trên slot LEFT — chọn slot phù hợp
    std_cfg.slot_cfg.slot_mask = I2S_STD_SLOT_LEFT;

    ESP_ERROR_CHECK(i2s_channel_init_std_mode(rx_chan, &std_cfg));
    ESP_ERROR_CHECK(i2s_channel_enable(rx_chan));
    ESP_LOGI(TAG, "RX (mic) ready @ %d Hz", SAMPLE_RATE);
}

// ─── TX (speaker) ────────────────────────────────────────────────
void i2s_setup_tx(void) {
    // 1. Tạo channel TX trên I2S_NUM_1
    i2s_chan_config_t chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(
        I2S_NUM_1, I2S_ROLE_MASTER);
    chan_cfg.dma_desc_num  = 8;
    chan_cfg.dma_frame_num = PLAY_DMA_LEN;
    chan_cfg.auto_clear    = true;   // fill silence khi DMA rỗng (chống noise)
    ESP_ERROR_CHECK(i2s_new_channel(&chan_cfg, &tx_chan, NULL));

    // 2. Cấu hình Standard I2S mode
    i2s_std_config_t std_cfg = {
        .clk_cfg  = I2S_STD_CLK_DEFAULT_CONFIG(SAMPLE_RATE),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(
                        I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO),
        .gpio_cfg = {
            .mclk = I2S_GPIO_UNUSED,
            .bclk = (gpio_num_t)PIN_SPK_BCLK,
            .ws   = (gpio_num_t)PIN_SPK_LRC,
            .dout = (gpio_num_t)PIN_SPK_DOUT,
            .din  = I2S_GPIO_UNUSED,
            .invert_flags = {
                .mclk_inv = false,
                .bclk_inv = false,
                .ws_inv   = false,
            },
        },
    };

    ESP_ERROR_CHECK(i2s_channel_init_std_mode(tx_chan, &std_cfg));
    ESP_ERROR_CHECK(i2s_channel_enable(tx_chan));
    ESP_LOGI(TAG, "TX (speaker) ready @ %d Hz", SAMPLE_RATE);
}

void i2s_setup_all(void) {
    i2s_setup_rx();
    i2s_setup_tx();
}