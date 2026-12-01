# reTerminal E1004 firmware

The frame wakes every 5–30 minutes (the server decides, by mode), asks the NUC for `/frame.bin` and goes back to sleep. If
nothing changed, the server answers "not modified" and the panel isn't touched at all. Through
the quiet hours (00–05 by default) the server tells the frame to sleep until morning, and it wakes just after each mode starts.

The server does all the work: `/frame.bin` is the finished picture, already converted to the
panel's six colours (4 bits per pixel, 1600×1200, 960 000 bytes).

## Flash it

1. Install the Arduino IDE, add the ESP32 boards (Espressif `esp32` package) and the **Seeed_GFX**
   library (Seeed's fork of TFT_eSPI with e-paper support).
2. Open `e1004.ino`. `driver.h` in this folder selects the E1004 panel (`BOARD_SCREEN_COMBO 523`).
3. Copy `secrets.example.h` to `secrets.h` and fill in your Wi-Fi details and the NUC's address.
4. Tools → Board: **XIAO_ESP32S3**. Tools → PSRAM: **OPI PSRAM**. Connect with USB-C and upload.
5. Open the serial monitor at 115200 baud to watch the first run.

## First run checks

This firmware has not been tested on a real E1004 yet, so look at three things:

- **Rotation:** if the picture is upside down, set `FRAME_ROTATION` to 3.
- **Colours:** if two colours are swapped, change the order in `COLOURS[]` in `e1004.ino`.
- **Seeed_GFX version:** this uses `EPaper`, `drawPixel`, `update()` and `sleep()` as in Seeed's
  colour examples. If your library version names them differently, follow its HelloWorld example.

## Why not ESPHome?

ESPHome supports the E1004 panel, but its `online_image` component currently hangs or crashes on
this panel at full size ([esphome#18797](https://github.com/esphome/esphome/issues/18797)).
Once that is fixed, an ESPHome config pulling `/frame.png` would also work.
