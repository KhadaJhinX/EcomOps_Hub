#!/usr/bin/env python
"""电商运营中枢 EcomOps Hub · 一键启动脚本。

用法：
    python run.py                 # 默认 http://127.0.0.1:8787（不自动打开浏览器）
    python run.py --port 9000     # 指定端口
    python run.py --open          # 启动后自动打开浏览器（默认不打开）

端口：默认 8787，若被占用会自动向后探测（8788…，最多 10 个），
      因此与 KnowledgeBase_Hub 可同时启动、无需手动改端口。

零第三方依赖，Python 3.10+ 标准库即可运行。
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backend.app import main

if __name__ == "__main__":
    main()
