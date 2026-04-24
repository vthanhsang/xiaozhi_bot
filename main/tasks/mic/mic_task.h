#pragma once

/**
 * MicTask — chạy trên Core 0
 *
 * State machine:
 *   EV_IDLE      → chạy WakeNet liên tục, KHÔNG gửi audio
 *   EV_LISTENING → thu âm và gửi lên WebSocket sau RECORD_SECONDS giây
 *   EV_WAITING   → dừng mic, chờ server
 *   EV_PLAYING   → dừng mic, chờ audio xong
 */

#define RECORD_SECONDS  3
#define VOICE_THRESHOLD 1500   // ngưỡng RMS phát hiện có giọng nói

void mic_task(void* arg);