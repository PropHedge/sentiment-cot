#!/usr/bin/env python3
"""
make_icon.py
============
Genera il logo dell'app (assets/logo.png) e l'icona Windows
(assets/icon.ico, 16-256 px). Stesso disegno dell'SVG usato nella
dashboard: quadrato arrotondato con sfumatura indaco -> verde acqua e
una linea di prezzo bianca che sale fino a un punto.

Uso:  py make_icon.py
"""

import os

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "assets")

C1 = (99, 91, 255)     # indaco-viola (in alto a sinistra)
C2 = (45, 212, 191)    # verde acqua (in basso a destra)

# linea di prezzo (coordinate 0-1), uguale all'SVG in dashboard.html
LINE = [(0.23, 0.67), (0.42, 0.47), (0.55, 0.58), (0.75, 0.34)]
DOT = (0.75, 0.34)


def gradient(size):
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * (size - 1))
            px[x, y] = tuple(int(C1[i] + (C2[i] - C1[i]) * t) for i in range(3))
    return img


def render(size, ss=4):
    S = size * ss
    base = gradient(S).convert("RGBA")

    # leggera luce in alto per dare profondità
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((-S * 0.4, -S * 0.9, S * 0.9, S * 0.4), fill=(255, 255, 255, 40))
    base = Image.alpha_composite(base, glow.filter(ImageFilter.GaussianBlur(S * 0.18)))

    # segno bianco
    mark = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(mark)
    w = max(2, int(S * 0.085))
    pts = [(x * S, y * S) for x, y in LINE]
    d.line(pts, fill=(255, 255, 255, 255), width=w, joint="curve")
    r = w / 2
    for x, y in pts[:-1]:                       # estremi arrotondati
        d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, 255))
    R = S * 0.085                               # punto finale
    cx, cy = DOT[0] * S, DOT[1] * S
    d.ellipse((cx - R, cy - R, cx + R, cy + R), fill=(255, 255, 255, 255))

    # ombra morbida sotto il segno
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shadow.paste((20, 16, 60, 90), mask=mark.split()[3])
    shadow = shadow.filter(ImageFilter.GaussianBlur(S * 0.02))
    base = Image.alpha_composite(base, shadow.transform((S, S), Image.AFFINE, (1, 0, 0, 0, 1, -S * 0.012)))
    base = Image.alpha_composite(base, mark)

    # maschera "squircle" (angoli molto arrotondati, stile app moderna)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.27), fill=255)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(base, (0, 0), mask)
    return out.resize((size, size), Image.LANCZOS)


def main():
    os.makedirs(ASSETS, exist_ok=True)
    big = render(512)
    big.save(os.path.join(ASSETS, "logo.png"))
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [render(s) for s in sizes]
    frames[-1].save(os.path.join(ASSETS, "icon.ico"), sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    print("Creati assets/logo.png e assets/icon.ico")


if __name__ == "__main__":
    main()
