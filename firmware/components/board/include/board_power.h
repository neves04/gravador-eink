#pragma once
#include <stdbool.h>
#include <stdint.h>

// Primeira coisa a chamar no arranque: segura o latch da bateria e
// deixa os rails do painel e do áudio desligados.
void power_init(void);

void power_epd(bool on);
void power_audio(bool on);
bool power_audio_is_on(void);

// Larga o latch da bateria. Só desliga se estiver a correr só com bateria;
// com USB ligado a placa continua alimentada.
void power_release_latch(void);

void battery_init(void);
// Tensão da bateria em mV (média de várias leituras), ou -1 em erro.
int battery_mv(void);
// Percentagem aproximada (curva linear 3.0–4.12 V, como no exemplo oficial).
int battery_percent(int mv);

// true se o host USB estiver a falar com o USB-Serial-JTAG (PC ligado).
// Um carregador "burro" não é detetado: só serve para logs/decisões suaves.
bool power_usb_host_connected(void);
