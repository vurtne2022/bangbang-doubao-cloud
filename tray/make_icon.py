# -*- coding: utf-8 -*-
"""重新生成托盘图标：实际实现在项目根目录的 build_icons.py（桌面端与手机端同源）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from build_icons import build  # noqa: E402

if __name__ == '__main__':
    build()
