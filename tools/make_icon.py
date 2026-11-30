"""生成应用图标：靛蓝渐变圆角方块 + 白色声波。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

SIZE = 512
OUT = Path(__file__).resolve().parents[1] / "assets"
OUT.mkdir(exist_ok=True)

# 对角渐变 #4F46E5 -> #7C3AED
top = np.array([79, 70, 229], dtype=np.float32)
bottom = np.array([124, 58, 237], dtype=np.float32)
y, x = np.mgrid[0:SIZE, 0:SIZE]
t = (x * 0.35 + y * 0.65) / SIZE
rgb = (top[None, None, :] * (1 - t[..., None]) + bottom[None, None, :] * t[..., None]).astype(np.uint8)
img = Image.fromarray(rgb, "RGB").convert("RGBA")

mask = Image.new("L", (SIZE, SIZE), 0)
ImageDraw.Draw(mask).rounded_rectangle((0, 0, SIZE - 1, SIZE - 1), radius=116, fill=255)
img.putalpha(mask)

draw = ImageDraw.Draw(img)
bars = [(128, 128), (190, 220), (252, 316), (314, 196), (376, 268)]
bar_w = 34
for cx, h in bars:
    top_y = (SIZE - h) // 2
    draw.rounded_rectangle(
        (cx - bar_w // 2, top_y, cx + bar_w // 2, top_y + h),
        radius=bar_w // 2,
        fill=(255, 255, 255, 242),
    )

# 右下角强调点（薄荷绿）
draw.ellipse((392, 372, 448, 428), fill=(52, 211, 153, 255))

img.save(OUT / "icon.png")
img.resize((256, 256), Image.LANCZOS).save(OUT / "icon_256.png")
img.save(OUT / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icon written to", OUT)


def make_checkbox(checked: bool) -> None:
    """生成 36px 复选框图标（4x 超采样后缩小）。"""
    from PIL import Image, ImageDraw

    scale = 4
    size = 18 * scale
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    margin = 2 * scale
    radius = 5 * scale
    if checked:
        d.rounded_rectangle((margin, margin, size - margin - 1, size - margin - 1),
                            radius=radius, fill=(79, 70, 229, 255))
        w = 3 * scale
        pts = [(5.2 * scale, 9.4 * scale), (8.0 * scale, 12.2 * scale), (13.2 * scale, 6.4 * scale)]
        d.line(pts, fill=(255, 255, 255, 255), width=w, joint="curve")
    else:
        d.rounded_rectangle((margin, margin, size - margin - 1, size - margin - 1),
                            radius=radius, fill=(255, 255, 255, 255),
                            outline=(201, 206, 218, 255), width=1 * scale)
    img = img.resize((36, 36), Image.LANCZOS)
    name = "check_on.png" if checked else "check_off.png"
    img.save(OUT / name)


make_checkbox(True)
make_checkbox(False)
print("checkbox icons written")
