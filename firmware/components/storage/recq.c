#include "recq.h"
#include "storage.h"
#include "wavfile.h"

#include <dirent.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "nvs.h"

static const char *TAG = "recq";
static SemaphoreHandle_t s_lock;
static int s_pending = -1;

static const char *STATE_NAMES[] = { "recording", "pending", "sent", "confirmed" };

const char *recq_state_name(rec_state_t s) { return s <= REC_CONFIRMED ? STATE_NAMES[s] : "?"; }

static void path_of(const rec_meta_t *m, const char *ext, char *buf, size_t len)
{
    snprintf(buf, len, "%s/%s.%s", m->dir, m->id, ext);
}

void recq_wav_path(const rec_meta_t *m, char *buf, size_t len) { path_of(m, "wav", buf, len); }

static bool parse_meta(const char *path, rec_meta_t *m)
{
    FILE *f = fopen(path, "r");
    if (!f) return false;
    char line[96];
    bool state_ok = false, end_ok = false;
    while (fgets(line, sizeof(line), f)) {
        char *eq = strchr(line, '=');
        if (!eq) continue;
        *eq = 0;
        char *v = eq + 1;
        v[strcspn(v, "\r\n")] = 0;
        if (!strcmp(line, "state")) {
            for (int i = 0; i <= REC_CONFIRMED; i++) {
                if (!strcmp(v, STATE_NAMES[i])) { m->state = i; state_ok = true; }
            }
        } else if (!strcmp(line, "bytes")) m->bytes = strtoul(v, NULL, 10);
        else if (!strcmp(line, "started")) m->started = strtoll(v, NULL, 10);
        else if (!strcmp(line, "dur_ms")) m->dur_ms = strtoul(v, NULL, 10);
        else if (!strcmp(line, "attempts")) m->attempts = atoi(v);
        else if (!strcmp(line, "seq")) m->seq = strtoul(v, NULL, 10);
        else if (!strcmp(line, "end")) end_ok = true;
    }
    fclose(f);
    return state_ok && end_ok;  // a trailing "end=1" proves the file is complete
}

static esp_err_t write_meta(const rec_meta_t *m)
{
    char tmp[64], meta[64];
    path_of(m, "tmp", tmp, sizeof(tmp));
    path_of(m, "meta", meta, sizeof(meta));
    FILE *f = fopen(tmp, "w");
    if (!f) return ESP_FAIL;
    fprintf(f, "id=%s\nstate=%s\nbytes=%" PRIu32 "\nstarted=%" PRId64 "\ndur_ms=%" PRIu32 "\nattempts=%d\nseq=%" PRIu32 "\nend=1\n",
            m->id, recq_state_name(m->state), m->bytes, m->started, m->dur_ms, m->attempts, m->seq);
    bool ok = fflush(f) == 0 && fsync(fileno(f)) == 0;
    ok = (fclose(f) == 0) && ok;
    if (!ok) return ESP_FAIL;
    // FAT rename does not overwrite: unlink, then rename. A crash in between
    // leaves only the complete .tmp, which recovery picks up.
    unlink(meta);
    return rename(tmp, meta) == 0 ? ESP_OK : ESP_FAIL;
}

static void scan_dir(const char *dir, bool (*cb)(const rec_meta_t *, void *), void *arg)
{
    DIR *d = opendir(dir);
    if (!d) return;
    struct dirent *e;
    char path[64];
    while ((e = readdir(d))) {
        size_t n = strlen(e->d_name);
        if (n < 6 || n >= 31 + 5 || strcmp(e->d_name + n - 5, ".meta")) continue;
        rec_meta_t m = { 0 };
        snprintf(m.id, sizeof(m.id), "%.*s", (int)(n - 5), e->d_name);
        snprintf(m.dir, sizeof(m.dir), "%s", dir);
        snprintf(path, sizeof(path), "%.15s/%.40s", dir, e->d_name);
        if (!parse_meta(path, &m)) {
            ESP_LOGW(TAG, "unreadable meta: %s", path);
            continue;
        }
        if (!cb(&m, arg)) break;
    }
    closedir(d);
}

void recq_foreach(bool (*cb)(const rec_meta_t *m, void *arg), void *arg)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    scan_dir(STORAGE_FLASH_ROOT, cb, arg);
    if (storage_has_sd()) scan_dir(STORAGE_SD_ROOT, cb, arg);
    xSemaphoreGive(s_lock);
}

static bool count_cb(const rec_meta_t *m, void *arg)
{
    if (m->state == REC_PENDING || m->state == REC_SENT) (*(int *)arg)++;
    return true;
}

static void recount(void)
{
    int n = 0;
    recq_foreach(count_cb, &n);
    s_pending = n;
}

