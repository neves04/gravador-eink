#include "sync_http.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include "cJSON.h"
#include "esp_http_client.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "mbedtls/sha256.h"

static const char *TAG = "http";
#define CHUNK 8192
#define TIMEOUT_MS 30000

esp_err_t sha256_file(const char *path, char hex[65])
{
    FILE *f = fopen(path, "rb");
    if (!f) return ESP_ERR_NOT_FOUND;
    uint8_t *buf = malloc(CHUNK);
    if (!buf) { fclose(f); return ESP_ERR_NO_MEM; }
    mbedtls_sha256_context ctx;
    mbedtls_sha256_init(&ctx);
    mbedtls_sha256_starts(&ctx, 0);
    size_t n;
    while ((n = fread(buf, 1, CHUNK, f)) > 0) mbedtls_sha256_update(&ctx, buf, n);
    bool ok = !ferror(f);
    uint8_t d[32];
    mbedtls_sha256_finish(&ctx, d);
    mbedtls_sha256_free(&ctx);
    free(buf);
    fclose(f);
    if (!ok) return ESP_FAIL;
    for (int i = 0; i < 32; i++) sprintf(hex + 2 * i, "%02x", d[i]);
    return ESP_OK;
}

static void auth_header(esp_http_client_handle_t c, const char *token)
{
    char v[112];
    snprintf(v, sizeof(v), "Bearer %s", token);
    esp_http_client_set_header(c, "Authorization", v);
}

// Reads a small JSON answer and pulls out the fields we use.
static void read_answer(esp_http_client_handle_t c, sync_resp_t *out)
{
    char body[768];
    int len = 0, r;
    while (len < (int)sizeof(body) - 1 &&
           (r = esp_http_client_read(c, body + len, sizeof(body) - 1 - len)) > 0) len += r;
    body[len] = 0;
    cJSON *j = cJSON_Parse(body);
    if (!j) return;
    const cJSON *sha = cJSON_GetObjectItem(j, "sha256");
    if (cJSON_IsString(sha) && strlen(sha->valuestring) == 64) {
        snprintf(out->sha256, sizeof(out->sha256), "%s", sha->valuestring);
    }
    const cJSON *counts = cJSON_GetObjectItem(j, "counts");
    static const char *busy[] = { "queued", "transcribing", "transcribed", "summarizing" };
    for (int i = 0; i < 4; i++) {
        const cJSON *n = cJSON_GetObjectItem(counts, busy[i]);
        if (cJSON_IsNumber(n)) out->server_busy += n->valueint;
    }
    const cJSON *tz = cJSON_GetObjectItem(j, "tz");
    if (cJSON_IsString(tz)) snprintf(out->tz, sizeof(out->tz), "%s", tz->valuestring);
    const cJSON *lg = cJSON_GetObjectItem(j, "lang");
    if (cJSON_IsString(lg)) snprintf(out->lang, sizeof(out->lang), "%s", lg->valuestring);
    const cJSON *fw = cJSON_GetObjectItem(j, "firmware");
    const cJSON *fv = cJSON_GetObjectItem(fw, "version"), *fs = cJSON_GetObjectItem(fw, "sha256"),
                *fz = cJSON_GetObjectItem(fw, "size");
    if (cJSON_IsString(fv) && cJSON_IsString(fs) && cJSON_IsNumber(fz) && strlen(fs->valuestring) == 64) {
        snprintf(out->fw_version, sizeof(out->fw_version), "%s", fv->valuestring);
        snprintf(out->fw_sha256, sizeof(out->fw_sha256), "%s", fs->valuestring);
        out->fw_size = fz->valueint;
    }
    const cJSON *t = cJSON_GetObjectItem(j, "time");
    if (cJSON_IsNumber(t)) out->server_time = (int64_t)t->valuedouble;
    cJSON_Delete(j);
}

esp_err_t sync_get_status(const char *server, const char *token, const sync_report_t *rep,
                          sync_resp_t *out)
{
    memset(out, 0, sizeof(*out));
    char url[160];
    snprintf(url, sizeof(url), "%s/api/v1/status", server);
    esp_http_client_config_t cfg = { .url = url, .timeout_ms = TIMEOUT_MS, .buffer_size = 1024 };
    esp_http_client_handle_t c = esp_http_client_init(&cfg);
    if (!c) return ESP_ERR_NO_MEM;
    auth_header(c, token);
    if (rep) {
        char v[24];
        if (rep->device_id) esp_http_client_set_header(c, "X-Device-Id", rep->device_id);
        if (rep->firmware) esp_http_client_set_header(c, "X-Firmware", rep->firmware);
        if (rep->battery_mv > 0) {
            snprintf(v, sizeof(v), "%d", rep->battery_mv);
            esp_http_client_set_header(c, "X-Battery-Mv", v);
        }
        if (rep->rssi) {
            snprintf(v, sizeof(v), "%d", rep->rssi);
            esp_http_client_set_header(c, "X-Rssi", v);
        }
        snprintf(v, sizeof(v), "%d", rep->pending);
        esp_http_client_set_header(c, "X-Pending", v);
    }
    esp_err_t err = esp_http_client_open(c, 0);
    if (err == ESP_OK && esp_http_client_fetch_headers(c) >= 0) {
        out->http_status = esp_http_client_get_status_code(c);
        if (out->http_status == 200) read_answer(c, out);
    } else if (err == ESP_OK) {
        err = ESP_FAIL;
    }
    esp_http_client_cleanup(c);
    return err;
}

