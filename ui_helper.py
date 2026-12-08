# -*- coding: utf-8 -*-
"""
豆包桥接 UI 辅助脚本（Windows，仅用标准库 ctypes）
--------------------------------------------------
子命令：
  find                       列出匹配标题关键词的可见窗口及矩形（只读）
  screenshot --key K --out P 截取目标窗口到 P（只读，不输入）
  type --key K --text T [--confirmed] [--enter]
                             把文字输入目标窗口输入框。
                             不带 --confirmed 时仅 dry-run（打印将要做什么，
                             绝不实际发送按键），带 --confirmed 才真正执行。

安全约定：
  - 所有窗口操作前都重新获取窗口矩形（DPI 感知）
  - 输入框位置用相对窗口左上角的比例/偏移，可环境变量覆盖
  - 本脚本默认不按回车；只有 --enter 才发送
"""
import sys
import os
import time
import ctypes
from ctypes import wintypes as w

# 强制 stdout/stderr 用 UTF-8，避免在 GBK 环境下输出中文窗口标题时抛异常退出
try:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass


# 兜底诊断：任何未捕获异常都写入固定日志，便于排查服务进程下的诡异失败
def _excepthook(tp, val, tb):
    try:
        import traceback
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '_ui_error.log'), 'a',
                  encoding='utf-8') as f:
            f.write('\n=== %s ===\n' % time.strftime('%Y-%m-%d %H:%M:%S'))
            traceback.print_exception(tp, val, tb, file=f)
    except Exception:
        pass
    sys.__excepthook__(tp, val, tb)


sys.excepthook = _excepthook

# 启动即记录（诊断服务进程下 python 是否真的被拉起、参数是什么）
try:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '_ui_start.log'), 'a',
              encoding='utf-8') as f:
        f.write('%s pid=%d argv=%r\n' % (time.strftime('%H:%M:%S'), os.getpid(), sys.argv[1:]))
except Exception:
    pass

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAwareness(1)
    except Exception:
        pass

u = ctypes.windll.user32
gdi = ctypes.windll.gdi32

# ---- 关键：声明 64 位句柄返回值 ----
# 不声明的话 ctypes 默认按 int(32 位) 返回，HDC/HBITMAP 句柄值一旦超过 2^31
# 就会被截断成野指针，PrintWindow/GetDIBits 会偶发 0xC0000005 访问违例
# （表现为“截几次就崩”）。必须在调用前显式设置 restype/argtypes。
u.GetWindowDC.argtypes = [w.HWND]
u.GetWindowDC.restype = w.HDC
u.ReleaseDC.argtypes = [w.HWND, w.HDC]
u.ReleaseDC.restype = ctypes.c_int
u.PrintWindow.argtypes = [w.HWND, w.HDC, w.UINT]
u.PrintWindow.restype = w.BOOL

gdi.CreateCompatibleDC.argtypes = [w.HDC]
gdi.CreateCompatibleDC.restype = w.HDC
gdi.CreateCompatibleBitmap.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int]
gdi.CreateCompatibleBitmap.restype = w.HBITMAP
gdi.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
gdi.SelectObject.restype = w.HGDIOBJ
gdi.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT,
                          ctypes.c_void_p, ctypes.c_void_p, w.UINT]
gdi.GetDIBits.restype = ctypes.c_int
gdi.DeleteObject.argtypes = [w.HGDIOBJ]
gdi.DeleteObject.restype = w.BOOL
gdi.DeleteDC.argtypes = [w.HDC]
gdi.DeleteDC.restype = w.BOOL

# ---- Win32 结构 ----
class RECT(ctypes.Structure):
    _fields_ = [('left', w.LONG), ('top', w.LONG),
                ('right', w.LONG), ('bottom', w.LONG)]

WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, w.HWND, w.LPARAM)


def find_windows(keyword):
    out = []

    def cb(hwnd, lparam):
        # 不按 IsWindowVisible 过滤：豆包最小化时仍是可截图的合法目标，
        # 但 IsWindowVisible 会返回 False；改为只按标题和尺寸判断。
        n = u.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        if keyword and keyword not in title:
            return True
        # 排除托盘小程序等含"豆包"字样的非客户端窗口：豆包客户端类名是 Chrome_WidgetWin_1
        cbuf = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, cbuf, 256)
        if cbuf.value and cbuf.value != 'Chrome_WidgetWin_1':
            return True
        r = RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        width, height = r.right - r.left, r.bottom - r.top
        iconic = bool(u.IsIconic(hwnd))
        # 最小化窗口的 rect 是 (-32000,-32000) 之类，尺寸异常；仍记录但标记 iconic
        if not iconic and (width < 200 or height < 150):
            return True
        out.append({
            'hwnd': int(hwnd), 'title': title,
            'left': r.left, 'top': r.top,
            'right': r.right, 'bottom': r.bottom,
            'width': width, 'height': height,
            'iconic': iconic,
        })
        return True

    u.EnumWindows(WNDENUMPROC(cb), 0)
    # 主窗口优先：面积最大的
    out.sort(key=lambda x: x['width'] * x['height'], reverse=True)
    return out


