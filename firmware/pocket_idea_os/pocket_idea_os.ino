// ============================================================================
// Pocket Idea OS — V1 firmware
// READY -> REC (hold touch) -> SENDING -> SAVED / ERR -> READY
// Records I2S audio to RAM, POSTs WAV to laptop, shows ACK status on OLED.
// Non-blocking touch handling; failed uploads retained and retried.
// ============================================================================

#include <Arduino.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "ESP_I2S.h"
#include "config.h"
#include "wifi_credentials.h"   // local file, gitignored (copy from example)

// ---------------- Objects ----------------
Adafruit_SSD1306 display(OLED_WIDTH, OLED_HEIGHT, &Wire, -1);
I2SClass i2s;
WiFiClient netClient;

// ---------------- State machine ----------------
enum State : uint8_t { ST_READY, ST_RECORDING, ST_SENDING, ST_SAVED, ST_ERROR };
State state = ST_READY;
const char* errLine = "";        // small text under ERROR/READY
unsigned long stateUntilMs = 0;  // auto-return timer for SAVED/ERROR

// ---------------- Touch debounce ----------------
bool touchStable = false, touchRawPrev = false;
unsigned long debounceAtMs = 0;

// ---------------- Audio buffer (allocated after WiFi up) ----------------
uint8_t* wavBuf = nullptr;
size_t   wavCap = 0;        // total bytes incl. 44-byte WAV header
size_t   wavLen = 0;        // bytes valid at send time (header + PCM)
int      maxRecordMs = 0;   // actual cap after adaptive allocation
bool     i2sActive = false;
unsigned long recStartMs = 0, lastDrawMs = 0;
unsigned long zeroSinceMs = 0;  // mic-dead detection

// ---------------- Upload bookkeeping ----------------
bool pendingUpload = false;     // WAV still in buffer, needs (re)send
unsigned long nextRetryMs = 0;
uint8_t attemptsThisCapture = 0, autoRetries = 0;
uint32_t recCounter = 0;
String deviceId;

// ---------------- Display ----------------
void drawCentered(int16_t y, const char* text, uint8_t size) {
  display.setTextSize(size);
  display.setTextColor(SSD1306_WHITE);
  int16_t x1, y1; uint16_t w, h;
  display.getTextBounds(text, 0, 0, &x1, &y1, &w, &h);
  display.setCursor((int16_t)(OLED_WIDTH - w) / 2, y);
  display.print(text);
}
void drawStatus(const char* big, const char* small = nullptr) {
  display.clearDisplay();
  if (small && small[0]) {
    drawCentered(4, big, 3);
    drawCentered(44, small, 1);
  } else {
    drawCentered((OLED_HEIGHT - 24) / 2, big, 3);
  }
  display.display();
}
void showError(const char* msg, unsigned long ms = ERROR_SHOW_MS) {
  state = ST_ERROR;
  errLine = msg;
  stateUntilMs = millis() + ms;
  Serial.printf("[STATE] ERROR: %s\n", msg);
  drawStatus("ERR", msg);
}

// ---------------- WAV header (44 bytes, PCM16 mono) ----------------
static void putU32(uint8_t* p, uint32_t v) { p[0]=v; p[1]=v>>8; p[2]=v>>16; p[3]=v>>24; }
static void putU16(uint8_t* p, uint16_t v) { p[0]=v; p[1]=v>>8; }
static void writeWavHeader(uint8_t* b, uint32_t pcmBytes) {
  uint32_t br = AUDIO_SAMPLE_RATE * AUDIO_CHANNELS * (AUDIO_BITS / 8);
  memcpy(b, "RIFF", 4); putU32(b+4, 36 + pcmBytes); memcpy(b+8, "WAVE", 4);
  memcpy(b+12, "fmt ", 4); putU32(b+16, 16); putU16(b+20, 1);      // PCM
  putU16(b+22, AUDIO_CHANNELS); putU32(b+24, AUDIO_SAMPLE_RATE);
  putU32(b+28, br); putU16(b+32, AUDIO_CHANNELS * (AUDIO_BITS/8));
  putU16(b+34, AUDIO_BITS); memcpy(b+36, "data", 4); putU32(b+40, pcmBytes);
}

// ---------------- Recording ----------------
void startRecording() {
  wavLen = 44;                       // reserve header, fill later
  recStartMs = millis();
  lastDrawMs = recStartMs;
  zeroSinceMs = 0;

  i2s.setPins(PIN_I2S_BCLK, PIN_I2S_LRCLK, -1, PIN_I2S_DIN);
  bool ok = i2s.begin(I2S_MODE_STD, AUDIO_SAMPLE_RATE,
                      I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO,
                      I2S_STD_SLOT_LEFT);
  if (!ok) {
    showError("I2S INIT FAIL");
    return;
  }
  i2sActive = true;
  i2s.setTimeout(100);               // readBytes gives up after 100 ms
  state = ST_RECORDING;
  Serial.printf("[STATE] REC (heap %u bytes free)\n", (unsigned)ESP.getFreeHeap());
  drawStatus("REC", "0s");
}

