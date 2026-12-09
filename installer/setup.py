# -*- coding: utf-8 -*-
"""帮帮豆包 · 安装程序

目标：一台全新的 Windows 电脑，双击本 EXE 就能装好一切。
Python（含 Pillow）与 Node 运行时都在安装包里，不需要用户另装任何东西。

命令行（批量部署 / 自测用，全部走同一套安装逻辑）：
    帮帮豆包_安装程序.exe --silent --dir "C:\\帮帮豆包" ^
        --relay https://xxx.app.workbuddy.host --sharecode XXXX --wbpk wbpk_xxx ^
        [--no-shortcut] [--no-launch] [--autostart]

安装布局（exe 放在根目录，托盘按 exe 所在目录找 server.js / cloud-agent）：
    <安装目录>\\帮帮豆包.exe          托盘（PyInstaller 单文件）
    <安装目录>\\server.js             本机桥接服务
    <安装目录>\\ui_helper.py          UIA 读窗口
    <安装目录>\\ui_worker.py          常驻 worker
    <安装目录>\\cloud-agent\\          本机云代理
    <安装目录>\\cloud-relay\\          中转站源码 + relay.config.json
    <安装目录>\\runtime\\python\\      自带 Python 3.12 + Pillow
    <安装目录>\\runtime\\node\\        自带 node.exe
"""
import json
import os
import queue
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
import zipfile

import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox

APP_NAME = '帮帮豆包'
APP_TITLE = '帮帮豆包（一起帮版）· 安装程序'
APP_VER = '4.4'

CREATE_NO_WINDOW = 0x08000000
FROZEN = getattr(sys, 'frozen', False)
BASE = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
PAYLOAD = os.environ.get('BB_PAYLOAD') or os.path.join(BASE, 'payload.zip')
ICON = os.environ.get('BB_ICON') or os.path.join(BASE, 'icon.ico')

DEFAULT_DIR = os.path.join(os.environ.get('LOCALAPPDATA',
                                          os.path.expanduser('~')), 'Programs', APP_NAME)
EXE_NAME = APP_NAME + '.exe'


# ----------------------------------------------------------------- 基础工具
def design_px(root, n):
    try:
        s = root.winfo_fpixels('1i') / 96.0
    except Exception:
        s = 1.0
    return max(1, int(round(n * s)))


def gen_token():
    return secrets.token_urlsafe(24)


def ps_shortcut(lnk, target, workdir, icon):
    """用 WScript.Shell 建快捷方式，不弹黑窗。"""
    script = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');"
        "$s.TargetPath='%s';$s.WorkingDirectory='%s';$s.IconLocation='%s';$s.Save()"
        % (lnk.replace("'", "''"), target.replace("'", "''"),
           workdir.replace("'", "''"), icon.replace("'", "''")))
    subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                    '-Command', script],
                   creationflags=CREATE_NO_WINDOW, capture_output=True, timeout=40)


def set_autostart(exe_path, on=True):
    """自启项名与托盘保持一致（BangBangDoubao），托盘界面才会显示同一个状态。

    取消勾选时只删「指向本安装目录」的那条，别把用户另装的同名程序一并清了。
    """
    import winreg
    key = r'Software\Microsoft\Windows\CurrentVersion\Run'
    name = 'BangBangDoubao'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, '"%s" --tray-only' % exe_path)
        else:
            try:
                cur, _ = winreg.QueryValueEx(k, name)
                if os.path.dirname(exe_path).lower() in str(cur).lower():
                    winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass


def read_existing_cfg(install_dir):
    """升级安装时沿用原有配置和令牌，别让用户重填一遍。"""
    p = os.path.join(install_dir, 'cloud-relay', 'relay.config.json')
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f) or {}
    except Exception:
        return {}


