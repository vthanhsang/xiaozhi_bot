#include "app_state.h"

EventGroupHandle_t stateEvent   = nullptr;
QueueHandle_t      playQueue    = nullptr;
QueueHandle_t      displayQueue = nullptr;
volatile bool      wsConnected  = false;