void stopRecordingAndQueueUpload() {
  if (i2sActive) { i2s.end(); i2sActive = false; }
  unsigned long durMs = millis() - recStartMs;
  size_t pcmBytes = wavLen - 44;

  if (durMs < MIN_RECORD_MS || pcmBytes == 0) {
    wavLen = 44;
    showError("TOO SHORT", 1500);
    return;
  }
  writeWavHeader(wavBuf, (uint32_t)pcmBytes);   // finalize header
  pendingUpload = true;
  attemptsThisCapture = 0;
  autoRetries = 0;
  recCounter++;
  Serial.printf("[STATE] captured %lu ms, %u bytes PCM -> queued for upload\n",
                durMs, (unsigned)pcmBytes);
  state = ST_SENDING;
  nextRetryMs = millis();            // first attempt right now
}

// ---------------- Upload ----------------
// Returns: 1 = server ACKed, 0 = failed (network/server), -1 = rejected (4xx)
int attemptUpload() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[WIFI] not connected, reconnecting...");
    WiFi.disconnect(); WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    unsigned long t0 = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - t0 < WIFI_TIMEOUT_MS) delay(100);
    if (WiFi.status() != WL_CONNECTED) return 0;
  }

  String url = String("http://") + SERVER_HOST + ":" + SERVER_PORT + "/upload";
  String reqId = deviceId + "-" + String(recCounter) + "-" + String(millis());

  HTTPClient http;
  http.setConnectTimeout(UPLOAD_TIMEOUT_MS);
  http.setTimeout(UPLOAD_TIMEOUT_MS);
  http.begin(netClient, url);
  http.addHeader("Content-Type", "audio/wav");
  http.addHeader("X-Request-ID", reqId);
  int code = http.POST(wavBuf, wavLen);
  String body = http.getString();
  http.end();

  Serial.printf("[UPLOAD] HTTP %d, %u bytes, req %s\n", code, (unsigned)wavLen, reqId.c_str());
  if (code == 200 && body.indexOf("\"ok\":true") >= 0) return 1;
  if (code >= 400 && code < 500) return -1;   // permanent: don't retry
  return 0;                                    // network/5xx: retry
}

// ---------------- Wi-Fi ----------------
void connectWifi() {
  drawStatus("READY", "wifi...");
  Serial.printf("[WIFI] connecting to %s", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < WIFI_TIMEOUT_MS) {
    delay(250); Serial.print(".");
  }
  Serial.println();
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("[WIFI] OK, IP=%s, heap=%u\n",
                  WiFi.localIP().toString().c_str(), (unsigned)ESP.getFreeHeap());
  } else {
    Serial.println("[WIFI] FAILED — will retry before each upload");
  }
}

// ---------------- Setup ----------------
void setup() {
  Serial.begin(SERIAL_BAUD);
  delay(300);

  pinMode(PIN_TOUCH, INPUT);
  bool raw = digitalRead(PIN_TOUCH) == HIGH;
  touchStable = touchRawPrev = raw;

  deviceId = String((uint32_t)(ESP.getEfuseMac() >> 24), HEX);

  Serial.println("=================================================");
  Serial.println("[Pocket Idea OS] V1 full firmware");
  Serial.printf("  Free heap at boot: %u bytes\n", (unsigned)ESP.getFreeHeap());

  // OLED (touch logging continues even if OLED missing)
  Wire.begin(PIN_OLED_SDA, PIN_OLED_SCL);
  bool oledOk = display.begin(SSD1306_SWITCHCAPVCC, OLED_I2C_ADDR);
  if (!oledOk) Serial.println("[ERROR] SSD1306 not found at 0x3C — check wiring.");
  if (oledOk) drawStatus("READY");

  // Wi-Fi BEFORE buffer allocation, so we size the buffer to what's left.
  connectWifi();

  // Adaptive buffer: shrink target until malloc succeeds with headroom.
  const int candidates[] = {TARGET_MAX_RECORD_S, 4, 3, 2}; // seconds
  const size_t need = 44 + (size_t)AUDIO_SAMPLE_RATE * (AUDIO_BITS/8) * 1; // 1s unit
  for (int s : candidates) {
    size_t want = 44 + (size_t)AUDIO_SAMPLE_RATE * (AUDIO_BITS/8) * s;
    uint8_t* p = (uint8_t*)malloc(want);
    if (p && ESP.getFreeHeap() > need * 2) {   // keep >=2s headroom
      wavBuf = p; wavCap = want; maxRecordMs = s * 1000;
      break;
    }
    if (p) free(p);
  }
  if (!wavBuf) {
    Serial.println("[FATAL] cannot allocate audio buffer even at 2 s.");
    while (true) { drawStatus("ERR", "no memory"); delay(1000); }
  }
  Serial.printf("[AUDIO] buffer %u bytes, max record %d s, heap now %u\n",
                (unsigned)wavCap, maxRecordMs/1000, (unsigned)ESP.getFreeHeap());
  Serial.println("=================================================");

  state = ST_READY;
  drawStatus("READY");
  Serial.println("[STATE] READY");
}

