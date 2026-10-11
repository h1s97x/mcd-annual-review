#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 ``assets_src/`` 里的原始插画加工成可内联的小图。

为什么要这一步
--------------
AI 生成的原始图有两个问题，直接内联进单文件报告会炸或很难看：

1. **右下角带生成工具的水印**。位置固定，按比例裁掉即可。
2. **背景是不透明的洋红色**（生成时就要求模型铺纯洋红）。报告是深色底，
   不抠掉背景就会像贴了一张膏药。这里做**色键抠图**转成透明 PNG。

处理完再缩小并转 WebP：1024px 的 PNG 有 700+ KB，缩到 560px 的 WebP 只要 10 来 KB。

用法
----
    uv run --with pillow python3 scripts/prepare_assets.py

产物写到 ``src/mcd_annual_review/render/assets/img/<name>.webp``，
由 ``render/media.py`` 在生成报告时 base64 内联（运行时不依赖 Pillow）。

为什么用 uv
-----------
本机 Python 由 uv 托管（PEP 668），不能直接 pip install。
``uv run --with pillow`` 起一个临时环境，不污染系统。
"""
import os
import sys

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    sys.exit(
        "缺少 Pillow。请用：uv run --with pillow python3 scripts/prepare_assets.py")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC_DIR = os.path.join(ROOT, "assets_src")
OUT_DIR = os.path.join(ROOT, "src", "mcd_annual_review", "render", "assets", "img")

#: 输出宽度。540px 在手机/桌面都够清晰。
OUT_WIDTH = 540
#: 有损质量。
WEBP_QUALITY = 76
#: 透明度通道质量。**这是体积的大头**：插画带大量柔和渐变边缘，
#: alpha 从 100 降到 70，单张能从 143 KB 掉到 55 KB（视觉上几乎看不出），
#: 而 quality 从 82 降到 74 只省一点点。所以优先调这个。
WEBP_ALPHA_QUALITY = 70

#: 色键的**兜底**参考色。实际以每张图自适应检测出的背景色为准——
#: 生成时虽然要求纯洋红，但每张图渲染出来都不一样（有的偏紫、有的偏粉），
#: 硬编码一个色值会漏抠出一片洋红背景。
KEY_BG_FALLBACK = (255, 60, 188)
KEY_INNER = 70    # 距离小于此值 → 完全透明
KEY_OUTER = 160   # 距离大于此值 → 完全不透明（之间线性过渡，保留边缘柔化）

#: 边缘采样带宽（按比例），用来估计背景色。
BG_SAMPLE_BAND = 0.06

#: 水印所在的右下角区域（按比例）。该区域一律抹成透明。
WATERMARK_RECT = (0.80, 0.84, 1.0, 1.0)   # x0, y0, x1, y1

#: 是否统一裁剪成正方形（拱窗旁的插画用方形更稳）。
SQUARE = True


def detect_bg(im):
    """从图片四周采样估计背景色（取各通道中位数，抗噪）。"""
    w, h = im.size
    band = max(4, int(min(w, h) * BG_SAMPLE_BAND))
    px = im.load()
    rs, gs, bs = [], [], []
    for y in range(h):
        for x in range(w):
            if x >= band and x < w - band and y >= band and y < h - band:
                continue
            r, g, b = px[x, y]
            rs.append(r)
            gs.append(g)
            bs.append(b)
    if not rs:
        return KEY_BG_FALLBACK
    rs.sort()
    gs.sort()
    bs.sort()
    mid = len(rs) // 2
    return (rs[mid], gs[mid], bs[mid])


def key_out_background(im):
    """把洋红背景抠成透明，返回 RGBA 图。

    用**每张图自适应检测出的背景色**做软阈值：距离小于 KEY_INNER 的像素全透明，
    大于 KEY_OUTER 的全保留，中间线性过渡以保住边缘羽化。
    """
    im = im.convert("RGB")
    w, h = im.size
    px = im.load()
    br, bgc, bb = detect_bg(im)
    out = Image.new("RGBA", (w, h))
    op = out.load()
    span = float(KEY_OUTER - KEY_INNER)
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            d = abs(r - br) + abs(g - bgc) + abs(b - bb)
            if d <= KEY_INNER:
                a = 0
            elif d >= KEY_OUTER:
                a = 255
            else:
                a = int((d - KEY_INNER) * 255 / span)
            op[x, y] = (r, g, b, a)
    return out


def erase_watermark(im):
    """把右下角的水印区域抹成透明（生成工具固定加在那里）。"""
    w, h = im.size
    x0, y0, x1, y1 = WATERMARK_RECT
    box = (int(w * x0), int(h * y0), int(w * x1), int(h * y1))
    im.paste((0, 0, 0, 0), box)
    return im


def trim_and_square(im):
    """按内容裁掉多余透明边，必要时补成正方形。"""
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    if not SQUARE:
        return im
    w, h = im.size
    side = max(w, h)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(im, ((side - w) // 2, (side - h) // 2))
    return canvas


def process(src_path, out_path):
    im = Image.open(src_path)
    # 顺序很重要：必须**先色键抠图、再擦水印**。
    # 反过来的话，key_out_background 里的 convert("RGB") 会把擦除用的 alpha 丢掉，
    # 被填成「透明黑」的水印区会重新变成**不透明黑块**。
    im = key_out_background(im)
    im = erase_watermark(im)
    im = trim_and_square(im)
    w, h = im.size
    if w > OUT_WIDTH:
        im = im.resize((OUT_WIDTH, int(h * OUT_WIDTH / w)), Image.LANCZOS)
    im.save(out_path, "WEBP", quality=WEBP_QUALITY,
            alpha_quality=WEBP_ALPHA_QUALITY, method=6)
    return im.size, os.path.getsize(out_path)


def main():
    if not os.path.isdir(SRC_DIR):
        sys.exit("没有 assets_src/ 目录")
    os.makedirs(OUT_DIR, exist_ok=True)
    names = sorted(f for f in os.listdir(SRC_DIR) if f.lower().endswith(".png"))
    if not names:
        sys.exit("assets_src/ 里没有 PNG")
    total = 0
    for f in names:
        stem = os.path.splitext(f)[0]
        out = os.path.join(OUT_DIR, stem + ".webp")
        size, nbytes = process(os.path.join(SRC_DIR, f), out)
        total += nbytes
        print("  %-12s %sx%s -> %5.1f KB  (内联约 %.1f KB)"
              % (stem, size[0], size[1], nbytes / 1024, nbytes * 1.34 / 1024))
    print("共 %d 张，合计 %.1f KB（内联约 %.1f KB）"
          % (len(names), total / 1024, total * 1.34 / 1024))
    print("输出目录：%s" % os.path.relpath(OUT_DIR, ROOT))


if __name__ == "__main__":
    main()
