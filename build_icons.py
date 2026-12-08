# -*- coding: utf-8 -*-
"""从品牌原图生成桌面端托盘图标和 Android 启动器图标（同一张图）。"""
import os
from collections import deque
from PIL import Image

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, 'brand', 'icon_source.png')
BLUE = (30, 105, 205, 255)  # 与原图圆形边缘蓝色一致


def square_art():
    im = Image.open(SRC).convert('RGBA')
    w, h = im.size
    px = im.load()
    # 原图圆形外是白色，Android 方形启动器会露出白角：
    # 从四角做 flood fill，只把与边缘连通的白色换成蓝色，
    # 女孩衣服上的白色有黑线包围，不会被误改。
    seen = set()
    q = deque()
    for x, y in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
        q.append((x, y))
    while q:
        x, y = q.popleft()
        if (x, y) in seen or not (0 <= x < w and 0 <= y < h):
            continue
        seen.add((x, y))
        r, g, b, a = px[x, y]
        if r > 245 and g > 245 and b > 245 and a > 200:
            px[x, y] = BLUE
            q.extend([(x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)])
    return im


def build():
    art = square_art()

    # ---- 桌面端：托盘 ICO + 窗口图标 ----
    tray = os.path.join(ROOT, 'tray')
    png256 = art.resize((256, 256), Image.LANCZOS)
    png256.save(os.path.join(tray, 'icon.png'))
    png256.save(os.path.join(tray, 'icon.ico'), format='ICO',
                sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

    # ---- 手机端：Android 各密度启动器图标 ----
    res = os.path.join(ROOT, 'app', 'res')
    sizes = {'mdpi': 48, 'hdpi': 72, 'xhdpi': 96, 'xxhdpi': 144, 'xxxhdpi': 192}
    for dpi, size in sizes.items():
        d = os.path.join(res, 'mipmap-' + dpi)
        os.makedirs(d, exist_ok=True)
        art.resize((size, size), Image.LANCZOS).save(os.path.join(d, 'ic_launcher.png'))
    print('图标已生成：托盘 ICO/PNG + Android 5 档 mipmap')


if __name__ == '__main__':
    build()
