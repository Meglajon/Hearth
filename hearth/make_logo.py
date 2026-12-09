"""Draws the Hearth logo: a fireplace arch with a flame, on a dark rounded tile."""
import math, sys
from PIL import Image, ImageDraw, ImageFilter

def teardrop(cx, base_y, height, width, m=1.6, n=240, lean=0.0):
    """Flame outline: pointed top, round bottom. base_y = bottom, height upward."""
    pts = []
    for i in range(n):
        t = 2 * math.pi * i / n
        x = math.sin(t) * (math.sin(t / 2) ** m)
        y = math.cos(t)                         # 1 at the tip, -1 at the bottom
        k = (y + 1) / 2                         # 0 bottom .. 1 tip
        px = cx + x * width / 2 + lean * width * (k ** 2.2)
        py = base_y - k * height
        pts.append((px, py))
    return pts

def draw(size=1024, small=False):
    S = size * 4                               # supersample for smooth edges
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    r = int(S * 0.22)
    # tile with a gentle vertical gradient
    tile = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    grad = Image.new("RGBA", (1, S))
    top, bot = (44, 52, 66), (24, 28, 36)
    for y in range(S):
        f = y / (S - 1)
        grad.putpixel((0, y), tuple(int(top[i] + (bot[i] - top[i]) * f) for i in range(3)) + (255,))
    grad = grad.resize((S, S))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=r, fill=255)
    tile.paste(grad, (0, 0), mask)
    im = Image.alpha_composite(im, tile)
    d = ImageDraw.Draw(im)

    cx = S / 2
    # fireplace arch (opening), cream outline
    aw, ah = (S * 0.66, S * 0.62) if small else (S * 0.56, S * 0.56)
    left, right = cx - aw / 2, cx + aw / 2
    bottom = S * (0.78 if small else 0.76)
    top_y = bottom - ah
    lw = int(S * (0.10 if small else 0.062))
    cream = (244, 232, 210, 255)
    # inner glow behind the flame
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([cx - S * 0.2, bottom - S * 0.33, cx + S * 0.2, bottom + S * 0.02], fill=(255, 140, 40, 120))
    glow = glow.filter(ImageFilter.GaussianBlur(S * 0.05))
    if not small:
        im = Image.alpha_composite(im, glow)
    d = ImageDraw.Draw(im)
    # arch = two straight sides + semicircle top
    rad = aw / 2
    d.arc([left, top_y, right, top_y + 2 * rad], 180, 360, fill=cream, width=lw)
    d.line([(left + lw / 2, top_y + rad), (left + lw / 2, bottom)], fill=cream, width=lw)
    d.line([(right - lw / 2, top_y + rad), (right - lw / 2, bottom)], fill=cream, width=lw)
    # hearth slab
    sh = S * 0.075
    d.rounded_rectangle([cx - aw / 2 - S * 0.07, bottom - lw * 0.15, cx + aw / 2 + S * 0.07, bottom + sh],
                        radius=int(sh * 0.35), fill=cream)

    # flame: outer amber, middle orange, inner yellow
    fb = bottom - S * 0.035
    if small:                                    # bolder, simpler flame for 16-32 px
        d.polygon(teardrop(cx, fb, S * 0.46, S * 0.40, m=1.5, lean=0.05), fill=(245, 120, 36, 255))
        d.polygon(teardrop(cx, fb, S * 0.24, S * 0.20, m=1.3), fill=(255, 214, 90, 255))
    else:
        d.polygon(teardrop(cx, fb, S * 0.43, S * 0.30, m=1.7, lean=0.10), fill=(240, 106, 38, 255))
        d.polygon(teardrop(cx + S * 0.005, fb, S * 0.31, S * 0.205, m=1.6, lean=-0.06), fill=(250, 160, 40, 255))
        d.polygon(teardrop(cx, fb, S * 0.17, S * 0.11, m=1.4, lean=0.05), fill=(255, 226, 120, 255))
    return im.resize((size, size), Image.Resampling.LANCZOS)

if __name__ == "__main__":
    out = sys.argv[1]
    big = draw(1024)
    big.save(f"{out}/icon_1024.png")
    big.resize((256, 256), Image.Resampling.LANCZOS).save(f"{out}/icon.png")
    frames = []
    for s in (256, 128, 64, 48, 40, 32, 24, 20, 16):
        frames.append(draw(s, small=s <= 32) if s <= 64 else big.resize((s, s), Image.Resampling.LANCZOS))
    frames[0].save(f"{out}/icon.ico", format="ICO", sizes=[f.size for f in frames], append_images=frames[1:])
    for s in (32, 24, 16):
        draw(s, small=True).save(f"{out}/icon_{s}.png")
