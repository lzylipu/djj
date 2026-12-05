#!/usr/bin/env python3
"""生成液态玻璃底板壁纸（深色极光缎带，程序化，不引第三方素材）。

视频网站的壁纸只做两件事：
1. 让右侧玻璃面板底下有东西可折射（否则玻璃采样到一片纯黑，看着就是灰蒙版）；
2. 视频 letterbox 的黑边不再是死黑。

关键在「结构」：平滑渐变折射出来等于没有。所以画几条带亮芯的缎带
（宽而柔的辉光 + 2~3px 亮芯），玻璃边缘扫过亮芯时才会出现明显的弯折与高光。
亮度压在中间调偏暗，不跟视频抢注意力。
"""
import math
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter

W, H = 1600, 1000
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "img", "lg-wall.jpg")


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def curve(y0, amp, phase, w):
    pts = []
    for x in range(-60, w + 60, 8):
        t = x / w
        pts.append((x, y0 + math.sin(t * 4.6 + phase) * amp + t * 70))
    return pts


def base_layer():
    img = Image.new("RGB", (W, H))
    px = img.load()
    top, bot = (17, 21, 33), (30, 20, 32)
    lt, lb = (12, 15, 25), (38, 24, 36)
    for y in range(H):
        f = y / (H - 1)
        c1 = lerp(top, bot, f)
        c2 = lerp(lt, lb, f)
        for x in range(W):
            g = x / (W - 1)
            px[x, y] = lerp(c1, c2, 0.25 + 0.45 * g)
    return img


def ribbon(y0, amp, phase, thick, color, glow, core, rim_rgb):
    mask = Image.new("L", (W, H), 0)
    mid = curve(y0, amp, phase, W)
    top = [(x, y - thick / 2) for x, y in mid]
    bot = [(x, y + thick / 2 + math.sin(x / W * 7 + phase) * 10) for x, y in mid]
    ImageDraw.Draw(mask).polygon(top + bot[::-1], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(glow))

    band = Image.new("RGB", (W, H), color)
    out = Image.new("RGB", (W, H), (0, 0, 0))
    out.paste(band, (0, 0), mask)

    core_mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(core_mask).line(mid, fill=255, width=core)
    core_mask = core_mask.filter(ImageFilter.GaussianBlur(1.2))
    rim = Image.new("RGB", (W, H), rim_rgb)
    out.paste(rim, (0, 0), core_mask)
    return out


if __name__ == "__main__":
    img = base_layer()
    specs = [
        # y0, amp, phase, thick, 辉光色,        辉光半径, 亮芯宽, 亮芯色
        (250, 60, 0.4, 210, (18, 56, 62), 30, 2, (150, 205, 210)),
        (430, 85, 2.1, 140, (38, 72, 92), 26, 2, (175, 205, 225)),
        (610, 70, 4.4, 250, (46, 36, 78), 34, 3, (170, 150, 225)),
        (820, 55, 1.2, 180, (36, 58, 74), 28, 2, (155, 200, 215)),
        (960, 40, 3.4, 120, (50, 30, 56), 24, 2, (200, 150, 190)),
    ]
    for y0, amp, ph, th, col, gl, cr, rim in specs:
        img = ImageChops.add(img, ribbon(y0, amp, ph, th, col, gl, cr, rim))

    # 右下角更亮的一团光，给面板下半部一点可折射的对比
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).ellipse((W * 0.60, H * 0.50, W * 1.04, H * 1.14), fill=110)
    glow = glow.filter(ImageFilter.GaussianBlur(130))
    img = Image.composite(Image.new("RGB", (W, H), (74, 104, 140)), img, glow.point(lambda v: int(v * 0.5)))

    img = img.filter(ImageFilter.GaussianBlur(0.4))
    os.makedirs(os.path.dirname(os.path.normpath(OUT)), exist_ok=True)
    img.save(OUT, "JPEG", quality=85, optimize=True, progressive=True)
    print("wrote", os.path.normpath(OUT), os.path.getsize(OUT), "bytes")
