# reTerminal E1001 firmware (7.5" black and white)

Set `frame: panel: e1001` in `config.yaml` (the default). The NUC then renders the compact
800×480 layout in pure black and white and serves it as `/frame.bin` (48 000 bytes, 1 bit per
pixel). Preview it in a browser at `http://<nuc>:8080/compact`.

The frame wakes every 10 minutes, asks for `/frame.bin`, and only redraws when the picture
changed. Between midnight and 05:00 the server tells it to sleep until morning.

## Flash it

1. Arduino IDE with the Espressif `esp32` boards and the **Seeed_GFX** library.
2. Open `e1001.ino`. `driver.h` selects the E1001 (`BOARD_SCREEN_COMBO 520`).
3. Copy `secrets.example.h` to `secrets.h` and fill in Wi-Fi and the NUC's address.
4. Tools → Board: **XIAO_ESP32S3**, PSRAM: **OPI PSRAM**. Upload over USB-C.
5. Watch the serial monitor at 115200 baud on the first run.

## First run checks (untested on hardware so far)

- **Upside down:** set `FRAME_ROTATION` to 2.
- **Inverted (white text on black):** swap `TFT_WHITE` and `TFT_BLACK` in `e1001.ino`.
- **Blank screen:** check `BOARD_SCREEN_COMBO` against Seeed's current list for the E1001.
