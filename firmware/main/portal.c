#include "portal.h"
#include "app.h"
#include "lang.h"
#include "netcfg.h"
#include "recq.h"
#include "sync.h"
#include "sync_http.h"
#include "wifi.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "esp_app_desc.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_random.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/sockets.h"

static const char *TAG = "portal";
#define IDLE_TIMEOUT_MS (15 * 60 * 1000)  // closes by itself when nobody uses it
#define MAX_NETS 20

static volatile portal_state_t s_state = PORTAL_OFF;
static char s_ssid[33], s_pass[9], s_msg[160];
static httpd_handle_t s_httpd;
static TaskHandle_t s_dns_task;
static volatile bool s_dns_run;
static volatile TickType_t s_last_use;
static wifi_net_t s_nets[MAX_NETS];
static int s_nnets;

bool portal_active(void) { return s_state != PORTAL_OFF; }
portal_state_t portal_state(void) { return s_state; }
const char *portal_ssid(void) { return s_ssid; }
const char *portal_password(void) { return s_pass; }
const char *portal_message(void) { return s_msg; }

static void set_state(portal_state_t st, const char *msg)
{
    s_state = st;
    snprintf(s_msg, sizeof(s_msg), "%s", msg ? msg : "");
    g_app.redraw = true;
}

// --- DNS: every name resolves to us (192.168.4.1), so phones open the portal -------

static void dns_task(void *arg)
{
    int sock = socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in a = { .sin_family = AF_INET, .sin_port = htons(53), .sin_addr.s_addr = htonl(INADDR_ANY) };
    if (sock < 0 || bind(sock, (struct sockaddr *)&a, sizeof(a)) < 0) {
        ESP_LOGE(TAG, "DNS socket failed");
        if (sock >= 0) close(sock);
        s_dns_task = NULL;
        vTaskDelete(NULL);
    }
    struct timeval tv = { .tv_sec = 1 };
    setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    uint8_t buf[512];
    while (s_dns_run) {
        struct sockaddr_in from;
        socklen_t fl = sizeof(from);
        int n = recvfrom(sock, buf, sizeof(buf) - 16, 0, (struct sockaddr *)&from, &fl);
        if (n < 12 || (buf[2] & 0x80)) continue;  // too short, or not a query
        // Find the end of the question (name + type + class) and answer with an A record.
        int p = 12;
        while (p < n && buf[p]) p += buf[p] + 1;
        p += 5;
        if (p > n) continue;
        buf[2] = 0x81; buf[3] = 0x80;              // response, recursion available, no error
        buf[6] = 0; buf[7] = 1;                    // one answer
        buf[8] = buf[9] = buf[10] = buf[11] = 0;   // no authority/additional records
        static const uint8_t ans[] = { 0xC0, 0x0C, 0, 1, 0, 1, 0, 0, 0, 60, 0, 4, 192, 168, 4, 1 };
        memcpy(buf + p, ans, sizeof(ans));
        sendto(sock, buf, p + sizeof(ans), 0, (struct sockaddr *)&from, fl);
    }
    close(sock);
    s_dns_task = NULL;
    vTaskDelete(NULL);
}

// --- HTML helpers ---------------------------------------------------------------

static void send_esc(httpd_req_t *r, const char *s)
{
    char out[8];
    for (; *s; s++) {
        const char *e = NULL;
        switch (*s) {
        case '&': e = "&amp;"; break;
        case '<': e = "&lt;"; break;
        case '>': e = "&gt;"; break;
        case '"': e = "&quot;"; break;
        case '\'': e = "&#39;"; break;
        }
        if (e) httpd_resp_sendstr_chunk(r, e);
        else { out[0] = *s; out[1] = 0; httpd_resp_sendstr_chunk(r, out); }
    }
}

