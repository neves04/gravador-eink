#pragma once
#include <stdint.h>

typedef struct {
    uint32_t offset;  // byte inicial no bitmap
    uint8_t w, h;
    int8_t xo, yo;    // deslocamento relativo à origem / linha de base
    uint8_t adv;      // avanço horizontal
} font_glyph_t;

typedef struct {
    const uint8_t *bitmap;
    const font_glyph_t *glyphs;
    uint16_t first, last;
    uint8_t line_h, ascent;
} font_t;

extern const font_t font_small;   // DejaVu Sans 14 px
extern const font_t font_medium;  // DejaVu Sans Bold 18 px
extern const font_t font_big;     // DejaVu Sans Bold 44 px (só ' '..':')