int recq_pending_count(void)
{
    if (s_pending < 0) recount();
    return s_pending;
}

// --- Recovery ----------------------------------------------------------------

static void recover_dir(const char *dir)
{
    DIR *d = opendir(dir);
    if (!d) return;
    struct dirent *e;
    char a[64], b[64];
    int fixed = 0;
    while ((e = readdir(d))) {
        size_t n = strlen(e->d_name);
        if (n < 5 || n > 31) continue;
        const char *ext = e->d_name + n - 4;
        rec_meta_t m = { 0 };
        snprintf(m.dir, sizeof(m.dir), "%s", dir);
        if (!strcmp(ext, ".tmp")) {
            // Crash between writing the .tmp and renaming it: use the .tmp if complete.
            snprintf(m.id, sizeof(m.id), "%.*s", (int)(n - 4), e->d_name);
            path_of(&m, "tmp", a, sizeof(a));
            path_of(&m, "meta", b, sizeof(b));
            rec_meta_t t = m;
            if (parse_meta(a, &t)) { unlink(b); rename(a, b); }
            else unlink(a);
            fixed++;
        } else if (!strcmp(ext, ".wav")) {
            snprintf(m.id, sizeof(m.id), "%.*s", (int)(n - 4), e->d_name);
            path_of(&m, "meta", b, sizeof(b));
            struct stat st;
            if (stat(b, &st) != 0) {  // WAV without meta: crash right after creating the file
                path_of(&m, "wav", a, sizeof(a));
                m.bytes = wav_repair(a);
                m.state = REC_PENDING;
                m.dur_ms = (uint64_t)m.bytes * 1000 / 32000;
                if (m.bytes == 0) unlink(a);
                else write_meta(&m);
                fixed++;
            }
        }
    }
    closedir(d);

    // Interrupted recordings: fix the WAV and queue it.
    d = opendir(dir);
    if (!d) return;
    while ((e = readdir(d))) {
        size_t n = strlen(e->d_name);
        if (n < 6 || n > 31 + 5 || strcmp(e->d_name + n - 5, ".meta")) continue;
        rec_meta_t m = { 0 };
        snprintf(m.dir, sizeof(m.dir), "%s", dir);
        snprintf(m.id, sizeof(m.id), "%.*s", (int)(n - 5), e->d_name);
        path_of(&m, "meta", b, sizeof(b));
        if (!parse_meta(b, &m)) continue;
        if (m.state == REC_CONFIRMED) {
            // Crash between confirming and deleting the audio: finish the job.
            path_of(&m, "wav", a, sizeof(a));
            if (unlink(a) == 0) fixed++;
            continue;
        }
        if (m.state != REC_RECORDING) continue;
        path_of(&m, "wav", a, sizeof(a));
        m.bytes = wav_repair(a);
        m.dur_ms = (uint64_t)m.bytes * 1000 / 32000;
        m.state = REC_PENDING;
        write_meta(&m);
        ESP_LOGW(TAG, "recovered interrupted recording %s (%.1f s)", m.id, m.dur_ms / 1000.0);
        fixed++;
    }
    closedir(d);
    if (fixed) ESP_LOGI(TAG, "%s: %d file(s) recovered", dir, fixed);
}

esp_err_t recq_init(void)
{
    if (!s_lock) s_lock = xSemaphoreCreateMutex();
    xSemaphoreTake(s_lock, portMAX_DELAY);
    recover_dir(STORAGE_FLASH_ROOT);
    if (storage_has_sd()) recover_dir(STORAGE_SD_ROOT);
    xSemaphoreGive(s_lock);
    recount();
    ESP_LOGI(TAG, "%d recording(s) not uploaded", s_pending);
    return ESP_OK;
}

static uint32_t next_seq(void)
{
    nvs_handle_t h;
    uint32_t seq = 0;
    if (nvs_open("rec", NVS_READWRITE, &h) == ESP_OK) {
        nvs_get_u32(h, "seq", &seq);
        seq++;
        nvs_set_u32(h, "seq", seq);
        nvs_commit(h);
        nvs_close(h);
    }
    return seq;
}

esp_err_t recq_create(const char *dir, int64_t started, rec_meta_t *m)
{
    *m = (rec_meta_t){ .state = REC_RECORDING, .started = started };
    snprintf(m->dir, sizeof(m->dir), "%s", dir);
    uint32_t seq = next_seq();
    m->seq = seq;
    if (started > 0) {
        time_t t = started;
        struct tm u;
        gmtime_r(&t, &u);
        char id[64];
        snprintf(id, sizeof(id), "%04d%02d%02d-%02d%02d%02d-%04" PRIu32, u.tm_year + 1900,
                 u.tm_mon + 1, u.tm_mday, u.tm_hour, u.tm_min, u.tm_sec, seq % 10000);
        snprintf(m->id, sizeof(m->id), "%.31s", id);
    } else {
        snprintf(m->id, sizeof(m->id), "semhora-%06" PRIu32, seq);
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    esp_err_t err = write_meta(m);
    xSemaphoreGive(s_lock);
    return err;
}

esp_err_t recq_save(const rec_meta_t *m)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    esp_err_t err = write_meta(m);
    xSemaphoreGive(s_lock);
    recount();
    return err;
}

