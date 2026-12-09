# -*- coding: utf-8 -*-
"""
帮帮豆包（一起帮版）· 电脑端（系统托盘小程序）
------------------------------------------------
- 带系统托盘图标，关闭窗口=缩到托盘（不退出），双击图标/菜单恢复
- 显示配对二维码（手机 APP 一扫即连）
- 一键守护本机桥接服务与云代理（公网走 WorkBuddy 云主机）
零第三方依赖（仅标准库 ctypes + tkinter + PIL/qrcode，均本机已有）。
"""
import os
import sys
import time
import json
import threading
import subprocess
import ctypes
from ctypes import wintypes as w

import tkinter as tk
from tkinter import messagebox, font as tkfont
from PIL import Image, ImageTk, ImageDraw, ImageFilter, ImageFont
import qrcode

def _enable_dpi_awareness():
    """声明 DPI 感知：PIL 像素与 Tk 逻辑像素 1:1，高分屏不模糊、圆角不发虚。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # PER_MONITOR_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


_enable_dpi_awareness()


def _set_hd_window_icons(root, path):
    """把高分辨率图标直接交给窗口，别再让系统把小图拉大。

    tk 的 iconbitmap 只给窗口一枚 16px 的 HICON，任务栏按 24 CSS px（200% 屏 = 48 物理像素）
    去取，只能把 16px 拉伸 3 倍 —— 这就是任务栏图标糊的真正原因，跟原图是否照片无关。
    这里按当前 DPI 直接从 ico 里取「任务栏档」和「Alt+Tab 档」，WM_SETICON 换上。
    """
    try:
        u = ctypes.windll.user32
        u.GetAncestor.argtypes = [w.HWND, ctypes.c_uint]
        u.GetAncestor.restype = w.HWND
        u.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, ctypes.c_uint,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u.LoadImageW.restype = w.HANDLE
        u.SendMessageW.argtypes = [w.HWND, ctypes.c_uint, w.WPARAM, w.LPARAM]
        u.SendMessageW.restype = w.LPARAM
        try:
            dpi = u.GetDpiForSystem()
        except Exception:
            hdc = u.GetDC(None)
            dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)   # LOGPIXELSX
            u.ReleaseDC(None, hdc)
        sc = (dpi or 96) / 96.0
        small = max(16, int(round(24 * sc)))    # 任务栏按钮
        big = max(small, int(round(32 * sc)))   # Alt+Tab / 窗口缩略图
        root.update_idletasks()
        hwnd = u.GetAncestor(root.winfo_id(), 2) or root.winfo_id()   # GA_ROOT
        for flag, px in ((0, small), (1, big)):     # ICON_SMALL / ICON_BIG
            h = u.LoadImageW(None, path, 1, px, px, 0x00000010)   # IMAGE_ICON|LR_LOADFROMFILE
            if h:
                u.SendMessageW(hwnd, 0x0080, flag, h)             # WM_SETICON
    except Exception:
        pass


def _round_window(root, radius=None):
    """把窗口裁成圆角。

    Win11 有原生圆角（DWM，带抗锯齿与阴影）；Win10 只能 SetWindowRgn 裁区域，
    边缘略硬，但视觉上是圆角窗口。半径按 DPI 折算成物理像素。
    """
    try:
        u = ctypes.windll.user32
        u.GetAncestor.argtypes = [w.HWND, ctypes.c_uint]
        u.GetAncestor.restype = w.HWND
        hwnd = u.GetAncestor(root.winfo_id(), 2) or root.winfo_id()   # GA_ROOT
        try:
            pref = ctypes.c_int(2)      # DWMWCP_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                w.HWND(hwnd), 33, ctypes.byref(pref), ctypes.sizeof(pref))
        except Exception:
            pass
        try:
            dark = ctypes.c_int(1)      # DWMWA_USE_IMMERSIVE_DARK_MODE
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                w.HWND(hwnd), 20, ctypes.byref(dark), ctypes.sizeof(dark))
        except Exception:
            pass
        if radius is None:
            try:
                dpi = u.GetDpiForSystem()
            except Exception:
                dpi = 96
            radius = max(6, int(round(11 * (dpi or 96) / 96.0)))   # 物理像素
        rect = w.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(rect))
        rw, rh = rect.right - rect.left, rect.bottom - rect.top
        if rw <= 0 or rh <= 0:
            return
        gdi = ctypes.windll.gdi32
        gdi.CreateRoundRectRgn.restype = w.HANDLE
        gdi.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
        rgn = gdi.CreateRoundRectRgn(0, 0, rw + 1, rh + 1, radius * 2, radius * 2)
        if rgn:
            u.SetWindowRgn(hwnd, rgn, True)
    except Exception:
        pass


def _apply_frameless_style(root):
    """无边框窗口默认不进任务栏，补一个 WS_EX_APPWINDOW 让它照常出现。"""
    try:
        u = ctypes.windll.user32
        u.GetAncestor.argtypes = [w.HWND, ctypes.c_uint]
        u.GetAncestor.restype = w.HWND
        hwnd = u.GetAncestor(root.winfo_id(), 2) or root.winfo_id()
        GWL_EXSTYLE, WS_EX_APPWINDOW, WS_EX_TOOLWINDOW = -20, 0x00040000, 0x00000080
        ex = u.GetWindowLongW(w.HWND(hwnd), GWL_EXSTYLE)
        u.SetWindowLongW(w.HWND(hwnd), GWL_EXSTYLE,
                         (ex | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW)
        u.SetWindowPos(w.HWND(hwnd), None, 0, 0, 0, 0,
                       0x0020 | 0x0002 | 0x0001 | 0x0004)
    except Exception:
        pass


# ============================================================
# Aurora Glass 视觉引擎（与手机端「弥散冰玻」同风格）
# 所有圆角/文字统一 3x 超采样后 LANCZOS 缩回，消除锯齿与发虚。
# ============================================================
_FONT_PATH = r'C:\Windows\Fonts\msyh.ttc'
_FONT_BOLD = r'C:\Windows\Fonts\msyhbd.ttc'
_UI_SCALE = 1.0          # 全局缩放因子，由 _draw_canvas 按 Canvas 实际尺寸设置
_DESIGN_W = 470          # 设计基准宽度

# 自绘窗口边框。
# Win10（19045）上 SetWindowRgn 会把窗口退化成「经典粗灰边框 + 无阴影」，
# 圆角边缘还是无抗锯齿的硬台阶，看起来像一刀切。所以改成无边框窗口：
#   窗口背景 = 色键（-transparentcolor）→ 圆角外自动透出桌面
#   标题栏、拖动、缩放、收起按钮全部自己画
FRAMELESS = True
KEY_HEX = '#0e0f11'
KEY_RGB = (14, 15, 17)
CORNER_PX = 24           # 设计像素半径（按 _px 折算成物理像素）
_DESIGN_H = 548          # 设计基准高度（二维码收起；去掉「③ 装 APK」那行后整体上移 22）
_AA = 3                  # 超采样倍数


def _px(v):
    return max(1, int(round(v * _UI_SCALE)))


def _font(size, bold=False, s=1):
    try:
        return ImageFont.truetype(_FONT_BOLD if bold else _FONT_PATH,
                                  max(7, int(round(size * _UI_SCALE * s))))
    except Exception:
        return ImageFont.load_default()


def _aa(w, h, painter):
    """在 _AA 倍画布绘制后 LANCZOS 缩回；painter(draw, scale)。"""
    w, h = max(1, int(w)), max(1, int(h))
    s = _AA
    img = Image.new('RGBA', (w * s, h * s), (0, 0, 0, 0))
    painter(ImageDraw.Draw(img), s)
    return ImageTk.PhotoImage(img.resize((w, h), Image.Resampling.LANCZOS))


def _rrect(d, box, radius, s=1, **kw):
    d.rounded_rectangle([v * s for v in box], radius=radius * s, **kw)


def _corner_mask(w, h, r):
    """四角圆角掩膜（0/255 硬边）。

    只对四个 r×r 的角做 4x 超采样再阈值化，直边直接给 255。
    整窗 4x 超采样在 699×1139 上光掩膜就要近百毫秒，拖边缩放会明显掉帧。
    硬阈值是必须的：-transparentcolor 逐像素精确比色，任何半透明边缘
    都会被混进很深的色键色，看起来就是一圈黑锯齿。
    """
    w, h = max(1, int(w)), max(1, int(h))
    r = max(2, int(r))
    # 块只要盖住圆弧那 r×r，但矩形本身得画得比块大：
    # 半径 r 画在只有 r+2 见方的块上，形状会退化成一个圆（四角都被削掉），
    # 贴到窗口角上就是一个圆形白洞。矩形超出块的部分被画布裁掉，只留下左上角圆弧。
    t, s = min(r + 2, w, h), 4
    tile = Image.new('L', (t * s, t * s), 0)
    ImageDraw.Draw(tile).rounded_rectangle(
        [0, 0, (t + 2 * r) * s, (t + 2 * r) * s], radius=r * s, fill=255)
    tile = tile.resize((t, t), Image.Resampling.LANCZOS)
    tile = tile.point(lambda v: 255 if v >= 132 else 0)
    m = Image.new('L', (w, h), 255)
    m.paste(tile, (0, 0))
    m.paste(tile.transpose(Image.Transpose.FLIP_LEFT_RIGHT), (w - t, 0))
    m.paste(tile.transpose(Image.Transpose.FLIP_TOP_BOTTOM), (0, h - t))
    m.paste(tile.transpose(Image.Transpose.ROTATE_180), (w - t, h - t))
    return m


def aurora_background(w, h, corner_r=0):
    """纵向深蓝→浅灰白渐变 + 三团弥散光斑。

    corner_r > 0 时把四角裁成圆角并填成色键色：窗口是 -transparentcolor 的，
    这些像素会直接透出桌面，等效「抗锯齿圆角」。
    """
    stops = [(0.00, (8, 13, 28)), (0.16, (18, 32, 66)), (0.32, (49, 88, 186)),
             (0.46, (143, 176, 240)), (0.60, (226, 235, 248)), (1.00, (242, 246, 252))]
    grad = Image.new('RGB', (1, 256))
    px = grad.load()
    for y in range(256):
        t = y / 255.0
        for i in range(len(stops) - 1):
            t0, c0 = stops[i]
            t1, c1 = stops[i + 1]
            if t0 <= t <= t1:
                f = (t - t0) / (t1 - t0)
                px[0, y] = tuple(int(c0[k] + (c1[k] - c0[k]) * f) for k in range(3))
                break
    base = grad.resize((w, h)).convert('RGBA')

    def blob(cx, cy, r, color, alpha):
        layer = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(layer).ellipse([cx - r, cy - r, cx + r, cy + r], fill=color + (alpha,))
        return layer.filter(ImageFilter.GaussianBlur(max(1, r * 0.5)))

    base = Image.alpha_composite(base, blob(int(w * 0.10), int(h * 0.30), int(w * 0.95), (59, 108, 235), 140))
    base = Image.alpha_composite(base, blob(int(w * 0.90), int(h * 0.56), int(w * 0.85), (154, 184, 252), 105))
    base = Image.alpha_composite(base, blob(int(w * 0.14), int(h * 0.84), int(w * 0.80), (102, 146, 248), 70))
    top = Image.new('RGBA', (w, max(1, int(h * 0.22))), (0, 0, 0, 0))
    td = ImageDraw.Draw(top)
    for y in range(top.height):
        a = int(140 * (1 - y / top.height))
        td.line([(0, y), (w, y)], fill=(6, 10, 22, a))
    base.alpha_composite(top, (0, 0))
    if corner_r and corner_r > 1:
        out = Image.new('RGB', (w, h), KEY_RGB)
        out.paste(base.convert('RGB'), (0, 0), _corner_mask(w, h, corner_r))
        return ImageTk.PhotoImage(out)
    return ImageTk.PhotoImage(base.convert('RGB'))


def _hex_rgb(s):
    s = s.lstrip('#')
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))


def header_overlay(w, title, sub):
    def paint(d, s):
        d.text((_px(80) * s, _px(12) * s), title, font=_font(26, True, s), fill=(246, 248, 255, 255))
        d.text((_px(80) * s, _px(52) * s), sub, font=_font(13, False, s), fill=(219, 230, 255, 255))
    return _aa(w, _px(96), paint)


def info_card(w, h, status_text, status_color, is_lan, url, token, show_addr=False,
              lan_text='', lan_color='#75849f', badge=None):
    pad = _px(12)
    # 默认值在外层算好，paint 里只读；若在闭包内写 badge = badge or ...，
    # Python 会把它当成 paint 的局部变量，读取时抛 UnboundLocalError。
    badge = badge or ('局域网版' if is_lan else '云主机版')
    def paint(d, s):
        _rrect(d, [pad, pad + _px(7), pad + w, pad + h + _px(7)], _px(20), s, fill=(16, 36, 86, 46))
        _rrect(d, [pad, pad, pad + w, pad + h], _px(20), s,
               fill=(255, 255, 255, 196), outline=(255, 255, 255, 240), width=s)
        ox, oy = pad + _px(16), pad + _px(8)
        d.rectangle([ox * s, (oy + _px(3)) * s, (ox + _px(3)) * s, (oy + _px(18)) * s],
                    fill=(59, 102, 230, 255))
        d.text(((ox + _px(12)) * s, oy * s), '连接手机',
               font=_font(16, True, s), fill=(19, 33, 61, 255))
        bf = _font(12, False, s)
        bb = d.textbbox((0, 0), badge, font=bf)
        d.text(((pad + w - _px(16)) * s - (bb[2] - bb[0]), (oy + _px(3)) * s),
               badge, font=bf, fill=(117, 132, 159, 255))
        d.text((ox * s, (oy + _px(34)) * s), status_text,
               font=_font(14, False, s), fill=_hex_rgb(status_color) + (255,))
        f = _font(14, False, s)
        fs = _font(12, False, s)   # 云主机地址较长，拆「域名 + 参数」两行，既完整又清晰
        if '?' in url:
            u_head, u_tail = url.split('?', 1)
            u_tail = '?' + u_tail
        else:
            u_head, u_tail = url, ''
        rows = [(_px(56), '① 手机装「帮帮豆包」APP，点下方按钮扫码', (75, 91, 120, 255), f)]
        if show_addr:
            rows += [
                (_px(78), '② 或手动填地址（两行拼起来）：', (75, 91, 120, 255), f),
                (_px(96), u_head, (59, 102, 230, 255), fs),
                (_px(112), u_tail, (59, 102, 230, 255), fs),
                (_px(140), '令牌：' + token, (117, 132, 159, 255), f),
            ]
        else:
            # 默认收起：只留一行提示，点它展开（点击热区在 _draw_canvas 里绑定）
            rows += [
                (_px(78), '② 手动填地址：点这里显示 ›', (47, 102, 214, 255), f),
                (_px(98), '令牌：' + token, (117, 132, 159, 255), f),
                (_px(124), lan_text or '点「复制配对信息」可一次复制地址和令牌',
                 _hex_rgb(lan_color) + (255,), fs),
            ]
        for dy, txt, col, font in rows:
            d.text((ox * s, (oy + dy) * s), txt, font=font, fill=col)
    return _aa(w + pad * 2, h + pad * 2, paint)


def glass_card(w, h, radius=20, alpha=196):
    pad = _px(12)
    def paint(d, s):
        _rrect(d, [pad, pad + _px(7), pad + w, pad + h + _px(7)], _px(radius), s, fill=(16, 36, 86, 46))
        _rrect(d, [pad, pad, pad + w, pad + h], _px(radius), s,
               fill=(255, 255, 255, alpha), outline=(255, 255, 255, 240), width=s)
    return _aa(w + pad * 2, h + pad * 2, paint)


_PILL_STYLES = {
    'navy':   ((20, 37, 74), (255, 255, 255), (32, 56, 104)),
    'accent': ((47, 102, 230), (255, 255, 255), (61, 118, 240)),
    'glass':  ((234, 241, 255), (47, 102, 214), (220, 231, 255)),
    'green':  ((230, 252, 245), (8, 127, 91), (206, 245, 232)),
    'purple': ((243, 240, 255), (103, 65, 217), (231, 224, 255)),
    'orange': ((255, 244, 230), (208, 76, 12), (255, 232, 202)),
    'gray':   ((241, 243, 245), (73, 80, 87), (226, 230, 234)),
}


_PILL_CACHE = {}


def pill_image(w, h, text, style='glass', hover=False):
    """胶囊按钮：圆角 0.30h（不再是整条胶囊）+ 纵向微渐变 + 顶部高光 + 柔化投影。

    字号跟随按钮高度联动（以前固定 15px，按钮一放大就显得「扁、字小」）。
    h 传进来时已经过 _px()，而 _font() 内部还会再乘一次 _UI_SCALE，所以先除回去。
    结果按 (w,h,文字,样式,悬停) 缓存：每次重绘要画 10 张，重算一次约 1 秒，缩放会卡。
    """
    key = (w, h, text, style, hover)
    hit = _PILL_CACHE.get(key)
    if hit is not None:
        return hit
    base, fg, hover_fill = _PILL_STYLES.get(style, _PILL_STYLES['glass'])
    fill = hover_fill if hover else base
    r = int(round(h * 0.30))
    fpx = max(11, int(round(h / max(0.01, _UI_SCALE) * 0.29)))
    s = 2                       # 按钮单独用 2x 超采样：视觉与 3x 几乎无差，耗时减半
    W, HH = max(1, w * s), max(1, (h + _px(10)) * s)
    img = Image.new('RGBA', (W, HH), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # 投影：三层递进代替高斯模糊（视觉接近，速度快一个数量级）
    for i, (off, alpha) in enumerate(((3, 24), (2, 19), (1, 14))):
        d.rounded_rectangle([off * s, (_px(4) + off) * s, (w - off) * s, (h + _px(4) + off) * s],
                            radius=r * s, fill=(14, 32, 78, alpha))
    # 本体纵向渐变 + 顶部高光一次性算进 1px 竖条（省掉整幅 composite，快很多）
    dark = sum(fill) / 3.0 < 210
    top = (247, 251, 255) if not dark else tuple(min(255, c + 30) for c in fill)
    bot = (221, 232, 250) if not dark else tuple(max(0, c - 18) for c in fill)
    gh = max(1, int(h * s * 0.48))
    strip = Image.new('RGBA', (1, h * s))
    sp = strip.load()
    for y in range(h * s):
        t = y / float(max(1, h * s - 1))
        c = [top[i] + (bot[i] - top[i]) * t for i in range(3)]
        if y < gh:
            a = (60 * (1 - y / float(gh))) / 255.0
            c = [c[i] * (1 - a) + 255 * a for i in range(3)]
        sp[0, y] = (int(c[0]), int(c[1]), int(c[2]), 255)
    body = strip.resize((W, h * s), Image.Resampling.BILINEAR)
    mask = Image.new('L', (W, h * s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, h * s - 1], radius=r * s, fill=255)
    img.paste(body, (0, 0), mask)
    # 描边
    d.rounded_rectangle([0, 0, (w - 1) * s, (h - 1) * s], radius=r * s,
                        outline=(255, 255, 255, 228), width=max(1, s))
    f = _font(fpx, True, s)
    box = d.textbbox((0, 0), text, font=f)
    tw, th = box[2] - box[0], box[3] - box[1]
    d.text(((w * s - tw) / 2 - box[0], (h * s - th) / 2 - box[1]), text, font=f, fill=fg + (255,))
    # s 是整数倍，BOX（面积平均）比 LANCZOS 快 2.5 倍且不会振铃
    ph = ImageTk.PhotoImage(img.resize((w, h + _px(10)), Image.Resampling.BOX))
    if len(_PILL_CACHE) > 60:      # 尺寸变来变去时别无限堆
        _PILL_CACHE.clear()
    _PILL_CACHE[key] = ph
    return ph


def device_chip_image(w, h, name, is_pc=False, hover=False, online=True):
    """一起帮版：设备图标卡，尺寸随在线设备数量自适应（内部按 w/h 比例绘制）。"""
    k = h / float(max(1, _px(68)))          # 相对基准高度的倍数，与 UI 缩放无关
    def paint(d, s):
        _rrect(d, [0, _px(4) * k, w - 1, h + _px(4) * k], _px(14) * k, s,
               fill=(16, 36, 86, 34))
        _rrect(d, [0, 0, w - 1, h - 1], _px(14) * k, s,
               fill=(255, 255, 255, 232 if hover else 198),
               outline=(255, 255, 255, 240), width=s)
        cx = w / 2.0
        blue = (47, 102, 230, 255)
        iw = min(w * 0.38, h * 0.42)        # 图标随卡片等比，内留白比旧版收紧
        top = h * 0.13
        lw = max(1, int(round(2 * k * s)))
        if is_pc:
            bw, bh = iw, iw * 0.72
            d.rounded_rectangle([(cx - bw / 2) * s, top * s,
                                 (cx + bw / 2) * s, (top + bh) * s],
                                radius=_px(3) * k * s, outline=blue, width=lw)
            d.rectangle([(cx - bw * 0.18) * s, (top + bh) * s,
                         (cx + bw * 0.18) * s, (top + bh + iw * 0.10) * s], fill=blue)
            d.line([(cx - bw * 0.34) * s, (top + bh + iw * 0.13) * s,
                    (cx + bw * 0.34) * s, (top + bh + iw * 0.13) * s],
                   fill=blue, width=lw)
        else:
            pw, ph = iw * 0.62, iw * 1.08
            d.rounded_rectangle([(cx - pw / 2) * s, top * s,
                                 (cx + pw / 2) * s, (top + ph) * s],
                                radius=_px(4) * k * s, outline=blue, width=lw)
            d.line([(cx - pw * 0.22) * s, (top + ph * 0.14) * s,
                    (cx + pw * 0.22) * s, (top + ph * 0.14) * s],
                   fill=blue, width=max(1, s))
            d.ellipse([(cx - pw * 0.10) * s, (top + ph * 0.84) * s,
                       (cx + pw * 0.10) * s, (top + ph * 0.94) * s], fill=blue)
        dot = (47, 176, 106, 255) if online else (150, 158, 175, 255)
        dr = max(2.5, iw * 0.075)
        d.ellipse([(w - iw * 0.28) * s, (h * 0.10) * s,
                   (w - iw * 0.28 + dr * 2) * s, (h * 0.10 + dr * 2) * s], fill=dot)
        f = _font(max(9, min(20, int(11 * k))), True, s)
        label = name if len(name) <= 7 else name[:6] + '…'
        bb = d.textbbox((0, 0), label, font=f)
        d.text(((w * s - (bb[2] - bb[0])) / 2 - bb[0], (h * 0.77) * s),
               label, font=f, fill=(19, 33, 61, 255))
    return _aa(w, h + _px(8) * k, paint)


def collapsed_bar_image(w, h, count):
    """一起帮版：卡片收起后的标题条，右侧显示在线设备数。"""
    def paint(d, s):
        _rrect(d, [0, _px(4), w - 1, h + _px(4)], _px(16), s, fill=(16, 36, 86, 40))
        _rrect(d, [0, 0, w - 1, h - 1], _px(16), s,
               fill=(255, 255, 255, 210), outline=(255, 255, 255, 240), width=s)
        d.rectangle([_px(14) * s, _px(10) * s, _px(17) * s, _px(24) * s], fill=(59, 102, 230, 255))
        d.text((_px(26) * s, _px(9) * s), '在线设备 · 一起帮版',
               font=_font(14, True, s), fill=(19, 33, 61, 255))
        f = _font(12, False, s)
        txt = '%d 台在线 · 点右上角图标扫码' % count
        bb = d.textbbox((0, 0), txt, font=f)
        d.text(((w - _px(14)) * s - (bb[2] - bb[0]), _px(11) * s), txt,
               font=f, fill=(47, 102, 214, 255))
    return _aa(w, h + _px(8), paint)


def brand_mark_image(size=40):
    """品牌标记：直接用 LOGO（女孩 + 机械手），圆角裁切 + 细白描边。"""
    box = max(8, int(size))
    s = _AA
    big = box * s
    img = Image.new('RGBA', (big, big), (0, 0, 0, 0))
    try:
        src = Image.open(LOGO_PNG).convert('RGB').resize((big, big), Image.Resampling.LANCZOS)
    except Exception:
        # 兜底：没图就画个白框，避免界面塌掉
        d0 = ImageDraw.Draw(img)
        d0.rounded_rectangle([0, 0, big - 1, big - 1], radius=int(big * 0.30),
                             fill=(255, 255, 255, 46), outline=(255, 255, 255, 140), width=s)
        return ImageTk.PhotoImage(img.resize((box, box), Image.Resampling.LANCZOS))
    radius = int(big * 0.30)
    mask = Image.new('L', (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, big - 1, big - 1], radius=radius, fill=255)
    img.paste(src, (0, 0), mask)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, big - 1, big - 1], radius=radius,
                        outline=(255, 255, 255, 150), width=max(1, s))
    return ImageTk.PhotoImage(img.resize((box, box), Image.Resampling.LANCZOS))


def _link_color(state):
    """状态图标配色：亮绿实心=正在使用，绿描边=链路就绪待连，
    橙/红=异常，灰=检测中或服务已停止。"""
    return {
        'active': ((105, 219, 124, 255), 'fill'),
        'ready':  ((150, 205, 168, 255), 'outline'),
        'warn':   ((255, 198, 82, 255), 'fill'),
        'bad':    ((255, 135, 135, 255), 'fill'),
        'off':    ((178, 188, 208, 255), 'fill'),
    }.get(state, ((178, 188, 208, 255), 'fill'))


def _wifi_icon(d, x, y, size, s, col, mode):
    """WiFi 信号：三条同心弧（225°~315° 上半扇）+ 底部圆点。"""
    lw = max(1, int(round((1.6 if mode == 'outline' else 2.2) * s)))
    cx, cy = x + size / 2.0, y + size * 0.80
    dot = max(1.5, size * 0.078)
    for r in (size * 0.30, size * 0.50, size * 0.70):
        d.arc([(cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s],
              225, 315, fill=col, width=lw)
    if mode == 'outline':
        d.ellipse([(cx - dot) * s, (cy - dot) * s, (cx + dot) * s, (cy + dot) * s],
                  outline=col, width=lw)
    else:
        d.ellipse([(cx - dot) * s, (cy - dot) * s, (cx + dot) * s, (cy + dot) * s],
                  fill=col)


def _cloud_icon(d, x, y, iw, ih, s, col, mode):
    """云朵：底部圆角条 + 三个叠圆。outline 模式只描边，表示链路就绪但暂未使用。"""
    lw = max(1, int(round(1.6 * s)))
    parts_rect = [x * s, (y + ih * 0.50) * s, (x + iw) * s, (y + ih * 0.88) * s]
    circles = [
        [(x + iw * 0.08) * s, (y + ih * 0.26) * s, (x + iw * 0.46) * s, (y + ih * 0.68) * s],
        [(x + iw * 0.34) * s, (y + ih * 0.06) * s, (x + iw * 0.76) * s, (y + ih * 0.62) * s],
        [(x + iw * 0.62) * s, (y + ih * 0.28) * s, (x + iw * 0.96) * s, (y + ih * 0.72) * s],
    ]
    if mode == 'outline':
        d.rounded_rectangle(parts_rect, radius=ih * 0.18 * s, outline=col, width=lw)
        for box in circles:
            d.ellipse(box, outline=col, width=lw)
    else:
        d.rounded_rectangle(parts_rect, radius=ih * 0.18 * s, fill=col)
        for box in circles:
            d.ellipse(box, fill=col)


def chrome_btn_image(size, hover=False):
    """无边框窗口右上角的「收起」按钮：玻璃圆钮 + 白色 ✕。"""
    def paint(d, s):
        n = size * s
        a = 46 if hover else 26
        d.ellipse([0, 0, n - 1, n - 1], fill=(255, 255, 255, a))
        d.ellipse([0, 0, n - 1, n - 1], outline=(255, 255, 255, 96 if hover else 62),
                  width=max(1, s))
        pad = n * 0.32
        lw = max(1, int(round(s * 1.4)))
        d.line([pad, pad, n - pad, n - pad], fill=(238, 244, 255, 235), width=lw)
        d.line([n - pad, pad, pad, n - pad], fill=(238, 244, 255, 235), width=lw)
    return _aa(size, size, paint)


def status_pill_image(w, h, wifi_state, cloud_state, label, expanded=False):
    """右上角状态按钮：左边 WiFi 信号 = 局域网直连，右边云朵 = 云主机链路。

    它同时是二维码浮层的唯一开关（点它才弹出）。状态刷新只替换这一张图，
    主界面 items 一个都不动，连接变化不会再「弹出」任何东西。
    """
    wc, wm = _link_color(wifi_state)
    cc, cm = _link_color(cloud_state)
    def paint(d, s):
        _rrect(d, [0, 0, w - 1, h - 1], h // 2, s,
               fill=(255, 255, 255, 62), outline=(255, 255, 255, 200), width=s)
        iy = h * 0.24
        _wifi_icon(d, _px(9), iy, _px(17), s, wc, wm)
        _cloud_icon(d, _px(31), iy + _px(1), _px(20), _px(16), s, cc, cm)
        f = _font(11, False, s)
        d.text((_px(56) * s, (h / 2 - _px(7)) * s), label,
               font=f, fill=(246, 249, 255, 255))
        ax, ay = (w - _px(15)) * s, (h / 2) * s
        r = _px(4) * s
        if expanded:
            pts = [(ax - r, ay + r * 0.5), (ax + r, ay + r * 0.5), (ax, ay - r * 0.5)]
        else:
            pts = [(ax - r, ay - r * 0.5), (ax + r, ay - r * 0.5), (ax, ay + r * 0.5)]
        d.polygon(pts, fill=(246, 249, 255, 255))
    return _aa(w, h, paint)


def hint_bar_image(w, h, text):
    """设备区小提示：PIL 绘制，字号跟界面同比例，杜绝 Tk 字体叠影。"""
    def paint(d, s):
        f = _font(11, False, s)
        bb = d.textbbox((0, 0), text, font=f)
        d.text(((w * s - (bb[2] - bb[0])) / 2 - bb[0],
                (h * s - (bb[3] - bb[1])) / 2 - bb[1]),
               text, font=f, fill=(52, 70, 108, 255))
    return _aa(w, h, paint)


def overlay_mask(w, h, alpha=95, corner_r=0):
    """浮层遮罩：只压暗，不重排、不替换主界面任何 items。

    corner_r > 0 时四角保持色键色，否则遮罩会把无边框窗口的透明圆角填成方块。
    """
    img = Image.new('RGBA', (max(1, w), max(1, h)), (8, 14, 32, alpha))
    if corner_r and corner_r > 1:
        # 同 aurora_background：掩膜走四角小块的硬阈值版本，
        # 否则圆角外侧残留半透明像素和色键混色，浮层弹出时四角会再冒黑边。
        img = Image.composite(img, Image.new('RGBA', (w, h), KEY_RGB + (255,)),
                              _corner_mask(w, h, corner_r))
    return ImageTk.PhotoImage(img)


def qr_overlay_card(w, h, qr_src, title, lines, foot):
    """二维码浮层卡片：标题 + 二维码 + 说明 + 关闭圆钮，全部 PIL 绘制。"""
    s = _AA
    img = Image.new('RGBA', (max(1, w * s), max(1, h * s)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = _px(9)
    _rrect(d, [pad, pad + _px(7), w - pad, h - pad + _px(7)], _px(24), s,
           fill=(8, 16, 38, 70))
    _rrect(d, [pad, pad, w - pad, h - pad], _px(24), s,
           fill=(255, 255, 255, 250), outline=(255, 255, 255, 255), width=s)
    # 右上角关闭圆钮
    cx, cy, r = w - pad - _px(21), pad + _px(21), _px(11)
    d.ellipse([(cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s],
              fill=(231, 238, 251, 255))
    q = _px(5)
    d.line([(cx - q) * s, (cy - q) * s, (cx + q) * s, (cy + q) * s],
           fill=(86, 102, 136, 255), width=max(1, 2 * s))
    d.line([(cx + q) * s, (cy - q) * s, (cx - q) * s, (cy + q) * s],
           fill=(86, 102, 136, 255), width=max(1, 2 * s))
    # 标题
    ft = _font(17, True, s)
    bb = d.textbbox((0, 0), title, font=ft)
    d.text(((w * s - (bb[2] - bb[0])) / 2 - bb[0], _px(24) * s), title,
           font=ft, fill=(24, 40, 76, 255))
    # 二维码（白底留边）
    qs, qy = _px(196), _px(64)
    qimg = qr_src.resize((max(1, qs * s), max(1, qs * s)),
                         Image.Resampling.LANCZOS).convert('RGBA')
    qbox = Image.new('RGBA', (qs * s + _px(12) * s, qs * s + _px(12) * s),
                     (255, 255, 255, 255))
    qbox.alpha_composite(qimg, (_px(6) * s, _px(6) * s))
    img.alpha_composite(qbox, (int((w * s - qbox.width) / 2), int(qy * s)))
    # 说明文字
    f1, f2 = _font(12, False, s), _font(10, False, s)
    ty = qy + qs + _px(22)
    for i, txt in enumerate(lines):
        fnt = f1 if i == 0 else f2
        col = (40, 58, 96, 255) if i == 0 else (110, 124, 150, 255)
        b = d.textbbox((0, 0), txt, font=fnt)
        d.text(((w * s - (b[2] - b[0])) / 2 - b[0], (ty + i * _px(22)) * s),
               txt, font=fnt, fill=col)
    b = d.textbbox((0, 0), foot, font=f2)
    d.text(((w * s - (b[2] - b[0])) / 2 - b[0], (h - pad - _px(24)) * s),
           foot, font=f2, fill=(120, 134, 160, 255))
    return ImageTk.PhotoImage(
        img.resize((max(1, w), max(1, h)), Image.Resampling.LANCZOS))


# 路径分两类，打包成单文件 exe 后两者不再相同：
#   ASSET —— 随程序一起打包进去的资源（图标、品牌图），onefile 时在临时解包目录
#   ROOT  —— 程序所在目录，server.js / cloud-agent / relay.config.json 都从这儿找，
#            绝不能用 _MEIPASS，否则 exe 一退出临时目录就没了
_FROZEN = bool(getattr(sys, 'frozen', False))
ASSET = (getattr(sys, '_MEIPASS', '') if _FROZEN else
         os.path.dirname(os.path.abspath(__file__))) or '.'
HERE = ASSET
ROOT = (os.path.dirname(os.path.abspath(sys.executable)) if _FROZEN
        else os.path.dirname(HERE))                # doubao-bridge 根目录
ICON = os.path.join(ASSET, 'icon.ico')
ICON_PNG = os.path.join(ASSET, 'icon.png')
LOGO_PNG = (os.path.join(ASSET, 'logo_mark.png') if _FROZEN
            else os.path.join(ROOT, 'brand', 'logo_mark.png'))   # 界面左上角品牌标记用的高清图
QR_PNG = os.path.join(ROOT, '_pair_qr.png')

# 云主机版：公网入口走 WorkBuddy 云主机中转站，不再用 Cloudflare 隧道。
# 分享链接网关强制每次请求都带 sharecode，二维码/配对信息必须带完整链接，APP 会自动拆出。
#
# 地址与令牌全部集中在 cloud-relay/relay.config.json —— 云端 relay、本机云代理、
# 本机桥接服务(server.js)、这个托盘程序共用同一份。换人部署时只改那一个文件。
RELAY_CFG_FILE = os.path.join(ROOT, 'cloud-relay', 'relay.config.json')


def load_relay_config():
    """读统一配置；文件缺失或损坏时返回空 dict，由下面的默认值兜底（行为与历史版本一致）。"""
    try:
        with open(RELAY_CFG_FILE, 'r', encoding='utf-8') as f:
            return json.load(f) or {}
    except Exception:
        return {}


_CFG = load_relay_config()
_CFG_CLOUD = _CFG.get('cloud') or {}

BASE_URL = (_CFG.get('relayUrl') or '').rstrip('/')
SHARECODE = _CFG.get('sharecode') or ''
# 没填 relayUrl = 局域网版：手机和电脑连同一个 WiFi 直连 8787，不经过云端。
# 填了 relayUrl 的照旧走云主机公网版，行为不变。
LAN_ONLY = not BASE_URL


def _lan_token():
    """局域网版的令牌：每台机器首次启动随机生成，存进 settings.json，二维码带上。

    绝不能像配置文件那样随包分发——扫码就等于拿到这台电脑的读写权
    （能发指令、读豆包对话、往本机传文件）。随机 + 落盘，才只对「扫到码的人」有效。
    """
    import secrets
    path = os.path.join(os.environ.get('APPDATA', os.path.expanduser('~')),
                        'BangBangDoubao', 'settings.json')
    cfg = {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            cfg = json.load(f) or {}
    except Exception:
        cfg = {}
    tok = str(cfg.get('lanToken') or '')
    if len(tok) >= 20:
        return tok
    tok = secrets.token_urlsafe(24)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        cfg['lanToken'] = tok
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return tok


TOKEN = _lan_token() if LAN_ONLY else (_CFG.get('userToken') or '')
AGENT_TOKEN = _CFG.get('agentToken') or ''
IS_LAN = LAN_ONLY

# ---------- 局域网直连：手机与电脑同 WiFi 时直连 8787，需要放行防火墙 ----------
# 规则名用英文，避免 netsh 命令行中文编码问题；只在「专用网络 + 本子网」放行，不暴露公网。
FW_RULE = 'BangBangDoubao LAN 8787'
LAN_PORT = 8787


_LAN_IP = {'ip': '', 'ts': 0.0}


def _ip_score(ip):
    """越像「家里/办公室 WiFi 的地址」分越高。172.18.x 是 Docker/WSL 的虚拟网卡，直接排除。"""
    if not ip or ip.startswith(('127.', '169.254.', '0.')):
        return -1
    if ip.startswith('172.18.'):
        return -1
    if ip.startswith('192.168.'):
        return 3
    if ip.startswith('10.'):
        return 2
    if ip.startswith('172.'):
        try:
            second = int(ip.split('.')[1])
        except Exception:
            return -1
        return 1 if 16 <= second <= 31 else -1
    return -1


def lan_ip(force=False):
    """本机局域网 IP：先问桥接服务（它自己过滤虚拟网卡），再枚举网卡，最后才用 UDP 出口兜底。"""
    now = time.time()
    if not force and _LAN_IP['ip'] and now - _LAN_IP['ts'] < 120:
        return _LAN_IP['ip']

    cands = []
    # 1) 桥接服务的 /api/localip：最准，明确排除了 172.18 这类虚拟网段
    try:
        import http.client
        c = http.client.HTTPConnection('127.0.0.1', LAN_PORT, timeout=1.5)
        c.request('GET', '/api/localip?token=' + TOKEN)
        j = json.loads(c.getresponse().read().decode('utf-8'))
        c.close()
        for it in (j.get('ips') or []):
            cands.append(str((it or {}).get('ip') or ''))
    except Exception:
        pass
    # 2) 本机主机名解析
    try:
        import socket as _s
        cands += list(_s.gethostbyname_ex(_s.gethostname())[2])
    except Exception:
        pass
    # 3) UDP 出口网卡（可能落在 Hyper-V/WSL 虚拟网卡上，只当兜底）
    try:
        import socket as _s
        s = _s.socket(_s.AF_INET, _s.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1))
        cands.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass

    best, best_score = '', -1
    for ip in cands:
        sc = _ip_score(ip)
        if sc > best_score:
            best, best_score = ip, sc
    if best_score < 0:
        best = ''
    _LAN_IP['ip'], _LAN_IP['ts'] = best, now
    return best


def server_url():
    """配对链接：公网版是 域名/?sharecode=xxx，局域网版是 http://ip:8787。"""
    if not LAN_ONLY:
        return BASE_URL + '/?sharecode=' + SHARECODE
    return 'http://%s:%d' % (lan_ip() or '127.0.0.1', LAN_PORT)