// Copies UTF-8 text, dropping tabs/newlines and mapping common typographic characters
// to Latin-1 equivalents; anything else outside Latin-1 becomes '?'.
static size_t clean_copy(char *dst, size_t cap, const char *src)
{
    static const struct { const char *from, *to; } map[] = {
        { "\u2014", "-" }, { "\u2013", "-" }, { "\u2026", "..." }, { "\u201c", "\"" },
        { "\u201d", "\"" }, { "\u2018", "'" }, { "\u2019", "'" }, { "\u00a0", " " },
    };
    size_t n = 0;
    while (*src && n + 4 < cap) {
        const unsigned char c = *src;
        bool done = false;
        for (size_t i = 0; i < sizeof(map) / sizeof(map[0]) && !done; i++) {
            size_t l = strlen(map[i].from);
            if (!strncmp(src, map[i].from, l)) {
                for (const char *t = map[i].to; *t && n + 4 < cap; t++) dst[n++] = *t;
                src += l;
                done = true;
            }
        }
        if (done) continue;
        if (c == '\t' || c == '\n' || c == '\r') { dst[n++] = ' '; src++; }
        else if (c < 0x80) { dst[n++] = c; src++; }
        else if ((c & 0xE0) == 0xC0 && (src[1] & 0xC0) == 0x80) {
            if (c <= 0xC3) { dst[n++] = src[0]; dst[n++] = src[1]; }  // U+0080..U+00FF
            else dst[n++] = '?';
            src += 2;
        } else {  // 3/4-byte sequence or invalid byte
            dst[n++] = '?';
            src++;
            while ((*src & 0xC0) == 0x80) src++;
        }
    }
    dst[n] = 0;
    return n;
}

esp_err_t sync_get_tasks(const char *server, const char *token, int limit,
                         char *out, size_t out_len, int *count, int *http_status)
{
    *count = 0;
    *http_status = 0;
    out[0] = 0;
    char url[176];
    snprintf(url, sizeof(url), "%s/api/v1/tasks?limit=%d", server, limit);
    esp_http_client_config_t cfg = { .url = url, .timeout_ms = TIMEOUT_MS };
    esp_http_client_handle_t c = esp_http_client_init(&cfg);
    if (!c) return ESP_ERR_NO_MEM;
    auth_header(c, token);
    const int cap = 16384;
    char *body = malloc(cap);
    esp_err_t err = body ? esp_http_client_open(c, 0) : ESP_ERR_NO_MEM;
    if (err == ESP_OK && esp_http_client_fetch_headers(c) < 0) err = ESP_FAIL;
    if (err == ESP_OK) {
        *http_status = esp_http_client_get_status_code(c);
        int len = 0, r;
        while (len < cap - 1 && (r = esp_http_client_read(c, body + len, cap - 1 - len)) > 0) len += r;
        body[len] = 0;
        cJSON *j = *http_status == 200 ? cJSON_Parse(body) : NULL;
        if (*http_status == 200 && !cJSON_IsArray(j)) err = ESP_ERR_INVALID_RESPONSE;
        size_t used = 0;
        const cJSON *t;
        cJSON_ArrayForEach(t, j) {
            const char *f[3] = { "text", "owner", "due" };
            char line[400];
            size_t n = 0;
            for (int i = 0; i < 3; i++) {
                const cJSON *v = cJSON_GetObjectItem(t, f[i]);
                if (cJSON_IsString(v)) n += clean_copy(line + n, sizeof(line) - n - 3, v->valuestring);
                // A deduced owner is marked with '?' (the screen has no room for "provável").
                if (i == 1 && cJSON_IsString(v) && cJSON_IsTrue(cJSON_GetObjectItem(t, "owner_inferred")))
                    line[n++] = '?';
                line[n++] = i < 2 ? '\t' : '\n';
            }
            line[n] = 0;
            if (used + n + 1 > out_len) break;
            memcpy(out + used, line, n + 1);
            used += n;
            (*count)++;
        }
        cJSON_Delete(j);
    }
    free(body);
    esp_http_client_cleanup(c);
    return err;
}

