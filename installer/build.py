# -*- coding: utf-8 -*-
"""帮帮豆包 · 安装包构建脚本

一条命令产出「帮帮豆包_安装程序_vX.exe」，把这个 exe 发给别人，对方双击即可，
不用装 Python、不用装 Node —— 两个运行时都打进去了。

    python installer/build.py                # 用缓存的运行时
    python installer/build.py --refresh      # 重新下载运行时
    python installer/build.py --proxy http://127.0.0.1:57804

产物：
    dist_installer/帮帮豆包_安装程序_v{VER}.exe
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
WORK = os.path.join(REPO, 'build_installer')
DL = os.path.join(WORK, 'dl')
RT = os.path.join(WORK, 'runtime')
OUT = os.path.join(WORK, 'out')
PAYLOAD_DIR = ''   # 每次构建现算：payload_<时间戳>，不复用旧目录，避免残留混进安装包
DIST = os.path.join(REPO, 'dist_installer')

PY_VER = '3.12.9'
NODE_VER = '22.23.4'
PY_EMBED_URL = 'https://www.python.org/ftp/python/%s/python-%s-embed-amd64.zip' % (PY_VER, PY_VER)
NODE_URL = 'https://nodejs.org/dist/v%s/node-v%s-win-x64.zip' % (NODE_VER, NODE_VER)

# 装机后必须有的东西：源码、运行时、托盘 exe、手机 APP
PAYLOAD_ITEMS = [
    'server.js', 'ui_helper.py', 'ui_worker.py',
    'uia_conv.ps1', 'uia_dump.ps1', 'uia_helper.ps1', 'uia_messages.ps1',
    'cloud-agent', 'cloud-relay', 'brand',
    '一键部署.md', 'README.md',
]
PAYLOAD_SKIP = {'relay.config.json', 'config.json', 'package-lock.json',
                '__pycache__', 'node_modules', 'build', 'transfer',
                '*.log', '*.pyc', '*.bak*'}


def sh(cmd, **kw):
    print('  $', ' '.join(cmd) if isinstance(cmd, list) else cmd)
    subprocess.run(cmd, check=True, **kw)


def download(url, dest, proxy=None):
    if os.path.exists(dest) and os.path.getsize(dest) > 1024 * 1024:
        print('  已缓存 %s' % os.path.basename(dest))
        return
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    print('  下载 %s' % url)
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({'http': proxy, 'https': proxy}))
    op = urllib.request.build_opener(*handlers)
    op.addheaders = [('User-Agent', 'curl/8.4.0')]
    tmp = dest + '.part'
    with op.open(url, timeout=180) as r, open(tmp, 'wb') as f:
        shutil.copyfileobj(r, f, 1024 * 512)
    os.replace(tmp, dest)


def ensure_runtime(refresh=False, proxy=None):
    """自带运行时：嵌入式 Python（含 Pillow）+ 单个 node.exe。"""
    if refresh and os.path.isdir(RT):
        shutil.rmtree(RT)
    py_dir = os.path.join(RT, 'python')
    node_exe = os.path.join(RT, 'node', 'node.exe')
    if os.path.exists(os.path.join(py_dir, 'python.exe')) and os.path.exists(node_exe):
        print('运行时已存在，跳过（--refresh 可重建）')
        return

    py_zip = os.path.join(DL, 'py-embed-%s.zip' % PY_VER)
    node_zip = os.path.join(DL, 'node-%s.zip' % NODE_VER)
    download(PY_EMBED_URL, py_zip, proxy)
    download(NODE_URL, node_zip, proxy)

    os.makedirs(py_dir, exist_ok=True)
    with zipfile.ZipFile(py_zip) as z:
        z.extractall(py_dir)
    # 嵌入式包默认不认 site-packages，改成认，Pillow 才有地方放
    pth = os.path.join(py_dir, 'python%d%d._pth' % tuple(int(x) for x in PY_VER.split('.')[:2]))
    with open(pth, 'w', encoding='utf-8') as f:
        f.write('python%d%d.zip\n.\nLib\\site-packages\nimport site\n'
                % tuple(int(x) for x in PY_VER.split('.')[:2]))

    # Pillow：只给 ui_helper 截图用，按 3.12 / win_amd64 取轮子
    site = os.path.join(py_dir, 'Lib', 'site-packages')
    os.makedirs(site, exist_ok=True)
    wheel_dir = os.path.join(DL, 'wheels')
    have = [n for n in os.listdir(wheel_dir)] if os.path.isdir(wheel_dir) else []
    if not [n for n in have if n.lower().startswith('pillow')]:
        os.makedirs(wheel_dir, exist_ok=True)
        cmd = [sys.executable, '-m', 'pip', 'download', '--only-binary=:all:',
               '--platform', 'win_amd64', '--python-version', '312',
               '--implementation', 'cp', '--abi', 'cp312', '--no-deps',
               '-d', wheel_dir, 'Pillow']
        if proxy:
            cmd += ['--proxy', proxy]
        sh(cmd)
    whl = [n for n in os.listdir(wheel_dir) if n.lower().startswith('pillow')][0]
    with zipfile.ZipFile(os.path.join(wheel_dir, whl)) as z:
        z.extractall(site)

    os.makedirs(os.path.dirname(node_exe), exist_ok=True)
    with zipfile.ZipFile(node_zip) as z:
        for name in z.namelist():
            if name.endswith('/node.exe') and name.count('/') == 1:
                with z.open(name) as src, open(node_exe, 'wb') as dst:
                    shutil.copyfileobj(src, dst)
                break
    if not os.path.exists(node_exe):
        raise RuntimeError('node.exe 没取出来，压缩包结构变了？')

    # 立刻验一遍，别等装机时才发现运行时是坏的
    sh([os.path.join(py_dir, 'python.exe'), '-c',
        'import sys,PIL.Image;print("runtime py",sys.version.split()[0],"PIL",PIL.__version__)'])
    sh([node_exe, '-e', 'console.log("runtime node",process.version)'])


def build_tray():
    """托盘冻结成单文件 exe，资源图打包进去（ASSET 走 _MEIPASS）。"""
    icon = os.path.join(REPO, 'tray', 'icon.ico')
    logo = os.path.join(REPO, 'brand', 'logo_mark.png')
    sh([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile',
        '--windowed', '--name', '帮帮豆包', '--icon', icon,
        '--add-data', '%s%s.' % (icon, os.pathsep),
        '--add-data', '%s%s.' % (os.path.join(REPO, 'tray', 'icon.png'), os.pathsep),
        '--add-data', '%s%s.' % (logo, os.pathsep),
        '--distpath', OUT, '--workpath', os.path.join(WORK, 'work'),
        '--specpath', os.path.join(WORK, 'work'),
        os.path.join(REPO, 'tray', 'tray_app.py')])
    return os.path.join(OUT, '帮帮豆包.exe')


def stage_payload(tray_exe):
    """把运行时 + 源码 + 托盘 exe 拼成安装后应有的目录结构。

    每次构建开一个全新的 payload_<时间戳> 目录，不复用、不删除旧目录：
    上一版残留（比如 app/ 被摊平到根目录）绝不会悄悄带进安装包。
    """
    global PAYLOAD_DIR
    PAYLOAD_DIR = os.path.join(WORK, 'payload_' + time.strftime('%m%d_%H%M%S'))
    os.makedirs(PAYLOAD_DIR)
    print('  暂存目录 %s' % os.path.basename(PAYLOAD_DIR))

    def copy(src):
        """按原名字整块搬过去：目录就成 payload/<名字>/，文件就成 payload/<名字>。"""
        target = os.path.join(PAYLOAD_DIR, os.path.basename(src.rstrip('\\/')))
        if os.path.isdir(src):
            shutil.copytree(src, target,
                            ignore=shutil.ignore_patterns(*PAYLOAD_SKIP))
        else:
            shutil.copy2(src, target)

    for item in PAYLOAD_ITEMS:
        copy(os.path.join(REPO, item))
    shutil.copy2(tray_exe, os.path.join(PAYLOAD_DIR, '帮帮豆包.exe'))
    shutil.copytree(RT, os.path.join(PAYLOAD_DIR, 'runtime'))

    # 手机 APP 只带最新那一版，安装目录里就一份，不让人纠结装哪个
    apk_dir = os.path.join(REPO, 'app')
    apks = sorted([n for n in os.listdir(apk_dir) if n.endswith('.apk')],
                  key=lambda n: os.path.getmtime(os.path.join(apk_dir, n)))
    apk = ''
    if apks:
        apk = os.path.join(apk_dir, apks[-1])
        os.makedirs(os.path.join(PAYLOAD_DIR, 'app'), exist_ok=True)
        shutil.copy2(apk, os.path.join(PAYLOAD_DIR, 'app', apks[-1]))
    return apk


def zip_payload():
    zpath = os.path.join(WORK, 'payload.zip')
    if os.path.exists(zpath):
        os.remove(zpath)
    total = 0
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, _dirs, files in os.walk(PAYLOAD_DIR):
            for n in files:
                full = os.path.join(root, n)
                rel = os.path.relpath(full, PAYLOAD_DIR)
                z.write(full, rel)
                total += os.path.getsize(full)
    print('  payload.zip %.1f MB（解压后 %.1f MB）'
          % (os.path.getsize(zpath) / 1048576, total / 1048576))
    return zpath


def build_installer(payload_zip):
    icon = os.path.join(REPO, 'tray', 'icon.ico')
    os.makedirs(DIST, exist_ok=True)
    sh([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile',
        '--windowed', '--name', '帮帮豆包_安装程序',
        '--icon', icon,
        '--add-data', '%s%s.' % (payload_zip, os.pathsep),
        '--add-data', '%s%s.' % (icon, os.pathsep),
        '--distpath', DIST, '--workpath', os.path.join(WORK, 'work2'),
        '--specpath', os.path.join(WORK, 'work2'),
        os.path.join(HERE, 'setup.py')])
    return os.path.join(DIST, '帮帮豆包_安装程序.exe')


def cleanup_intermediate():
    """删掉上一轮的暂存树与 PyInstaller 工作目录：一次构建就占 150 MB，攒几次很可观。

    只动 build_installer 下的中间产物，运行时的下载缓存（dl / runtime）保留，
    下次构建不用重新下载。
    """
    targets = []
    for name in os.listdir(WORK):
        p = os.path.join(WORK, name)
        if not os.path.isdir(p):
            continue
        if name in ('work', 'work2') or (name.startswith('payload') and p != PAYLOAD_DIR):
            targets.append(p)
    for p in targets:
        try:
            shutil.rmtree(p)
        except Exception:
            print('  跳过（可能被占用）：%s' % os.path.basename(p))
    print('  已清理中间目录，运行时缓存保留在 build_installer\\')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--refresh', action='store_true', help='重新下载运行时')
    ap.add_argument('--proxy', default=os.environ.get('HTTPS_PROXY') or '')
    a = ap.parse_args()

    print('[1/5] 运行时')
    ensure_runtime(a.refresh, a.proxy or None)
    print('[2/5] 冻结托盘')
    tray = build_tray()
    print('[3/5] 拼装安装树')
    apk = stage_payload(tray)
    print('[4/5] 压缩 payload')
    pz = zip_payload()
    print('[5/5] 生成安装程序')
    exe = build_installer(pz)
    cleanup_intermediate()

    ver = json.load(open(os.path.join(REPO, 'package.json'), encoding='utf-8')).get('version', '') \
        if os.path.exists(os.path.join(REPO, 'package.json')) else ''
    print('\n完成：%s  (%.1f MB)%s' % (exe, os.path.getsize(exe) / 1048576,
                                  ('  APK: ' + os.path.basename(apk)) if apk else ''))


if __name__ == '__main__':
    main()