static const char *HEAD =
    "<!doctype html><html lang=%s><meta charset=utf-8>"
    "<meta name=viewport content='width=device-width,initial-scale=1'>%s<title>Gravador</title><style>"
    "body{font:16px system-ui,sans-serif;margin:0;background:#f6f6f8;color:#1d1d1f}"
    "main{max-width:480px;margin:0 auto;padding:1em 1.2em 3em}h1{font-size:1.4em}"
    "label{display:block;margin:1em 0 .3em;font-weight:600}"
    "input,select{font:inherit;width:100%%;box-sizing:border-box;padding:.6em;border:1px solid #ccc;"
    "border-radius:8px;background:#fff}.hint{color:#6e6e73;font-size:.88em;margin:.3em 0}"
    "button,.btn{display:block;width:100%%;margin-top:1.4em;padding:.8em;font:inherit;font-weight:600;"
    "border:0;border-radius:10px;background:#0b57d0;color:#fff;text-align:center;text-decoration:none}"
    ".lang{text-align:right;font-size:.9em}.lang a{color:#0b57d0}.lang b{color:#1d1d1f}"
    ".sec{background:#e8e8ed;color:#1d1d1f}.card{background:#fff;border-radius:12px;padding:.9em 1.1em;"
    "margin:1em 0;border:1px solid #e3e3e8}.ok{color:#1e7d32}.err{color:#b3261e}"
    "</style><main>";

static void page_start(httpd_req_t *r, const char *extra_head)
{
    httpd_resp_set_type(r, "text/html; charset=utf-8");
    httpd_resp_set_hdr(r, "Cache-Control", "no-store");
    char head[1400];
    snprintf(head, sizeof(head), HEAD, L("en", "pt-PT"), extra_head ? extra_head : "");
    httpd_resp_sendstr_chunk(r, head);
}

static esp_err_t page_end(httpd_req_t *r)
{
    httpd_resp_sendstr_chunk(r, "</main></html>");
    return httpd_resp_sendstr_chunk(r, NULL);
}

// --- pages ----------------------------------------------------------------------

