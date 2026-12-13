"""Draws Hearth's icons: the app logo (a fireplace with a log fire on a dark tile) and one
coloured tile per tool, in the same style. A developer tool, not used while Hearth runs:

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

# top and bottom of each tool's tile gradient
TOOL_COLOURS: Dict[str, Tuple[Colour, Colour]] = {
    "home": ((255, 168, 76), (232, 89, 12)),
    "photos": ((92, 182, 255), (28, 112, 214)),
    "mail": ((160, 128, 255), (98, 64, 214)),
}


# ===== building blocks
def gradient_tile(size: int, top: Colour, bottom: Colour, radius_share: float = 0.22) -> Image.Image:
    """A rounded square filled with a top-to-bottom gradient and a faint sheen at the top."""
    column = Image.new("RGBA", (1, size))
    for y in range(size):
        share = y / (size - 1)
        column.putpixel((0, y), tuple(int(top[i] + (bottom[i] - top[i]) * share) for i in range(3)) + (255,))
    fill = column.resize((size, size))
    sheen = Image.new("RGBA", (size, size), (255, 255, 255, 0))
    ImageDraw.Draw(sheen).ellipse([-size * 0.3, -size * 0.75, size * 1.3, size * 0.42],
                                  fill=(255, 255, 255, 26))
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
def _fire_glow(canvas: Image.Image, cx: float, base: float, size: int, strength: int) -> Image.Image:
    glow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([cx - size * 0.42, base - size * 0.40, cx + size * 0.42, base + size * 0.02],
                                 fill=(255, 128, 36, strength))   # lights the wall either side of the fireplace
    return Image.alpha_composite(canvas, glow.filter(ImageFilter.GaussianBlur(size * 0.06)))


def _logs(draw: ImageDraw.ImageDraw, cx: float, base: float, size: int) -> None:
    """Two logs crossed under the flame, cut ends showing."""
    bark, bark_edge, end_grain = (132, 74, 42, 255), (86, 46, 26, 255), (214, 156, 104, 255)
    half, thick = size * 0.12, size * 0.032
    for direction in (1, -1):                   # the second log is drawn over the first
        low = (cx - direction * half, base)
        high = (cx + direction * half * 0.95, base - thick * 2.6)
        draw.line([low, high], fill=bark_edge, width=int(thick * 2.3))
        draw.line([low, high], fill=bark, width=int(thick * 1.7))
        draw.ellipse([high[0] - thick * 0.8, high[1] - thick * 1.1, high[0] + thick * 0.8,
                      high[1] + thick * 1.1], fill=bark_edge)
        draw.ellipse([high[0] - thick * 0.55, high[1] - thick * 0.85, high[0] + thick * 0.55,
                      high[1] + thick * 0.85], fill=end_grain)


def _flame(draw: ImageDraw.ImageDraw, cx: float, base: float, size: int) -> None:
    draw.polygon(teardrop(cx - size * 0.075, base, size * 0.20, size * 0.12, 1.5, lean=-0.25), fill=FLAME_OUTER)
    draw.polygon(teardrop(cx + size * 0.08, base, size * 0.22, size * 0.12, 1.5, lean=0.25), fill=FLAME_OUTER)
    draw.polygon(teardrop(cx, base, size * 0.40, size * 0.22, 1.7, lean=0.10), fill=FLAME_OUTER)
    draw.polygon(teardrop(cx + size * 0.004, base, size * 0.29, size * 0.155, 1.6, lean=-0.07), fill=FLAME_MIDDLE)
    draw.polygon(teardrop(cx, base, size * 0.16, size * 0.085, 1.4, lean=0.05), fill=FLAME_INNER)


def draw_logo(size: int) -> Image.Image:
    """The full fireplace: stone surround and mantel, log fire, warm glow on the tile."""
    big = size * SUPERSAMPLE
    image = gradient_tile(big, (46, 56, 78), (20, 24, 34))
    image = _fire_glow(image, big / 2, big * 0.78, big, 55)
    draw = ImageDraw.Draw(image)
    cx = big / 2
    # mantel shelf and the stone surround below it
    draw.rounded_rectangle([big * 0.13, big * 0.17, big * 0.87, big * 0.26], radius=int(big * 0.025), fill=STONE)
    draw.rectangle([big * 0.18, big * 0.24, big * 0.82, big * 0.27], fill=STONE_SHADE)
    draw.rectangle([big * 0.19, big * 0.27, big * 0.81, big * 0.80], fill=STONE)
    opening = arch(big * 0.31, big * 0.36, big * 0.69, big * 0.80)
    draw.polygon(opening, fill=OPENING)
    # firelight inside the opening
    light = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(light).ellipse([cx - big * 0.17, big * 0.56, cx + big * 0.17, big * 0.92],
                                  fill=(255, 110, 30, 150))
    light = light.filter(ImageFilter.GaussianBlur(big * 0.04))
    inside = Image.new("L", image.size, 0)
    ImageDraw.Draw(inside).polygon(opening, fill=255)
    light.putalpha(ImageChops.multiply(light.getchannel("A"), inside))
    image = Image.alpha_composite(image, light)
    draw = ImageDraw.Draw(image)
    base = big * 0.75
    _flame(draw, cx, base, big)
    _logs(draw, cx, big * 0.785, big)
    # hearth stone across the bottom
    draw.rounded_rectangle([big * 0.10, big * 0.79, big * 0.90, big * 0.865], radius=int(big * 0.02), fill=STONE)
    draw.rectangle([big * 0.12, big * 0.84, big * 0.88, big * 0.865], fill=STONE_SHADE)
    return finish(image, size)


def draw_small_logo(size: int) -> Image.Image:
    """For 16-32 px: fewer, bolder shapes that stay readable on a taskbar."""
    big = size * SUPERSAMPLE
    image = gradient_tile(big, (46, 56, 78), (20, 24, 34))
    draw = ImageDraw.Draw(image)
    cx = big / 2
    draw.rectangle([big * 0.10, big * 0.14, big * 0.90, big * 0.27], fill=STONE)
    draw.rectangle([big * 0.16, big * 0.24, big * 0.84, big * 0.86], fill=STONE)
    draw.polygon(arch(big * 0.30, big * 0.34, big * 0.70, big * 0.86), fill=OPENING)
    draw.polygon(teardrop(cx, big * 0.84, big * 0.46, big * 0.34, 1.5, lean=0.06), fill=(246, 118, 34, 255))
    draw.polygon(teardrop(cx, big * 0.84, big * 0.22, big * 0.17, 1.3), fill=(255, 214, 90, 255))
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


GLYPHS: Dict[str, Callable[[ImageDraw.ImageDraw, int], None]] = {
    "home": _house, "photos": _photo, "mail": _envelope,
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
