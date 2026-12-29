"""Draws Hearth's icons: the app logo (a fireplace with its fire on a round, ember-coloured
badge) and one coloured tile per tool. A developer tool, not used while Hearth runs:

    python -m hearth.make_icons

writes hearth/icon.png, hearth/icon.ico (every size Windows asks for, with simpler drawings
for the tiny ones) and hearth/apps/<tool>/icon.png. Needs Pillow only. No Qt here.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable, Dict, List, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
SUPERSAMPLE = 4             # draw big and shrink, for smooth edges
TOOL_ICON_SIZE = 128        # tool tiles are shown at 22-48 px; 128 keeps them sharp on 4K screens
ICO_SIZES = (256, 128, 64, 48, 40, 32, 24, 20, 16)

Colour = Tuple[int, int, int]
STONE = (246, 234, 214, 255)
STONE_SHADE = (222, 204, 178, 255)
OPENING = (28, 20, 22, 255)
FLAME_OUTER, FLAME_MIDDLE, FLAME_INNER = (240, 98, 34, 255), (252, 156, 38, 255), (255, 226, 120, 255)
BADGE_TOP, BADGE_BOTTOM = (255, 166, 72), (214, 62, 28)     # the logo's round badge: embers
BADGE_RIM = (150, 40, 20, 255)
CREAM = (255, 244, 228, 255)
HEARTH_DARK = (74, 26, 20, 255)                             # inside the fireplace

# top and bottom of each tool's tile gradient
TOOL_COLOURS: Dict[str, Tuple[Colour, Colour]] = {
    "home": ((255, 168, 76), (232, 89, 12)),
    "photos": ((92, 182, 255), (28, 112, 214)),
    "mail": ((160, 128, 255), (98, 64, 214)),
    "printing": ((72, 214, 170), (12, 140, 112)),
    "myapps": ((255, 128, 160), (214, 40, 96)),
}


# ===== building blocks
def gradient_tile(size: int, top: Colour, bottom: Colour, radius_share: float = 0.22,
                  soft_sheen: bool = False) -> Image.Image:
    """A rounded square filled with a top-to-bottom gradient and a faint sheen at the top
    (blurred into the colour with soft_sheen, rather than ending in a crisp line)."""
    column = Image.new("RGBA", (1, size))
    for y in range(size):
        share = y / (size - 1)
        column.putpixel((0, y), tuple(int(top[i] + (bottom[i] - top[i]) * share) for i in range(3)) + (255,))
    fill = column.resize((size, size))
    sheen = Image.new("RGBA", (size, size), (255, 255, 255, 0))
    ImageDraw.Draw(sheen).ellipse([-size * 0.3, -size * 0.75, size * 1.3, size * 0.42],
                                  fill=(255, 255, 255, 26))
    if soft_sheen:
        sheen = sheen.filter(ImageFilter.GaussianBlur(size * 0.06))
    fill = Image.alpha_composite(fill, sheen)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=int(size * radius_share),
                                           fill=255)
    tile = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    tile.paste(fill, (0, 0), mask)
    return tile


def teardrop(cx: float, base_y: float, height: float, width: float, roundness: float = 1.6,
             lean: float = 0.0, points: int = 240) -> List[Tuple[float, float]]:
    """A flame outline: pointed top, round bottom, standing on base_y and leaning by `lean`."""
    out = []
    for i in range(points):
        angle = 2 * math.pi * i / points
        x = math.sin(angle) * (math.sin(angle / 2) ** roundness)
        rise = (math.cos(angle) + 1) / 2            # 0 at the bottom, 1 at the tip
        out.append((cx + x * width / 2 + lean * width * rise ** 2.2, base_y - rise * height))
    return out


def arch(left: float, top: float, right: float, bottom: float) -> List[Tuple[float, float]]:
    """An opening with straight sides and a round top, as a polygon."""
    radius = (right - left) / 2
    cx, spring = left + radius, top + radius
    out = [(left, bottom)]
    for i in range(61):
        angle = math.pi + math.pi * i / 60
        out.append((cx + radius * math.cos(angle), spring + radius * math.sin(angle)))
    out.append((right, bottom))
    return out


def glyph_on_tile(tile: Image.Image, mask: Image.Image, colour=(255, 255, 255, 255)) -> Image.Image:
    """Lay a white shape (given as a mask) on a tile, with a soft shadow underneath."""
    size = tile.size[0]
    shadow_mask = mask.filter(ImageFilter.GaussianBlur(size * 0.018)).point(lambda v: int(v * 0.30))
    shadow = Image.new("RGBA", tile.size, (0, 0, 0, 255))
    shadow.putalpha(ImageChops.offset(shadow_mask, 0, int(size * 0.014)))
    shadow.putalpha(ImageChops.multiply(shadow.getchannel("A"), tile.getchannel("A")))
    out = Image.alpha_composite(tile, shadow)
    glyph = Image.new("RGBA", tile.size, colour)
    glyph.putalpha(mask)
    return Image.alpha_composite(out, glyph)


def finish(big: Image.Image, size: int) -> Image.Image:
    return big.resize((size, size), Image.Resampling.LANCZOS)


# ===== the app logo
def round_badge(size: int, top: Colour = BADGE_TOP, bottom: Colour = BADGE_BOTTOM) -> Image.Image:
    """A circle filled with a top-to-bottom gradient, a soft sheen and a thin darker rim;
    see-through outside the circle."""
    tile = gradient_tile(size, top, bottom, radius_share=0.5, soft_sheen=True)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
    badge = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    badge.paste(tile, (0, 0), mask)
    rim = max(1, int(size * 0.018))
    ImageDraw.Draw(badge).ellipse([rim / 2, rim / 2, size - 1 - rim / 2, size - 1 - rim / 2],
                                  outline=BADGE_RIM, width=rim)
    return badge


def _logo_flame(draw: ImageDraw.ImageDraw, cx: float, base: float, size: int, scale: float = 1.0) -> None:
    """Three layers of flame standing on `base`, sized to the opening."""
    s = size * scale
    draw.polygon(teardrop(cx, base, s * 0.30, s * 0.19, 1.6, lean=0.10), fill=(255, 140, 40, 255))
    draw.polygon(teardrop(cx + s * 0.004, base, s * 0.21, s * 0.13, 1.5, lean=-0.08), fill=(255, 196, 70, 255))
    draw.polygon(teardrop(cx, base, s * 0.11, s * 0.07, 1.3, lean=0.05), fill=(255, 245, 200, 255))


def draw_logo(size: int) -> Image.Image:
    """The full logo: a cream fireplace - mantel, surround and hearth stone - with a fire
    in its arched opening, on a round ember-coloured badge."""
    big = size * SUPERSAMPLE
    image = round_badge(big)
    shadow = Image.new("L", image.size, 0)
    _fireplace(ImageDraw.Draw(shadow), big, fill=255)
    shadow = ImageChops.offset(shadow.filter(ImageFilter.GaussianBlur(big * 0.02)), 0, int(big * 0.015))
    dark = Image.new("RGBA", image.size, (90, 20, 10, 255))
    dark.putalpha(ImageChops.multiply(shadow.point(lambda v: int(v * 0.45)), image.getchannel("A")))
    image = Image.alpha_composite(image, dark)
    draw = ImageDraw.Draw(image)
    opening = _fireplace(draw, big, fill=CREAM)
    draw.polygon(opening, fill=HEARTH_DARK)
    glow = Image.new("RGBA", image.size, (0, 0, 0, 0))     # firelight on the back of the opening
    ImageDraw.Draw(glow).ellipse([big * 0.38, big * 0.56, big * 0.62, big * 0.80], fill=(255, 110, 30, 170))
    glow = glow.filter(ImageFilter.GaussianBlur(big * 0.035))
    inside = Image.new("L", image.size, 0)
    ImageDraw.Draw(inside).polygon(opening, fill=255)
    glow.putalpha(ImageChops.multiply(glow.getchannel("A"), inside))
    image = Image.alpha_composite(image, glow)
    _logo_flame(ImageDraw.Draw(image), big / 2, big * 0.715, big)
    return finish(image, size)


def _fireplace(draw: ImageDraw.ImageDraw, big: int, fill) -> List[Tuple[float, float]]:
    """Mantel, surround and hearth stone in `fill`; returns the arched opening's outline
    (not drawn) so the caller can fill it."""
    draw.rounded_rectangle([big * 0.22, big * 0.25, big * 0.78, big * 0.33], radius=int(big * 0.025), fill=fill)
    draw.rectangle([big * 0.28, big * 0.32, big * 0.72, big * 0.72], fill=fill)
    draw.rounded_rectangle([big * 0.20, big * 0.70, big * 0.80, big * 0.77], radius=int(big * 0.02), fill=fill)
    return arch(big * 0.37, big * 0.41, big * 0.63, big * 0.72)


def draw_small_logo(size: int) -> Image.Image:
    """For 16-32 px: the badge, the fireplace and one bold flame, readable on a taskbar."""
    big = size * SUPERSAMPLE
    image = round_badge(big)
    draw = ImageDraw.Draw(image)
    draw.rectangle([big * 0.20, big * 0.22, big * 0.80, big * 0.34], fill=CREAM)
    draw.rectangle([big * 0.26, big * 0.30, big * 0.74, big * 0.80], fill=CREAM)
    draw.polygon(arch(big * 0.36, big * 0.40, big * 0.64, big * 0.80), fill=HEARTH_DARK)
    draw.polygon(teardrop(big / 2, big * 0.79, big * 0.34, big * 0.24, 1.5, lean=0.06), fill=(255, 150, 40, 255))
    draw.polygon(teardrop(big / 2, big * 0.79, big * 0.16, big * 0.12, 1.3), fill=(255, 236, 150, 255))
    return finish(image, size)


# ===== tool icons
def _house(draw: ImageDraw.ImageDraw, big: int) -> None:
    draw.rectangle([big * 0.62, big * 0.25, big * 0.70, big * 0.44], fill=255)          # chimney
    draw.polygon([(big * 0.16, big * 0.52), (big * 0.50, big * 0.20), (big * 0.84, big * 0.52),
                  (big * 0.76, big * 0.59), (big * 0.50, big * 0.34), (big * 0.24, big * 0.59)], fill=255)
    draw.polygon([(big * 0.27, big * 0.53), (big * 0.50, big * 0.32), (big * 0.73, big * 0.53),
                  (big * 0.73, big * 0.82), (big * 0.27, big * 0.82)], fill=255)
    draw.rounded_rectangle([big * 0.43, big * 0.60, big * 0.57, big * 0.84], radius=int(big * 0.05), fill=0)


def _photo(draw: ImageDraw.ImageDraw, big: int) -> None:
    left, top, right, bottom = big * 0.17, big * 0.24, big * 0.83, big * 0.76
    draw.rounded_rectangle([left, top, right, bottom], radius=int(big * 0.07), fill=255)
    inset = big * 0.055
    draw.rounded_rectangle([left + inset, top + inset, right - inset, bottom - inset],
                           radius=int(big * 0.035), fill=0)
    floor = bottom - inset
    draw.polygon([(left + inset, floor), (big * 0.40, big * 0.44), (big * 0.55, big * 0.60),
                  (big * 0.63, big * 0.52), (right - inset, floor)], fill=255)
    draw.ellipse([big * 0.60, big * 0.33, big * 0.71, big * 0.44], fill=255)


def _envelope(draw: ImageDraw.ImageDraw, big: int) -> None:
    left, top, right, bottom = big * 0.16, big * 0.27, big * 0.84, big * 0.73
    draw.rounded_rectangle([left, top, right, bottom], radius=int(big * 0.06), fill=255)
    line = int(big * 0.045)
    draw.line([(left + big * 0.03, top + big * 0.04), (big * 0.50, big * 0.53),
               (right - big * 0.03, top + big * 0.04)], fill=0, width=line, joint="curve")


def _printer(draw: ImageDraw.ImageDraw, big: int) -> None:
    """A 3D printer: its frame, the nozzle on its bar, and a part standing on the plate."""
    left, top, right, bottom = big * 0.18, big * 0.18, big * 0.82, big * 0.82
    draw.rounded_rectangle([left, top, right, bottom], radius=int(big * 0.05), fill=255)
    bar = big * 0.06
    draw.rectangle([left + bar, top + bar, right - bar, bottom - big * 0.09], fill=0)
    draw.rectangle([left, big * 0.33, right, big * 0.38], fill=255)
    draw.rectangle([big * 0.43, big * 0.29, big * 0.57, big * 0.43], fill=255)
    draw.polygon([(big * 0.43, big * 0.42), (big * 0.57, big * 0.42), (big * 0.50, big * 0.51)], fill=255)
    draw.rectangle([big * 0.36, big * 0.55, big * 0.64, big * 0.75], fill=255)


def _tiles(draw: ImageDraw.ImageDraw, big: int) -> None:
    """Four rounded tiles, the last one a plus: a set of apps that more can be added to."""
    size, radius = big * 0.26, int(big * 0.05)
    for left, top in ((0.21, 0.21), (0.53, 0.21), (0.21, 0.53)):
        draw.rounded_rectangle([big * left, big * top, big * left + size, big * top + size],
                               radius=radius, fill=255)
    middle, arm, half = big * 0.66, big * 0.12, big * 0.033
    draw.rectangle([middle - arm, middle - half, middle + arm, middle + half], fill=255)
    draw.rectangle([middle - half, middle - arm, middle + half, middle + arm], fill=255)


GLYPHS: Dict[str, Callable[[ImageDraw.ImageDraw, int], None]] = {
    "home": _house, "photos": _photo, "mail": _envelope, "printing": _printer,
    "myapps": _tiles,
}


def draw_tool_icon(tool: str, size: int = TOOL_ICON_SIZE) -> Image.Image:
    """One tool's tile: its colour, with its white glyph."""
    big = size * SUPERSAMPLE
    top, bottom = TOOL_COLOURS[tool]
    tile = gradient_tile(big, top, bottom, radius_share=0.24)
    mask = Image.new("L", (big, big), 0)
    GLYPHS[tool](ImageDraw.Draw(mask), big)
    return finish(glyph_on_tile(tile, mask), size)


# ===== writing the files
def write_all(root: Path = HERE) -> List[Path]:
    """Draw every icon into the source tree. Returns the files written."""
    written = []
    logo = draw_logo(256)
    logo.save(root / "icon.png")
    frames = [draw_small_logo(s) if s <= 32 else (logo if s == 256 else draw_logo(s)) for s in ICO_SIZES]
    frames[0].save(root / "icon.ico", format="ICO", sizes=[f.size for f in frames], append_images=frames[1:])
    written += [root / "icon.png", root / "icon.ico"]
    for tool in GLYPHS:
        path = root / "apps" / tool / "icon.png"
        draw_tool_icon(tool).save(path)
        written.append(path)
    return written


if __name__ == "__main__":
    for path in write_all():
        print("wrote", path)