static esp_err_t form_get(httpd_req_t *r)
{
    s_last_use = xTaskGetTickCount();
    char q[32], v[8];
    if (httpd_req_get_url_query_str(r, q, sizeof(q)) == ESP_OK) {
        if (strstr(q, "scan")) s_nnets = wifi_scan(s_nets, MAX_NETS);
        if (httpd_query_key_value(q, "lang", v, sizeof(v)) == ESP_OK) lang_set(v);  // also the screen
    }
    netcfg_t c;
    netcfg_load(&c);
    page_start(r, NULL);
    httpd_resp_sendstr_chunk(r, L("<p class=lang><b>English</b> · <a href='/?lang=pt'>Português</a></p>",
                                  "<p class=lang><a href='/?lang=en'>English</a> · <b>Português</b></p>"));
    httpd_resp_sendstr_chunk(r, L("<h1>Set up the recorder</h1>"
        "<p class=hint>The recorder uploads your notes over Wi-Fi to the gravador server on your "
        "network. The server address and the token are on the server's dashboard, under "
        "<b>Settings → Recorders</b>.</p>"
        "<form method=post action=/save>"
        "<label>Wi-Fi network</label><select name=ssid>",
        "<h1>Configurar o gravador</h1>"
        "<p class=hint>O gravador envia as notas pelo Wi-Fi para o servidor gravador, na tua rede. "
        "O endereço do servidor e o token estão no painel do servidor, em <b>Definições → Gravadores</b>.</p>"
        "<form method=post action=/save>"
        "<label>Rede Wi-Fi</label><select name=ssid>"));
    bool listed = false;
    for (int i = 0; i < s_nnets; i++) {
        bool sel = !strcmp(s_nets[i].ssid, c.ssid);
        listed |= sel;
        httpd_resp_sendstr_chunk(r, sel ? "<option selected value=\"" : "<option value=\"");
        send_esc(r, s_nets[i].ssid);
        httpd_resp_sendstr_chunk(r, "\">");
        send_esc(r, s_nets[i].ssid);
        char sig[48];
        snprintf(sig, sizeof(sig), " (%s%s)",
                 s_nets[i].rssi > -60 ? L("strong", "forte") : s_nets[i].rssi > -75 ? L("medium", "média") : L("weak", "fraca"),
                 s_nets[i].open ? L(", open", ", aberta") : "");
        httpd_resp_sendstr_chunk(r, sig);
        httpd_resp_sendstr_chunk(r, "</option>");
    }
    if (c.ssid[0] && !listed) {
        httpd_resp_sendstr_chunk(r, "<option selected value=\"");
        send_esc(r, c.ssid);
        httpd_resp_sendstr_chunk(r, "\">");
        send_esc(r, c.ssid);
        httpd_resp_sendstr_chunk(r, L(" (current, not found)</option>", " (atual, não encontrada)</option>"));
    }
    httpd_resp_sendstr_chunk(r, L("<option value=\"\">Another network (type its name)…</option></select>"
        "<input name=ssid_other placeholder='Network name, if it is not listed' style='margin-top:.5em'>"
        "<p class=hint>2.4 GHz networks only. <a href='/?scan=1'>Scan again</a></p>"
        "<label>Wi-Fi password</label><input type=password name=pass autocomplete=off placeholder='",
        "<option value=\"\">Outra rede (escrever o nome)…</option></select>"
        "<input name=ssid_other placeholder='Nome da rede, se não estiver na lista' style='margin-top:.5em'>"
        "<p class=hint>Só redes de 2,4 GHz. <a href='/?scan=1'>Procurar redes de novo</a></p>"
        "<label>Password do Wi-Fi</label><input type=password name=pass autocomplete=off placeholder='"));
    httpd_resp_sendstr_chunk(r, c.pass[0] ? L("(saved; leave empty to keep it)", "(guardada; deixa vazio para manter)") : "");
    httpd_resp_sendstr_chunk(r, L("'><label>Server</label>", "'><label>Servidor</label>"));
    httpd_resp_sendstr_chunk(r, "<input type=url name=server required placeholder='http://192.168.1.10:8000' value=\"");
    send_esc(r, c.server);
    httpd_resp_sendstr_chunk(r, L("\"><p class=hint>With http:// and the port, as shown on the dashboard.</p>",
                                  "\"><p class=hint>Com http:// e a porta, como aparece no painel.</p>"));
    httpd_resp_sendstr_chunk(r, "<label>Token</label><input name=token autocomplete=off autocapitalize=off "
                                "spellcheck=false placeholder='");
    httpd_resp_sendstr_chunk(r, c.token[0] ? L("(saved; leave empty to keep it)", "(guardado; deixa vazio para manter)")
                                           : L("64 letters and digits from the dashboard", "64 letras e números do painel"));
    httpd_resp_sendstr_chunk(r, L("'><button>Save and test</button></form>"
                                  "<form method=post action=/done><button class=sec>Leave without changes</button></form>",
                                  "'><button>Guardar e testar</button></form>"
                                  "<form method=post action=/done><button class=sec>Sair sem mudar nada</button></form>"));
    char foot[96];
    snprintf(foot, sizeof(foot), "<p class=hint>%s · firmware %s</p>", wifi_device_id(), esp_app_get_description()->version);
    httpd_resp_sendstr_chunk(r, foot);
    return page_end(r);
}

// URL-decodes "key=value&..." form fields in place.
static void form_value(char *body, const char *key, char *out, size_t len)
{
    out[0] = 0;
    size_t kl = strlen(key);
    for (char *p = body; p && *p; p = strchr(p, '&') ? strchr(p, '&') + 1 : NULL) {
        if (strncmp(p, key, kl) || p[kl] != '=') continue;
        const char *v = p + kl + 1;
        size_t n = 0;
        while (*v && *v != '&' && n + 1 < len) {
            if (*v == '+') { out[n++] = ' '; v++; }
            else if (*v == '%' && isxdigit((unsigned char)v[1]) && isxdigit((unsigned char)v[2])) {
                char h[3] = { v[1], v[2], 0 };
                out[n++] = (char)strtol(h, NULL, 16);
                v += 3;
            } else out[n++] = *v++;
        }
        out[n] = 0;
        return;
    }
}