def cmd_find(args):
    key = get_arg(args, '--key', '')
    wins = find_windows(key)
    print('FOUND', len(wins))
    for x in wins:
        print('HWND={hwnd} RECT=({left},{top},{right},{bottom}) '
              'SIZE={width}x{height} TITLE={title}'.format(**x))
    return 0


def restore_window(hwnd):
    """把最小化窗口还原到前台（仅截图时需要，且仅针对目标豆包窗口）。"""
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
        time.sleep(0.6)
    return True


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', w.DWORD), ('biWidth', w.LONG), ('biHeight', w.LONG),
                ('biPlanes', w.WORD), ('biBitCount', w.WORD),
                ('biCompression', w.DWORD), ('biSizeImage', w.DWORD),
                ('biXPelsPerMeter', w.LONG), ('biYPelsPerMeter', w.LONG),
                ('biClrUsed', w.DWORD), ('biClrImportant', w.DWORD)]


def print_window_png(hwnd, out, crop_left=0):
    """用 PrintWindow 直接抓窗口位图并保存 PNG（不需要交互桌面会话）。
    Electron/Chromium 返回的 DIB 是上下颠倒的，这里翻转回正常方向。"""
    from PIL import Image, ImageOps
    g = gdi  # 复用模块级已声明好 restype/argtypes 的 gdi32，避免句柄被截断
    hwnd = w.HWND(hwnd)
    r = RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    W, H = r.right - r.left, r.bottom - r.top
    if W <= 0 or H <= 0:
        raise RuntimeError('bad window rect %dx%d' % (W, H))
    hdc = u.GetWindowDC(hwnd)
    if not hdc:
        raise RuntimeError('GetWindowDC failed')
    mem = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, W, H)
    old = g.SelectObject(mem, bmp)
    try:
        if not u.PrintWindow(hwnd, mem, 2):  # PW_RENDERFULLCONTENT
            raise RuntimeError('PrintWindow returned 0')
        bi = BITMAPINFOHEADER()
        bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        # 显式指定 32bpp BI_RGB，避免依赖 GetDIBits 的默认推断
        bi.biWidth = W
        bi.biHeight = H
        bi.biPlanes = 1
        bi.biBitCount = 32
        bi.biCompression = 0
        if not g.GetDIBits(mem, bmp, 0, H, None, ctypes.byref(bi), 0):
            raise RuntimeError('GetDIBits size query failed')
        if bi.biSizeImage <= 0:
            raise RuntimeError('empty bitmap')
        buf = ctypes.create_string_buffer(bi.biSizeImage)
        if not g.GetDIBits(mem, bmp, 0, H, buf, ctypes.byref(bi), 0):
            raise RuntimeError('GetDIBits read failed')
        # 用 bytes 拷贝构造（不用 frombuffer 引用 ctypes buffer），避免 PIL 持有已失效
        # 的 ctypes 内存导致偶发访问违规崩溃（0xC0000005）
        raw = bytes(buf.raw)
        im = Image.frombytes('RGB', (W, H), raw, 'raw', 'BGRX', 0, 1)
        im = ImageOps.flip(im)  # DIB 自下而上 -> 翻转回来
        if crop_left > 0:
            im = im.crop((crop_left, 0, W, H))
        im.save(out)
        return im.size
    finally:
        g.SelectObject(mem, old)
        g.DeleteObject(bmp)
        g.DeleteDC(mem)
        u.ReleaseDC(hwnd, hdc)


def _write_status(out, code, msg):
    """把结果写侧车文件（out + '.status'），供服务端在不依赖 stdout 的情况下判定。"""
    try:
        with open(out + '.status', 'w', encoding='utf-8') as f:
            f.write('%d\n%s\n' % (code, msg))
    except Exception:
        pass


