#pragma once

/**
 * display_TFT.h — Xiaozhi Bot Display (LVGL + esp_lcd ST7789, 240x240)
 *
 * Layout:
 *  Y=0..23   Header  : WiFi icon (trái) | Clock HH:MM (phải)
 *  Y=24..163 Eyes    : 2 mắt bo góc animate (LVGL canvas/rect)
 *  Y=164..195 Status : icon + trạng thái (IDLE/LISTENING/...)
 *  Y=196..239 Response: text từ server, word-wrap
 *
 * Pin SPI (sửa cho đúng mạch của bạn trong display_TFT.cpp)
 */

#include "lvgl.h"
#include "../app/app_state.h"

// ── SPI + LCD pins ── SỬA CHO ĐÚNG MẠCH CỦA BẠN ────────────────
#define LCD_HOST        SPI2_HOST
#define LCD_PIXEL_CLK   40000000   // 40MHz

#define PIN_LCD_MOSI    11
#define PIN_LCD_CLK     12
#define PIN_LCD_CS      3
#define PIN_LCD_DC       10
#define PIN_LCD_RST      9
#define PIN_LCD_BL      13   // backlight (đặt -1 nếu không có)

// ── Resolution ───────────────────────────────────────────────────
#define LCD_W  240
#define LCD_H  240

// ── Layout zones (Y start, height) ───────────────────────────────
#define ZONE_HEADER_Y    0
#define ZONE_HEADER_H   24
#define ZONE_EYES_Y     24
#define ZONE_EYES_H    140
#define ZONE_STATUS_Y  164
#define ZONE_STATUS_H   32
#define ZONE_RESP_Y    196
#define ZONE_RESP_H     44

// Task entry — gọi từ main sau display_init()
void display_init(void);
void display_task(void* arg);