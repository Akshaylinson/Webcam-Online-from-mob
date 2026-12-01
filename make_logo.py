#!/usr/bin/env python3
from PIL import Image, ImageDraw, ImageFont
import os

SIZE = 256
img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))

# ── rounded square background ─────────────────────────────────────────────
bg = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
bg_d = ImageDraw.Draw(bg)
bg_d.rounded_rectangle([(0, 0), (SIZE-1, SIZE-1)], radius=48,
                        fill=(18, 42, 100, 255))
img = Image.alpha_composite(img, bg)

d = ImageDraw.Draw(img)

# ── phone body ────────────────────────────────────────────────────────────
px, py, pw, ph = 82, 48, 82, 136
d.rounded_rectangle([(px, py), (px+pw, py+ph)], radius=14,
                    fill=(210, 228, 255, 255))

# screen
d.rounded_rectangle([(px+8, py+18), (px+pw-8, py+ph-30)], radius=6,
                    fill=(18, 42, 100, 255))

# home bar
bar_y = py + ph - 18
d.rounded_rectangle([(px+pw//2-14, bar_y), (px+pw//2+14, bar_y+6)],
                    radius=3, fill=(160, 185, 220, 255))

# ── cast arcs (top-right, teal) ───────────────────────────────────────────
cx = px + pw + 2
cy = py + 22

for radius, alpha in [(22, 255), (36, 180), (50, 110)]:
    arc_layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    arc_d = ImageDraw.Draw(arc_layer)
    # full filled pie
    arc_d.pieslice([(cx-radius, cy-radius), (cx+radius, cy+radius)],
                   start=195, end=285, fill=(0, 210, 170, alpha))
    # cut inner hole (radius - 10)
    inner = radius - 11
    if inner > 2:
        arc_d.pieslice([(cx-inner, cy-inner), (cx+inner, cy+inner)],
                       start=195, end=285, fill=(0, 0, 0, 0))
    img = Image.alpha_composite(img, arc_layer)

d = ImageDraw.Draw(img)

# dot at arc origin
d.ellipse([(cx-5, cy-5), (cx+5, cy+5)], fill=(0, 210, 170, 255))

# ── "DC" label on screen ──────────────────────────────────────────────────
try:
    font = ImageFont.truetype(
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 26)
except Exception:
    font = ImageFont.load_default()

text = "DC"
bbox = d.textbbox((0, 0), text, font=font)
tw, th = bbox[2]-bbox[0], bbox[3]-bbox[1]
screen_cx = px + pw // 2
screen_cy = py + 18 + (ph - 48) // 2
d.text((screen_cx - tw//2, screen_cy - th//2), text,
       font=font, fill=(0, 210, 170, 255))

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "droidcast.png")
img.save(out, optimize=False, compress_level=1)
print(f"Saved {out}  size={os.path.getsize(out)} bytes")