// ---------------- Loop ----------------
void loop() {
  unsigned long now = millis();

  // --- Touch debounce (runs every pass; edges acted on per-state) ---
  bool raw = digitalRead(PIN_TOUCH) == TOUCH_ACTIVE_LEVEL;
  if (raw != touchRawPrev) { touchRawPrev = raw; debounceAtMs = now; }
  bool pressed = false, released = false;
  if (raw != touchStable && (now - debounceAtMs) >= TOUCH_DEBOUNCE_MS) {
    touchStable = raw;
    pressed = touchStable;
    released = !touchStable;
  }

  // --- State timers ---
  if ((state == ST_SAVED || state == ST_ERROR) && now >= stateUntilMs) {
    state = ST_READY;
    errLine = "";
    drawStatus("READY");
    Serial.println("[STATE] READY");
  }

  // --- Touch actions ---
  if (pressed) {
    if (state == ST_READY) {
      if (pendingUpload) {
        // A previous capture already showed NOT SAVED + retried; user wants
        // to record something new — discard it EXPLICITLY (logged, was shown).
        Serial.println("[UPLOAD] pending unsent capture discarded by new press");
        pendingUpload = false;
      }
      startRecording();
    } else if (state == ST_SAVED || state == ST_ERROR) {
      if (pendingUpload) {           // new capture reuses the buffer: say so
        Serial.println("[UPLOAD] pending unsent capture discarded by new press");
        pendingUpload = false;
      }
      state = ST_READY;
      startRecording();
    }
    // SENDING: ignore (prevents duplicate submissions)
  }
  if (released && state == ST_RECORDING) {
    stopRecordingAndQueueUpload();
  }

  // --- Recording: fill buffer, refresh REC timer ---
  if (state == ST_RECORDING) {
    size_t room = wavCap - wavLen;
    if (room >= 512) {
      static int32_t tmp[128];                     // 128 x 32-bit = 512 B = 128 samples
      size_t got = i2s.readBytes((char*)tmp, sizeof(tmp));
      if (got > 0) {
        zeroSinceMs = 0;
        size_t samples = got / 4;
        int16_t* out = (int16_t*)(wavBuf + wavLen);
        for (size_t i = 0; i < samples; i++) out[i] = (int16_t)(tmp[i] >> 16);
        wavLen += samples * 2;
      } else {
        if (zeroSinceMs == 0) zeroSinceMs = now;
        else if (now - zeroSinceMs > 1000) {       // mic dead / not wired
          if (i2sActive) { i2s.end(); i2sActive = false; }
          wavLen = 44;                             // discard partial garbage
          showError("NO MIC DATA");
          Serial.println("[AUDIO] I2S returned no data for 1 s — check mic wiring.");
          return;
        }
      }
    }
    if (wavLen + 512 > wavCap) {                   // buffer full = max duration
      Serial.println("[AUDIO] max duration reached — stopping.");
      stopRecordingAndQueueUpload();
    } else if (now - lastDrawMs >= 250) {
      lastDrawMs = now;
      char s[16];
      snprintf(s, sizeof(s), "%lus", (now - recStartMs) / 1000);
      drawStatus("REC", s);
    }
  }

  // --- Sending / retrying ---
  if (state == ST_SENDING && pendingUpload && now >= nextRetryMs) {
    drawStatus("SENDING", attemptsThisCapture ? "retry..." : nullptr);
    int r = attemptUpload();
    attemptsThisCapture++;

    if (r == 1) {
      pendingUpload = false;
      state = ST_SAVED;
      stateUntilMs = now + SAVED_SHOW_MS;
      Serial.println("[STATE] SAVED (server ACK)");
      drawStatus("SAVED");
    } else if (r == -1) {
      pendingUpload = false;
      showError("SERVER REJECTED");                 // 4xx: bad request, no retry
    } else if (attemptsThisCapture >= MAX_UPLOAD_ATTEMPTS) {
      // Keep WAV in buffer for auto-retry from READY after the ERR screen.
      showError("NOT SAVED — WILL RETRY");
      pendingUpload = true;
      nextRetryMs = now + AUTO_RETRY_MS;
      Serial.println("[UPLOAD] all attempts failed — WAV retained for auto-retry.");
    } else {
      nextRetryMs = now + RETRY_BACKOFF_MS;         // 1s, 2s... between tries
    }
  }

  // --- Auto-retry retained capture while sitting in READY ---
  // touchStable == true means "currently touching" (raw was compared to ACTIVE)
  if (state == ST_READY && pendingUpload && !touchStable) {
    if (autoRetries < MAX_AUTO_RETRIES && now >= nextRetryMs) {
      autoRetries++;
      Serial.printf("[UPLOAD] auto-retry %u/%u\n", autoRetries, MAX_AUTO_RETRIES);
      state = ST_SENDING;
      drawStatus("SENDING", "retry...");
      nextRetryMs = now;
    } else if (autoRetries >= MAX_AUTO_RETRIES && now >= nextRetryMs) {
      pendingUpload = false;
      autoRetries = 0;
      showError("NOT SAVED", ERROR_SHOW_MS);        // explicit: won't keep trying
      Serial.println("[UPLOAD] giving up — capture NOT saved.");
    }
  }
}