static void trim(char *s)
{
    char *b = s;
    while (isspace((unsigned char)*b)) b++;
    memmove(s, b, strlen(b) + 1);
    size_t n = strlen(s);
    while (n && isspace((unsigned char)s[n - 1])) s[--n] = 0;
}

static void test_task(void *arg)
{
    netcfg_t c;
    netcfg_load(&c);
    set_state(PORTAL_TESTING, L("Connecting to Wi-Fi...", "A ligar ao Wi-Fi..."));
    esp_err_t err = wifi_up(c.ssid, c.pass, 20000);
    if (err != ESP_OK) {
        set_state(PORTAL_FAILED,
                  err == ESP_ERR_NOT_FOUND
                      ? L("The Wi-Fi network was not found. Is it 2.4 GHz and in range?",
                          "A rede Wi-Fi não foi encontrada. É de 2,4 GHz e está perto?")
                  : err == ESP_ERR_INVALID_RESPONSE ? L("The Wi-Fi password is wrong.", "A password do Wi-Fi está errada.")
                                                    : L("Could not connect to the Wi-Fi.", "Não foi possível ligar ao Wi-Fi."));
        vTaskDelete(NULL);
    }
    set_state(PORTAL_TESTING, L("Wi-Fi connected. Contacting the server...", "Wi-Fi ligado. A contactar o servidor..."));
    sync_resp_t st;
    err = sync_get_status(c.server, c.token, NULL, &st);
    wifi_down();  // only leaves the home network: the portal's own network stays up
    if (err != ESP_OK || st.http_status == 0) {
        set_state(PORTAL_FAILED, L("The Wi-Fi works, but the server does not answer. Check the address and port.",
                                   "O Wi-Fi funciona, mas o servidor não responde. Confirma o endereço e a porta."));
    } else if (st.http_status == 401) {
        set_state(PORTAL_FAILED, L("The server answered, but the token is wrong. Copy it again from the dashboard.",
                                   "O servidor respondeu, mas o token está errado. Copia-o outra vez do painel."));
    } else if (st.http_status != 200) {
        char m[110];
        snprintf(m, sizeof(m), L("The server answered with an error (HTTP %d). Is it the gravador server?",
                                 "O servidor respondeu com um erro (HTTP %d). É mesmo o servidor gravador?"),
                 st.http_status);
        set_state(PORTAL_FAILED, m);
    } else {
        if (st.lang[0]) lang_set(st.lang);
        set_state(PORTAL_OK, L("All set: Wi-Fi and server working.", "Tudo certo: Wi-Fi e servidor a funcionar."));
    }
    vTaskDelete(NULL);
}

