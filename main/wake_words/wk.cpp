/**
 * wk.cpp — Wake Word Detection via ESP-SR WakeNet
 *
 * Dependencies (thêm vào idf_component.yml):
 *   espressif/esp-sr: ">=1.3.0"
 *
 * Wake word model được chọn qua menuconfig:
 *   idf.py menuconfig → Component config → ESP Speech Recognition
 *   → WakeNet model → chọn "wakenet9_hiesp" (Hi ESP) hoặc model khác
 *
 * ESP-SR feed format: 16kHz, 16-bit, mono, 256 samples per chunk
 */

#include "wk.h"
#include <esp_log.h>
#include <esp_wn_iface.h>       // WakeNet interface
#include <esp_wn_models.h>      // Model definitions
#include <model_path.h>         // srmodel_list (auto-generated)
#include <string.h>

static const char* TAG = "WakeWord";

// ─── ESP-SR objects ──────────────────────────────────────────────
static esp_wn_iface_t*    s_wn_iface  = nullptr;
static model_iface_data_t* s_wn_model = nullptr;
static srmodel_list_t*    s_models    = nullptr;

// ESP-SR yêu cầu đúng 256 samples mỗi lần feed
#define WAKENET_SAMPLES_PER_CHUNK 512

// Internal accumulation buffer (nhận chunk bất kỳ size từ mic)
static int16_t  s_acc_buf[WAKENET_SAMPLES_PER_CHUNK];
static size_t   s_acc_pos = 0;

bool wakeword_init(void) {
    ESP_LOGI(TAG, "Loading WakeNet model...");

    // Scan các model có sẵn trong flash (sinh ra bởi ESP-SR component)
    s_models = esp_srmodel_init("model");
    if (!s_models) {
        ESP_LOGE(TAG, "No models found in partition 'model'");
        return false;
    }

    // Lấy model WakeNet đầu tiên tìm thấy
    char* wn_name = esp_srmodel_filter(s_models, ESP_WN_PREFIX, NULL);
    if (!wn_name) {
        ESP_LOGE(TAG, "No WakeNet model found");
        return false;
    }
    ESP_LOGI(TAG, "Using model: %s", wn_name);

    // Load interface và khởi tạo model
    s_wn_iface = (esp_wn_iface_t*)esp_wn_handle_from_name(wn_name);
    if (!s_wn_iface) {
        ESP_LOGE(TAG, "Failed to get WakeNet handle");
        return false;
    }

    // det_mode: 2 = normal (cân bằng FA và miss rate)
    s_wn_model = s_wn_iface->create(wn_name, DET_MODE_2CH_90);
    if (!s_wn_model) {
        ESP_LOGE(TAG, "Failed to create WakeNet model");
        return false;
    }

    int chunk = s_wn_iface->get_samp_chunksize(s_wn_model);
    ESP_LOGI(TAG, "WakeNet ready, chunk=%d samples", chunk);
    // chunk thường = 256; nếu model khác thì assert ở đây
    if (chunk != WAKENET_SAMPLES_PER_CHUNK) {
        ESP_LOGW(TAG, "Expected chunk=256, got %d — check model!", chunk);
    }

    s_acc_pos = 0;
    return true;
}

bool wakeword_feed(const int16_t* samples, size_t n_samples) {
    if (!s_wn_model || !s_wn_iface) return false;

    bool detected = false;
    size_t i = 0;

    while (i < n_samples) {
        // Nạp vào accumulation buffer
        size_t space  = WAKENET_SAMPLES_PER_CHUNK - s_acc_pos;
        size_t to_copy = (n_samples - i) < space ? (n_samples - i) : space;
        memcpy(s_acc_buf + s_acc_pos, samples + i, to_copy * sizeof(int16_t));
        s_acc_pos += to_copy;
        i         += to_copy;

        // Khi đủ 256 samples → feed vào model
        if (s_acc_pos == WAKENET_SAMPLES_PER_CHUNK) {
            int wn_state = s_wn_iface->detect(s_wn_model, s_acc_buf);
            if (wn_state > 0) {
                ESP_LOGI(TAG, "*** Wake word detected! (index=%d) ***", wn_state);
                detected  = true;
            }
            s_acc_pos = 0;
        }
    }

    return detected;
}

void wakeword_destroy(void) {
    if (s_wn_model && s_wn_iface) {
        s_wn_iface->destroy(s_wn_model);
        s_wn_model = nullptr;
        ESP_LOGI(TAG, "WakeNet model destroyed");
    }
}