esp_err_t recq_delete(const rec_meta_t *m)
{
    char w[64], t[64];
    path_of(m, "wav", w, sizeof(w));
    path_of(m, "meta", t, sizeof(t));
    xSemaphoreTake(s_lock, portMAX_DELAY);
    // Meta first: a crash in between leaves a WAV without meta, which recovery
    // re-queues instead of silently losing it.
    int r1 = unlink(t);
    int r2 = unlink(w);
    xSemaphoreGive(s_lock);
    recount();
    ESP_LOGI(TAG, "deleted %s", m->id);
    return (r1 == 0 || r2 == 0) ? ESP_OK : ESP_ERR_NOT_FOUND;
}

typedef struct {
    rec_meta_t best;
    bool found;
    int confirmed;
    uint32_t keep_from;  // confirmed entries with seq < keep_from are pruned
} scan_t;

static bool oldest_pending_cb(const rec_meta_t *m, void *arg)
{
    scan_t *s = arg;
    if ((m->state == REC_PENDING || m->state == REC_SENT) &&
        (!s->found || m->seq < s->best.seq)) {
        s->best = *m;
        s->found = true;
    }
    return true;
}

bool recq_oldest_pending(rec_meta_t *out)
{
    scan_t s = { 0 };
    recq_foreach(oldest_pending_cb, &s);
    if (s.found) *out = s.best;
    return s.found;
}

#define KEEP_CONFIRMED 5

static bool confirmed_seq_cb(const rec_meta_t *m, void *arg)
{
    uint32_t *seqs = arg;  // seqs[0..KEEP_CONFIRMED-1]: highest confirmed seqs seen
    if (m->state != REC_CONFIRMED) return true;
    for (int i = 0; i < KEEP_CONFIRMED; i++) {
        if (m->seq > seqs[i]) {
            memmove(&seqs[i + 1], &seqs[i], (KEEP_CONFIRMED - 1 - i) * sizeof(uint32_t));
            seqs[i] = m->seq;
            break;
        }
    }
    return true;
}

typedef struct {
    uint32_t below;
    rec_meta_t list[16];
    int n;
} prune_t;

static bool prune_cb(const rec_meta_t *m, void *arg)
{
    prune_t *p = arg;
    if (m->state == REC_CONFIRMED && m->seq < p->below && p->n < 16) p->list[p->n++] = *m;
    return true;
}

esp_err_t recq_confirm(rec_meta_t *m)
{
    // Meta first, then the audio: after a crash in between, recovery sees
    // CONFIRMED with a leftover WAV and deletes it; the note is never re-sent.
    m->state = REC_CONFIRMED;
    esp_err_t err = recq_save(m);
    if (err != ESP_OK) return err;
    char w[64];
    path_of(m, "wav", w, sizeof(w));
    unlink(w);

    // Only a few confirmed metas are kept (for "last note" on screen).
    uint32_t seqs[KEEP_CONFIRMED] = { 0 };
    recq_foreach(confirmed_seq_cb, seqs);
    static prune_t p;
    p.below = seqs[KEEP_CONFIRMED - 1];
    p.n = 0;
    if (p.below) recq_foreach(prune_cb, &p);
    for (int i = 0; i < p.n; i++) {
        path_of(&p.list[i], "meta", w, sizeof(w));
        unlink(w);
    }
    return ESP_OK;
}

typedef struct {
    rec_meta_t best;
    bool found;
    bool with_audio;
} latest_t;

static uint32_t seq_of(const rec_meta_t *m)
{
    if (m->seq) return m->seq;
    const char *dash = strrchr(m->id, '-');  // older metas without "seq="
    return dash ? strtoul(dash + 1, NULL, 10) : 0;
}

static bool latest_cb(const rec_meta_t *m, void *arg)
{
    latest_t *l = arg;
    if (l->with_audio && m->state == REC_CONFIRMED) return true;
    if (!l->found || seq_of(m) > seq_of(&l->best)) {
        l->best = *m;
        l->found = true;
    }
    return true;
}

bool recq_latest(rec_meta_t *out, bool with_audio)
{
    latest_t l = { .found = false, .with_audio = with_audio };
    recq_foreach(latest_cb, &l);
    if (l.found) *out = l.best;
    return l.found;
}