def pair_string():
    return 'BBANG|%s|%s' % (server_url(), TOKEN)


def lan_ip_list():
    """问本机桥接服务要它的局域网 IP（它自己枚举网卡，比 Python 猜得准）。"""
    # 用 http.client 而不是 urllib：urllib 会读 http_proxy 环境变量，
    # 把 127.0.0.1 的请求也丢给代理，表现为「时通时不通」。
    try:
        import http.client
        c = http.client.HTTPConnection('127.0.0.1', LAN_PORT, timeout=2.0)
        c.request('GET', '/api/localip?token=' + TOKEN)
        r = c.getresponse()
        body = r.read()
        c.close()
        j = json.loads(body.decode('utf-8'))
        return [x.get('ip') for x in (j.get('ips') or []) if x.get('ip')]
    except Exception:
        return []


def fw_rule_exists():
    """8787 入站规则是否已存在。查不到/没权限时返回 None。"""
    try:
        p = subprocess.run(['netsh', 'advfirewall', 'firewall', 'show', 'rule', 'name=' + FW_RULE],
                           capture_output=True, timeout=6, creationflags=0x08000000)
        out = (p.stdout or b'').decode('gbk', 'replace') + (p.stderr or b'').decode('gbk', 'replace')
        return (p.returncode == 0) and (FW_RULE in out)
    except Exception:
        return None