def pids_by_exe(exe):
    """按可执行文件路径精确匹配进程（tasklist 拿不到路径）。"""
    pids = []
    try:
        out = subprocess.run(
            ['powershell', '-NoProfile', '-Command',
             "Get-Process | Where-Object { $_.Path -eq '%s' } | ForEach-Object { $_.Id }"
             % exe.replace("'", "''")],
            capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, timeout=25)
        for line in out.stdout.split():
            if line.strip().isdigit():
                pids.append(int(line.strip()))
    except Exception:
        pass
    return pids


def kill_exe(exe):
    for pid in pids_by_exe(exe):
        subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'],
                       capture_output=True, creationflags=CREATE_NO_WINDOW)


# ----------------------------------------------------------------- 安装主流程
def install(target, cfg, opts, emit):
    """真正干活的地方：GUI 与 --silent 共用。emit(kind, value)。"""
    target = os.path.abspath(target)
    emit('p', 3)
    emit('log', '· 安装目录：%s' % target)
    os.makedirs(target, exist_ok=True)
    if not os.access(target, os.W_OK):
        raise RuntimeError('没有写入权限：%s' % target)

    # 旧版本占着 exe 会写不进去，先结束它
    exe = os.path.join(target, EXE_NAME)
    if os.path.exists(exe) and pids_by_exe(exe):
        emit('log', '· 检测到旧版本在运行，先结束它')
        kill_exe(exe)
        time.sleep(1.2)

    # 展开 payload（自带运行时也在这里面）
    if not os.path.exists(PAYLOAD):
        raise RuntimeError('安装包损坏：缺少 payload.zip')
    with zipfile.ZipFile(PAYLOAD) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        total = max(1, len(infos))
        emit('log', '· 展开 %d 个文件（含自带 Python / Node 运行时）' % total)
        for n, info in enumerate(infos, 1):
            z.extract(info, target)
            if n % 60 == 0 or n == total:
                emit('p', 5 + int(70.0 * n / total))
    emit('log', '· 运行时已就位：runtime\\python、runtime\\node')

    # 写统一配置：三个令牌每台机器各自随机，不随包分发
    emit('p', 78)
    rl = (cfg.get('relayUrl') or '').rstrip('/')
    conf = {
        '_readme': '本文件由安装程序生成。改完要重启托盘才生效。',
        'relayUrl': rl,
        'sharecode': cfg.get('sharecode') or '',
        'userToken': gen_token(),
        'agentToken': gen_token(),
        'localToken': gen_token(),
        'cloud': {'endpoint': rl, 'publishableKey': cfg.get('publishableKey') or ''},
        'jobTimeoutMs': 55000,
    }
    old = read_existing_cfg(target)
    for k in ('userToken', 'agentToken', 'localToken'):
        if old.get(k):
            conf[k] = old[k]
    cfg_dir = os.path.join(target, 'cloud-relay')
    os.makedirs(cfg_dir, exist_ok=True)
    if rl:
        with open(os.path.join(cfg_dir, 'relay.config.json'), 'w', encoding='utf-8') as f:
            json.dump(conf, f, ensure_ascii=False, indent=2)
        emit('log', '· 已写入 cloud-relay\\relay.config.json（三个令牌本机随机生成）')
    else:
        emit('log', '· 没填中转站域名：先按「同一 WiFi 局域网直连」工作')
        emit('log', '  搭好云端后把域名/sharecode/publishableKey 填进 '
                    'cloud-relay\\relay.config.json，重启托盘即可')

    # 启动脚本（给不习惯点快捷方式的场景留一份）
    with open(os.path.join(target, '启动帮帮豆包.vbs'), 'w', encoding='utf-8-sig') as f:
        f.write('Set sh = CreateObject("WScript.Shell")\r\n'
                'sh.CurrentDirectory = "%s"\r\n'
                'sh.Run """%s""", 0, False\r\n' % (target, exe))
    emit('p', 82)

    icon = ICON
    if opts.get('shortcut', True):
        try:
            desk = os.path.join(os.path.expanduser('~'), 'Desktop')
            ps_shortcut(os.path.join(desk, APP_NAME + '.lnk'), exe, target, icon or exe)
            start = os.path.join(os.environ.get('APPDATA', ''), 'Microsoft', 'Windows',
                                 'Start Menu', 'Programs')
            os.makedirs(start, exist_ok=True)
            ps_shortcut(os.path.join(start, APP_NAME + '.lnk'), exe, target, icon or exe)
            emit('log', '· 已在桌面和开始菜单创建快捷方式')
        except Exception as e:
            emit('log', '· 建快捷方式失败（不影响使用）：%s' % e)
    emit('p', 88)

    try:
        set_autostart(exe, bool(opts.get('autostart')))
        emit('log', '· 开机自启：%s' % ('已开启' if opts.get('autostart') else '未开启'))
    except Exception as e:
        emit('log', '· 写开机自启失败：%s' % e)

    emit('p', 94)
    if opts.get('launch', True):
        try:
            subprocess.Popen([exe], cwd=target, creationflags=CREATE_NO_WINDOW)
            emit('log', '· 已启动托盘，稍等几秒会出现在屏幕中间偏上')
        except Exception as e:
            emit('log', '· 启动失败：%s' % e)
    emit('p', 100)

    msg = '装好了，程序在：\n%s\n\n' % target
    if rl:
        msg += ('托盘右上角「连接状态」按钮里可以扫码；\n'
                '手机装 app\\%s 后扫这个码就能连上。' % _apk_name(target))
    else:
        msg += ('这次没填云端配置，程序按「同一 WiFi 直连」工作。\n'
                '要在外面也能连，就让 WorkBuddy 按 cloud-relay 里的说明给你搭一套云端。')
    return msg


