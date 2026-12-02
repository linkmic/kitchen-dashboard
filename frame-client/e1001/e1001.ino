// Kitchen frame firmware for the Seeed reTerminal E1001 (7.5" black and white, 800x480, ESP32-S3).
//
// Every wake-up it asks the NUC for /frame.bin. If the picture is unchanged (HTTP 304) it goes
// straight back to sleep without touching the panel. Otherwise it draws the new picture and
// sleeps for as long as the server says (X-Sleep-Seconds: 10 minutes, longer through the night).
//
// /frame.bin is 1 bit per pixel, 100 bytes per row, rows top to bottom, leftmost pixel in the
// highest bit, 1 = black: exactly the layout drawBitmap() expects.
//
// Build with the Arduino IDE: board "XIAO_ESP32S3" (or ESP32S3 Dev Module), PSRAM "OPI PSRAM",
// library Seeed_GFX. Copy secrets.example.h to secrets.h and fill it in. See README.md here.
// Untested on hardware so far: check the rotation on first run (see README).

#include <WiFi.h>
#include <HTTPClient.h>
#include "TFT_eSPI.h"
#include "secrets.h"   // WIFI_SSID, WIFI_PASSWORD, FRAME_URL, FRAME_ROTATION
#ifndef FRAME_ROTATION
#define FRAME_ROTATION 0
#endif

static const int W = 800;
static const int H = 480;
static const size_t FRAME_BYTES = W * H / 8;     // 48 000
static const uint32_t RETRY_SECONDS = 300;

RTC_DATA_ATTR char lastEtag[40] = "";
EPaper epaper;
static uint8_t frameBuf[FRAME_BYTES];

static void sleepFor(uint32_t seconds) {
  Serial.printf("sleeping %u s\n", seconds);
  Serial.flush();
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  esp_sleep_enable_timer_wakeup((uint64_t)seconds * 1000000ULL);
  esp_deep_sleep_start();
}

static bool connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) delay(250);
  return WiFi.status() == WL_CONNECTED;
}

void setup() {
  Serial.begin(115200);
  delay(200);
  if (!connectWifi()) sleepFor(RETRY_SECONDS);

  HTTPClient http;
  http.setTimeout(20000);
  http.begin(FRAME_URL);
  const char *keep[] = { "ETag", "X-Sleep-Seconds" };
  http.collectHeaders(keep, 2);
  if (lastEtag[0]) http.addHeader("If-None-Match", lastEtag);

  int code = http.GET();
  uint32_t sleepSeconds = http.header("X-Sleep-Seconds").toInt();
  if (sleepSeconds == 0) sleepSeconds = RETRY_SECONDS;
  Serial.printf("GET %s -> %d\n", FRAME_URL, code);

  if (code == HTTP_CODE_NOT_MODIFIED) { http.end(); sleepFor(sleepSeconds); }
  if (code != HTTP_CODE_OK || http.getSize() != (int)FRAME_BYTES) { http.end(); sleepFor(RETRY_SECONDS); }

  WiFiClient *stream = http.getStreamPtr();
  size_t got = 0;
  uint32_t started = millis();
  while (got < FRAME_BYTES && http.connected() && millis() - started < 30000) {
    size_t n = stream->available();
    if (n) got += stream->readBytes(frameBuf + got, min(n, FRAME_BYTES - got));
    else delay(2);
  }
  String etag = http.header("ETag");
  http.end();
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  if (got != FRAME_BYTES) { Serial.printf("short read %u\n", got); sleepFor(RETRY_SECONDS); }

  epaper.begin();
  epaper.setRotation(FRAME_ROTATION);
  epaper.fillScreen(TFT_WHITE);
  epaper.drawBitmap(0, 0, frameBuf, W, H, TFT_BLACK);
  epaper.update();          // a full black-and-white refresh takes a few seconds
  epaper.sleep();

  strlcpy(lastEtag, etag.c_str(), sizeof(lastEtag));
  sleepFor(sleepSeconds);
}

void loop() {}
