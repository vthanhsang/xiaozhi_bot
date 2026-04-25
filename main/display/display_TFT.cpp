/**
 * display_TFT.cpp — LVGL + esp_lcd ST7789, ESP-IDF v5.x
 * Fixed: gpio_num_t cast, data_endian, lvgl_port cfg, esp_random, unused vars
 */

#include "display_TFT.h"

#include <esp_log.h>
#include <esp_lcd_panel_io.h>
#include <esp_lcd_panel_vendor.h>
#include <esp_lcd_panel_ops.h>
#include <driver/spi_master.h>
#include <driver/gpio.h>
#include <esp_lvgl_port.h>
#include <esp_random.h>          // FIX: esp_random() cần header này
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <time.h>
#include <string.h>
#include <stdio.h>

static const char* TAG = "Display";

// Flag: display_init() xong mới cho display_task() chạy
static volatile bool s_lvgl_ready = false;

// ─── LVGL display handle ─────────────────────────────────────────
static lv_disp_t*  s_disp      = NULL;

// ─── LVGL objects ────────────────────────────────────────────────
static lv_obj_t*   s_lbl_time   = NULL;
static lv_obj_t*   s_wifi_icon  = NULL;
static lv_obj_t*   s_eye_l      = NULL;
static lv_obj_t*   s_eye_r      = NULL;
static lv_obj_t*   s_pupil_l    = NULL;
static lv_obj_t*   s_pupil_r    = NULL;
static lv_obj_t*   s_lbl_status = NULL;
static lv_obj_t*   s_lbl_resp   = NULL;

// FIX: chỉ giữ 1 anim handle (dùng chung cho cả 2 mắt qua cb riêng)
static lv_anim_t   s_anim_l;
static lv_anim_t   s_anim_r;

// ─── Eye geometry ────────────────────────────────────────────────
#define EYE_W         52
#define EYE_H         52
#define EYE_RADIUS    12
#define EYE_GAP       28
#define PUPIL_W       18
#define PUPIL_H       18
#define PUPIL_RADIUS   9

#define EYE_CENTER_X  (LCD_W / 2)
#define EYE_L_X       (EYE_CENTER_X - EYE_GAP/2 - EYE_W)
#define EYE_R_X       (EYE_CENTER_X + EYE_GAP/2)
#define EYE_Y         (ZONE_EYES_Y + (ZONE_EYES_H - EYE_H) / 2)

// ─── Colors ──────────────────────────────────────────────────────
#define COL_BG        lv_color_hex(0x000000)
#define COL_HEADER_BG lv_color_hex(0x111111)
#define COL_DIVIDER   lv_color_hex(0x333333)
#define COL_RESP_TEXT lv_color_hex(0xAAAAAA)

// ─── State helpers ───────────────────────────────────────────────
static lv_color_t state_to_eye_color(EventBits_t bits) {
    if (bits & EV_LISTENING) return lv_color_hex(0x00FF00);
    if (bits & EV_WAITING)   return lv_color_hex(0x00FFFF);
    if (bits & EV_PLAYING)   return lv_color_hex(0x00BFFF);
    return lv_color_hex(0xFFFFFF);
}

static const char* state_to_label(EventBits_t bits) {
    if (bits & EV_LISTENING) return LV_SYMBOL_AUDIO " Dang nghe...";
    if (bits & EV_WAITING)   return LV_SYMBOL_REFRESH " Dang xu ly...";
    if (bits & EV_PLAYING)   return LV_SYMBOL_VOLUME_MAX " Dang tra loi";
    return LV_SYMBOL_EYE_OPEN " Noi: Hi ESP";
}

// ─── Blink animation ─────────────────────────────────────────────
// FIX: bỏ cur_y (unused), dùng trực tiếp EYE_Y làm center
static void eye_height_cb(void* obj, int32_t val) {
    lv_obj_t* eye      = (lv_obj_t*)obj;
    int32_t center_y   = EYE_Y + EYE_H / 2;
    lv_obj_set_height(eye, val);
    lv_obj_set_y(eye, center_y - val / 2);
}