def _apk_name(target):
    d = os.path.join(target, 'app')
    try:
        for n in os.listdir(d):
            if n.endswith('.apk'):
                return n
    except Exception:
        pass
    return '帮帮豆包（一起帮版）.apk'


# ----------------------------------------------------------------- GUI
class Setup(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.resizable(False, False)
        self.configure(bg='#0e1117')
        self.q = queue.Queue()
        self.busy = False
        px = design_px
        self._px = px
        W, H = px(self, 760), px(self, 632)
        self.geometry('%dx%d' % (W, H))
        try:
            self.iconbitmap(ICON)
        except Exception:
            pass

        f_base = tkfont.Font(family='Microsoft YaHei UI', size=-px(self, 14))
        f_small = tkfont.Font(family='Microsoft YaHei UI', size=-px(self, 12))
        f_h1 = tkfont.Font(family='Microsoft YaHei UI', size=-px(self, 22), weight='bold')
        f_lbl = tkfont.Font(family='Microsoft YaHei UI', size=-px(self, 13))
        bg, card, fg, dim, accent = '#0e1117', '#161b24', '#e6edf7', '#8b98ad', '#3b82f6'

        tk.Label(self, text=APP_NAME, font=f_h1, bg=bg, fg=fg).place(x=px(self, 34), y=px(self, 28))
        tk.Label(self, text='一起帮版 v%s · 自带 Python 与 Node，装完就能用' % APP_VER,
                 font=f_small, bg=bg, fg=dim).place(x=px(self, 36), y=px(self, 62))

        y = px(self, 104)
        tk.Label(self, text='安装到', font=f_lbl, bg=bg, fg=dim).place(
            x=px(self, 34), y=y, width=px(self, 58), height=px(self, 36))
        self.var_dir = tk.StringVar(value=DEFAULT_DIR)
        tk.Entry(self, textvariable=self.var_dir, font=f_base, bg=card, fg=fg, insertbackground=fg,
                 relief='flat', highlightthickness=1, highlightbackground='#2a3446',
                 highlightcolor=accent).place(x=px(self, 100), y=y, width=px(self, 480), height=px(self, 36))
        tk.Button(self, text='浏览…', font=f_small, bg='#222b39', fg=fg, activebackground='#2b3547',
                  activeforeground=fg, relief='flat', command=self.pick_dir).place(
            x=px(self, 592), y=y, width=px(self, 74), height=px(self, 36))

        y2 = y + px(self, 58)
        tk.Label(self, text='云端中转站（可以先留空，装完再配）', font=f_lbl,
                 bg=bg, fg=dim).place(x=px(self, 34), y=y2)
        cfg = read_existing_cfg(DEFAULT_DIR)
        self.vars = {}
        yy = y2 + px(self, 26)
        for label, key in (('中转站域名', 'relay'), ('sharecode', 'sharecode'),
                           ('publishableKey', 'wbpk')):
            tk.Label(self, text=label, font=f_small, bg=bg, fg=dim, anchor='w').place(
                x=px(self, 34), y=yy, width=px(self, 104), height=px(self, 32))
            v = tk.StringVar(value=(cfg.get(key) if key != 'wbpk'
                                    else (cfg.get('cloud') or {}).get('publishableKey', '')) or '')
            tk.Entry(self, textvariable=v, font=f_small, bg=card, fg=fg, insertbackground=fg,
                     relief='flat', highlightthickness=1, highlightbackground='#2a3446',
                     highlightcolor=accent).place(x=px(self, 146), y=yy, width=px(self, 520),
                                                  height=px(self, 32))
            self.vars[key] = v
            yy += px(self, 40)

        yy += px(self, 6)
        self.var_lnk = tk.BooleanVar(value=True)
        self.var_run = tk.BooleanVar(value=True)
        self.var_auto = tk.BooleanVar(value=False)
        for text, var in (('创建桌面快捷方式', self.var_lnk),
                          ('完成安装后立即启动', self.var_run),
                          ('开机自动启动（常驻托盘）', self.var_auto)):
            tk.Checkbutton(self, text=text, variable=var, font=f_small, bg=bg, fg=fg,
                           selectcolor=card, activebackground=bg, activeforeground=fg,
                           relief='flat', bd=0, highlightthickness=0).place(x=px(self, 34), y=yy)
            yy += px(self, 26)

        # 用 Canvas 画进度条：ttk 的槽色在深色主题下会被系统主题覆盖成一条白线
        self._pb_w = px(self, 632)
        self._pb_h = px(self, 6)
        self._pb_y = yy + px(self, 10)
        self.pb = tk.Canvas(self, bg='#1b2230', highlightthickness=0, bd=0)
        self.pb.place(x=px(self, 34), y=self._pb_y, width=self._pb_w, height=self._pb_h)
        self._pb_val = 0
        self.txt = tk.Text(self, bg='#080b11', fg='#9fb0c8', font=f_small, relief='flat', bd=0,
                           height=6, wrap='word', highlightthickness=1,
                           highlightbackground='#1d2635')
        self.txt.place(x=px(self, 34), y=yy + px(self, 30), width=px(self, 632), height=px(self, 104))
        self.btn = tk.Button(self, text='开始安装', font=f_base, bg=accent, fg='white',
                             activebackground='#2f6fd0', activeforeground='white',
                             relief='flat', command=self.start)
        self.btn.place(x=px(self, 34), y=yy + px(self, 174), width=px(self, 632), height=px(self, 46))

        self.log('准备就绪。Python 与 Node 都在安装包里，不会联网下载。')
        self.after(120, self._drain)

    def _set_pb(self, v):
        self._pb_val = v
        self.pb.delete('fill')
        w = int(self._pb_w * v / 100.0)
        if w > 0:
            self.pb.create_rectangle(0, 0, w, self._pb_h, fill='#3b82f6',
                                     outline='', tags='fill')

    def log(self, s):
        self.txt.insert('end', s.rstrip() + '\n')
        self.txt.see('end')
        self.update_idletasks()

    def pick_dir(self):
        d = filedialog.askdirectory(initialdir=os.path.dirname(self.var_dir.get()) or 'C:\\')
        if d:
            d = d.replace('/', '\\')
            self.var_dir.set(d if os.path.basename(d) == APP_NAME else os.path.join(d, APP_NAME))

    def _drain(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == 'p':
                    self._set_pb(val)
                elif kind == 'log':
                    self.log(val)
                elif kind in ('ok', 'err'):
                    self.busy = False
                    self.btn.configure(state='normal')
                    if kind == 'ok':
                        self.btn.configure(text='安装完成', state='disabled', bg='#1f6b3f')
                        messagebox.showinfo('安装完成', val)
                    else:
                        self.btn.configure(text='重试安装')
                        messagebox.showerror('安装失败', val)
        except queue.Empty:
            pass
        self.after(120, self._drain)

    def start(self):
        if self.busy:
            return
        target = self.var_dir.get().strip()
        if not target:
            messagebox.showwarning('请填写安装位置', '先选一个安装目录。')
            return
        self.busy = True
        self.btn.configure(state='disabled', text='正在安装…')
        self.txt.delete('1.0', 'end')
        cfg = {'relayUrl': self.vars['relay'].get().strip(),
               'sharecode': self.vars['sharecode'].get().strip(),
               'publishableKey': self.vars['wbpk'].get().strip()}
        opts = {'shortcut': self.var_lnk.get(), 'launch': self.var_run.get(),
                'autostart': self.var_auto.get()}
        threading.Thread(target=self._work, args=(target, cfg, opts), daemon=True).start()

    def _work(self, target, cfg, opts):
        try:
            msg = install(target, cfg, opts, lambda k, v: self.q.put((k, v)))
            self.q.put(('ok', msg))
        except Exception:
            self.q.put(('err', '安装出错：\n' + traceback.format_exc(limit=3)))


# ----------------------------------------------------------------- 入口
def parse_silent(argv):
    o = {'dir': DEFAULT_DIR, 'relay': '', 'sharecode': '', 'wbpk': '',
         'shortcut': True, 'launch': True, 'autostart': False}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--dir' and i + 1 < len(argv):
            o['dir'] = argv[i + 1]; i += 2; continue
        if a == '--relay' and i + 1 < len(argv):
            o['relay'] = argv[i + 1]; i += 2; continue
        if a == '--sharecode' and i + 1 < len(argv):
            o['sharecode'] = argv[i + 1]; i += 2; continue
        if a == '--wbpk' and i + 1 < len(argv):
            o['wbpk'] = argv[i + 1]; i += 2; continue
        if a == '--no-shortcut':
            o['shortcut'] = False
        elif a == '--no-launch':
            o['launch'] = False
        elif a == '--autostart':
            o['autostart'] = True
        i += 1
    return o


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    def emit(kind, val):
        if kind == 'log':
            print(val, flush=True)
        elif kind == 'p':
            print('  %d%%' % val, flush=True)

    argv = sys.argv[1:]
    if '--silent' in argv:
        o = parse_silent(argv)
        try:
            msg = install(o['dir'], {'relayUrl': o['relay'], 'sharecode': o['sharecode'],
                                     'publishableKey': o['wbpk']},
                          {'shortcut': o['shortcut'], 'launch': o['launch'],
                           'autostart': o['autostart']}, emit)
            print('\n安装完成：' + msg)
            return 0
        except Exception:
            print('安装失败：\n' + traceback.format_exc(limit=4), file=sys.stderr)
            return 1

    if not os.path.exists(PAYLOAD):
        r = tk.Tk(); r.withdraw()
        messagebox.showerror('安装包损坏', '找不到 payload.zip，无法安装。')
        return 1
    Setup().mainloop()
    return 0


if __name__ == '__main__':
    sys.exit(main())
