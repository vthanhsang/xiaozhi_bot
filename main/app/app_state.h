#pragma once
#include <freertos/FreeRTOS.h>
#include <freertos/event_groups.h>
#include <freertos/queue.h>

// ─────────────────────────────────────────────
//  State machine bits
// ─────────────────────────────────────────────
#define EV_IDLE      BIT0   // chờ wake word
#define EV_LISTENING BIT1   // đang thu âm, sẵn sàng gửi
#define EV_WAITING   BIT2   // đã gửi, chờ server reply
#define EV_PLAYING   BIT3   // đang phát audio

// ─────────────────────────────────────────────
//  Audio chunk (WSTask → PlayTask)
// ─────────────────────────────────────────────
typedef struct {
    uint8_t* data;
    size_t   len;
    bool     isEnd;   // true = server báo kết thúc stream
} AudioChunk;

// ─────────────────────────────────────────────
//  Display event (WSTask → DisplayTask)
// ─────────────────────────────────────────────
#define DISPLAY_TEXT_MAX  128

typedef enum {
    DISP_EV_STATE_CHANGE = 0,   // state thay đổi → update RoboEyes mood
    DISP_EV_RESPONSE_TEXT,      // server gửi text → in lên màn hình
    DISP_EV_WIFI_CHANGE,        // wifi on/off
} DisplayEventType;

typedef struct {
    DisplayEventType type;
    char  text[DISPLAY_TEXT_MAX]; // dùng cho DISP_EV_RESPONSE_TEXT
    bool  wifiOk;                 // dùng cho DISP_EV_WIFI_CHANGE
} DisplayEvent;

// ─────────────────────────────────────────────
//  Global RTOS objects  (định nghĩa trong app_state.cpp)
// ─────────────────────────────────────────────
extern EventGroupHandle_t stateEvent;
extern QueueHandle_t      playQueue;
extern QueueHandle_t      displayQueue;  // → DisplayTask
extern volatile bool      wsConnected;

// Helper: chuyển state an toàn
static inline void setState(EventBits_t newBit) {
    xEventGroupClearBits(stateEvent,
        EV_IDLE | EV_LISTENING | EV_WAITING | EV_PLAYING);
    xEventGroupSetBits(stateEvent, newBit);
    // Thông báo display task cập nhật mood
    DisplayEvent ev = {};
    ev.type = DISP_EV_STATE_CHANGE;
    if (displayQueue) xQueueSend(displayQueue, &ev, 0);
}