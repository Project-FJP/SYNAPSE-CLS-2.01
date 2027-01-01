"""Zeichnet das App-Symbol (Fenster, Taskleiste, EXE) und das Favicon der Oberfläche.

Aufruf: python scripts/make_icon.py   (braucht Pillow; nur zum Erzeugen, nicht zur Laufzeit)
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SIZES = [16, 24, 32, 48, 64, 128, 256]
PRIMARY = (6, 182, 212, 255)  # --color-primary
CONTAINER = (0, 54, 64, 255)  # --color-primary-container
SURFACE = (11, 15, 23, 255)  # --color-surface


def draw(size: int) -> Image.Image:
    """Chip-Symbol der Kopfzeile auf dunkler Kachel; bei kleinen Größen ohne Pins, damit es scharf bleibt."""
    scale = 8
    big = size * scale
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = round(big * 0.04)
    radius = round(big * 0.2)
    border = max(scale, round(big * 0.035))
    d.rounded_rectangle([pad, pad, big - pad, big - pad], radius=radius, fill=SURFACE)
    d.rounded_rectangle([pad, pad, big - pad, big - pad], radius=radius, fill=CONTAINER, outline=PRIMARY, width=border)
    stroke = max(scale, round(big * (0.075 if size <= 24 else 0.055)))
    outer = big * 0.3
    d.rounded_rectangle([outer, outer, big - outer, big - outer], radius=round(big * 0.06), outline=PRIMARY, width=stroke)
    inner = big * 0.42
    d.rounded_rectangle([inner, inner, big - inner, big - inner], radius=round(big * 0.025), fill=PRIMARY)
    if size >= 32:
        for t in (0.42, 0.58):
            p = big * t
            pin = big * 0.1
            d.line([(p, outer - pin), (p, outer)], fill=PRIMARY, width=stroke)
            d.line([(p, big - outer), (p, big - outer + pin)], fill=PRIMARY, width=stroke)
            d.line([(outer - pin, p), (outer, p)], fill=PRIMARY, width=stroke)
            d.line([(big - outer, p), (big - outer + pin, p)], fill=PRIMARY, width=stroke)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    images = [draw(s) for s in SIZES]
    ico = ROOT / "installers" / "windows" / "synapse-cls.ico"
    images[-1].save(ico, format="ICO", sizes=[(s, s) for s in SIZES], append_images=images[:-1])
    images[2].save(ROOT / "public" / "favicon.ico", format="ICO", sizes=[(16, 16), (32, 32)], append_images=[images[0]])
    draw(512).save(ROOT / "public" / "app-icon.png")
    print(f"geschrieben: {ico.relative_to(ROOT)}, public/favicon.ico, public/app-icon.png")


if __name__ == "__main__":
    main()
