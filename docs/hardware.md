# Hardware — Waveshare ESP32-S3-ePaper-1.54 **V2**

Fonte de verdade: exemplos oficiais da Waveshare para a **V2**
(`gitee.com/waveshare/ESP32-S3-ePaper-1.54`, pasta `02_Example/ESP-IDF/V2`,
ficheiros `epaper_config.h`, `port_power.cpp`, `board_power_bsp.cpp`,
`codec_board/board_cfg.txt`, `port_adc.cpp`, `port_sdcard.cpp`) e documentação em
`docs.waveshare.com/ESP32-S3-ePaper-1.54`. A Waveshare pede **ESP-IDF ≥ 5.5.0**.

O pinout usado no código está em `firmware/components/board/include/board_pins.h`.

## Pinout confirmado

| Função | GPIO | Notas |
|---|---|---|
| EPD PWR | 6 | **ativo LOW** (0 = painel ligado) |
| EPD BUSY / RST / DC / CS / SCLK / MOSI | 8 / 9 / 10 / 11 / 12 / 13 | BUSY HIGH = ocupado |
| **Audio PWR** | **42** | **ativo LOW**: alimenta o codec/amplificador (ver diferenças) |
| PA enable | 46 | `board_cfg.txt`: `pa: 46` |
| I2S MCLK / BCLK / LRCK | 14 / 15 / 38 | |
| I2S DIN (codec→ESP) / DOUT (ESP→codec) | 16 / 45 | |
| I2C SDA / SCL | 47 / 48 | ES8311 0x18, PCF85063 0x51, SHTC3 0x70 |
| RTC INT | 5 | usado como fonte de wake-up nos exemplos |
| microSD CLK / CMD / D0 | 39 / 41 / 40 | SDMMC 1-bit |
| BOOT / PWR | 0 / 18 | ativos LOW, com pull-up |
| Latch da bateria | 17 | **ativo HIGH** (1 = mantém alimentação da bateria) |
| ADC bateria | 4 (ADC1_CH3) | VBAT = VADC × 2 |
| LED | 3 | os exemplos piscam o GPIO3 |
| (só versão touch) TP RST / TP INT | 7 / 21 | livres na versão sem toque, mas evitamos |

## Diferenças em relação ao pinout inicial do pedido

1. **GPIO42 não é PA_EN.** Nos exemplos V2, o GPIO42 é o *enable* do rail de
   alimentação do áudio, **ativo LOW**. O amplificador é controlado só pelo
   **GPIO46** (`pa: 46`). O código trata 42 como `PIN_AUDIO_PWR`, 46 como `PIN_PA_EN`.
   A polaridade do 46 é confirmada na Fase 2 (o `esp_codec_dev` usa ativo HIGH por omissão).
2. **Tamanho da flash.** O `sdkconfig.defaults` dos exemplos oficiais diz 4 MB, mas o
   módulo é N8R8. Configurámos **8 MB** (necessário para OTA + partição de gravações).
   O firmware regista a flash física no arranque; o teste da Fase 1 confirma-o.
3. **Ecrã.** Os exemplos carregam LUTs (waveforms) próprias. Nós usamos as waveforms
   OTP do painel (comando `0x22` com `0xF7` completo / `0xFF` parcial), que é o modo
   suportado pelo datasheet do SSD1681 e evita copiar tabelas. Se o refresh parcial
   ficar com mau contraste no teu painel, o plano B é passar para LUT própria.
4. **ES8311 responde no I2C mesmo com o rail de áudio desligado** (confirmado na placa
   a 2026-12-15: scan `0x18 0x51 0x70` com e sem rail). O GPIO42 deverá alimentar só a
   parte analógica/amplificador; a confirmar na Fase 2.

## Resultados do bring-up (2026-12-15)

- Flash GigaDevice 8 MB (QIO 80 MHz), PSRAM octal AP 8 MB: OK.
- I2C: ES8311 0x18, PCF85063 0x51, SHTC3 0x70: OK.
- SHTC3 dá NACK ao comando de wake-up quando já está acordado (logo após ligar):
  comportamento normal, o driver ignora-o.
- VBAT lê ~4,2 V sem bateria (é a saída do carregador com USB ligado).

## Notas

- **GPIO0 (BOOT) é strapping**: se estiver premido num reset/ligar, o chip entra em
  modo de download. Por isso nenhuma ação depende de segurar BOOT ao ligar.
- O latch do GPIO17 só importa com bateria: com USB ligado a placa fica sempre alimentada.
  Para dormir sem perder a alimentação da bateria, o GPIO17 fica em *hold* a HIGH.
- PSRAM octal ocupa GPIO33–37. USB nativo GPIO19/20.