static esp_err_t save_post(httpd_req_t *r)
{
    s_last_use = xTaskGetTickCount();
    char body[640];
    int n = 0, k;
    if (r->content_len >= sizeof(body)) return httpd_resp_send_err(r, HTTPD_400_BAD_REQUEST, "too long");
    while (n < r->content_len && (k = httpd_req_recv(r, body + n, r->content_len - n)) > 0) n += k;
    body[n] = 0;
    char ssid[33], other[33], pass[65], server[96], token[96];
    form_value(body, "ssid", ssid, sizeof(ssid));
    form_value(body, "ssid_other", other, sizeof(other));
    form_value(body, "pass", pass, sizeof(pass));
    form_value(body, "server", server, sizeof(server));
    form_value(body, "token", token, sizeof(token));
    trim(other); trim(server); trim(token);
    if (other[0]) strcpy(ssid, other);
    size_t sl = strlen(server);
    while (sl && server[sl - 1] == '/') server[--sl] = 0;

    const char *problem = NULL;
    netcfg_t c;
    netcfg_load(&c);
    if (!ssid[0]) problem = L("Choose a Wi-Fi network or type its name.", "Escolhe uma rede Wi-Fi ou escreve o nome.");
    else if (strncmp(server, "http://", 7) && strncmp(server, "https://", 8))
        problem = L("The server must start with http://", "O servidor tem de começar por http://");
    else if (!token[0] && !c.token[0])
        problem = L("The token is missing (it is on the server's dashboard).", "Falta o token (está no painel do servidor).");
    if (problem) {
        page_start(r, NULL);
        httpd_resp_sendstr_chunk(r, L("<h1>Something is missing</h1><p class=err>", "<h1>Falta algo</h1><p class=err>"));
        httpd_resp_sendstr_chunk(r, problem);
        httpd_resp_sendstr_chunk(r, L("</p><a class=btn href=/>Back</a>", "</p><a class=btn href=/>Voltar</a>"));
        return page_end(r);
    }
    // An empty password keeps the saved one only for the same network.
    bool keep_pass = !pass[0] && !strcmp(ssid, c.ssid);
    netcfg_set("ssid", ssid);
    if (!keep_pass) netcfg_set("pass", pass);
    netcfg_set("server", server);
    if (token[0]) netcfg_set("token", token);
    ESP_LOGI(TAG, "settings saved for network %s, server %s", ssid, server);
    sync_reload_config();
    set_state(PORTAL_TESTING, L("Testing...", "A testar..."));
    xTaskCreate(test_task, "portal_test", 6144, NULL, 4, NULL);
    httpd_resp_set_status(r, "303 See Other");
    httpd_resp_set_hdr(r, "Location", "/result");
    return httpd_resp_send(r, NULL, 0);
}

static esp_err_t result_get(httpd_req_t *r)
{
    s_last_use = xTaskGetTickCount();
    portal_state_t st = s_state;
    page_start(r, st == PORTAL_TESTING ? "<meta http-equiv=refresh content=2>" : NULL);
    if (st == PORTAL_TESTING) {
        httpd_resp_sendstr_chunk(r, L("<h1>Testing…</h1><div class=card>", "<h1>A testar…</h1><div class=card>"));
        send_esc(r, s_msg);
        httpd_resp_sendstr_chunk(r, L("</div><p class=hint>The phone may lose the connection to the recorder for a "
                                      "few seconds. If this page stops, join the recorder's network again.</p>",
                                      "</div><p class=hint>O telemóvel pode perder a ligação ao gravador "
                                      "uns segundos. Se esta página parar, volta a ligar-te à rede do gravador.</p>"));
    } else if (st == PORTAL_OK) {
        httpd_resp_sendstr_chunk(r, L("<h1 class=ok>✓ Done</h1><div class=card>", "<h1 class=ok>✓ Pronto</h1><div class=card>"));
        send_esc(r, s_msg);
        httpd_resp_sendstr_chunk(r, L("</div><p>The recorder uploads your notes by itself whenever there is Wi-Fi.</p>"
                                      "<form method=post action=/done><button>Finish</button></form>",
                                      "</div><p>O gravador vai enviar as notas sozinho sempre que houver Wi-Fi.</p>"
                                      "<form method=post action=/done><button>Terminar</button></form>"));
    } else {
        httpd_resp_sendstr_chunk(r, L("<h1 class=err>It did not work</h1><div class=card>",
                                      "<h1 class=err>Não funcionou</h1><div class=card>"));
        send_esc(r, s_msg);
        httpd_resp_sendstr_chunk(r, L("</div><p class=hint>The settings were saved. Fix them and test again, or "
                                      "finish and the recorder keeps trying later.</p>"
                                      "<a class=btn href=/>Fix</a>"
                                      "<form method=post action=/done><button class=sec>Finish anyway</button></form>",
                                      "</div><p class=hint>As definições ficaram guardadas. Corrige e testa de novo, "
                                      "ou termina e o gravador continua a tentar mais tarde.</p>"
                                      "<a class=btn href=/>Corrigir</a>"
                                      "<form method=post action=/done><button class=sec>Terminar assim</button></form>"));
    }
    return page_end(r);
}

