#!/usr/bin/env python3
"""베트남 트레이닝 런처 아이콘 생성.

웹앱 아이콘(icons/icon-512.png)에서 마이크+‘VN’ 그림만 뽑아 알파 채널로 만들고,
안드로이드 런처용 배경(붉은 그라데이션)과 합성해 각 밀도별 ic_launcher 를 만든다.
또한 적응형 아이콘(API 26+)용 foreground/background 도 만든다.
"""
import os
from PIL import Image, ImageDraw, ImageFilter

SRC = "icons/icon-512.png"
OUT = "android/app/src/main/res"

TOP = (168, 82, 70)
BOTTOM = (198, 39, 31)


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def gradient_canvas(size):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for y in range(size):
        d.line([(0, y), (size, y)], fill=lerp(TOP, BOTTOM, y / max(1, size - 1)) + (255,))
    return img


def content_layer(src):
    """원본에서 흰색/금색 그림(마이크·VN·밑줄)만 알파로 뽑는다."""
    w, h = src.size
    px = src.load()
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    op = out.load()
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a < 8:
                continue
            # 배경(붉은색)은 G 성분이 90 이하, 흰색/금색은 120 이상
            alpha = int(max(0.0, min(1.0, (g - 92) / 48.0)) * a)
            if alpha <= 0:
                continue
            op[x, y] = (r, g, b, alpha)
    return out.crop(out.getbbox())


def fit(layer, box_w, box_h):
    """그림을 비율 유지하며 box 안에 맞춘다."""
    lw, lh = layer.size
    scale = min(box_w / lw, box_h / lh)
    return layer.resize((max(1, int(lw * scale)), max(1, int(lh * scale))), Image.LANCZOS)


def compose(size, shape, content_ratio, radius_ratio=0.0):
    """shape: 'square' | 'circle'"""
    bg = gradient_canvas(size)
    if shape == "circle":
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
        bg.putalpha(mask)
    elif radius_ratio > 0:
        mask = Image.new("L", (size * 2, size * 2), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            [0, 0, size * 2 - 1, size * 2 - 1], radius=int(size * 2 * radius_ratio), fill=255
        )
        bg.putalpha(mask.resize((size, size), Image.LANCZOS))

    c = fit(content, int(size * content_ratio), int(size * content_ratio))
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    layer.alpha_composite(c, ((size - c.width) // 2, (size - c.height) // 2))
    return Image.alpha_composite(bg, layer)


src = Image.open(SRC).convert("RGBA")
content = content_layer(src)

DENSITIES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}

for name, size in DENSITIES.items():
    d = os.path.join(OUT, f"mipmap-{name}")
    os.makedirs(d, exist_ok=True)
    compose(size, "square", 0.64, radius_ratio=0.22).save(os.path.join(d, "ic_launcher.png"))
    compose(size, "circle", 0.58).save(os.path.join(d, "ic_launcher_round.png"))

# 적응형 아이콘: 108dp 캔버스, 내용은 가운데 66dp 안전영역에
os.makedirs(os.path.join(OUT, "drawable-nodpi"), exist_ok=True)
fg_size = 432
fg = fit(content, int(fg_size * 0.56), int(fg_size * 0.56))
fg_canvas = Image.new("RGBA", (fg_size, fg_size), (0, 0, 0, 0))
fg_canvas.alpha_composite(fg, ((fg_size - fg.width) // 2, (fg_size - fg.height) // 2))
fg_canvas.save(os.path.join(OUT, "drawable-nodpi", "ic_launcher_foreground.png"))

# 테마 아이콘(모노크롬): 흰색 실루엣
mono = Image.new("RGBA", (fg_size, fg_size), (0, 0, 0, 0))
white = Image.new("RGBA", fg_canvas.size, (255, 255, 255, 255))
mono.paste(white, (0, 0), fg_canvas.split()[3])
mono.save(os.path.join(OUT, "drawable-nodpi", "ic_launcher_monochrome.png"))

# 배경 그라데이션
os.makedirs(os.path.join(OUT, "drawable"), exist_ok=True)
with open(os.path.join(OUT, "drawable", "ic_launcher_background.xml"), "w", encoding="utf-8") as f:
    f.write(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<shape xmlns:android="http://schemas.android.com/apk/res/android"\n'
        '    android:shape="rectangle">\n'
        "    <gradient\n"
        f'        android:startColor="#{TOP[0]:02X}{TOP[1]:02X}{TOP[2]:02X}"\n'
        f'        android:endColor="#{BOTTOM[0]:02X}{BOTTOM[1]:02X}{BOTTOM[2]:02X}"\n'
        '        android:angle="270" />\n'
        "</shape>\n"
    )

ADAPTIVE = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
    '    <background android:drawable="@drawable/ic_launcher_background" />\n'
    '    <foreground android:drawable="@drawable/ic_launcher_foreground" />\n'
    '    <monochrome android:drawable="@drawable/ic_launcher_monochrome" />\n'
    "</adaptive-icon>\n"
)
anydpi = os.path.join(OUT, "mipmap-anydpi-v26")
os.makedirs(anydpi, exist_ok=True)
for fname in ("ic_launcher.xml", "ic_launcher_round.xml"):
    with open(os.path.join(anydpi, fname), "w", encoding="utf-8") as f:
        f.write(ADAPTIVE)

print("icons written:", sorted(os.listdir(os.path.join(OUT, "mipmap-xxxhdpi"))))
