"""Draws citadel/assets/icon-1024.png: the page's own look (night ground, teal beams) as a keep with its voice rising.

Run with a Python that has Pillow: `python3 citadel/assets/icon.py [out.png]`. The app build (citadel/app.py) turns the PNG into the .icns.
"""

import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

S = 2048  # drawn at 2x, shrunk to 1024
TEAL, AMBER, GROUND, INK = (46, 242, 214), (255, 168, 56), (4, 7, 12), (219, 231, 240)


def mask_of(draw_fn) -> Image.Image:
    layer = Image.new("L", (S, S), 0)
    draw_fn(ImageDraw.Draw(layer))
    return layer


def keep(d: ImageDraw.ImageDraw) -> None:
    """The silhouette: a tall centre tower, two lower flanking towers, a wall, crenellations; coordinates in 1024 space."""
    r = lambda x0, y0, x1, y1: d.rectangle([x0 * 2, y0 * 2, x1 * 2, y1 * 2], fill=255)  # noqa: E731
    r(250, 640, 774, 800)  # wall
    r(430, 330, 594, 640)  # centre tower
    r(270, 470, 395, 640)  # left tower
    r(629, 470, 754, 640)  # right tower
    for x in (430, 497, 564):  # centre merlons
        r(x, 270, x + 30, 330)
    for x in (270, 355):  # side merlons
        r(x, 420, x + 40, 470)
    for x in (629, 714):
        r(x, 420, x + 40, 470)
    r(235, 800, 789, 830)  # plinth


def build(out: Path) -> None:
    tile = mask_of(lambda d: d.rounded_rectangle([100 * 2, 100 * 2, 924 * 2, 924 * 2], radius=190 * 2, fill=255))
    ground = Image.new("RGB", (S, S), GROUND)
    top = Image.linear_gradient("L").resize((S, S))  # black top to white bottom
    ground = Image.composite(Image.new("RGB", (S, S), GROUND), Image.new("RGB", (S, S), (14, 30, 44)), top)
    glow = Image.new("L", (S, S), 0)
    ImageDraw.Draw(glow).ellipse([380 * 2, 160 * 2, 644 * 2, 500 * 2], fill=140)
    glow = glow.filter(ImageFilter.GaussianBlur(120))
    ground = Image.composite(Image.new("RGB", (S, S), TEAL), ground, glow.point(lambda v: v * 0.55))
    art = ground.convert("RGBA")
    for radius, width, alpha in ((70, 16, 255), (118, 14, 190), (166, 12, 120)):  # the voice: beams rising from the keep
        box = [(512 - radius) * 2, (262 - radius) * 2, (512 + radius) * 2, (262 + radius) * 2]
        arc = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(arc).arc(box, 225, 315, fill=TEAL + (alpha,), width=width * 2)
        art = Image.alpha_composite(art, arc)
    body = mask_of(keep)
    halo = Image.new("RGBA", (S, S), TEAL + (0,))
    halo.putalpha(body.filter(ImageFilter.GaussianBlur(40)).point(lambda v: min(255, v * 2) * 0.55))
    art = Image.alpha_composite(art, halo)
    gradient = Image.linear_gradient("L").resize((S, S))
    fill = Image.composite(Image.new("RGB", (S, S), (22, 60, 74)), Image.new("RGB", (S, S), INK), gradient.crop((0, 0, S, S)).point(lambda v: min(255, max(0, (v - 90) * 1.6))))
    art = Image.composite(fill.convert("RGBA"), art, body)
    windows = mask_of(
        lambda d: [d.rectangle([x * 2, y * 2, (x + w) * 2, (y + h) * 2], fill=255) for x, y, w, h in ((486, 400, 52, 110), (318, 520, 34, 70), (672, 520, 34, 70), (470, 700, 84, 100))]
    )
    lit = Image.new("RGBA", (S, S), AMBER + (255,))
    art = Image.composite(lit, art, ImageChops.multiply(windows, body))
    art.putalpha(tile)
    edge = mask_of(lambda d: d.rounded_rectangle([100 * 2, 100 * 2, 924 * 2, 924 * 2], radius=190 * 2, outline=255, width=6))
    art = Image.alpha_composite(art, Image.merge("RGBA", (*Image.new("RGB", (S, S), TEAL).split(), edge.point(lambda v: v * 0.35))))
    art.resize((1024, 1024), Image.LANCZOS).save(out)


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("icon-1024.png"))