static void start_blink(lv_obj_t* eye, lv_anim_t* anim, uint32_t delay_ms) {
    lv_anim_init(anim);
    lv_anim_set_var(anim, eye);
    lv_anim_set_exec_cb(anim, (lv_anim_exec_xcb_t)eye_height_cb);
    lv_anim_set_values(anim, EYE_H, 4);
    lv_anim_set_time(anim, 80);
    lv_anim_set_playback_time(anim, 80);
    lv_anim_set_delay(anim, delay_ms);
    lv_anim_set_repeat_count(anim, LV_ANIM_REPEAT_INFINITE);
    lv_anim_set_repeat_delay(anim, 3000);
    lv_anim_start(anim);
}

static void stop_blink(lv_obj_t* eye) {
    lv_anim_del(eye, (lv_anim_exec_xcb_t)eye_height_cb);
    lv_obj_set_size(eye, EYE_W, EYE_H);
    lv_obj_set_y(eye, EYE_Y);
}

// ─── Apply state ─────────────────────────────────────────────────
static void ui_apply_state(EventBits_t bits) {
    lv_color_t col = state_to_eye_color(bits);
    lv_obj_set_style_bg_color(s_eye_l, col, 0);
    lv_obj_set_style_bg_color(s_eye_r, col, 0);
    lv_label_set_text(s_lbl_status, state_to_label(bits));

    if (bits & (EV_IDLE | EV_PLAYING)) {
        start_blink(s_eye_l, &s_anim_l, 0);
        start_blink(s_eye_r, &s_anim_r, 150);
    } else {
        stop_blink(s_eye_l);
        stop_blink(s_eye_r);
    }

    if (bits & EV_LISTENING) {
        lv_obj_set_size(s_eye_l, EYE_W, EYE_H + 8);
        lv_obj_set_size(s_eye_r, EYE_W, EYE_H + 8);
    }
    if (bits & EV_WAITING) {
        lv_obj_set_size(s_eye_l, EYE_W, EYE_H / 2);
        lv_obj_set_size(s_eye_r, EYE_W, EYE_H / 2);
    }
}

static void ui_update_clock(void) {
    time_t now; struct tm ti;
    time(&now); localtime_r(&now, &ti);
    char buf[8];
    if (ti.tm_year > 70)
        snprintf(buf, sizeof(buf), "%02d:%02d", ti.tm_hour, ti.tm_min);
    else
        strncpy(buf, "--:--", sizeof(buf));
    lv_label_set_text(s_lbl_time, buf);
}