def cmd_screenshot(args):
    key = get_arg(args, '--key', '')
    out = get_arg(args, '--out', '')
    region = get_arg(args, '--region', 'full')
    if not out:
        print('ERROR missing --out', flush=True)
        return 2
    wins = find_windows(key)
    if not wins:
        _write_status(out, 3, 'no window matched key=%r' % key)
        print('ERROR no window matched key=' + repr(key), flush=True)
        return 3
    win = wins[0]
    hwnd = w.HWND(win['hwnd'])
    # 最小化窗口 PrintWindow 抓不到有效位图（RECT=-32000）。临时还原再截，截完再最小化回去。
    was_iconic = bool(u.IsIconic(hwnd))
    if was_iconic:
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
        # 轮询等待窗口还原完成（rect 不再是 -32000），最多等 3 秒
        for _ in range(30):
            time.sleep(0.1)
            wins2 = [x for x in find_windows(key) if x['hwnd'] == win['hwnd']]
            if wins2 and wins2[0]['right'] > wins2[0]['left'] + 100 \
                    and wins2[0]['bottom'] > wins2[0]['top'] + 100:
                win = wins2[0]
                break
    crop_left = 0
    if region == 'result':
        # 只截对话结果区：裁掉左侧导航栏约 200 逻辑px（按 DPI 比例换算）
        dpi = u.GetDpiForWindow(hwnd) if hasattr(u, 'GetDpiForWindow') else 96
        crop_left = int(200 * (dpi / 96.0))
    try:
        size = print_window_png(win['hwnd'], out, crop_left)
    except Exception as e:
        if was_iconic:
            u.ShowWindow(hwnd, 6)  # SW_MINIMIZE 复原状态
        import traceback
        tb = traceback.format_exc()
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '_ui_error.log'), 'a',
                      encoding='utf-8') as f:
                f.write('\n=== %s shot fail ===\n%s\nwin=%r crop=%d\n' %
                        (time.strftime('%H:%M:%S'), tb, win, crop_left))
        except Exception:
            pass
        _write_status(out, 5, 'print window failed: %s' % e)
        print('ERROR print window failed: ' + str(e), flush=True)
        return 5
    if was_iconic:
        u.ShowWindow(hwnd, 6)  # SW_MINIMIZE，恢复用户原来的最小化状态
    _write_status(out, 0, 'SAVED %dx%d region=%s window=%s' % (size[0], size[1], region, win['title']))
    print('SAVED', out, size, 'window=', win['title'], 'region=', region,
          '(restored-then-recalled)' if was_iconic else '', flush=True)
    return 0


# ---- 键盘输入 ----
INPUT_KEYBOARD = 1
KEYEVENTF_UNICODE = 0x4
KEYEVENTF_KEYUP = 0x2
VK_RETURN = 0x0D


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [('wVk', w.WORD), ('wScan', w.WORD),
                ('dwFlags', w.DWORD), ('time', w.DWORD),
                ('dwExtraInfo', ctypes.c_void_p)]


class INPUTUNION(ctypes.Union):
    _fields_ = [('ki', KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [('type', w.DWORD), ('u', INPUTUNION)]


def send_unicode(text):
    for ch in text:
        code = ord(ch)
        if code > 0xFFFF:
            continue
        for up in (0, 1):
            inp = INPUT()
            inp.type = INPUT_KEYBOARD
            inp.u.ki = KEYBDINPUT(
                0, code,
                KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0), 0, None)
            u.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
            time.sleep(0.004)


def send_return():
    for up in (0, 1):
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.u.ki = KEYBDINPUT(VK_RETURN, 0, KEYEVENTF_KEYUP if up else 0, 0, None)
        u.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def cmd_type(args):
    key = get_arg(args, '--key', '')
    text = get_arg(args, '--text', '')
    confirmed = '--confirmed' in args
    press_enter = '--enter' in args

    # 输入框相对窗口左上角的比例（可用环境变量覆盖）
    xr = float(os.environ.get('INPUT_X_RATIO', '0.30'))
    yr = float(os.environ.get('INPUT_Y_RATIO', '0.53'))

    wins = find_windows(key)
    if not wins:
        print('ERROR no window matched key=' + repr(key))
        return 3
    win = wins[0]

    x = win['left'] + int(win['width'] * xr)
    y = win['top'] + int(win['height'] * yr)

    print('TARGET window=', win['title'])
    print('INPUT_POINT x=%d y=%d (ratio %.2f,%.2f)' % (x, y, xr, yr))
    print('TEXT=', repr(text))
    print('PRESS_ENTER=', press_enter)

    if not confirmed:
        print('DRY_RUN - nothing typed. Add --confirmed to actually type.')
        return 0

    # 真正执行：激活窗口 -> 点击输入框 -> 输入 -> (可选)回车
    u.SetForegroundWindow(win['hwnd'])
    time.sleep(0.6)
    u.SetCursorPos(x, y)
    time.sleep(0.2)
    u.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
    u.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
    time.sleep(0.3)
    send_unicode(text)
    if press_enter:
        time.sleep(0.2)
        send_return()
    print('TYPED OK')
    return 0


def get_arg(args, name, default=''):
    if name in args:
        i = args.index(name)
        if i + 1 < len(args):
            return args[i + 1]
    return default


def main():
    if len(sys.argv) < 2:
        print('usage: ui_helper.py {find|screenshot|type} [options]')
        return 1
    cmd = sys.argv[1]
    args = sys.argv[2:]
    if cmd == 'find':
        return cmd_find(args)
    if cmd == 'screenshot':
        return cmd_screenshot(args)
    if cmd == 'type':
        return cmd_type(args)
    print('unknown command', cmd)
    return 1


if __name__ == '__main__':
    sys.exit(main())
