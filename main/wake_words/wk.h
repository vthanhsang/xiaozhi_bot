#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

// ─────────────────────────────────────────────────────────────────
//  ESP-SR Wake Word Detection
//
//  Sử dụng WakeNet + MultiNet (Espressif Speech Recognition)
//  Wake word mặc định: "Hi ESP" (English) hoặc "你好小智" (Chinese)
//
//  Cách dùng:
//    1. wakeword_init()        — gọi 1 lần khi khởi động
//    2. wakeword_feed(buf, n)  — gọi liên tục với audio 16kHz 16-bit mono
//    3. wakeword_destroy()     — giải phóng khi không dùng
//
//  Lưu ý: ESP-SR yêu cầu PSRAM (ESP32-S3 với 8MB PSRAM là lý tưởng)
// ─────────────────────────────────────────────────────────────────

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Khởi tạo WakeNet model.
 *        Phải gọi trước wakeword_feed().
 * @return true nếu init thành công
 */
bool wakeword_init(void);

/**
 * @brief Nạp audio samples vào detector.
 *        ESP-SR yêu cầu đúng 256 samples (512 bytes) mỗi lần gọi.
 *
 * @param samples  Con trỏ đến buffer int16_t PCM 16kHz mono
 * @param n_samples Số samples (phải = 256)
 * @return true nếu wake word được phát hiện
 */
bool wakeword_feed(const int16_t* samples, size_t n_samples);

/**
 * @brief Giải phóng model (gọi khi cần tiết kiệm RAM, ví dụ khi đang playing)
 */
void wakeword_destroy(void);

#ifdef __cplusplus
}
#endif