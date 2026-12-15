# Hardware: Waveshare ESP32-S3-ePaper-1.54 **V2**

Sources of truth:

- Waveshare's official **V2** examples (`gitee.com/waveshare/ESP32-S3-ePaper-1.54`, folder
  `02_Example/ESP-IDF/V2`: `epaper_config.h`, `port_power.cpp`, `board_power_bsp.cpp`,
  `codec_board/board_cfg.txt`, `port_adc.cpp`, `port_sdcard.cpp`);
- the board schematic linked from `docs.waveshare.com/ESP32-S3-ePaper-1.54`
  (`04_Hardware/Schematics/ESP32-S3-Touch-ePaper-1.54-Schematic.pdf`, dated 2025-11-28);
- the docs at `docs.waveshare.com/ESP32-S3-ePaper-1.54`. Waveshare requires **ESP-IDF ≥ 5.5.0**.

The pinout used in code lives in `firmware/components/board/include/board_pins.h`.

## Verified pinout

| Function | GPIO | Notes |
|---|---|---|
| EPD power | 6 | **active LOW** (0 = panel powered) |
| EPD BUSY / RST / DC / CS / SCLK / MOSI | 8 / 9 / 10 / 11 / 12 / 13 | BUSY HIGH = busy |
| **Codec power** | **42** | **active LOW**; drives AO3401 (Q6) that switches 3V3 → PAVCC (ES8311 PVDD/DVDD). R73 pulls the gate up, so the rail is **off whenever GPIO42 floats** |
| Amplifier enable | 46 | `board_cfg.txt`: `pa: 46`, active HIGH |
| I2S MCLK / BCLK / LRCK | 14 / 15 / 38 | |
| I2S DIN (codec→ESP) / DOUT (ESP→codec) | 16 / 45 | |
| I2C SDA / SCL | 47 / 48 | ES8311 0x18, PCF85063 0x51, SHTC3 0x70 |
| RTC INT | 5 | wake-up source in the examples |
| microSD CLK / CMD / D0 | 39 / 41 / 40 | SDMMC 1-bit |
| BOOT / PWR buttons | 0 / 18 | active LOW, pulled up |
| Battery latch | 17 | **active HIGH** (1 = keep battery power on) |
| Battery ADC | 4 (ADC1_CH3) | VBAT = VADC × 2 |
| LED | 3 | |
| (touch version only) TP RST / TP INT | 7 / 21 | unused on the non-touch board, avoided anyway |

The PCF85063 is powered from **3V3 or VBAT through two Schottky diodes (D1/D2,
RB521S-30)**, so it keeps time on battery and is not affected by GPIO42.

## Differences from the initially assumed pinout / docs

1. **GPIO42 is not PA_EN.** The docs' pin table labels it "PA EN", but in the V2
   examples and the schematic it enables the codec power rail (active LOW). The amplifier
   is controlled only by **GPIO46**. Code: `PIN_AUDIO_PWR` = 42, `PIN_PA_EN` = 46.
2. **Flash size.** The official examples' `sdkconfig.defaults` says 4 MB, but the module
   is N8R8. We configure **8 MB** (needed for OTA + the recordings partition); the
   firmware logs the physical flash size at boot.
3. **Display.** The examples load their own LUTs. We use the panel's OTP waveforms
   (command `0x22` with `0xF7` full / `0xFF` partial), as supported by the SSD1681
   datasheet; no tables copied.
4. **The codec rail must stay on.** With the rail off, the ES8311 is back-powered
   through the I2C pull-ups (it still answers at 0x18). Right after a chip reset this
   state disturbs the bus for more than a second: every address ACKs, RTC reads return
   garbage (e.g. `0x42` in every register), and the PCF85063 ends up with its
   oscillator-stop (OS) flag set. A chip reset alone triggers it, because GPIO42 floats
   and R73 turns the rail off.
   **Fix:** `power_init()` turns the rail on and latches it with `gpio_hold_en`, so it
   stays on across resets and deep sleep. The official RTC/SHTC3 examples also power the
   codec rail before using I2C. The cost is the codec's standby current in sleep; this
   will be measured in phase 7. RTC reads are also validated (BCD ranges) and retried.
   Residual: after flashing over USB (the chip sits in the ROM download mode for several
   seconds) the OS flag is still occasionally set. Plain resets and software resets (as
   used by OTA) keep it clear. Since phase 5 the device also takes its clock from the
   backend, and does so right after any boot without a valid time.

## Bring-up results (2026-12-15)

- GigaDevice 8 MB flash (QIO 80 MHz), AP 8 MB octal PSRAM: OK.
- I2C: ES8311 0x18, PCF85063 0x51, SHTC3 0x70: OK (with the codec rail on).
- The SHTC3 NACKs the wake-up command when already awake (right after power-up):
  expected, the driver ignores it.
- VBAT reads ~4.2 V with no battery (charger output while on USB).
- Mic at 30 dB PGA gain: speech peaks around −3 to −8 dBFS at close range, noise floor
  around −64 dBFS.
- Codec rail fix verified: 3 flashes + 13 chip resets in a row, clean I2C scan and a
  valid RTC every time (before the fix: garbage on nearly every chip reset).

## Notes

- **GPIO0 (BOOT) is a strapping pin**: held during reset/power-up it enters download
  mode, so no action depends on holding BOOT at power-up.
- The GPIO17 latch only matters on battery: on USB the board is always powered. It is
  held HIGH in deep sleep so the battery stays connected.
- Octal PSRAM uses GPIO33–37; native USB uses GPIO19/20.
