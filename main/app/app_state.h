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
//  Global RTOS objects  (định nghĩa trong app_state.cpp)
// ─────────────────────────────────────────────
extern EventGroupHandle_t stateEvent;
extern QueueHandle_t      playQueue;
extern volatile bool      wsConnected;

// Helper: chuyển state an toàn (clear tất cả bits cũ, set bit mới)
static inline void setState(EventBits_t newBit) {
    xEventGroupClearBits(stateEvent,
        EV_IDLE | EV_LISTENING | EV_WAITING | EV_PLAYING);
    xEventGroupSetBits(stateEvent, newBit);
}