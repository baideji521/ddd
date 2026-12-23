# -*- coding: utf-8 -*-
"""双击打开网页 AI 专门窗口（渲染窗口盖住真实聊天窗口）。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "hub"))
sys.path.insert(0, HERE)

from webai_window import main

if __name__ == "__main__":
    main()
