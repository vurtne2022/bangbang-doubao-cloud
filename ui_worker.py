# -*- coding: utf-8 -*-
"""
常驻 UI worker：通过 stdin 收 JSON 命令、stdout 回 JSON 结果。
避免 Node 每次操作都 spawn 一个 python 进程（Windows 上反复 spawn 会退化）。
命令：
  {"id":1,"cmd":"screenshot","key":"豆包","out":"...","region":"result"}
  {"id":2,"cmd":"find","key":"豆包"}
  {"id":3,"cmd":"ping"}
"""
import sys
import json
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ui_helper as H  # 复用已有的窗口/截图函数


def do_screenshot(req):
    key = req.get('key', '')
    out = req.get('out', '')
    region = req.get('region', 'full')
    if not out:
        return {'ok': False, 'code': 2, 'msg': 'missing out'}
    wins = H.find_windows(key)
    if not wins:
        return {'ok': False, 'code': 3, 'msg': 'no window matched key=%r' % key}
    win = wins[0]
    hwnd = H.w.HWND(win['hwnd'])
    was_iconic = bool(H.u.IsIconic(hwnd))
    if was_iconic:
        H.u.ShowWindow(hwnd, 9)
        for _ in range(30):
            H.time.sleep(0.1)
            wins2 = [x for x in H.find_windows(key) if x['hwnd'] == win['hwnd']]
            if wins2 and wins2[0]['right'] > wins2[0]['left'] + 100 \
                    and wins2[0]['bottom'] > wins2[0]['top'] + 100:
                win = wins2[0]
                break
    crop_left = 0
    if region == 'result':
        dpi = H.u.GetDpiForWindow(hwnd) if hasattr(H.u, 'GetDpiForWindow') else 96
        crop_left = int(200 * (dpi / 96.0))
    try:
        size = H.print_window_png(win['hwnd'], out, crop_left)
    except Exception as e:
        if was_iconic:
            H.u.ShowWindow(hwnd, 6)
        return {'ok': False, 'code': 5, 'msg': 'print failed: %s' % e}
    if was_iconic:
        H.u.ShowWindow(hwnd, 6)
    return {'ok': True, 'code': 0, 'width': size[0], 'height': size[1], 'title': win['title']}


def do_find(req):
    wins = H.find_windows(req.get('key', ''))
    return {'ok': True, 'count': len(wins), 'items': [
        {k: w[k] for k in ('hwnd', 'title', 'left', 'top', 'right', 'bottom', 'width', 'height', 'iconic')}
        for w in wins]}


def main():
    # 行式 JSON 协议：一行一个请求，一行一个响应
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception as e:
            print(json.dumps({'ok': False, 'error': 'bad json: %s' % e}), flush=True)
            continue
        cmd = req.get('cmd')
        rid = req.get('id')
        try:
            if cmd == 'ping':
                res = {'ok': True, 'pong': True}
            elif cmd == 'screenshot':
                res = do_screenshot(req)
            elif cmd == 'find':
                res = do_find(req)
            else:
                res = {'ok': False, 'error': 'unknown cmd %r' % cmd}
        except Exception as e:
            import traceback
            res = {'ok': False, 'error': str(e), 'trace': traceback.format_exc()}
        res['id'] = rid
        print(json.dumps(res, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
