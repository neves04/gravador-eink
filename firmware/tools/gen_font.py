#!/usr/bin/env python3
"""Gera fontes bitmap 1-bit (C) a partir de TTF, para o ecrã e-ink.

Cobre U+0020..U+00FF (ASCII + Latin-1), suficiente para português.
Uso: gen_font.py <ttf> <px> <nome> <saida.h> [ultimo_codepoint_hex]
"""
import sys
from PIL import Image, ImageDraw, ImageFont


def main():
    ttf, px, name, out = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
    last = int(sys.argv[5], 16) if len(sys.argv) > 5 else 0xFF
    first = 0x20
    font = ImageFont.truetype(ttf, px)
    ascent, descent = font.getmetrics()

    bits = []  # stream contínuo de bits
    glyphs = []
    for cp in range(first, last + 1):
        ch = chr(cp)
        if 0x7F <= cp <= 0x9F:  # controlo C1: sem glifo
            glyphs.append((len(bits) // 8, 0, 0, 0, 0, 0))
            continue
        adv = int(round(font.getlength(ch)))
        bbox = font.getbbox(ch)
        w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
        if w <= 0 or h <= 0:
            glyphs.append((len(bits) // 8, 0, 0, 0, 0, adv))
            continue
        img = Image.new("L", (w, h), 0)
        ImageDraw.Draw(img).text((-bbox[0], -bbox[1]), ch, font=font, fill=255)
        # alinha cada glifo ao byte para simplificar o offset
        while len(bits) % 8:
            bits.append(0)
        off = len(bits) // 8
        px_ = img.load()
        for y in range(h):
            for x in range(w):
                bits.append(1 if px_[x, y] >= 128 else 0)
        glyphs.append((off, w, h, bbox[0], bbox[1] - ascent, adv))
    while len(bits) % 8:
        bits.append(0)
    data = bytes(
        sum(b << (7 - i) for i, b in enumerate(bits[n:n + 8]))
        for n in range(0, len(bits), 8)
    )

    with open(out, "w") as f:
        f.write(f"// Gerado por tools/gen_font.py a partir de {ttf.split('/')[-1]} {px}px. Não editar.\n")
        f.write("// Fonte DejaVu: licença Bitstream Vera / DejaVu (permite redistribuição).\n")
        f.write('#pragma once\n#include "font.h"\n\n')
        f.write(f"static const uint8_t {name}_bitmap[{len(data)}] = {{\n")
        for i in range(0, len(data), 16):
            f.write("    " + ",".join(f"0x{b:02x}" for b in data[i:i + 16]) + ",\n")
        f.write("};\n\n")
        f.write(f"static const font_glyph_t {name}_glyphs[{len(glyphs)}] = {{\n")
        for cp, g in zip(range(first, last + 1), glyphs):
            f.write(f"    {{{g[0]},{g[1]},{g[2]},{g[3]},{g[4]},{g[5]}}}, // U+{cp:04X}\n")
        f.write("};\n\n")
        f.write(
            f"const font_t {name} = {{ {name}_bitmap, {name}_glyphs, 0x{first:02X}, 0x{last:02X}, "
            f"{ascent + descent}, {ascent} }};\n"
        )


if __name__ == "__main__":
    main()