def add_fw_rule():
    """提权添加放行规则（会弹 UAC 确认）。"""
    params = ('advfirewall firewall add rule name="%s" dir=in action=allow '
              'protocol=TCP localport=%d profile=private remoteip=localsubnet'
              % (FW_RULE, LAN_PORT))
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(None, 'runas', 'netsh', params, None, 1)
        return rc > 32
    except Exception:
        return False


def lan_status():
    """给卡片那行小字用：返回 (文字, 颜色)。"""
    ips = lan_ip_list()
    if not ips:
        return ('局域网：本机服务未就绪', '#75849f')
    ip = ips[0]
    ok = fw_rule_exists()
    if ok is True:
        return ('局域网 %s:%d ｜ 已放行，手机同 WiFi 可直连' % (ip, LAN_PORT), '#2f9e44')
    if ok is None:
        return ('局域网 %s:%d（防火墙状态未知）' % (ip, LAN_PORT), '#75849f')
    return ('局域网 %s:%d 未放行，点此行放行' % (ip, LAN_PORT), '#e8590c')


def config_issues():
    """自检统一配置：缺项、自相矛盾都报出来。返回问题描述列表。"""
    issues = []
    if LAN_ONLY:
        return issues if len(TOKEN) >= 20 else ['局域网令牌过短']
    if not _CFG:
        return ['缺少 relay.config.json，正在用内置默认地址']
    if not SHARECODE:
        issues.append('sharecode 为空')
    if '?' in BASE_URL:
        issues.append('relayUrl 里不该带 ?sharecode，应拆到独立字段')
    if not str(_CFG_CLOUD.get('publishableKey') or '').startswith('wbpk_'):
        issues.append('cloud.publishableKey 未填')
    if len(TOKEN) < 12 or len(AGENT_TOKEN) < 12:
        issues.append('令牌过短，建议 20 位以上随机串')
    return issues