esp_err_t sync_ota(const char *server, const char *token, const char *sha_hex, int size,
                   bool (*abort_fn)(void))
{
    const esp_partition_t *part = esp_ota_get_next_update_partition(NULL);
    if (!part) return ESP_ERR_NOT_FOUND;
    if (size <= 0 || size > (int)part->size) return ESP_ERR_INVALID_SIZE;
    char url[160];
    snprintf(url, sizeof(url), "%s/api/v1/firmware", server);
    esp_http_client_config_t cfg = { .url = url, .timeout_ms = TIMEOUT_MS };
    esp_http_client_handle_t c = esp_http_client_init(&cfg);
    if (!c) return ESP_ERR_NO_MEM;
    auth_header(c, token);
    uint8_t *buf = malloc(CHUNK);
    esp_ota_handle_t ota = 0;
    mbedtls_sha256_context sha;
    mbedtls_sha256_init(&sha);
    mbedtls_sha256_starts(&sha, 0);
    esp_err_t err = buf ? esp_http_client_open(c, 0) : ESP_ERR_NO_MEM;
    int64_t len = err == ESP_OK ? esp_http_client_fetch_headers(c) : -1;
    if (err == ESP_OK && (esp_http_client_get_status_code(c) != 200 || len != size)) {
        ESP_LOGW(TAG, "firmware download: HTTP %d, %lld bytes (expected %d)",
                 esp_http_client_get_status_code(c), (long long)len, size);
        err = ESP_ERR_INVALID_RESPONSE;
    }
    if (err == ESP_OK) err = esp_ota_begin(part, size, &ota);
    int got = 0;
    while (err == ESP_OK && got < size) {
        if (abort_fn && abort_fn()) { err = ESP_ERR_INVALID_STATE; break; }
        int r = esp_http_client_read(c, (char *)buf, CHUNK);
        if (r <= 0) { err = ESP_FAIL; break; }
        mbedtls_sha256_update(&sha, buf, r);
        err = esp_ota_write(ota, buf, r);
        got += r;
    }
    uint8_t d[32];
    char hex[65];
    mbedtls_sha256_finish(&sha, d);
    mbedtls_sha256_free(&sha);
    for (int i = 0; i < 32; i++) sprintf(hex + 2 * i, "%02x", d[i]);
    if (err == ESP_OK && strcmp(hex, sha_hex)) {
        ESP_LOGE(TAG, "firmware checksum mismatch");
        err = ESP_ERR_INVALID_CRC;
    }
    if (ota) {
        if (err == ESP_OK) err = esp_ota_end(ota);  // also validates the image
        else esp_ota_abort(ota);
    }
    if (err == ESP_OK) err = esp_ota_set_boot_partition(part);
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) {
        ESP_LOGW(TAG, "firmware update failed after %d of %d bytes: %s", got, size, esp_err_to_name(err));
    }
    free(buf);
    esp_http_client_cleanup(c);
    return err;
}

esp_err_t sync_put_recording(const char *server, const char *token, const char *id,
                             const char *path, const char *sha_hex, int64_t recorded_at,
                             const char *device_id, sync_abort_fn abort_fn, sync_resp_t *out)
{
    memset(out, 0, sizeof(*out));
    struct stat st;
    if (stat(path, &st) != 0) return ESP_ERR_NOT_FOUND;
    FILE *f = fopen(path, "rb");
    if (!f) return ESP_ERR_NOT_FOUND;
    uint8_t *buf = malloc(CHUNK);
    if (!buf) { fclose(f); return ESP_ERR_NO_MEM; }

    char url[192], v[24];
    snprintf(url, sizeof(url), "%s/api/v1/recordings/%s", server, id);
    esp_http_client_config_t cfg = { .url = url, .method = HTTP_METHOD_PUT, .timeout_ms = TIMEOUT_MS };
    esp_http_client_handle_t c = esp_http_client_init(&cfg);
    esp_err_t err = c ? ESP_OK : ESP_ERR_NO_MEM;
    if (c) {
        auth_header(c, token);
        esp_http_client_set_header(c, "Content-Type", "audio/wav");
        esp_http_client_set_header(c, "X-Content-SHA256", sha_hex);
        esp_http_client_set_header(c, "X-Device-Id", device_id);
        if (recorded_at > 0) {
            snprintf(v, sizeof(v), "%" PRId64, recorded_at);
            esp_http_client_set_header(c, "X-Recorded-At", v);
        }
        err = esp_http_client_open(c, st.st_size);
    }
    size_t sent = 0;
    while (err == ESP_OK && sent < (size_t)st.st_size) {
        if (abort_fn && abort_fn()) { err = ESP_ERR_INVALID_STATE; break; }
        size_t n = fread(buf, 1, CHUNK, f);
        if (n == 0) { err = ESP_FAIL; break; }  // file shrank or read error
        for (size_t off = 0; off < n;) {
            int w = esp_http_client_write(c, (const char *)buf + off, n - off);
            if (w <= 0) { err = ESP_FAIL; break; }
            off += w;
        }
        sent += n;
    }
    if (err == ESP_OK) {
        if (esp_http_client_fetch_headers(c) < 0) {
            err = ESP_FAIL;
        } else {
            out->http_status = esp_http_client_get_status_code(c);
            read_answer(c, out);
        }
    }
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) {
        ESP_LOGW(TAG, "upload of %s failed after %u of %ld bytes: %s", id, (unsigned)sent,
                 (long)st.st_size, esp_err_to_name(err));
    }
    if (c) esp_http_client_cleanup(c);
    free(buf);
    fclose(f);
    return err;
}
