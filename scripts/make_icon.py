"""Draw AutoTFT's icon: a gold-rimmed hexagon (a board tile) holding a crown (first place)
above a small hex board. Original art, no Riot asset.

    uv run --with pillow python scripts/make_icon.py

writes packaging/AutoTFT.ico (the exe's icon, 16 to 256 pixels) and
src/autotft/web/static/icon.png (the tray icon and the page's favicon).
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
BIG = 1024  # drawn large, then scaled down
ICO_SIZES = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]

GOLD_LIGHT = (250, 224, 150)
GOLD = (224, 179, 84)
GOLD_DARK = (150, 104, 32)
NAVY_TOP = (34, 48, 68)
NAVY_BOTTOM = (9, 13, 19)
TEAL = (64, 196, 186)
RUBY = (226, 78, 96)


def hexagon(cx: float, cy: float, r: float, *, flat: bool = False) -> list[tuple[float, float]]:
    start = 0 if flat else -90
    return [(cx + r * math.cos(math.radians(start + 60 * i)), cy + r * math.sin(math.radians(start + 60 * i)))
            for i in range(6)]


def vertical_gradient(size: int, top: tuple, bottom: tuple) -> Image.Image:
    column = Image.new("RGBA", (1, size))
    for y in range(size):
        t = y / (size - 1)
        column.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
    return column.resize((size, size))


def fill(shape_mask: Image.Image, top: tuple, bottom: tuple) -> Image.Image:
    layer = vertical_gradient(shape_mask.size[0], top, bottom)
    layer.putalpha(shape_mask)
    return layer


def mask(draw_fn) -> Image.Image:
    m = Image.new("L", (BIG, BIG), 0)
    draw_fn(ImageDraw.Draw(m))
    return m


def crown_points(cx: float, base_y: float, width: float, height: float) -> list[tuple[float, float]]:
    w, h = width / 2, height
    return [
        (cx - w, base_y),
        (cx - w * 1.08, base_y - h * 0.78),  # left point
        (cx - w * 0.52, base_y - h * 0.36),
        (cx, base_y - h),  # middle point
        (cx + w * 0.52, base_y - h * 0.36),
        (cx + w * 1.08, base_y - h * 0.78),  # right point
        (cx + w, base_y),
    ]


def draw_icon(*, detailed: bool = True) -> Image.Image:
    """The icon at BIG pixels; ``detailed=False`` keeps only what reads at 16 to 24 pixels."""
    c = BIG / 2
    image = Image.new("RGBA", (BIG, BIG), (0, 0, 0, 0))

    # Soft shadow under the tile.
    shadow = mask(lambda d: d.polygon(hexagon(c, c + 18, BIG * 0.47), fill=150))
    shadow = shadow.resize((BIG // 4, BIG // 4)).filter(ImageFilter.GaussianBlur(6)).resize((BIG, BIG))
    image.alpha_composite(Image.merge("RGBA", [Image.new("L", (BIG, BIG), 0)] * 3 + [shadow]))

    outer = BIG * 0.47
    rim = BIG * (0.075 if detailed else 0.11)
    image.alpha_composite(fill(mask(lambda d: d.polygon(hexagon(c, c, outer), fill=255)), GOLD_LIGHT, GOLD_DARK))
    inner_mask = mask(lambda d: d.polygon(hexagon(c, c, outer - rim), fill=255))
    image.alpha_composite(fill(inner_mask, NAVY_TOP, NAVY_BOTTOM))
    if detailed:  # a thin bright bevel inside the rim
        bevel = ImageChops.subtract(mask(lambda d: d.polygon(hexagon(c, c, outer - rim + 6), fill=255)), inner_mask)
        image.alpha_composite(fill(bevel, (255, 240, 200), GOLD))

    # The board: a few flat hex tiles in perspective under the crown.
    if detailed:
        board = Image.new("RGBA", (BIG, BIG), (0, 0, 0, 0))
        bd = ImageDraw.Draw(board)
        r = BIG * 0.062
        for row, (y, count) in enumerate([(c + BIG * 0.175, 4), (c + BIG * 0.27, 3)]):
            for i in range(count):
                x = c + (i - (count - 1) / 2) * r * 1.95
                pts = [(px, y + (py - y) * 0.55) for px, py in hexagon(x, y, r * 0.93)]  # squashed: seen from above
                bd.polygon(pts, fill=TEAL + (150 - 40 * row,), outline=(150, 235, 225, 210), width=6)
        image.alpha_composite(board)

    # The crown.
    base_y = c + BIG * (0.035 if detailed else 0.14)
    width, height = BIG * (0.46 if detailed else 0.56), BIG * (0.33 if detailed else 0.4)
    points = crown_points(c, base_y, width, height)
    band = BIG * (0.07 if detailed else 0.1)
    crown_mask = mask(lambda d: (d.polygon(points, fill=255),
                                 d.rectangle([c - width / 2, base_y - 2, c + width / 2, base_y + band], fill=255)))
    outline_mask = crown_mask.filter(ImageFilter.MaxFilter(25 if detailed else 41))
    image.alpha_composite(fill(outline_mask, (60, 38, 8), (30, 18, 4)))
    image.alpha_composite(fill(crown_mask, GOLD_LIGHT, GOLD_DARK))
    if detailed:
        d = ImageDraw.Draw(image)
        d.line([(c - width / 2, base_y), (c + width / 2, base_y)], fill=(110, 72, 16, 255), width=10)
        for x, y in (points[1], points[3], points[5]):  # a pearl on each point
            pr = BIG * 0.032
            d.ellipse([x - pr, y - pr, x + pr, y + pr], fill=GOLD_LIGHT, outline=(110, 72, 16, 255), width=8)
        gem_y = base_y + band / 2
        for x, colour in ((c - width * 0.3, TEAL), (c, RUBY), (c + width * 0.3, TEAL)):
            gr = BIG * (0.03 if colour == TEAL else 0.038)
            d.polygon(hexagon(x, gem_y, gr), fill=colour + (255,), outline=(60, 38, 8, 255), width=6)
    return image


def render(size: int) -> Image.Image:
    source = draw_icon(detailed=size >= 32)
    return source.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    frames = [render(size) for size in ICO_SIZES]
    ico = ROOT / "packaging" / "AutoTFT.ico"
    frames[-1].save(ico, format="ICO", sizes=[(s, s) for s in ICO_SIZES], append_images=frames[:-1])
    png = ROOT / "src" / "autotft" / "web" / "static" / "icon.png"
    frames[-1].save(png)
    print(f"Wrote {ico.relative_to(ROOT)} and {png.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