def api_url(path):
    """拼云端 API 地址：网关强制每次请求带 sharecode。局域网版直连 8787，不带 sharecode。"""
    if LAN_ONLY:
        return 'http://%s:%d' % (lan_ip() or '127.0.0.1', LAN_PORT) + path
    sep = '&' if '?' in path else '?'
    return BASE_URL + path + sep + 'sharecode=' + SHARECODE
# ---------- 接收文件夹（公网版/局域网版共用同一份 APPDATA 配置）----------
CONFIG_DIR = os.path.join(os.environ.get('APPDATA', os.path.expanduser('~')), 'BangBangDoubao')
CONFIG_FILE = os.path.join(CONFIG_DIR, 'settings.json')

def load_settings():
    try:
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}

def save_settings(s):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(s, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False

# ---------- 窗口尺寸记忆（关掉再开保持上次大小，不回默认值）----------
WIN_MIN_W, WIN_MIN_H = 320, 340


def get_saved_size():
    """上次窗口的大小；没有记录或记录明显不可用时返回 None（走默认尺寸）。"""
    s = load_settings()
    try:
        w = int(s.get('win_w') or 0)
        h = int(s.get('win_h') or 0)
    except Exception:
        return None
    if w < WIN_MIN_W or h < WIN_MIN_H or w > 8000 or h > 8000:
        return None
    return w, h


def save_window_size(w, h):
    """记住窗口大小。缩到托盘/最小化时的 1x1 之类的假尺寸会被丢掉。"""
    try:
        w = int(w); h = int(h)
    except Exception:
        return
    if w < WIN_MIN_W or h < WIN_MIN_H or w > 8000 or h > 8000:
        return
    s = load_settings()
    if s.get('win_w') == w and s.get('win_h') == h:
        return
    s['win_w'] = w
    s['win_h'] = h
    save_settings(s)


def get_transfer_dir():
    # 优先用用户在软件里指定的文件夹，没指定则回退到程序目录下的 transfer
    custom = load_settings().get('transfer_dir', '')
    if custom and os.path.isdir(custom):
        return custom
    return os.path.join(ROOT, 'transfer')

def get_auto_dir():
    # 电脑端拖入窗口的文件落这里，手机 APP 自动轮询下载
    return os.path.join(get_transfer_dir(), 'auto')


# ---------- 一起帮版：在线设备 / 定向投递 ----------
DEV_REFRESH_MS = 5000


def local_api(path, method='GET', body=None, timeout=8):
    """直连本机 8787。用 http.client 而非 urllib：后者会读 http_proxy 把本机请求丢给代理。"""
    import http.client
    import urllib.parse
    sep = '&' if '?' in path else '?'
    full = path + sep + 'token=' + urllib.parse.quote(TOKEN or '', safe='')
    headers = {'X-Token': TOKEN or ''}
    if body is not None:
        headers['Content-Type'] = 'application/octet-stream'
    c = http.client.HTTPConnection('127.0.0.1', LAN_PORT, timeout=timeout)
    try:
        c.request(method, full, body=body, headers=headers)
        r = c.getresponse()
        data = r.read()
        return r.status, data
    finally:
        c.close()


def device_list_fetch():
    """拉在线设备列表；服务没起来时返回空列表，不抛异常。"""
    try:
        st, data = local_api('/api/device/list')
        if st == 200:
            return (json.loads(data.decode('utf-8')) or {}).get('devices') or []
    except Exception:
        pass
    return []


def device_send_file(local_path, target_id, display_name=None):
    """把本机一个文件定向发给目标设备。返回 (ok, error)。"""
    import http.client
    import urllib.parse
    import os
    name = os.path.basename(display_name or local_path)
    q = urllib.parse.urlencode({
        'to': target_id, 'name': name,
        'from': 'pc', 'fromName': '这台电脑',
    })
    full = '/api/device/send?' + q + '&token=' + urllib.parse.quote(TOKEN or '', safe='')
    try:
        with open(local_path, 'rb') as f:
            buf = f.read()
        c = http.client.HTTPConnection('127.0.0.1', LAN_PORT, timeout=90)
        c.request('POST', full, body=buf,
                  headers={'X-Token': TOKEN or '',
                           'Content-Type': 'application/octet-stream'})
        r = c.getresponse()
        data = r.read()
        c.close()
        if r.status != 200:
            return False, 'HTTP %d %s' % (r.status, data[:120].decode('utf-8', 'replace'))
        j = json.loads(data.decode('utf-8'))
        if not j.get('sent'):
            return False, j.get('hint') or '目标设备不在线'
        return True, None
    except Exception as e:
        return False, str(e)


# ---------- Win32 托盘 ----------
user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32

WM_TRAYICON = 0x0800 + 100
WM_DROPFILES = 0x0233
NIM_ADD, NIM_DELETE, NIM_MODIFY = 0, 2, 1
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x01, 0x02, 0x04

# 文件拖放 API
shell32.DragQueryFileW.argtypes = [w.HANDLE, w.UINT, w.LPWSTR, w.UINT]
shell32.DragQueryFileW.restype = w.UINT
shell32.DragFinish.argtypes = [w.HANDLE]
shell32.DragFinish.restype = None
shell32.DragAcceptFiles.argtypes = [w.HWND, w.BOOL]
shell32.DragAcceptFiles.restype = None


class POINT(ctypes.Structure):
    _fields_ = [('x', ctypes.c_long), ('y', ctypes.c_long)]


# 一起帮版：取拖放瞬间的落点（窗口客户区坐标），用于判断投给哪个设备图标
shell32.DragQueryPoint.argtypes = [w.HANDLE, ctypes.POINTER(POINT)]
shell32.DragQueryPoint.restype = w.BOOL


class NOTIFYICONDATA(ctypes.Structure):
    _fields_ = [
        ('cbSize', w.DWORD),
        ('hWnd', w.HWND),
        ('uID', w.UINT),
        ('uFlags', w.UINT),
        ('uCallbackMessage', w.UINT),
        ('hIcon', w.HICON),
        ('szTip', w.WCHAR * 128),
        ('dwState', w.DWORD),
        ('dwStateMask', w.DWORD),
        ('szInfo', w.WCHAR * 256),
        ('uTimeout', w.UINT),
        ('szInfoTitle', w.WCHAR * 64),
        ('dwInfoFlags', w.DWORD),
        ('guidItem', ctypes.c_byte * 16),
        ('hBalloonIcon', w.HICON),
    ]


class TrayIcon:
    """系统托盘图标：用 tkinter 窗口自身作为消息接收窗口。"""
    def __init__(self, hwnd, on_double_click, on_menu, on_files=None):
        self.hwnd = hwnd
        self.on_double_click = on_double_click
        self.on_menu = on_menu
        self.on_files = on_files
        self.nid = NOTIFYICONDATA()
        self.nid.cbSize = ctypes.sizeof(NOTIFYICONDATA)
        self.nid.hWnd = hwnd
        self.nid.uID = 1
        self.nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        self.nid.uCallbackMessage = WM_TRAYICON
        # 托盘图标按系统小图标尺寸加载，避免 32px 被缩成糊图
        try:
            sm = user32.GetSystemMetrics(49) or 16   # SM_CXSMICON
            h = user32.LoadImageW(0, ICON, 1, sm, sm, 0x00000010)
            if not h:
                h = user32.LoadImageW(0, ICON, 1, 0, 0, 0x00000010)
            self.nid.hIcon = h
        except Exception:
            self.nid.hIcon = user32.LoadImageW(
                0, ICON, 1, 0, 0, 0x00000010)  # IMAGE_ICON | LR_LOADFROMFILE
        self.nid.szTip = '帮帮豆包（一起帮版）· 电脑端'
        self._hooked = False

    def add(self):
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self.nid))

    def remove(self):
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))

    def notify(self, title, msg):
        self.nid.uFlags |= 0x10  # NIF_INFO
        self.nid.szInfoTitle = title
        self.nid.szInfo = msg
        self.nid.dwInfoFlags = 1
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))
        self.nid.szInfo = ''
        self.nid.szInfoTitle = ''

    def install_hook(self):
        """子类化窗口过程，处理托盘消息。"""
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_long, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        GWL_WNDPROC = -4
        user32.SetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_void_p]
        user32.SetWindowLongPtrW.restype = ctypes.c_void_p
        user32.CallWindowProcW.argtypes = [ctypes.c_void_p, w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        user32.CallWindowProcW.restype = ctypes.c_long

        def new_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAYICON:
                ev = lparam & 0xFFFF
                if ev == 0x0203:      # WM_LBUTTONDBLCLK
                    self.on_double_click()
                    return 0
                if ev == 0x0205:      # WM_RBUTTONUP
                    self.on_menu()
                    return 0
            if msg == WM_DROPFILES and self.on_files:
                self._handle_drop(wparam)
                return 0
            return user32.CallWindowProcW(self._old_proc, hwnd, msg, wparam, lparam)

        self._new_proc = WNDPROC(new_proc)  # 保持引用，防止被 GC
        self._old_proc = user32.SetWindowLongPtrW(self.hwnd, GWL_WNDPROC,
                                                   ctypes.cast(self._new_proc, ctypes.c_void_p))
        self._hooked = True

    def _handle_drop(self, hdrop):
        """解析拖入的文件路径与落点，交给回调（在子线程里做，避免卡 UI）。

        drop_pt 是窗口客户区坐标；回调若不命中任何设备图标就退回原来的广播行为。
        """
        paths = []
        drop_pt = None
        try:
            pt = POINT()
            if shell32.DragQueryPoint(hdrop, ctypes.byref(pt)):
                drop_pt = (pt.x, pt.y)
            n = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
            for i in range(n):
                buf = ctypes.create_unicode_buffer(1024)
                shell32.DragQueryFileW(hdrop, i, buf, 1024)
                if buf.value:
                    paths.append(buf.value)
        finally:
            shell32.DragFinish(hdrop)
        if paths and self.on_files:
            try:
                threading.Thread(target=self.on_files, args=(paths, drop_pt),
                                 daemon=True).start()
            except TypeError:
                # 兼容旧签名 on_files(paths)
                threading.Thread(target=self.on_files, args=(paths,), daemon=True).start()

    def enable_drop(self):
        """让窗口接受文件拖放。"""
        try:
            shell32.DragAcceptFiles(self.hwnd, True)
        except Exception:
            pass

    def popup_menu(self, items):
        """items: [(id, label), ...] 返回选中的 id。用 GetCursorPos+TrackPopupMenu。"""
        MENU = user32.CreatePopupMenu()
        for mid, label in items:
            user32.AppendMenuW(MENU, 0x0000, mid, label)  # MF_STRING
        pt = w.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        sel = user32.TrackPopupMenuEx(MENU, 0x0100, pt.x, pt.y, self.hwnd, None)  # TPM_RETURNCMD
        user32.DestroyMenu(MENU)
        return sel


# ---------- 服务管理（托盘程序 = 守护进程）----------
CREATE_NO_WINDOW = 0x08000000
_node_proc = None
_agent_proc = None


def _pid_listening_on(port):
    """返回监听指定端口的 PID 集合（只按本软件专用端口，精确）。"""
    pids = set()
    try:
        out = subprocess.check_output(['netstat', '-ano', '-p', 'TCP'],
                                      creationflags=CREATE_NO_WINDOW, timeout=10)
        for line in out.decode('latin1').splitlines():
            if (':%d' % port) in line and 'LISTENING' in line:
                parts = line.split()
                if len(parts) >= 5:
                    pids.add(parts[-1])
    except Exception:
        pass
    return pids


def _kill_pid_tree(pid):
    """结束进程及其子进程树（node 会拉起 python worker，要一起结束）。"""
    try:
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(pid)],
                       creationflags=CREATE_NO_WINDOW,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    except Exception:
        pass


