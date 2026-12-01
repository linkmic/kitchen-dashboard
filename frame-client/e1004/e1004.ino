// Kitchen frame firmware for the Seeed reTerminal E1004 (13.3" E Ink Spectra 6, ESP32-S3).
//
// Every wake-up it asks the NUC for /frame.bin. If the picture is unchanged (HTTP 304) it goes
// straight back to sleep without touching the panel, which saves battery and avoids the ~20 s
// colour refresh. Otherwise it draws the new picture and sleeps for as long as the server says
// (X-Sleep-Seconds: normally 10 minutes, longer through the night).
//
// Build with the Arduino IDE: board "XIAO_ESP32S3" (or ESP32S3 Dev Module), PSRAM "OPI PSRAM",
// libraries Seeed_GFX. Copy secrets.example.h to secrets.h and fill it in. See README.md here.
//
// Untested on hardware so far: check the rotation and colour order on first run (see README).

#include <WiFi.h>
#include <HTTPClient.h>
#include "TFT_eSPI.h"
#include "secrets.h"   // WIFI_SSID, WIFI_PASSWORD, FRAME_URL, FRAME_ROTATION
#ifndef FRAME_ROTATION
#define FRAME_ROTATION 1
#endif

static const int W = 1600;          // picture as sent by the server (landscape)
static const int H = 1200;
static const size_t FRAME_BYTES = W * H / 2;    // 4 bits per pixel
static const uint32_t RETRY_SECONDS = 300;

// Palette index -> panel colour. Must match SPECTRA6 in app/render.py.
static const uint16_t COLOURS[6] = { TFT_BLACK, TFT_WHITE, TFT_YELLOW, TFT_RED, TFT_BLUE, TFT_GREEN };

RTC_DATA_ATTR char lastEtag[40] = "";
EPaper epaper;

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

static void draw(const uint8_t *buf) {
  epaper.begin();
  epaper.setRotation(FRAME_ROTATION);       // landscape; try 3 if the picture is upside down
  for (int y = 0; y < H; y++) {
    const uint8_t *row = buf + (size_t)y * (W / 2);
    for (int x = 0; x < W; x += 2) {
      uint8_t b = row[x / 2];
      epaper.drawPixel(x, y, COLOURS[(b >> 4) % 6]);
      epaper.drawPixel(x + 1, y, COLOURS[(b & 0x0F) % 6]);
    }
  }
  epaper.update();                          // the full colour refresh takes roughly 20 s
  epaper.sleep();
}

void setup() {
  Serial.begin(115200);
  delay(200);

  if (!connectWifi()) sleepFor(RETRY_SECONDS);

  HTTPClient http;
  http.setTimeout(30000);
  http.begin(FRAME_URL);
  const char *keep[] = { "ETag", "X-Sleep-Seconds" };
  http.collectHeaders(keep, 2);
  if (lastEtag[0]) http.addHeader("If-None-Match", lastEtag);

  int code = http.GET();
  uint32_t sleepSeconds = http.header("X-Sleep-Seconds").toInt();
  if (sleepSeconds == 0) sleepSeconds = RETRY_SECONDS;
  Serial.printf("GET %s -> %d\n", FRAME_URL, code);

  if (code == HTTP_CODE_NOT_MODIFIED) {
    http.end();
    sleepFor(sleepSeconds);
  }
  if (code != HTTP_CODE_OK || http.getSize() != (int)FRAME_BYTES) {
    http.end();
    sleepFor(RETRY_SECONDS);
  }

  uint8_t *buf = (uint8_t *)ps_malloc(FRAME_BYTES);
  if (!buf) { Serial.println("no PSRAM"); http.end(); sleepFor(RETRY_SECONDS); }

  WiFiClient *stream = http.getStreamPtr();
  size_t got = 0;
  uint32_t started = millis();
  while (got < FRAME_BYTES && http.connected() && millis() - started < 60000) {
    size_t n = stream->available();
    if (n) got += stream->readBytes(buf + got, min(n, FRAME_BYTES - got));
    else delay(2);
  }
  String etag = http.header("ETag");
  http.end();
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);                      // radio off while the panel refreshes

  if (got != FRAME_BYTES) { Serial.printf("short read %u\n", got); sleepFor(RETRY_SECONDS); }

  draw(buf);
  strlcpy(lastEtag, etag.c_str(), sizeof(lastEtag));
  free(buf);
  sleepFor(sleepSeconds);
}

void loop() {}
