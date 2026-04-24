#include "app_state.h"

EventGroupHandle_t stateEvent  = nullptr;
QueueHandle_t      playQueue   = nullptr;
volatile bool      wsConnected = false;