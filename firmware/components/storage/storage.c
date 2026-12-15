#include "storage.h"
#include "board_pins.h"

#include <sys/stat.h>
#include "driver/sdmmc_host.h"
#include "esp_log.h"
#include "esp_vfs_fat.h"
#include "sdmmc_cmd.h"
#include "wear_levelling.h"

static const char *TAG = "storage";
static sdmmc_card_t *s_card;
static wl_handle_t s_wl = WL_INVALID_HANDLE;
static bool s_host_ready;

static void ensure_dir(const char *p)
{
    struct stat st;
    if (stat(p, &st) != 0) mkdir(p, 0775);
}

static esp_err_t mount_flash(void)
{
    esp_vfs_fat_mount_config_t cfg = {
        .format_if_mount_failed = true,  // partição nossa: se estiver estragada, formata
        .max_files = 4,
        .allocation_unit_size = 4096,
    };
    esp_err_t err = esp_vfs_fat_spiflash_mount_rw_wl("/flash", "storage", &cfg, &s_wl);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "flash interna: %s", esp_err_to_name(err));
        return err;
    }
    ensure_dir(STORAGE_FLASH_ROOT);
    ESP_LOGI(TAG, "flash interna montada, %llu KB livres", storage_free_bytes(STORAGE_FLASH_ROOT) / 1024);
    return ESP_OK;
}

static bool mount_sd(void)
{
    esp_vfs_fat_mount_config_t cfg = {
        .format_if_mount_failed = false,  // nunca formatar o cartão do utilizador
        .max_files = 4,
        .allocation_unit_size = 32 * 1024,
        .disk_status_check_enable = true,  // deteta cartão removido em vez de escrever no vazio
    };
    sdmmc_host_t host = SDMMC_HOST_DEFAULT();
    host.max_freq_khz = SDMMC_FREQ_HIGHSPEED;
    sdmmc_slot_config_t slot = SDMMC_SLOT_CONFIG_DEFAULT();
    slot.width = 1;
    slot.clk = PIN_SD_CLK;
    slot.cmd = PIN_SD_CMD;
    slot.d0 = PIN_SD_D0;
    slot.flags |= SDMMC_SLOT_FLAG_INTERNAL_PULLUP;

    esp_log_level_t lvl = esp_log_level_get("sdmmc_common");
    esp_log_level_set("sdmmc_common", ESP_LOG_NONE);  // sem cartão é normal: não encher o log
    esp_log_level_set("vfs_fat_sdmmc", ESP_LOG_NONE);
    esp_err_t err = esp_vfs_fat_sdmmc_mount("/sdcard", &host, &slot, &cfg, &s_card);
    esp_log_level_set("sdmmc_common", lvl);
    esp_log_level_set("vfs_fat_sdmmc", ESP_LOG_WARN);
    s_host_ready = true;
    if (err != ESP_OK) {
        s_card = NULL;
        ESP_LOGD(TAG, "sem microSD (%s)", esp_err_to_name(err));
        return false;
    }
    ensure_dir(STORAGE_SD_ROOT);
    ESP_LOGI(TAG, "microSD montado: %s, %llu MB, %llu MB livres", s_card->cid.name,
             ((uint64_t)s_card->csd.capacity * s_card->csd.sector_size) >> 20,
             storage_free_bytes(STORAGE_SD_ROOT) >> 20);
    return true;
}

esp_err_t storage_init(void)
{
    esp_err_t err = mount_flash();
    if (!mount_sd()) ESP_LOGI(TAG, "sem microSD: a gravar na flash interna");
    return err;
}

bool storage_has_sd(void) { return s_card != NULL; }

bool storage_poll_sd(void)
{
    if (s_card) {
        if (sdmmc_get_status(s_card) == ESP_OK) return false;
        ESP_LOGW(TAG, "microSD deixou de responder");
        storage_sd_lost();
        return true;
    }
    return mount_sd();
}

void storage_sd_lost(void)
{
    if (!s_card) return;
    esp_vfs_fat_sdcard_unmount("/sdcard", s_card);
    s_card = NULL;
    ESP_LOGW(TAG, "microSD desmontado; novas gravações vão para a flash interna");
}

const char *storage_active_root(void) { return s_card ? STORAGE_SD_ROOT : STORAGE_FLASH_ROOT; }

uint64_t storage_free_bytes(const char *root)
{
    uint64_t total = 0, free_b = 0;
    const char *base = (root[1] == 's') ? "/sdcard" : "/flash";
    if (base[1] == 's' && !s_card) return 0;
    if (esp_vfs_fat_info(base, &total, &free_b) != ESP_OK) return 0;
    return free_b;
}
