#pragma once
// ============================================================================
// Pocket Idea OS — CONFIGURATION (single source of truth)
// Pins/values live HERE. Wi-Fi + server address live in wifi_credentials.h
// ============================================================================

// ---------- GPIO plan ----------
// Safe: 0,1,3,4,5,6,7,10 | NEVER: 2,8,9 (strapping/RGB) 18,19 (USB) 20,21 (UART)

// OLED (SSD1306 I2C)
#define PIN_OLED_SDA   4
#define PIN_OLED_SCL   5
#define OLED_I2C_ADDR  0x3C
#define OLED_WIDTH     128
#define OLED_HEIGHT    64       // 32 if yours is the 0.91" 128x32

// Touch (TTP223-style)
#define PIN_TOUCH          1
#define TOUCH_ACTIVE_LEVEL HIGH // flip to LOW if boot log shows idle=HIGH
#define TOUCH_DEBOUNCE_MS  50
#define MIN_TOUCH_MS       150  // shorter = accidental tap, ignored

// Microphone (INMP441-style I2S, L/R pin tied to GND = left channel)
#define PIN_I2S_BCLK   6        // mic SCK -> GPIO6
#define PIN_I2S_LRCLK  7        // mic WS  -> GPIO7
#define PIN_I2S_DIN    3        // mic SD  -> GPIO3

// ---------- Audio format (WAV PCM, sent as-is to server) ----------
#define AUDIO_SAMPLE_RATE 16000
#define AUDIO_BITS        16
#define AUDIO_CHANNELS    1
#define TARGET_MAX_RECORD_S 5   // seconds; auto-reduced if heap is low
#define MIN_RECORD_MS       300 // below this = empty/invalid recording

// ---------- Upload behavior ----------
#define MAX_UPLOAD_ATTEMPTS  3        // attempts per capture before "NOT SAVED"
#define RETRY_BACKOFF_MS     1000     // wait between attempts
#define AUTO_RETRY_MS        15000    // READY-state re-send interval
#define MAX_AUTO_RETRIES     5        // total auto retries before giving up
#define UPLOAD_TIMEOUT_MS    10000    // HTTP connect+response timeout
#define WIFI_TIMEOUT_MS      15000

// ---------- Display timing ----------
#define SAVED_SHOW_MS   1500
#define ERROR_SHOW_MS   3000

#define SERIAL_BAUD 115200
