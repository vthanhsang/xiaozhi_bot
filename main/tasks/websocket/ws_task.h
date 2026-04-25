#pragma once
#include <stdint.h>
#include <stddef.h>

#define WS_HOST   "192.168.1.16"
#define WS_PORT   8000
#define WS_PATH   "/ws/audio"

/**
 * Gọi từ MicTask để gửi audio lên server.
 * Thread-safe (dùng mutex nội bộ).
 */
void ws_send_binary(const uint8_t* data, size_t len);

/** Task entry point */
void ws_task(void* arg);