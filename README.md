# gravador-eink

Gravador de notas de voz de bolso, com ecrã e-ink e IA **100 % local**.

Carregas num botão, falas e carregas outra vez para parar. O dispositivo guarda o áudio
e envia-o, quando houver Wi-Fi, para um servidor na tua própria rede. O servidor
transcreve com [faster-whisper](https://github.com/SYSTRAN/faster-whisper) e gera título,
resumo, tarefas e tags com [Ollama](https://ollama.com). No ecrã do dispositivo vês o
estado, a última nota e as tarefas pendentes.

Não usa cloud nem chaves de API e não envia telemetria. O áudio nunca sai da tua rede.

> **Estado:** em desenvolvimento, por fases. O firmware grava, guarda e recupera notas.
> O backend começa na Fase 4. Ver [Estado](#estado).

```
┌──────────────── ESP32-S3 (firmware/) ────────────────┐        ┌────── servidor (backend/) ──────┐
│ botões → WAV 16 kHz mono → microSD ou flash interna  │  HTTP  │ FastAPI + SQLite                │
│ fila persistente, envio com checksum e repetições  ──────────▶│ fila → faster-whisper → Ollama  │
│ ecrã e-ink: hora, bateria, pendentes, tarefas      ◀──────────│ dashboard web + Markdown        │
└──────────────────────────────────────────────────────┘  LAN   └─────────────────────────────────┘
```

**Grava primeiro, sincroniza depois.** Gravar nunca depende do Wi-Fi, do servidor ou do
LLM. Cada nota só é apagada do dispositivo depois de o servidor confirmar a receção.

## Hardware

| Peça | Notas |
|---|---|
| [Waveshare ESP32-S3-ePaper-1.54](https://docs.waveshare.com/ESP32-S3-ePaper-1.54) **V2** (sem toque) | ESP32-S3 8 MB flash + 8 MB PSRAM, e-paper 200×200, codec ES8311 com microfone e altifalante, RTC, slot microSD |
| microSD (opcional) | FAT32. Sem cartão, grava na flash interna (~90 s) |
| Bateria LiPo 3,7 V (opcional) | conector MX1.25; com USB-C funciona sem bateria |
| Servidor | qualquer máquina com Docker na LAN; GPU opcional para o Whisper |

O pinout foi confirmado contra os exemplos oficiais da Waveshare para a V2. As diferenças
encontradas em relação à documentação estão em [docs/hardware.md](docs/hardware.md).

## Estrutura

```
firmware/                 ESP-IDF 5.5 (C)
  components/board/       pinos, rails de energia, bateria, I2C, RTC PCF85063, SHTC3
  components/display/     driver SSD1681, framebuffer, fontes (DejaVu, Latin-1)
  components/buttons/     leitura dos botões e gramática (curto/longo/combo)
  components/audio/       ES8311 via esp_codec_dev (gravar / tocar)
  components/storage/     microSD/flash, WAV em streaming, fila persistente com recuperação
  main/                   gravador, interface e-ink, consola série
  tools/                  idf.sh / esptool.sh (nativo ou Docker), wav_dump.py, gen_font.py
backend/                  FastAPI (a partir da Fase 4)
docs/hardware.md          pinout confirmado e notas de hardware
```

### Porquê ESP-IDF (e não Arduino)

1. A Waveshare só publica exemplos ESP-IDF completos para a V2 (codec, SD, sleep) e pede IDF ≥ 5.5.
2. O ES8311 tem driver oficial da Espressif (`esp_codec_dev`). SDMMC, OTA com rollback,
   NVS e deep sleep são nativos e estáveis no IDF, sem camadas por cima.
3. Versão fixada (`espressif/idf:v5.5.1`) e build reprodutível em Docker, sem instalar nada.

## Compilar e gravar (Linux)

Tudo corre a partir de `firmware/`. O `tools/idf.sh` usa o `idf.py` nativo se existir;
caso contrário corre a imagem Docker `espressif/idf:v5.5.1`.

```bash
cd firmware
tools/idf.sh build                              # compila
tools/idf.sh -p /dev/ttyACM0 flash              # grava na placa
tools/idf.sh -p /dev/ttyACM0 monitor            # consola série (sair: Ctrl+X)
tools/esptool.sh -p /dev/ttyACM0 flash_id       # confirma o tamanho da flash
```

- A placa aparece como `/dev/ttyACM0` (USB nativo). Em Arch Linux o utilizador precisa do
  grupo `uucp` (noutras distribuições, normalmente `dialout`). Sem ele, os scripts usam o Docker.
- Se a gravação falhar: segura **BOOT**, liga o USB, larga BOOT e tenta outra vez.
- Só pode haver **um** programa a usar a porta de cada vez. Os scripts avisam se já houver
  um monitor aberto.
- ESP-IDF nativo (opcional, mais rápido):
  `git clone -b v5.5.1 --recursive https://github.com/espressif/esp-idf ~/esp/esp-idf`,
  `~/esp/esp-idf/install.sh esp32s3` e, em cada terminal, `. ~/esp/esp-idf/export.sh`.

## Utilização

| Gesto | Ação |
|---|---|
| **PWR** curto | gravar / parar |
| **BOOT** curto | ecrã seguinte (início → tarefas → ajuda) |
| **BOOT** longo (1,5 s) | sincronizar agora (Fase 5) |
| **PWR** muito longo (5 s) | dormir (com bateria: desliga). Ignorado durante uma gravação. |
| **PWR + BOOT** 10 s | reposição de fábrica (Fase 7) |

Para acordar do sono, carrega em PWR. Nunca segures BOOT ao ligar o USB: o chip entra em
modo de download.

### Consola série

`help`, `hora [AAAA-MM-DD HH:MM:SS]` (hora local de Lisboa; o RTC guarda UTC), `i2c`,
`sensores`, `gravar [s]`, `parar`, `ouvir`, `lista`, `ganho [dB]` (omissão 30),
`volume [0-100]`, `wav`, `reiniciar`.

Para copiar a última gravação para o PC (com o monitor fechado):

```bash
tools/wav_dump.py -p /dev/ttyACM0     # cria memo-AAAAMMDD-HHMMSS.wav e mostra pico/RMS
```

## Como as gravações são guardadas

- Formato **WAV 16 kHz, 16-bit, mono**, escrito em streaming. Um buffer de 10 s na PSRAM
  separa o microfone do cartão ou da flash, e o DMA do I2S cobre ~0,5 s de pausa.
- Destino: `/sdcard/rec` se houver microSD (detetado no arranque e de 20 em 20 s),
  senão `/flash/rec` na partição FAT interna.
- Cada nota tem um ID único `AAAAMMDD-HHMMSS-NNNN` (hora UTC + contador em NVS) e um
  ficheiro `.meta` gravado de forma atómica, com o estado `recording` → `pending` →
  `sent` → `confirmed`.
- O cabeçalho WAV é atualizado a cada 5 s. Se a energia falhar a meio de uma gravação,
  no arranque seguinte o ficheiro é reparado e a nota entra na fila.

## Estado

| Fase | Estado |
|---|---|
| 1. Bring-up (ecrã, RTC, sensor, botões, bateria, sleep) | ✅ testada na placa |
| 2. Áudio ES8311 (gravar, ouvir, exportar WAV) | ✅ testada na placa |
| 3. Gravação persistente (microSD/flash), fila, interface | 🚧 implementada; testes na placa em curso |
| 4. Backend mínimo (FastAPI, faster-whisper, simulador) | por fazer |
| 5. Sincronização dispositivo ↔ servidor | por fazer |
| 6. Ollama, exportação Markdown, dashboard completo | por fazer |
| 7. Energia, portal de configuração Wi-Fi, OTA | partições OTA já preparadas |

Partições (8 MB): `nvs` 24 KB, `otadata`, `ota_0`/`ota_1` 2,5 MB cada, `storage` FAT 2,9 MB.

## Créditos e licenças

- Código: [MIT](LICENSE).
- Pinout e ordem de arranque confirmados contra os exemplos oficiais da Waveshare.
  Esses exemplos não têm licença explícita, por isso **nenhum código foi copiado**: os
  drivers foram escritos a partir dos datasheets SSD1681, PCF85063A e SHTC3.
- [`esp_codec_dev`](https://components.espressif.com/components/espressif/esp_codec_dev)
  (Espressif, Apache-2.0), descarregado pelo gestor de componentes do IDF.
- Fontes bitmap geradas a partir de [DejaVu Sans](https://dejavu-fonts.github.io/)
  (licença Bitstream Vera/DejaVu, que permite redistribuição) com `firmware/tools/gen_font.py`.
