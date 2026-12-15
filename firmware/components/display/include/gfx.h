#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "font.h"

// In-memory 1-bit 200x200 framebuffer. Draw here, then call
// epd_show(gfx_fb(), ...). Coordinates: (0,0) is the top-left corner.
typedef enum { GFX_BLACK = 0, GFX_WHITE = 1 } gfx_color_t;
typedef enum { GFX_LEFT, GFX_CENTER, GFX_RIGHT } gfx_align_t;

uint8_t *gfx_fb(void);
void gfx_clear(gfx_color_t c);
void gfx_pixel(int x, int y, gfx_color_t c);
void gfx_hline(int x, int y, int w, gfx_color_t c);
void gfx_vline(int x, int y, int h, gfx_color_t c);
void gfx_rect(int x, int y, int w, int h, gfx_color_t c);
void gfx_fill_rect(int x, int y, int w, int h, gfx_color_t c);

// UTF-8 text (Latin-1 range). 'y' is the top of the line. Returns the drawn width.
int gfx_text(int x, int y, const font_t *f, const char *s, gfx_color_t c);
int gfx_text_width(const font_t *f, const char *s);
int gfx_text_aligned(int y, const font_t *f, const char *s, gfx_align_t a, gfx_color_t c);
// Word-wraps within 'w' px, at most 'max_lines'. Returns the number of lines used.
int gfx_text_wrap(int x, int y, int w, int max_lines, const font_t *f, const char *s, gfx_color_t c);