def shutdown_all():
    """退出时关闭本软件拉起的全部通道：node 桥接服务(8787) + 本机云代理 agent.js。"""
    # 1) 本程序亲手拉起的进程，先结束（带子进程树）
    for proc in (_node_proc, _agent_proc):
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except Exception:
                        proc.kill()
            except Exception:
                pass
    # 2) 兜底：按 8787 端口杀掉仍存活的桥接服务（覆盖"复用已存在服务"的情况）
    for pid in _pid_listening_on(8787):
        if pid and pid != '0':
            _kill_pid_tree(pid)
    # 3) 本机云代理 agent.js：按命令行精确匹配，避免误杀其它 node 进程
    for pid in _agent_pids():
        _kill_pid_tree(pid)


def find_exe(name, candidates):
    """按候选绝对路径找可执行文件；找不到再退回 PATH。"""
    for c in candidates:
        if c and os.path.exists(c):
            return c
    import shutil
    return shutil.which(name) or name


NODE_EXE = find_exe('node', [
    os.path.join(ROOT, 'runtime', 'node', 'node.exe'),   # 安装包自带的运行时优先
    r'C:\Program Files\nodejs\node.exe',
    r'C:\Program Files (x86)\nodejs\node.exe',
    os.path.expandvars(r'%LOCALAPPDATA%\Programs\nodejs\node.exe'),
])


def _bundled_python():
    """安装包自带的 Python（ui_helper / ui_worker 要用）。没有就返回空，交回系统 PATH。"""
    p = os.path.join(ROOT, 'runtime', 'python', 'python.exe')
    return p if os.path.isfile(p) else ''


def _clean_env():
    """给 node 子进程一个干净环境，避免继承到会让 python 子进程异常的环境变量。"""
    keep = ['SystemRoot', 'SystemDrive', 'windir', 'TEMP', 'TMP',
            'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'USERNAME', 'COMPUTERNAME',
            'PATHEXT', 'COMSPEC', 'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE',
            'OS', 'ProgramData', 'ProgramFiles', 'ProgramFiles(x86)', 'PUBLIC', 'HOMEDRIVE', 'HOMEPATH']
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env['PATH'] = (r'C:\Program Files\nodejs;C:\Windows\System32;'
                   r'C:\Windows\System32\WindowsPowerShell\v1.0;C:\Windows;' + ROOT)
    # 安装包自带的运行时：node 目录前置进 PATH，Python 用 PYTHON_BIN 精确指过去，
    # server.js 里 spawn 的就是包里这份，不再依赖对方机器上装过什么。
    rt_node = os.path.join(ROOT, 'runtime', 'node')
    if os.path.isdir(rt_node):
        env['PATH'] = rt_node + ';' + env['PATH']
    py = _bundled_python()
    if py:
        env['PYTHON_BIN'] = py
    # 把用户指定的接收文件夹传给 node，两版用同一目录，避免目录差异
    try:
        env['BRIDGE_TRANSFER_DIR'] = get_transfer_dir()
    except Exception:
        pass
    # 本机桥接必须用同一个令牌：公网版取自 relay.config.json，局域网版是本机随机生成的那串。
    # 用环境变量传，省得为了一个随机串往磁盘写一份 relay.config.json。
    env['BRIDGE_TOKEN'] = TOKEN
    return env


def _spawn(cmd, cwd, logfile):
    log = open(os.path.join(cwd, logfile), 'a', encoding='utf-8', errors='replace')
    return subprocess.Popen(cmd, cwd=cwd, creationflags=CREATE_NO_WINDOW,
                            stdout=log, stderr=subprocess.STDOUT, env=_clean_env())


def ensure_node():
    """确保 node 桥接服务在跑（用本机 8787 端口探测）。"""
    global _node_proc
    import socket
    s = socket.socket()
    s.settimeout(1)
    alive = False
    try:
        s.connect(('127.0.0.1', 8787))
        alive = True
    except Exception:
        alive = False
    finally:
        s.close()
    if not alive:
        try:
            _node_proc = _spawn([NODE_EXE, 'server.js'], ROOT, 'bridge.log')
            time.sleep(2.5)
        except Exception:
            pass
    return alive


def _agent_pids():
    """按命令行精确找出正在运行的本机云代理 agent.js 进程 PID。"""
    pids = set()
    try:
        ps = ("Get-CimInstance Win32_Process -Filter \"name='node.exe'\" | "
              "Where-Object { $_.CommandLine -like '*agent.js*' } | "
              "Select-Object -ExpandProperty ProcessId")
        out = subprocess.check_output(
            ['powershell', '-NoProfile', '-Command', ps],
            creationflags=CREATE_NO_WINDOW, timeout=10)
        for line in out.decode('utf-8', 'replace').splitlines():
            line = line.strip()
            if line.isdigit():
                pids.add(line)
    except Exception:
        pass
    return pids


def ensure_cloud_agent():
    """确保本机云代理在跑（云主机版一键守护：托盘起来它就起来）。"""
    global _agent_proc
    if LAN_ONLY:
        return False   # 局域网版没有云端，不需要云代理
    if _agent_pids():
        return True   # 已在运行，避免多实例抢任务
    agent_js = os.path.join(ROOT, 'cloud-agent', 'agent.js')
    if not os.path.exists(agent_js):
        return False
    try:
        # agent.js 用 __dirname 读同目录 config.json，cwd 设为 cloud-agent 更稳妥
        _agent_proc = _spawn([NODE_EXE, agent_js], os.path.join(ROOT, 'cloud-agent'), 'agent.log')
        time.sleep(2.0)
        return True
    except Exception:
        return False


UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) BangBangDoubao/2.2'


def _open(url, timeout=6.0, token=None):
    """直连（不走系统代理）+ 正常 UA：Python 默认 UA 会被 Cloudflare 挡成 403。"""
    import urllib.request
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    if token:
        req.add_header('X-Token', token)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=timeout)


def local_status(timeout=1.5):
    """本地桥接服务是否在跑（快、可靠，用于自愈判断）。"""
    try:
        return _open('http://127.0.0.1:8787/healthz', timeout).status == 200
    except Exception:
        return False


def public_status(timeout=12.0):
    """云主机链路是否通：/api/agent/status 真实反映本机云代理是否连上云端。

    局域网版没有云端，「手机可达」等价于本机 8787 能通。
    """
    if LAN_ONLY:
        return local_status(timeout)
    try:
        import json as _json
        with _open(api_url('/api/agent/status'), timeout, token=AGENT_TOKEN) as r:
            data = _json.loads(r.read().decode('utf-8', 'replace'))
            return bool(data.get('agentOnline'))
    except Exception:
        return False


