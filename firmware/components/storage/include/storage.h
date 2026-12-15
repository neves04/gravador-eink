#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

// Dois sítios possíveis para gravações:
//  - microSD (SDMMC 1-bit) em /sdcard/rec, preferido quando existe;
//  - partição FAT interna "storage" (~2,8 MB, ~90 s) em /flash/rec, sempre disponível.
// Gravações já feitas na flash continuam lá até serem enviadas, mesmo depois de
// aparecer um cartão; só as novas vão para o cartão.
#define STORAGE_SD_ROOT    "/sdcard/rec"
#define STORAGE_FLASH_ROOT "/flash/rec"

esp_err_t storage_init(void);   // monta a flash e tenta o cartão
bool storage_has_sd(void);
// Tenta montar o cartão se ainda não estiver montado. Devolve true se mudou.
// Bloqueia até ~1 s se não houver cartão: chamar fora do caminho do áudio.
bool storage_poll_sd(void);
// Marca o cartão como perdido (ex.: erro de escrita) e desmonta-o.
void storage_sd_lost(void);
// Diretório onde vão as novas gravações.
const char *storage_active_root(void);
// Espaço livre em bytes no sistema de ficheiros que contém 'root'.
uint64_t storage_free_bytes(const char *root);
