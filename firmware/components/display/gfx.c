#include "gfx.h"
#include "epd.h"

#include <string.h>

static uint8_t s_fb[EPD_FB_SIZE];

uint8_t *gfx_fb(void) { return s_fb; }

void gfx_clear(gfx_color_t c) { memset(s_fb, c ? 0xFF : 0x00, sizeof(s_fb)); }

void gfx_pixel(int x, int y, gfx_color_t c)
{
    if ((unsigned)x >= EPD_W || (unsigned)y >= EPD_H) return;
    uint8_t *b = &s_fb[y * (EPD_W / 8) + (x >> 3)];
    uint8_t m = 0x80 >> (x & 7);
    *b = c ? (*b | m) : (*b & ~m);
}

void gfx_hline(int x, int y, int w, gfx_color_t c) { for (int i = 0; i < w; i++) gfx_pixel(x + i, y, c); }
void gfx_vline(int x, int y, int h, gfx_color_t c) { for (int i = 0; i < h; i++) gfx_pixel(x, y + i, c); }

void gfx_rect(int x, int y, int w, int h, gfx_color_t c)
{
    gfx_hline(x, y, w, c);
    gfx_hline(x, y + h - 1, w, c);
    gfx_vline(x, y, h, c);
    gfx_vline(x + w - 1, y, h, c);
}

void gfx_fill_rect(int x, int y, int w, int h, gfx_color_t c)
{
    for (int j = 0; j < h; j++) gfx_hline(x, y + j, w, c);
}

// Descodifica um codepoint UTF-8; avança *s. Inválido -> '?'.
static uint32_t utf8_next(const char **s)
{
    const uint8_t *p = (const uint8_t *)*s;
    uint32_t cp;
    int n;
    if (p[0] < 0x80) { cp = p[0]; n = 1; }
    else if ((p[0] & 0xE0) == 0xC0 && (p[1] & 0xC0) == 0x80) { cp = ((p[0] & 0x1F) << 6) | (p[1] & 0x3F); n = 2; }
    else if ((p[0] & 0xF0) == 0xE0 && (p[1] & 0xC0) == 0x80 && (p[2] & 0xC0) == 0x80) {
        cp = ((p[0] & 0x0F) << 12) | ((p[1] & 0x3F) << 6) | (p[2] & 0x3F); n = 3;
    } else { cp = '?'; n = 1; }
    *s += n;
    return cp;
}

static const font_glyph_t *glyph(const font_t *f, uint32_t cp)
{
    if (cp < f->first || cp > f->last) cp = '?';
    if (cp < f->first || cp > f->last) cp = f->first;  // fonte só com dígitos
    return &f->glyphs[cp - f->first];
}

static int draw_glyph(int x, int base, const font_t *f, const font_glyph_t *g, gfx_color_t c)
{
    const uint8_t *bm = f->bitmap + g->offset;
    int bit = 0;
    for (int j = 0; j < g->h; j++) {
        for (int i = 0; i < g->w; i++, bit++) {
            if (bm[bit >> 3] & (0x80 >> (bit & 7))) gfx_pixel(x + g->xo + i, base + g->yo + j, c);
        }
    }
    return g->adv;
}

int gfx_text(int x, int y, const font_t *f, const char *s, gfx_color_t c)
{
    int x0 = x, base = y + f->ascent;
    while (*s) x += draw_glyph(x, base, f, glyph(f, utf8_next(&s)), c);
    return x - x0;
}

static int width_n(const font_t *f, const char *s, size_t n)
{
    const char *end = s + n;
    int w = 0;
    while (*s && s < end) w += glyph(f, utf8_next(&s))->adv;
    return w;
}

int gfx_text_width(const font_t *f, const char *s) { return width_n(f, s, strlen(s)); }

int gfx_text_aligned(int y, const font_t *f, const char *s, gfx_align_t a, gfx_color_t c)
{
    int w = gfx_text_width(f, s);
    int x = a == GFX_LEFT ? 0 : a == GFX_CENTER ? (EPD_W - w) / 2 : EPD_W - w;
    return gfx_text(x, y, f, s, c);
}

int gfx_text_wrap(int x, int y, int w, int max_lines, const font_t *f, const char *s, gfx_color_t c)
{
    char line[128];
    int lines = 0;
    while (*s && lines < max_lines) {
        while (*s == ' ') s++;
        if (*s == '\n') { s++; lines++; continue; }  // linha vazia
        // Avança palavra a palavra enquanto couber.
        const char *p = s, *fit = s;
        while (*p && *p != '\n') {
            const char *q = p;
            while (*q == ' ') q++;
            while (*q && *q != ' ' && *q != '\n') q++;
            if (width_n(f, s, q - s) > w) break;
            fit = p = q;
        }
        if (fit == s) {  // palavra maior que a linha: corta por carateres
            fit = s;
            while (*fit && *fit != '\n') {
                const char *q = fit;
                utf8_next(&q);
                if (width_n(f, s, q - s) > w) break;
                fit = q;
            }
            if (fit == s) utf8_next(&fit);
        }
        size_t n = fit - s;
        if (n >= sizeof(line)) n = sizeof(line) - 1;
        memcpy(line, s, n);
        line[n] = 0;
        s = fit;
        if (*s == '\n') s++;
        bool more = *s && lines == max_lines - 1;
        if (more) {  // última linha visível e ainda há texto: reticências
            while (n > 0 && width_n(f, line, n) + width_n(f, "...", 3) > w) {
                do { n--; } while (n > 0 && (line[n] & 0xC0) == 0x80);
            }
            strcpy(line + n, "...");
        }
        gfx_text(x, y + lines * f->line_h, f, line, c);
        lines++;
    }
    return lines;
}