static void stop_later(void *arg)
{
    vTaskDelay(pdMS_TO_TICKS(1500));  // let the last page reach the phone
    portal_stop();
    vTaskDelete(NULL);
}

static esp_err_t done_post(httpd_req_t *r)
{
    page_start(r, NULL);
    httpd_resp_sendstr_chunk(r, L("<h1>See you</h1><p>The recorder's network is switching off. You can "
                                  "join your own Wi-Fi again.</p>",
                                  "<h1>Até já</h1><p>A rede do gravador vai desligar-se. "
                                  "Podes voltar a ligar o telemóvel ao teu Wi-Fi.</p>"));
    page_end(r);
    xTaskCreate(stop_later, "portal_stop", 3072, NULL, 4, NULL);
    return ESP_OK;
}

// Anything else (captive-portal checks like /generate_204 or /hotspot-detect.html)
// is sent to the form, which makes phones open it automatically.
static esp_err_t redirect_404(httpd_req_t *r, httpd_err_code_t code)
{
    httpd_resp_set_status(r, "302 Found");
    httpd_resp_set_hdr(r, "Location", "http://192.168.4.1/");
    return httpd_resp_send(r, NULL, 0);
}

// --- start/stop -----------------------------------------------------------------

static void watchdog_task(void *arg)
{
    while (portal_active()) {
        vTaskDelay(pdMS_TO_TICKS(10000));
        if (portal_active() && s_state != PORTAL_TESTING &&
            xTaskGetTickCount() - s_last_use > pdMS_TO_TICKS(IDLE_TIMEOUT_MS)) {
            ESP_LOGI(TAG, "closing after 15 min without use");
            portal_stop();
        }
    }
    vTaskDelete(NULL);
}

void portal_start(void)
{
    if (portal_active()) return;
    sync_hold(true);
    snprintf(s_ssid, sizeof(s_ssid), "%s", wifi_device_id());
    snprintf(s_pass, sizeof(s_pass), "%08lu", (unsigned long)(esp_random() % 100000000UL));
    if (wifi_ap_start(s_ssid, s_pass) != ESP_OK) {
        ESP_LOGE(TAG, "could not start the access point");
        return;
    }
    s_nnets = wifi_scan(s_nets, MAX_NETS);
    s_dns_run = true;
    xTaskCreate(dns_task, "dns", 3072, NULL, 4, &s_dns_task);
    httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
    cfg.lru_purge_enable = true;
    cfg.stack_size = 8192;
    if (httpd_start(&s_httpd, &cfg) == ESP_OK) {
        static const httpd_uri_t uris[] = {
            { .uri = "/", .method = HTTP_GET, .handler = form_get },
            { .uri = "/save", .method = HTTP_POST, .handler = save_post },
            { .uri = "/result", .method = HTTP_GET, .handler = result_get },
            { .uri = "/done", .method = HTTP_POST, .handler = done_post },
        };
        for (size_t i = 0; i < sizeof(uris) / sizeof(uris[0]); i++) httpd_register_uri_handler(s_httpd, &uris[i]);
        httpd_register_err_handler(s_httpd, HTTPD_404_NOT_FOUND, redirect_404);
    }
    s_last_use = xTaskGetTickCount();
    set_state(PORTAL_WAITING, NULL);
    xTaskCreate(watchdog_task, "portal_wd", 2560, NULL, 2, NULL);
    ESP_LOGI(TAG, "setup portal on network %s (%d networks found)", s_ssid, s_nnets);
}

void portal_stop(void)
{
    if (!portal_active()) return;
    if (s_httpd) {
        httpd_stop(s_httpd);
        s_httpd = NULL;
    }
    s_dns_run = false;
    wifi_ap_stop();
    set_state(PORTAL_OFF, NULL);
    ESP_LOGI(TAG, "setup portal closed");
    sync_hold(false);
}
