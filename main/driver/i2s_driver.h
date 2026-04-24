#pragma once

// IDF v5.x: legacy driver/i2s.h đã bị xóa.
// Dùng new driver: i2s_std.h (Standard mode = I2S Philips)
#include <driver/i2s_std.h>
#include <driver/gpio.h>

// ─── Pin map ────────────────────────────────
// MIC (INMP441 / SPH0645 — I2S port 0)
#define PIN_MIC_SD       6
#define PIN_MIC_WS       4
#define PIN_MIC_SCK      5

// SPEAKER (MAX98357 / NS4168 — I2S port 1)
#define PIN_SPK_BCLK    15
#define PIN_SPK_LRC     16
#define PIN_SPK_DOUT     7
#define PIN_SPK_SD_EN   46   // amp enable (HIGH=on, LOW=mute)

// ─── Audio params ───────────────────────────
#define SAMPLE_RATE      16000
#define MIC_CHUNK        512    // frames per i2s_channel_read call
#define PLAY_DMA_LEN     512

// ─── Channel handles (dùng trong mic_task / play_task) ──────────
// Khai báo extern — định nghĩa trong i2s_driver.cpp
extern i2s_chan_handle_t rx_chan;   // mic channel
extern i2s_chan_handle_t tx_chan;   // speaker channel

void i2s_setup_rx(void);
void i2s_setup_tx(void);
void i2s_setup_all(void);