class App:
    def __init__(self):
        self.root = tk.Tk()
        # 开机自启用：只驻留托盘、不弹主窗口（双击托盘图标即可唤出）
        self.tray_only = '--tray-only' in sys.argv
        if self.tray_only:
            self.root.withdraw()
        self.root.title('帮帮豆包（一起帮版）')
        _sz = get_saved_size()
        if _sz:
            self.root.geometry('%dx%d+120+60' % (_sz[0], _sz[1]))
        else:
            # 首启没有历史尺寸：按系统 DPI 把设计尺寸折算成物理像素。
            # 否则 200% 缩放的机器上会开出一个 470×548 的小窗，字都糊在一起。
            try:
                _dpi = ctypes.windll.user32.GetDpiForSystem() / 96.0
            except Exception:
                _dpi = 1.0
            _dw = int(round(_DESIGN_W * _dpi))
            _dh = int(round(_DESIGN_H * _dpi))
            _sw, _sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            _dw, _dh = min(_dw, _sw - 80), min(_dh, _sh - 120)
            self.root.geometry('%dx%d+%d+%d' % (_dw, _dh,
                                                max(20, (_sw - _dw) // 2),
                                                max(20, (_sh - _dh) // 3)))
        self.root.resizable(True, True)    # 双向自由拉伸，内容等比居中自适应
        self.root.minsize(WIN_MIN_W, WIN_MIN_H)   # 允许自由缩放
        self.root.iconbitmap(ICON)
        _set_hd_window_icons(self.root, ICON)   # 任务栏用原始像素，不让系统把 16px 拉大
        if FRAMELESS:
            # 无边框 + 色键透明：圆角由画布自己画，不再用 SetWindowRgn
            self.root.configure(bg=KEY_HEX)
            try:
                self.root.wm_attributes('-transparentcolor', KEY_HEX)
            except Exception:
                pass
            self.root.overrideredirect(True)
        else:
            self.root.after(260, lambda: _round_window(self.root))
        self.hidden = self.tray_only
        self.qr_photo = None
        self._st = {'local': None, 'pub': None}
        self._service_paused = False     # 用户按了「一键停止」后置 True，守护循环暂停自愈
        self.addr_visible = False        # 手动连接地址默认收起，点提示行才展开
        # 一起帮版：主界面恒为「在线设备页」，二维码是叠在它上层的浮层。
        # 浮层只有点右上角状态按钮才出现，连接状态/设备变化都不会把它弹出来。
        self.qr_overlay = False
        self._dev_dirty = False
        self._frame = None
        self._overlay_imgs = []
        self._devices = []
        self._dev_sig = None
        self._device_hits = []
        self._cfg_issues = config_issues()
        self._probing = False
        self._build_ui()
        self._in_zoom = False
        self._last_w = self.root.winfo_width()
        self.root.after(120, self._bind_zoom)
        self.root.after(700, self._watch_size)   # 尺寸看门狗，防止漏发 Configure 导致半屏
        self.root.update_idletasks()
        if FRAMELESS:
            _apply_frameless_style(self.root)   # 无边框窗口也要有任务栏按钮
        # 托盘
        hwnd = int(self.root.frame(), 16)
        self.tray = TrayIcon(hwnd, self.restore, self.show_tray_menu, on_files=self.on_files_dropped)
        self.tray.install_hook()
        self.tray.add()
        self.tray.enable_drop()
        # 关闭窗口 = 缩到托盘
        self.root.protocol('WM_DELETE_WINDOW', self.minimize_to_tray)
        # 启动即守护：拉起 node 桥接服务与本机云代理（后台线程，避免卡 UI）
        self._need_refresh = False
        threading.Thread(target=self._bootstrap_services, daemon=True).start()
        # 周期刷新状态 + 自愈
        self._probe()
        self._refresh_status()
        self.root.after(1500, self._ui_tick)
        self.root.after(8000, self._loop_status)
        self.root.after(1200, self._device_tick)   # 一起帮版：在线设备列表

    def _ui_tick(self):
        """主线程定时器：后台服务起好后补一次状态刷新（tkinter 只能在主线程操作）。"""
        if getattr(self, '_need_refresh', False):
            self._need_refresh = False
            try:
                self._refresh_status()
            except Exception:
                pass
        msg = getattr(self, '_notify_msg', None)
        if msg:
            self._notify_msg = None
            try:
                self.tray.notify('帮帮豆包', msg)
            except Exception:
                pass
        self.root.after(1500, self._ui_tick)

    def _bootstrap_services(self):
        try:
            ensure_node()
            ensure_cloud_agent()
        except Exception:
            pass
        self._need_refresh = True

    def _ensure_all(self):
        try:
            ensure_node()
            ensure_cloud_agent()
        except Exception:
            pass

    def toggle_services(self):
        """一键开关：开=拉起本机桥接(8787)+云代理；关=全部停掉且暂停自愈。

        关掉时托盘本身不退出，点「一键开启」随时恢复。
        """
        if self._service_paused:
            self._service_paused = False
            self._st = {'local': None, 'pub': None}
            threading.Thread(target=self._ensure_all, daemon=True).start()
        else:
            self._service_paused = True
            self._st = {'local': False, 'pub': False}
            try:
                shutdown_all()
            except Exception:
                pass
        self._draw_canvas()
        self.root.after(1200, self._probe)
        self.root.after(2600, self._draw_canvas)

    # ---------- Aurora Glass Canvas UI ----------
    def _is_lan(self):
        try:
            return bool(IS_LAN)
        except NameError:
            return server_url().startswith('http://')

    def _pill_ok(self):
        st = getattr(self, '_st', {})
        l, p = st.get('local'), st.get('pub')
        if l is False or p is False:
            return False
        if l and p:
            return True
        return None

    def _status_info(self):
        """返回 (状态行文字, 颜色)。公网/局域网文案各自适配。"""
        if getattr(self, '_service_paused', False):
            return ('服务已停止 ｜ 点上方「一键开启」恢复', '#e8590c')
        st = getattr(self, '_st', {})
        mark = lambda v: {True: '正常 √', False: '异常 ×', None: '检测中…'}[v]
        l, p = st.get('local'), st.get('pub')
        lan = self._is_lan()
        label = '局域网' if lan else '云主机'
        if l is False:
            color, tip = '#e5484d', '，正在自动修复…'
        elif l and p:
            color, tip = '#2f9e44', ''
        elif l:
            color, tip = '#e8590c', ('，手机可能未连同一 WiFi' if lan else '，云代理未连接')
        else:
            color, tip = '#e8590c', ''
        text = '本地服务 %s ｜ %s %s%s' % (mark(l), label, mark(p), tip)
        # 配置有问题时优先红字提示——这类错最典型的症状就是「连上了但对话是空的」
        issues = getattr(self, '_cfg_issues', None)
        if issues:
            return ('%s ｜ 配置：%s' % (text, issues[0]), '#e5484d')
        return (text, color)

    def _build_ui(self):
        self.qr_visible = False
        self._imgs = []
        self._btn_photos = {}
        self.canvas = tk.Canvas(self.root, highlightthickness=0, bd=0, bg='#eef2f8')
        self.canvas.pack(fill='both', expand=True)
        qr = qrcode.QRCode(version=None, box_size=6, border=2,
                           error_correction=qrcode.constants.ERROR_CORRECT_M)
        self._pair = pair_string()
        qr.add_data(self._pair)
        qr.make(fit=True)
        self._qr_src = qr.make_image(fill_color='#1f2329', back_color='white').convert('RGB')
        # 先把布局算完再画：否则 Canvas 还是 1x1，首帧会按 470x548 画在左上角，
        # 而窗口若从保存的尺寸恢复（比默认大），Tk 不会再发 Configure，画面就永远补不回来。
        self.root.update_idletasks()
        self._draw_canvas()
        self.root.after_idle(self._draw_canvas)
        if FRAMELESS:
            self._bind_chrome()

    # ---------- 无边框窗口：拖动 / 缩放 / 光标 ----------
    def _resize_zone(self, x, y):
        c = self.canvas
        cw, ch = c.winfo_width(), c.winfo_height()
        m = max(5, int(round(7 * _UI_SCALE)))
        z = ''
        if y <= m:
            z += 'n'
        elif y >= ch - m:
            z += 's'
        if x <= m:
            z += 'w'
        elif x >= cw - m:
            z += 'e'
        return z

    _ZONE_CURSOR = {'n': 'sb_v_double_arrow', 's': 'sb_v_double_arrow',
                    'e': 'sb_h_double_arrow', 'w': 'sb_h_double_arrow',
                    'ne': 'size_ne_sw', 'sw': 'size_ne_sw',
                    'nw': 'size_nw_se', 'se': 'size_nw_se'}

    def _bind_chrome(self):
        c = self.canvas
        self._wdrag = None

        def zone_at(e):
            return self._resize_zone(e.x, e.y)

        def on_press(e):
            z = zone_at(e)
            if z:
                self._wdrag = ('size', z, e.x_root, e.y_root,
                               self.root.winfo_x(), self.root.winfo_y(),
                               self.root.winfo_width(), self.root.winfo_height())
                return
            # 标题区（Logo/标题所在的一条）可拖动窗口；状态按钮/收起钮所在右侧不拖
            fr = self._frame
            if fr:
                ox, oy, W = fr[0], fr[1], fr[2]
                if e.y <= oy + _px(86) and e.x <= ox + _px(250):
                    self._wdrag = ('move', '', e.x_root, e.y_root,
                                   self.root.winfo_x(), self.root.winfo_y(), 0, 0)

        def on_motion(e):
            if not self._wdrag:
                z = zone_at(e)
                c.config(cursor=self._ZONE_CURSOR.get(z, ''))
                return
            kind, zone, sx, sy, x0, y0, w0, h0 = self._wdrag
            dx, dy = e.x_root - sx, e.y_root - sy
            if kind == 'move':
                self.root.geometry('+%d+%d' % (x0 + dx, y0 + dy))
                return
            x, y, w, h = x0, y0, w0, h0
            if 'e' in zone:
                w = w0 + dx
            if 's' in zone:
                h = h0 + dy
            if 'w' in zone:
                w = w0 - dx
            if 'n' in zone:
                h = h0 - dy
            w = max(WIN_MIN_W, w)
            h = max(WIN_MIN_H, h)
            if 'w' in zone:
                x = x0 + w0 - w
            if 'n' in zone:
                y = y0 + h0 - h
            self.root.geometry('%dx%d+%d+%d' % (w, h, x, y))

        def on_release(e):
            self._wdrag = None
            c.config(cursor='')

        c.bind('<Button-1>', on_press, add='+')
        c.bind('<B1-Motion>', on_motion, add='+')
        c.bind('<ButtonRelease-1>', on_release, add='+')
        c.bind('<Motion>', on_motion, add='+')

    def _qr_photo(self):
        size = _px(176)
        ph = ImageTk.PhotoImage(self._qr_src.resize((size, size), Image.Resampling.LANCZOS))
        self._imgs.append(ph)
        return ph

    def _draw_canvas(self):
        global _UI_SCALE
        c = self.canvas
        cw, ch = c.winfo_width(), c.winfo_height()
        if cw < 100:
            cw = _DESIGN_W
        if ch < 100:
            ch = _DESIGN_H
        # 记下这一帧是按什么尺寸画的，尺寸看门狗据此判断要不要补画
        self._drawn_for = (c.winfo_width(), c.winfo_height())
        # 主界面恒为「在线设备页」。v4.2：按钮组贴底、设备网格吃掉中间所有空间，
        # 所以设计高度不再写死 748，而是按窗口实际高度算 —— 窗口里不会再出现空带。
        min_h = 560
        # 等比取小：内容永远完整、不变形；窗口几何完全交给用户控制，绝不回写
        scale = min(cw / float(_DESIGN_W), ch / float(min_h))
        _UI_SCALE = max(0.55, min(2.6, scale))
        W = _px(470)
        H = max(_px(min_h), int(ch / _UI_SCALE))
        ox, oy = (cw - W) // 2, 0
        self._frame = (ox, oy, W, H, cw, ch)
        c.delete('all')
        self._imgs = []
        self._btn_photos = {}

        def keep(img):
            self._imgs.append(img)
            return img

        bg = keep(aurora_background(cw, ch, corner_r=_px(CORNER_PX) if FRAMELESS else 0))
        c.create_image(0, 0, image=bg, anchor='nw')

        mark = keep(brand_mark_image(_px(56)))
        c.create_image(ox + _px(16), oy + _px(12), image=mark, anchor='nw')
        devs_n = len(getattr(self, '_devices', []) or [])
        sub = '电脑端 · 一起帮版' if not devs_n else '电脑端 · 一起帮版 · %d 台在线' % devs_n
        head = keep(header_overlay(W, '帮帮豆包', sub))
        c.create_image(ox, oy + _px(2), image=head, anchor='nw')
        # 状态按钮：WiFi 信号 + 云朵，各自反映一条链路；点它才弹二维码浮层
        wifi, cloud, label = self._link_states()
        pw, ph = self._pill_size()
        pill = keep(status_pill_image(pw, ph, wifi, cloud, label,
                                      expanded=self.qr_overlay))
        self._pill_photo = pill
        pill_gap = _px(52) if FRAMELESS else _px(20)   # 无边框时给收起按钮让位
        self._pill_item = c.create_image(ox + W - pw - pill_gap, oy + _px(18),
                                         image=pill, anchor='nw')
        c.tag_bind(self._pill_item, '<Button-1>', lambda e: self.toggle_qr_overlay())
        c.tag_bind(self._pill_item, '<Enter>', lambda e: c.config(cursor='hand2'))
        c.tag_bind(self._pill_item, '<Leave>', lambda e: c.config(cursor=''))

        if FRAMELESS:
            # 自绘「收起」按钮（原来的系统 ✕ 随标题栏一起去掉了）
            bs = _px(28)
            self._close_photo = keep(chrome_btn_image(bs))
            self._close_photo_hi = keep(chrome_btn_image(bs, hover=True))
            self._close_item = c.create_image(ox + W - bs - _px(12), oy + _px(19),
                                              image=self._close_photo, anchor='nw')
            c.tag_bind(self._close_item, '<Button-1>', lambda e: self.minimize_to_tray())
            c.tag_bind(self._close_item, '<Enter>',
                       lambda e: (c.itemconfig(self._close_item, image=self._close_photo_hi),
                                  c.config(cursor='hand2')))
            c.tag_bind(self._close_item, '<Leave>',
                       lambda e: (c.itemconfig(self._close_item, image=self._close_photo),
                                  c.config(cursor='')))

        # v4.2：按钮组贴底（主 58 + 16 + 56 + 12 + 56 = 198，底部留 36），
        # 设备网格吃掉头部与按钮之间全部剩余空间，窗口里不再出现空带。
        btn_y = int(round(ch - _px(36 + 198)))

        # v4.1：去掉「在线设备」标题条（台数已并进副标题），整块空间还给设备网格
        self._draw_device_grid(c, ox, oy, keep,
                               area_top=oy + _px(100), area_bot=btn_y - _px(10))

        main_label = '■  一键停止服务' if not self._service_paused else '一键开启服务'
        self._add_button(ox + _px(16), oy + btn_y, _px(438), _px(58),
                         main_label, self.toggle_services,
                         'navy' if not self._service_paused else 'green')
        gy = btn_y + _px(74)
        auto_on = is_autostart_enabled()
        # 一起帮版：去掉「复制配对信息」「显示配对说明」，剩下 4 个重排为 2×2
        # （配对只靠右上角状态按钮展开的二维码）
        items = [
            ('打开服务状态页', self.open_status, 'glass'),
            ('打开互传文件夹', self.open_transfer, 'glass'),
            ('设置接收文件夹', self.set_transfer_dir, 'glass'),
            ('开机自启：已开' if auto_on else '开机自启：关闭',
             self.toggle_autostart_redraw, 'glass'),
        ]
        for i, (label, cmd, style) in enumerate(items):
            col, row = i % 2, i // 2
            x = ox + _px(16) + col * _px(225)
            y = oy + gy + row * _px(68)
            self._add_button(x, y, _px(213), _px(56), label, cmd, style)

        # 整屏重绘（缩放/设备变化/一键开关）时按当前开关把浮层补回上层；
        # 但连接状态变化走 _refresh_status → 只换状态按钮那张图，不触发这里。
        if getattr(self, 'qr_overlay', False):
            self._draw_qr_overlay()

    # ---------- 一起帮版：双链路状态 / 二维码浮层 ----------
    def _pill_size(self):
        return (_px(152), _px(26))

    def _link_states(self):
        """返回 (WiFi 状态, 云状态, 总文字)。

        WiFi  = 局域网直连：有手机 via=lan 正在用 → active；
                本机服务在跑 → ready（链路就绪待连）；服务挂 → bad。
                不掺防火墙配置（那是"放行设置"，不是"连接状态"），
                避免启动瞬间 netsh 探测抖动把图标误报成橙色。
        云    = 云主机链路：agent 在线 → active/ready；掉线 → bad。
        两态都取设备心跳里的 via 字段（APP 上报当前链路）+ 本机探测结果。
        """
        st = getattr(self, '_st', {})
        local, pub = st.get('local'), st.get('pub')
        devs = getattr(self, '_devices', []) or []
        via = [str(d.get('via') or '').lower() for d in devs]
        has_lan = any(v in ('lan', 'wifi', 'local') for v in via)
        has_wan = any(v in ('wan', 'relay', 'cloud') for v in via)
        if getattr(self, '_service_paused', False):
            return ('off', 'off', '已停止')
        # WiFi 直连：只看服务在不在 + 有没有手机真的走 LAN
        if local is False:
            wifi = 'bad'
        elif local is True:
            wifi = 'active' if has_lan else 'ready'
        else:
            wifi = 'off'
        # 云主机
        if pub is True:
            cloud = 'active' if has_wan else 'ready'
        elif pub is False:
            cloud = 'bad'
        else:
            cloud = 'off'
        if wifi in ('active', 'ready') and cloud in ('active', 'ready'):
            label = '已连接'
        elif wifi in ('bad', 'off') and cloud in ('bad', 'off'):
            label = '离线' if (wifi == 'bad' or cloud == 'bad') else '检测中'
        else:
            label = '部分连接'
        return (wifi, cloud, label)

    def _update_pill_only(self):
        """状态刷新只替换右上角按钮那张图，主界面 items 一个都不动。"""
        c = getattr(self, 'canvas', None)
        if c is None or not hasattr(self, '_pill_item'):
            return
        wifi, cloud, label = self._link_states()
        pw, ph = self._pill_size()
        img = status_pill_image(pw, ph, wifi, cloud, label,
                                expanded=getattr(self, 'qr_overlay', False))
        self._imgs.append(img)
        self._pill_photo = img
        try:
            c.itemconfig(self._pill_item, image=img)
        except Exception:
            pass

    def toggle_qr_overlay(self):
        """二维码浮层的唯一开关：只有点右上角状态按钮（或托盘菜单）才切换。

        显示时只往 Canvas 上层追加 items，隐藏时只删这一层；
        主界面背景从头到尾不重排、不替换、不消失。
        """
        self.qr_overlay = not getattr(self, 'qr_overlay', False)
        if self.qr_overlay:
            self._draw_qr_overlay()
        else:
            try:
                self.canvas.delete('qr_overlay')
            except Exception:
                pass
            # 浮层打开期间攒下的设备变化，关掉后一次性重画
            if getattr(self, '_dev_dirty', False):
                self._dev_dirty = False
                self._draw_canvas()
                return
        self._update_pill_only()

    def toggle_collapse(self):
        """兼容托盘菜单旧调用名，语义已改为「开关二维码浮层」。"""
        self.toggle_qr_overlay()

    def _draw_qr_overlay(self):
        """把二维码浮层画在主界面上层（独立 tag，点击任意处收起）。"""
        c = getattr(self, 'canvas', None)
        f = getattr(self, '_frame', None)
        if c is None or not f:
            return
        ox, oy, W, H, cw, ch = f
        try:
            c.delete('qr_overlay')
        except Exception:
            pass
        mask = overlay_mask(cw, ch, corner_r=_px(CORNER_PX) if FRAMELESS else 0)
        card_w, card_h = _px(330), _px(400)
        card = qr_overlay_card(
            card_w, card_h, self._qr_src, '扫码配对',
            ['用「帮帮豆包」APP 扫码配对', '连上后自动出现在设备列表里'],
            '点任意处或右上角图标收起')
        self._overlay_imgs = [mask, card]     # 覆盖旧引用，避免反复开关堆积
        c.create_image(0, 0, image=mask, anchor='nw', tags=('qr_overlay',))
        c.create_image(ox + (W - card_w) // 2, oy + (H - card_h) // 2,
                       image=card, anchor='nw', tags=('qr_overlay',))
        c.tag_bind('qr_overlay', '<Button-1>', lambda e: self.toggle_qr_overlay())
        c.tag_bind('qr_overlay', '<Enter>', lambda e: c.config(cursor='hand2'))
        c.tag_bind('qr_overlay', '<Leave>', lambda e: c.config(cursor=''))
        c.tag_raise('qr_overlay')

    def _draw_device_grid(self, c, ox, oy, keep, area_top=None, area_bot=None):
        """在线设备网格：按数量自适应列数与图标大小，整体水平/垂直居中。"""
        self._device_hits = []
        devs = [dict(d) for d in (getattr(self, '_devices', []) or [])][:7]
        chips = [{'id': d.get('id'), 'name': d.get('name') or '未命名', 'is_pc': False}
                 for d in devs]
        chips.append({'id': 'pc', 'name': '这台电脑', 'is_pc': True})
        chips = chips[:8]
        n = len(chips)
        # 设备少 → 少列大图标；设备多 → 多列小图标（图标内部按比例绘制）
        if n <= 1:
            cols, k = 1, 2.05
        elif n <= 2:
            cols, k = 2, 1.60
        elif n <= 4:
            cols, k = 2, 1.40
        elif n <= 6:
            cols, k = 3, 1.12
        else:
            cols, k = 4, 0.96
        # v4.1 瘦身：卡片改竖长比例（96×84），比原来的 100×68 更窄更挺，
        # 内部留白同步收紧，同样的面积能放下更大的图标与名字。
        w, h = int(_px(96) * k), int(_px(84) * k)
        gx, gy = _px(14), _px(12)
        rows = (n + cols - 1) // cols
        total_w = cols * w + (cols - 1) * gx
        total_h = rows * h + (rows - 1) * gy
        # 可用区域：副标题下方到按钮区上方，网格 + 提示整体垂直居中
        if area_top is None:
            area_top = oy + _px(104)
        if area_bot is None:
            area_bot = oy + _px(492)
        hint_h = _px(46) if n <= 4 else 0
        y0 = area_top + max(0, (area_bot - area_top - total_h - hint_h) // 2)
        x0 = ox + (_px(470) - total_w) // 2
        for i, d in enumerate(chips):
            col, row = i % cols, i // cols
            x = x0 + col * (w + gx)
            y = y0 + row * (h + gy)
            img = keep(device_chip_image(w, h, d['name'], is_pc=d['is_pc']))
            item = c.create_image(x, y, image=img, anchor='nw')
            c.tag_bind(item, '<Button-1>', lambda e, dd=d: self._on_device_click(dd))
            c.tag_bind(item, '<Enter>', lambda e: c.config(cursor='hand2'))
            c.tag_bind(item, '<Leave>', lambda e: c.config(cursor=''))
            self._device_hits.append((x, y, x + w, y + h, d['id'], d['name']))
        if n <= 4:
            hint = ('暂无手机连接 · 点右上角图标扫码'
                    if not devs else
                    '拖文件到图标即可发送 · 点图标可多选')
            hw, hh = _px(410), _px(24)
            himg = keep(hint_bar_image(hw, hh, hint))
            c.create_image(ox + (_px(470) - hw) // 2, y0 + total_h + _px(12),
                           image=himg, anchor='nw')

    def _device_tick(self):
        """后台拉在线设备；只在列表签名变化时重绘，避免闪屏。"""
        def work():
            try:
                devs = device_list_fetch()
            except Exception:
                devs = []
            try:
                self.root.after(0, lambda: self._apply_devices(devs))
            except Exception:
                pass
        try:
            threading.Thread(target=work, daemon=True).start()
        except Exception:
            pass
        try:
            self.root.after(DEV_REFRESH_MS, self._device_tick)
        except Exception:
            pass

    def _apply_devices(self, devs):
        sig = tuple((d.get('id'), d.get('name'), d.get('via')) for d in devs)
        if sig == getattr(self, '_dev_sig', None):
            return
        self._dev_sig = sig
        self._devices = devs
        if getattr(self, 'hidden', False):
            return
        if getattr(self, 'qr_overlay', False):
            # 浮层打开时背景主界面保持不变，只记脏标记，关掉后再补画
            self._dev_dirty = True
            self._update_pill_only()   # 链路可能变了，只更新状态图标
            return
        self._draw_canvas()

    def _hit_device(self, pt):
        """把拖放落点（窗口客户区坐标）映射到某个设备图标。"""
        if not pt:
            return None
        try:
            x, y = int(pt[0]), int(pt[1])
            for (x1, y1, x2, y2, did, name) in getattr(self, '_device_hits', []):
                if x1 <= x <= x2 and y1 <= y <= y2:
                    return {'id': did, 'name': name}
        except Exception:
            pass
        return None

    def _on_device_click(self, d):
        """点击设备图标 → 多选文件对话框（拖放的兜底路径）。"""
        from tkinter import filedialog
        try:
            paths = filedialog.askopenfilenames(
                title='选择要发给「%s」的文件（可多选）' % d['name'])
        except Exception:
            return
        if not paths:
            return
        prepared = [(p, os.path.basename(p), False) for p in paths]
        threading.Thread(target=self._send_prepared_to_device,
                         args=(prepared, d), daemon=True).start()

    def _prepare_drop_files(self, paths):
        """把拖入的目录打成临时 zip，统一成 [(本地路径, 显示名, 是否临时)]。"""
        import tempfile
        import zipfile
        out = []
        for src in paths:
            if not os.path.exists(src):
                continue
            name = os.path.basename(src.rstrip('/\\'))
            if os.path.isdir(src):
                try:
                    fd, tmp = tempfile.mkstemp(suffix='.zip', prefix='bbd_')
                    os.close(fd)
                    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as zf:
                        for dp, _dns, fns in os.walk(src):
                            for fn in fns:
                                fp = os.path.join(dp, fn)
                                zf.write(fp, os.path.relpath(fp, os.path.dirname(src)))
                    out.append((tmp, name + '.zip', True))
                except Exception:
                    pass
            else:
                out.append((src, name, False))
        return out

    def _send_prepared_to_device(self, prepared, target):
        ok, fail = 0, []
        for p, name, is_temp in prepared:
            good, err = device_send_file(p, target['id'], name)
            if good:
                ok += 1
            else:
                fail.append(name + ':' + str(err)[:40])
            if is_temp:
                try:
                    os.unlink(p)
                except Exception:
                    pass
        msg = '已发给 %s：%d 个文件 → 手机 Download/helpdoubao' % (target['name'], ok)
        if fail:
            msg += '（%d 个失败：%s）' % (len(fail), fail[0])
        self._notify_msg = msg
        self._need_refresh = True

    def _bind_zoom(self):
        self.root.bind('<Configure>', self._on_configure)

    def _lan_line(self):
        """局域网那行文字：缓存 30 秒。netsh 一次约 200ms，不能每次重绘都跑。"""
        now = time.time()
        if getattr(self, '_lan_cache', None) and now - getattr(self, '_lan_at', 0) < 30:
            return self._lan_cache
        val = lan_status()
        self._lan_cache = val
        self._lan_at = now
        return val

    def _lan_args(self):
        lt, lc = self._lan_line()
        return (lt, lc)

    def fix_firewall(self):
        """放行 8787（提权）。只在专用网络 + 本子网，不对外网开放。"""
        if fw_rule_exists() is True:
            messagebox.showinfo('帮帮豆包', '防火墙已放行。\n手机和电脑连同一个 WiFi 时，会自动走局域网直连。')
            return
        if add_fw_rule():
            self._lan_cache = None
            self.root.after(3000, self._reclip_card)
            messagebox.showinfo('帮帮豆包',
                '已提交放行请求，请在系统弹窗里点「是」。\n\n'
                '放行后手机连同一个 WiFi 会自动直连（更快、不耗流量），\n'
                '离开 WiFi 会自动切回云主机，不用手动改地址。')
        else:
            messagebox.showwarning('帮帮豆包',
                '放行失败（可能取消了 UAC 授权）。\n\n'
                '可以手动以管理员身份运行这行命令：\n'
                'netsh advfirewall firewall add rule name="%s" dir=in '
                'action=allow protocol=TCP localport=8787 profile=private' % FW_RULE)

    def _on_card_click(self, event):
        """标题条不再是可点热区：二维码只由右上角状态按钮开关。

        旧版「手动填地址 / 展开卡片」热区已移除，避免误触弹出浮层。
        """
        return

    def _on_card_motion(self, event):
        """标题条不做 hover 热区。"""
        try:
            self.canvas.config(cursor='')
        except Exception:
            pass

    def _reclip_card(self):
        """状态刷新时整屏重画：设备页 / 二维码页都由 _draw_canvas 统一绘制。"""
        self._draw_canvas()

    def _watch_size(self):
        """尺寸看门狗：Canvas 实际尺寸与上一帧绘制尺寸不一致就补画。

        有些情况下（首次映射、从保存的 geometry 恢复、系统缩放切换）Tk 会漏发
        Configure，表现为内容只画在左上角、旁边留一大片空白且永不恢复。
        这里每秒兜一次，保证画面始终保持满铺。
        """
        try:
            c = self.canvas
            if (c.winfo_width(), c.winfo_height()) != getattr(self, '_drawn_for', None):
                self._draw_canvas()
        except Exception:
            pass
        finally:
            try:
                self.root.after(1000, self._watch_size)
            except Exception:
                pass

    def _on_configure(self, event):
        """窗口尺寸变化 -> 防抖重绘；重绘绝不写 geometry，杜绝窗口瞬移。"""
        if event.widget is not self.root or getattr(self, '_in_zoom', False):
            return
        job = getattr(self, '_zoom_job', None)
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._zoom_job = self.root.after(90, self._do_zoom)
        self._schedule_size_save()

    def _schedule_size_save(self):
        """拖拽缩放停下来 900ms 后把尺寸记到配置里（防抖，避免频繁写盘）。"""
        job = getattr(self, '_size_job', None)
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._size_job = self.root.after(900, self._do_size_save)

    def _do_size_save(self):
        self._size_job = None
        if getattr(self, 'hidden', False):
            return          # 缩在托盘里时 winfo 拿到的是假尺寸，不能存
        try:
            w, h = self.root.winfo_width(), self.root.winfo_height()
        except Exception:
            return
        save_window_size(w, h)

    def _do_zoom(self):
        self._zoom_job = None
        self._in_zoom = True
        try:
            self._draw_canvas()
            if not FRAMELESS:
                _round_window(self.root)     # 尺寸变了圆角区域要跟着重裁
        finally:
            self._in_zoom = False

    def _apply_zoom(self):
        self._do_zoom()

    def _add_button(self, x, y, w, h, label, cmd, style):
        """画一个胶囊按钮并绑定点击/hover；每个事件只绑一次，避免覆盖。"""
        c = self.canvas
        normal = pill_image(w, h, label, style, False)
        hover = pill_image(w, h, label, style, True)
        self._imgs.append(normal)
        self._imgs.append(hover)
        item = c.create_image(x, y, image=normal, anchor='nw')
        self._btn_photos[item] = (normal, hover)
        c.tag_bind(item, '<Button-1>', lambda e, fn=cmd: fn())
        c.tag_bind(item, '<Enter>', lambda e, it=item: self._btn_hover(it, True))
        c.tag_bind(item, '<Leave>', lambda e, it=item: self._btn_hover(it, False))

    def _btn_hover(self, item, on):
        pair = self._btn_photos.get(item)
        if pair:
            self.canvas.itemconfig(item, image=pair[1] if on else pair[0])

    def _refresh_status(self):
        """状态探测回来后只更新右上角按钮的双图标。

        以前这里会把主界面卡片整张换成「连接手机」说明卡，
        表现为「每次连接变化都会弹出一块东西 / 显示紊乱」，现已彻底移除：
        主界面、设备页、浮层都不因状态刷新而重绘。
        """
        self._update_pill_only()

    def _probe(self):
        """后台线程探测本地+公网状态，避免卡界面。"""
        if getattr(self, '_probing', False):
            return
        self._probing = True
        def work():
            try:
                self._st['local'] = local_status()
                self._st['pub'] = public_status()
            finally:
                self._probing = False
                self._need_refresh = True
        threading.Thread(target=work, daemon=True).start()

    def _loop_status(self):
        # 自愈：本地服务挂了要拉起；云代理掉了也要拉起（云主机版一键守护）
        # 注意：这里任何异常都不能打断重排，否则守护循环会永久停摆
        try:
            if not getattr(self, '_service_paused', False):
                need = (not local_status(1.0)) if LAN_ONLY else (
                    not local_status(1.0) or not _agent_pids())
                if need:
                    threading.Thread(target=self._ensure_all, daemon=True).start()
            self._refresh_pair()
            self._probe()
        except Exception:
            pass
        finally:
            try:
                self.root.after(20000, self._loop_status)
            except Exception:
                pass

    def _refresh_pair(self):
        """局域网版的地址取决于本机 IP：换了网络（WiFi/网线）就要重算二维码，
        否则手机扫到的还是旧地址。公网版地址固定，直接跳过。"""
        if not LAN_ONLY:
            return
        try:
            new = pair_string()
            if new == getattr(self, '_pair', None):
                return
            qr = qrcode.QRCode(version=None, box_size=6, border=2,
                               error_correction=qrcode.constants.ERROR_CORRECT_M)
            qr.add_data(new)
            qr.make(fit=True)
            self._qr_src = qr.make_image(fill_color='#1f2329', back_color='white').convert('RGB')
            self._pair = new
            self._draw_canvas()
        except Exception:
            pass

    def copy_pair(self):
        self.root.clipboard_clear()
        pair = pair_string()
        self.root.clipboard_append(pair)
        messagebox.showinfo('已复制', '配对信息已复制，可在 APP 里粘贴配置。\n\n' + pair)

    def copy_download(self):
        # 云主机版：云端只暴露 /apk（带 token 转发到本机取安装包），/getapp 已不适用
        url = api_url('/apk?token=' + TOKEN)
        self.root.clipboard_clear()
        self.root.clipboard_append(url)
        messagebox.showinfo('已复制下载地址',
                            '用手机浏览器打开下面的地址即可下载安装 APK：\n\n' + url)

    def open_status(self):
        import webbrowser
        # format=html 让本机服务直接返回一张看得懂的状态面板，而不是一屏 JSON
        webbrowser.open(api_url('/api/status?token=' + TOKEN + '&format=html'))

    def toggle_qr(self):
        """显示/隐藏配对二维码（重绘 Canvas）。"""
        self.qr_visible = not self.qr_visible
        self._draw_canvas()

    def set_transfer_dir(self):
        """在软件里指定接收文件夹（两版共用配置），保存后重启服务使新目录生效。"""
        from tkinter import filedialog
        cur = get_transfer_dir()
        initial = cur if os.path.isdir(cur) else None
        d = filedialog.askdirectory(title='选择接收文件夹（手机传来的文件存这里）', initialdir=initial)
        if not d:
            return
        d = os.path.abspath(d)
        s = load_settings()
        s['transfer_dir'] = d
        if not save_settings(s):
            messagebox.showerror('保存失败', '无法写入配置：' + CONFIG_FILE)
            return
        try:
            os.makedirs(get_auto_dir(), exist_ok=True)
        except Exception:
            pass
        threading.Thread(target=self._restart_node_only, daemon=True).start()
        messagebox.showinfo('已设置',
                            '接收文件夹已设为：\n%s\n\n手机上传、电脑拖放的文件都会存到这里。\n正在重启服务使设置生效…' % d)

    def _restart_node_only(self):
        """只重启 8787 上的 node，让新的 BRIDGE_TRANSFER_DIR 生效（不动云代理）。"""
        try:
            out = subprocess.check_output(['netstat', '-ano', '-p', 'TCP'],
                                          creationflags=CREATE_NO_WINDOW, timeout=10)
            pids = set()
            for line in out.decode('latin1').splitlines():
                if ':8787' in line and 'LISTENING' in line:
                    parts = line.split()
                    if parts:
                        pids.add(parts[-1])
            for pid in pids:
                subprocess.run(['taskkill', '/F', '/PID', pid],
                               creationflags=CREATE_NO_WINDOW, timeout=10)
        except Exception:
            pass
        time.sleep(1.2)
        try:
            ensure_node()
        except Exception:
            pass
        self._need_refresh = True
        self._notify_msg = '接收文件夹设置已生效'

    def open_transfer(self):
        """打开传输目录：把文件放进去，手机 APP「互传」页即可下载。"""
        import subprocess as sp
        folder = get_transfer_dir()
        try:
            os.makedirs(folder, exist_ok=True)
        except Exception:
            pass
        try:
            sp.Popen(['explorer', folder], creationflags=CREATE_NO_WINDOW)
        except Exception:
            self.tray.notify('帮帮豆包', '打开失败，请手动打开：' + folder)

    def on_files_dropped(self, paths, drop_pt=None):
        """一起帮版：落在设备图标上=定向发给他；落在空白处=原来的广播行为。"""
        target = self._hit_device(drop_pt) if drop_pt else None
        prepared = self._prepare_drop_files(paths)
        if not prepared:
            return
        if target:
            threading.Thread(target=self._send_prepared_to_device,
                             args=(prepared, target), daemon=True).start()
            return
        import shutil
        import time as _t
        ok = 0
        fail = []
        try:
            auto = get_auto_dir()
            os.makedirs(auto, exist_ok=True)
        except Exception as e:
            self._notify_msg = '建传输目录失败：' + str(e)
            return
        for p, name, is_temp in prepared:
            try:
                dest = os.path.join(auto, name)
                if os.path.exists(dest):
                    stem, ext = os.path.splitext(name)
                    dest = os.path.join(auto, stem + '_' + str(int(_t.time())) + ext)
                if is_temp:
                    shutil.move(p, dest)
                else:
                    shutil.copy2(p, dest)
                ok += 1
            except Exception as e:
                fail.append(name + ':' + str(e))
            finally:
                if is_temp and os.path.exists(p):
                    try:
                        os.unlink(p)
                    except Exception:
                        pass
        msg = '已加入 %d 个文件，手机自动收到 → Download/helpdoubao' % ok
        if fail:
            msg += '（%d 个失败：%s）' % (len(fail), fail[0][:40])
        self._notify_msg = msg
        self._need_refresh = True

    def restart_service(self):
        if messagebox.askyesno('重启服务', '重启桥接服务？会短暂中断连接。'):
            def work():
                # 只杀占用 8787 端口的那一个进程（绝不误杀其它 node）
                try:
                    out = subprocess.check_output(['netstat', '-ano', '-p', 'TCP'],
                                                  creationflags=CREATE_NO_WINDOW, timeout=10)
                    pids = set()
                    for line in out.decode('latin1').splitlines():
                        if ':8787' in line and 'LISTENING' in line:
                            parts = line.split()
                            if parts:
                                pids.add(parts[-1])
                    for pid in pids:
                        subprocess.run(['taskkill', '/F', '/PID', pid],
                                       creationflags=CREATE_NO_WINDOW, timeout=10)
                except Exception:
                    pass
                time.sleep(1.5)
                self._ensure_all()
                self._need_refresh = True
                self._notify_msg = '服务已重启'
            threading.Thread(target=work, daemon=True).start()
            self.tray.notify('帮帮豆包', '正在重启服务…')

    def minimize_to_tray(self):
        # 关掉窗口前先把当前大小记下来，下次打开还是这个尺寸
        try:
            save_window_size(self.root.winfo_width(), self.root.winfo_height())
        except Exception:
            pass
        self.root.withdraw()
        self.hidden = True
        self.tray.notify('帮帮豆包', '已缩到托盘，双击图标可恢复')

    def restore(self):
        if self.hidden:
            self.root.deiconify()
            self.root.lift()
            self.hidden = False

    def toggle_autostart(self):
        """一键切换开机自启（绑定程序启动）。"""
        want = not is_autostart_enabled()
        now = set_autostart(want)
        if now == want:
            self.tray.notify('帮帮豆包（一起帮版）',
                             '已开启：下次开机自动启动' if now else '已关闭开机自启')
            return now == want
        else:
            messagebox.showwarning('设置失败', '开机自启设置未生效，可能被安全软件拦截。')
            return False

    def toggle_autostart_redraw(self):
        """主界面开关：切换自启后立刻重绘，刷新按钮文案。"""
        ok = self.toggle_autostart()
        if ok:
            self._draw_canvas()

    def show_tray_menu(self):
        auto = is_autostart_enabled()
        paused = getattr(self, '_service_paused', False)
        sel = self.tray.popup_menu([
            (1, '显示主窗口'),
            (3, ('一键开启服务' if paused else '■ 一键停止服务')),
            (2, '复制配对信息'),
            (5, '打开互传文件夹'),
            (6, '设置接收文件夹'),
            (7, ('✓ 开机自启（已开启）' if auto else '开机自启（点此开启）')),
            (8, '放行局域网端口（防火墙）'),
            (9, ('显示配对二维码' if not getattr(self, 'qr_overlay', False)
                 else '收起二维码（显示设备）')),
            (4, '退出'),
        ])
        if sel == 1:
            self.root.after(0, self.restore)
        elif sel == 2:
            self.root.after(0, self.copy_pair)
        elif sel == 5:
            self.root.after(0, self.open_transfer)
        elif sel == 6:
            self.root.after(0, self.set_transfer_dir)
        elif sel == 7:
            self.root.after(0, self.toggle_autostart)
        elif sel == 3:
            self.root.after(0, self.toggle_services)
        elif sel == 8:
            self.root.after(0, self.fix_firewall)
        elif sel == 9:
            self.root.after(0, self.toggle_collapse)
        elif sel == 4:
            self.root.after(0, self.quit)

    def quit(self):
        # 关闭所有通道：node 桥接服务 + 本机云代理，避免残留占端口
        try:
            save_window_size(self.root.winfo_width(), self.root.winfo_height())
        except Exception:
            pass
        try:
            shutdown_all()
        except Exception:
            pass
        try:
            self.tray.remove()
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


# ---------- 开机自启（注册表 Run 键，绑定程序启动）----------
AUTOSTART_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
AUTOSTART_NAME = 'BangBangDoubao'


def _autostart_cmd():
    """返回写入注册表的启动命令：带 --tray-only 只驻留托盘。

    源码运行时是 pythonw + 本脚本；打包成 exe 后必须直接写 exe 自己——
    冻结环境里 __file__ 指向临时解包目录，写进去下次开机必然找不到。
    """
    if _FROZEN:
        return '"%s" --tray-only' % os.path.abspath(sys.executable)
    pyw = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
    if not os.path.exists(pyw):
        pyw = sys.executable
    return '"%s" "%s" --tray-only' % (pyw, os.path.abspath(__file__))


def is_autostart_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY) as k:
            v, _ = winreg.QueryValueEx(k, AUTOSTART_NAME)
            return bool(v)
    except Exception:
        return False


def set_autostart(enable):
    """开启/关闭开机自启。返回设置后的状态。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            if enable:
                winreg.SetValueEx(k, AUTOSTART_NAME, 0, winreg.REG_SZ, _autostart_cmd())
            else:
                try:
                    winreg.DeleteValue(k, AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
    except Exception:
        pass
    return is_autostart_enabled()


def acquire_single_instance():
    """开机自启 + 手动双击可能同时触发，用命名互斥保证只有一个托盘程序。"""
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, w.BOOL, w.LPCWSTR]
    k32.CreateMutexW.restype = w.HANDLE
    m = k32.CreateMutexW(None, False, 'Local\\BangBangDoubaoTray')
    if not m or k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return False
    return True   # 句柄留在全局变量里，防止被 GC 释放


import atexit
atexit.register(shutdown_all)

if __name__ == '__main__':
    if not acquire_single_instance():
        sys.exit(0)
    app = App()
    app.run()
