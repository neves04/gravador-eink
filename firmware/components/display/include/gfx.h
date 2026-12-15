#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "font.h"

// Framebuffer 1-bit 200x200 em memória. Desenha-se aqui e depois chama-se
// epd_show(gfx_fb(), ...). Coordenadas: (0,0) canto superior esquerdo.
typedef enum { GFX_BLACK = 0, GFX_WHITE = 1 } gfx_color_t;
typedef enum { GFX_LEFT, GFX_CENTER, GFX_RIGHT } gfx_align_t;

uint8_t *gfx_fb(void);
void gfx_clear(gfx_color_t c);
void gfx_pixel(int x, int y, gfx_color_t c);
void gfx_hline(int x, int y, int w, gfx_color_t c);
void gfx_vline(int x, int y, int h, gfx_color_t c);
void gfx_rect(int x, int y, int w, int h, gfx_color_t c);
void gfx_fill_rect(int x, int y, int w, int h, gfx_color_t c);

// Texto UTF-8 (Latin-1). 'y' é o topo da linha. Devolve a largura desenhada.
int gfx_text(int x, int y, const font_t *f, const char *s, gfx_color_t c);
int gfx_text_width(const font_t *f, const char *s);
int gfx_text_aligned(int y, const font_t *f, const char *s, gfx_align_t a, gfx_color_t c);
// Quebra por palavras dentro de 'w' px; no máx. 'max_lines'. Devolve linhas usadas.
int gfx_text_wrap(int x, int y, int w, int max_lines, const font_t *f, const char *s, gfx_color_t c);