// ─── UI Build ────────────────────────────────────────────────────
static void ui_build(void) {
    lv_obj_t* scr = lv_scr_act();
    lv_obj_set_style_bg_color(scr, COL_BG, 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);

    // ── Header ───────────────────────────────────────────────────
    lv_obj_t* hdr = lv_obj_create(scr);
    lv_obj_set_size(hdr, LCD_W, ZONE_HEADER_H);
    lv_obj_set_pos(hdr, 0, 0);
    lv_obj_set_style_bg_color(hdr, COL_HEADER_BG, 0);
    lv_obj_set_style_bg_opa(hdr, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(hdr, 0, 0);
    lv_obj_set_style_radius(hdr, 0, 0);
    lv_obj_set_style_pad_all(hdr, 0, 0);
    lv_obj_clear_flag(hdr, LV_OBJ_FLAG_SCROLLABLE);

    s_wifi_icon = lv_label_create(hdr);
    lv_label_set_text(s_wifi_icon, LV_SYMBOL_WIFI);
    lv_obj_set_style_text_color(s_wifi_icon, lv_color_hex(0xFF0000), 0);
    lv_obj_align(s_wifi_icon, LV_ALIGN_LEFT_MID, 6, 0);

    s_lbl_time = lv_label_create(hdr);
    lv_label_set_text(s_lbl_time, "--:--");
    lv_obj_set_style_text_color(s_lbl_time, lv_color_hex(0xFFFFFF), 0);
    lv_obj_align(s_lbl_time, LV_ALIGN_RIGHT_MID, -6, 0);

    // Divider dưới header
    lv_obj_t* div1 = lv_obj_create(scr);
    lv_obj_set_size(div1, LCD_W, 1);
    lv_obj_set_pos(div1, 0, ZONE_HEADER_H);
    lv_obj_set_style_bg_color(div1, COL_DIVIDER, 0);
    lv_obj_set_style_border_width(div1, 0, 0);
    lv_obj_set_style_radius(div1, 0, 0);

    // ── Mắt trái ─────────────────────────────────────────────────
    s_eye_l = lv_obj_create(scr);
    lv_obj_set_size(s_eye_l, EYE_W, EYE_H);
    lv_obj_set_pos(s_eye_l, EYE_L_X, EYE_Y);
    lv_obj_set_style_bg_color(s_eye_l, lv_color_hex(0xFFFFFF), 0);
    lv_obj_set_style_bg_opa(s_eye_l, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(s_eye_l, EYE_RADIUS, 0);
    lv_obj_set_style_border_width(s_eye_l, 0, 0);
    lv_obj_set_style_pad_all(s_eye_l, 0, 0);
    lv_obj_clear_flag(s_eye_l, LV_OBJ_FLAG_SCROLLABLE);

    s_pupil_l = lv_obj_create(s_eye_l);
    lv_obj_set_size(s_pupil_l, PUPIL_W, PUPIL_H);
    lv_obj_set_style_bg_color(s_pupil_l, lv_color_hex(0x000000), 0);
    lv_obj_set_style_bg_opa(s_pupil_l, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(s_pupil_l, PUPIL_RADIUS, 0);
    lv_obj_set_style_border_width(s_pupil_l, 0, 0);
    lv_obj_clear_flag(s_pupil_l, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_align(s_pupil_l, LV_ALIGN_CENTER, 0, 0);

    // ── Mắt phải ─────────────────────────────────────────────────
    s_eye_r = lv_obj_create(scr);
    lv_obj_set_size(s_eye_r, EYE_W, EYE_H);
    lv_obj_set_pos(s_eye_r, EYE_R_X, EYE_Y);
    lv_obj_set_style_bg_color(s_eye_r, lv_color_hex(0xFFFFFF), 0);
    lv_obj_set_style_bg_opa(s_eye_r, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(s_eye_r, EYE_RADIUS, 0);
    lv_obj_set_style_border_width(s_eye_r, 0, 0);
    lv_obj_set_style_pad_all(s_eye_r, 0, 0);
    lv_obj_clear_flag(s_eye_r, LV_OBJ_FLAG_SCROLLABLE);

    s_pupil_r = lv_obj_create(s_eye_r);
    lv_obj_set_size(s_pupil_r, PUPIL_W, PUPIL_H);
    lv_obj_set_style_bg_color(s_pupil_r, lv_color_hex(0x000000), 0);
    lv_obj_set_style_bg_opa(s_pupil_r, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(s_pupil_r, PUPIL_RADIUS, 0);
    lv_obj_set_style_border_width(s_pupil_r, 0, 0);
    lv_obj_clear_flag(s_pupil_r, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_align(s_pupil_r, LV_ALIGN_CENTER, 0, 0);

    // ── Divider trên status ───────────────────────────────────────
    lv_obj_t* div2 = lv_obj_create(scr);
    lv_obj_set_size(div2, LCD_W, 1);
    lv_obj_set_pos(div2, 0, ZONE_STATUS_Y);
    lv_obj_set_style_bg_color(div2, COL_DIVIDER, 0);
    lv_obj_set_style_border_width(div2, 0, 0);
    lv_obj_set_style_radius(div2, 0, 0);

    // ── Status bar ───────────────────────────────────────────────
    s_lbl_status = lv_label_create(scr);
    lv_label_set_text(s_lbl_status, LV_SYMBOL_EYE_OPEN " Noi: Hi ESP");
    lv_obj_set_style_text_color(s_lbl_status, lv_color_hex(0x888888), 0);
    lv_obj_set_width(s_lbl_status, LCD_W - 12);
    lv_obj_set_pos(s_lbl_status, 6, ZONE_STATUS_Y + 8);

    // ── Response text ─────────────────────────────────────────────
    s_lbl_resp = lv_label_create(scr);
    lv_label_set_text(s_lbl_resp, "Chao mung! Noi 'Hi ESP'...");
    lv_obj_set_style_text_color(s_lbl_resp, COL_RESP_TEXT, 0);
    lv_obj_set_width(s_lbl_resp, LCD_W - 12);
    lv_label_set_long_mode(s_lbl_resp, LV_LABEL_LONG_WRAP);
    lv_obj_set_pos(s_lbl_resp, 6, ZONE_RESP_Y + 4);

    // Start blink cho IDLE
    start_blink(s_eye_l, &s_anim_l, 0);
    start_blink(s_eye_r, &s_anim_r, 150);
}

// ─── display_init ────────────────────────────────────────────────
void display_init(void) {
    ESP_LOGI(TAG, "Init SPI + ST7789 + LVGL...");

    // 1. SPI bus
    spi_bus_config_t buscfg = {};
    buscfg.mosi_io_num      = PIN_LCD_MOSI;
    buscfg.miso_io_num      = -1;
    buscfg.sclk_io_num      = PIN_LCD_CLK;
    buscfg.quadwp_io_num    = -1;
    buscfg.quadhd_io_num    = -1;
    buscfg.max_transfer_sz  = LCD_W * 40 * sizeof(uint16_t);
    ESP_ERROR_CHECK(spi_bus_initialize(LCD_HOST, &buscfg, SPI_DMA_CH_AUTO));

    // 2. Panel IO
    esp_lcd_panel_io_handle_t io_handle = NULL;
    esp_lcd_panel_io_spi_config_t io_cfg = {};
    io_cfg.dc_gpio_num       = (gpio_num_t)PIN_LCD_DC;   // FIX: cast
    io_cfg.cs_gpio_num       = (gpio_num_t)PIN_LCD_CS;   // FIX: cast
    io_cfg.pclk_hz           = LCD_PIXEL_CLK;
    io_cfg.lcd_cmd_bits      = 8;
    io_cfg.lcd_param_bits    = 8;
    io_cfg.spi_mode          = 0;
    io_cfg.trans_queue_depth = 10;
    ESP_ERROR_CHECK(esp_lcd_new_panel_io_spi(
        (esp_lcd_spi_bus_handle_t)LCD_HOST, &io_cfg, &io_handle));

    // 3. ST7789 panel
    esp_lcd_panel_handle_t panel_handle = NULL;
    esp_lcd_panel_dev_config_t panel_cfg = {};
    panel_cfg.reset_gpio_num = (gpio_num_t)PIN_LCD_RST;  // FIX: cast
    // FIX: IDF v5.2+: rgb_endian → data_endian
    panel_cfg.data_endian    = LCD_RGB_DATA_ENDIAN_BIG;
    panel_cfg.bits_per_pixel = 16;
    ESP_ERROR_CHECK(esp_lcd_new_panel_st7789(
        io_handle, &panel_cfg, &panel_handle));

    esp_lcd_panel_reset(panel_handle);
    esp_lcd_panel_init(panel_handle);
    esp_lcd_panel_invert_color(panel_handle, true);
    esp_lcd_panel_set_gap(panel_handle, 0, 0);
    esp_lcd_panel_disp_on_off(panel_handle, true);

    // 4. Backlight
    if (PIN_LCD_BL >= 0) {
        gpio_config_t bl_cfg = {};
        bl_cfg.pin_bit_mask = (1ULL << PIN_LCD_BL);
        bl_cfg.mode         = GPIO_MODE_OUTPUT;
        gpio_config(&bl_cfg);
        gpio_set_level((gpio_num_t)PIN_LCD_BL, 1);
    }

    // 5. LVGL port init
    const lvgl_port_cfg_t lvgl_cfg = ESP_LVGL_PORT_INIT_CONFIG();
    ESP_ERROR_CHECK(lvgl_port_init(&lvgl_cfg));

    // 6. Add display
    // FIX: zero-init toàn bộ struct trước, rồi set từng field
    // tránh lỗi "missing initializer for member"
    lvgl_port_display_cfg_t disp_cfg = {};
    disp_cfg.io_handle     = io_handle;
    disp_cfg.panel_handle  = panel_handle;
    disp_cfg.buffer_size   = LCD_W * 40;
    disp_cfg.double_buffer = true;
    disp_cfg.hres          = LCD_W;
    disp_cfg.vres          = LCD_H;
    disp_cfg.monochrome    = false;
    disp_cfg.rotation.swap_xy  = false;
    disp_cfg.rotation.mirror_x = false;
    disp_cfg.rotation.mirror_y = false;
    disp_cfg.flags.buff_dma    = true;
    disp_cfg.flags.buff_spiram = false;
    disp_cfg.flags.sw_rotate   = false;    // FIX: thêm field bắt buộc
    disp_cfg.flags.full_refresh = false;   // FIX: thêm field bắt buộc
    disp_cfg.flags.direct_mode  = false;   // FIX: thêm field bắt buộc

    s_disp = lvgl_port_add_disp(&disp_cfg);

    // 7. Build UI
    lvgl_port_lock(0);
    ui_build();
    lvgl_port_unlock();

    ESP_LOGI(TAG, "Display init OK");
}

// ─── Display Task ─────────────────────────────────────────────────
void display_task(void* arg) {
    ESP_LOGI(TAG, "started");

    TickType_t lastClockTick   = xTaskGetTickCount();
    TickType_t lastEyeMoveTick = xTaskGetTickCount();

    while (true) {
        DisplayEvent ev;
        bool hasEv = (xQueueReceive(displayQueue, &ev,
                                    pdMS_TO_TICKS(50)) == pdTRUE);
        if (hasEv) {
            lvgl_port_lock(0);
            switch (ev.type) {

            case DISP_EV_STATE_CHANGE: {
                EventBits_t bits = xEventGroupGetBits(stateEvent);
                ui_apply_state(bits);
                if (bits & EV_IDLE)
                    lv_label_set_text(s_lbl_resp,
                                      "Chao mung! Noi 'Hi ESP'...");
                break;
            }
            case DISP_EV_RESPONSE_TEXT:
                lv_label_set_text(s_lbl_resp, ev.text);
                lv_obj_set_style_text_color(s_lbl_resp,
                    lv_color_hex(0xFFFFFF), 0);
                break;

            case DISP_EV_WIFI_CHANGE:
                lv_obj_set_style_text_color(s_wifi_icon,
                    ev.wifiOk ? lv_color_hex(0x00FF00)
                              : lv_color_hex(0xFF0000), 0);
                break;

            default: break;
            }
            lvgl_port_unlock();
        }

        TickType_t now = xTaskGetTickCount();

        // Update clock mỗi 30s
        if ((now - lastClockTick) >= pdMS_TO_TICKS(30000)) {
            lvgl_port_lock(0);
            ui_update_clock();
            lvgl_port_unlock();
            lastClockTick = now;
        }

        // Pupil look-around mỗi 4s (chỉ IDLE)
        if ((now - lastEyeMoveTick) >= pdMS_TO_TICKS(4000)) {
            EventBits_t bits = xEventGroupGetBits(stateEvent);
            lvgl_port_lock(0);
            if (bits & EV_IDLE) {
                // FIX: include <esp_random.h> — dùng random() thay nếu vẫn lỗi
                int8_t ox = (int8_t)((int)(esp_random() % 21) - 10);
                int8_t oy = (int8_t)((int)(esp_random() % 15) - 7);
                lv_obj_align(s_pupil_l, LV_ALIGN_CENTER, ox, oy);
                lv_obj_align(s_pupil_r, LV_ALIGN_CENTER, ox, oy);
            } else {
                lv_obj_align(s_pupil_l, LV_ALIGN_CENTER, 0, 0);
                lv_obj_align(s_pupil_r, LV_ALIGN_CENTER, 0, 0);
            }
            lvgl_port_unlock();
            lastEyeMoveTick = now;
        }

        vTaskDelay(pdMS_TO_TICKS(10));
    }
}