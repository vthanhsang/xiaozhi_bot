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

i2s_chan_handle_t rx_chan = nullptr;
i2s_chan_handle_t tx_chan = nullptr;

// ─── RX (mic INMP441 @ 48kHz 32-bit) ────────────────────────────
void i2s_setup_rx(void) {
    i2s_chan_config_t chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(
        I2S_NUM_0, I2S_ROLE_MASTER);
    chan_cfg.dma_desc_num  = 8;
    chan_cfg.dma_frame_num = HW_CHUNK;   // 960 frames
    ESP_ERROR_CHECK(i2s_new_channel(&chan_cfg, NULL, &rx_chan));

    i2s_std_config_t std_cfg = {
        .clk_cfg  = I2S_STD_CLK_DEFAULT_CONFIG(HW_SAMPLE_RATE),  // 48000
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(
                        HW_BIT_WIDTH, I2S_SLOT_MODE_MONO),        // 32-bit
        .gpio_cfg = {
            .mclk = I2S_GPIO_UNUSED,
            .bclk = (gpio_num_t)PIN_MIC_SCK,
            .ws   = (gpio_num_t)PIN_MIC_WS,
            .dout = I2S_GPIO_UNUSED,
            .din  = (gpio_num_t)PIN_MIC_SD,
            .invert_flags = { false, false, false },
        },
    };
    // INMP441 output trên LEFT channel
    std_cfg.slot_cfg.slot_mask = I2S_STD_SLOT_LEFT;

    ESP_ERROR_CHECK(i2s_channel_init_std_mode(rx_chan, &std_cfg));
    ESP_ERROR_CHECK(i2s_channel_enable(rx_chan));
    ESP_LOGI(TAG, "RX ready: %dHz 32-bit mono (INMP441)", HW_SAMPLE_RATE);
}

// ─── TX (speaker @ 16kHz 16-bit) ────────────────────────────────
void i2s_setup_tx(void) {
    i2s_chan_config_t chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(
        I2S_NUM_1, I2S_ROLE_MASTER);
    chan_cfg.dma_desc_num  = 8;
    chan_cfg.dma_frame_num = PLAY_DMA_LEN;
    chan_cfg.auto_clear    = true;   // silence khi DMA rỗng
    ESP_ERROR_CHECK(i2s_new_channel(&chan_cfg, &tx_chan, NULL));

    i2s_std_config_t std_cfg = {
        .clk_cfg  = I2S_STD_CLK_DEFAULT_CONFIG(SPK_SAMPLE_RATE),  // 16000
        .slot_cfg = I2S_STD_MSB_SLOT_DEFAULT_CONFIG(
                        SPK_BIT_WIDTH, I2S_SLOT_MODE_MONO),        // 16-bit
        .gpio_cfg = {
            .mclk = I2S_GPIO_UNUSED,
            .bclk = (gpio_num_t)PIN_SPK_BCLK,
            .ws   = (gpio_num_t)PIN_SPK_LRC,
            .dout = (gpio_num_t)PIN_SPK_DOUT,
            .din  = I2S_GPIO_UNUSED,
            .invert_flags = { .mclk_inv = false,
                            .bclk_inv = false,
                            .ws_inv   = false,},
        },
    };
    ESP_ERROR_CHECK(i2s_channel_init_std_mode(tx_chan, &std_cfg));
    ESP_ERROR_CHECK(i2s_channel_enable(tx_chan));
    ESP_LOGI(TAG, "TX ready: %dHz 16-bit mono (speaker)", SPK_SAMPLE_RATE);
}

void i2s_setup_all(void) {
    i2s_setup_rx();
    i2s_setup_tx();
}