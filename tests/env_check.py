#!/usr/bin/env python
"""环境自检：确认当前解释器能跑本项目，并说明依赖状态。

为什么需要它：本项目依赖为零，出问题几乎不会出在「少装了包」，
而会出在「解释器本身不完整」—— 例如系统 Python 被清理过、标准库被删、
venv 的基础解释器被卸载。venv **不复制标准库**，所以这类故障会表现为
「解释器在、但 import 就报错」，这个脚本专门用来区分这两种情况。

用法：
    .venv\\Scripts\\python.exe tests/env_check.py     # 检指定的 venv
    python tests/env_check.py                        # 检当前解释器

退出码：0 = 环境可用，1 = 存在缺失。
"""

from __future__ import annotations

import ast
import importlib.util
import os
import sqlite3
import ssl
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def collect_imports() -> tuple[set[str], set[str]]:
    """扫描项目源码，返回（引用的标准库模块, 引用的第三方模块）。"""
    # 本地模块要连同子目录一起登记：tests/ 内部会互相 import（如 tune_rag 引 rag_eval），
    # 漏登记会把它误判成第三方依赖，报出假阳性。
    local = {
        p.stem
        for d in (ROOT, ROOT / "tests", ROOT / "backend")
        if d.is_dir()
        for p in d.glob("*.py")
    } | {
        "backend",
        "tests",
        "frontend",
    }
    targets = (
        list((ROOT / "backend").rglob("*.py"))
        + list((ROOT / "tests").glob("*.py"))
        + [ROOT / "run.py", ROOT / "demo.py", ROOT / "demo_scene2.py"]
    )
    std_names = set(sys.stdlib_module_names)
    stdlib: set[str] = set()
    third: set[str] = set()
    for f in targets:
        if not f.exists():
            continue
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                top = name.split(".")[0]
                if top in std_names:
                    stdlib.add(top)
                elif top not in local:
                    third.add(top)
    return stdlib, third


def main() -> int:
    print("=" * 68)
    print("  电商运营中枢 EcomOps Hub · 环境自检")
    print("=" * 68)

    ok = True
    print(f"  解释器      : {sys.executable}")
    print(f"  Python 版本 : {sys.version.split()[0]}")
    if sys.version_info < (3, 10):
        print("  ✗ 版本过低：本项目要求 Python 3.10+")
        ok = False

    # 是否运行在项目自带 venv 里
    venv_dir = ROOT / ".venv"
    in_venv = Path(sys.prefix).resolve() == venv_dir.resolve()
    if in_venv:
        print("  ✓ 正在使用项目自带虚拟环境 .venv（与系统环境隔离）")
    elif sys.prefix != sys.base_prefix:
        print(f"  · 处于其它虚拟环境：{sys.prefix}")
    else:
        print("  ! 正在使用系统全局解释器。能跑，但建议改用项目 .venv 以隔离环境污染")

    # venv 依赖基础解释器的标准库，这里显式披露
    if sys.prefix != sys.base_prefix:
        print(f"  基础解释器  : {sys.base_prefix}")
        base_exe = Path(sys.base_prefix) / (
            "python.exe" if os.name == "nt" else "bin/python3"
        )
        if not base_exe.exists():
            print("  ✗ 基础解释器已不存在（venv 无法独立工作，请重建 venv）")
            ok = False

    stdlib, third = collect_imports()
    missing = [m for m in sorted(stdlib) if importlib.util.find_spec(m) is None]
    print()
    print(f"  项目引用的标准库模块 : {len(stdlib)} 个")
    print(
        f"  缺失的标准库模块     : {len(missing)} 个"
        + (f" → {missing}" if missing else "（无）")
    )
    if missing:
        ok = False
    print(
        f"  引用的第三方模块     : {len(third)} 个"
        + (f" → {third}" if third else "（无，符合零依赖设计）")
    )
    if third:
        print("  ! 检测到第三方依赖：零依赖是本项目的硬约束，请确认是否误引入了包")

    print()
    print(f"  sqlite3 {sqlite3.sqlite_version}　ssl {ssl.OPENSSL_VERSION.split()[1]}")
    print(f"  工作目录 : {os.getcwd()}")
    print(f"  项目根目录: {ROOT}")
    print("=" * 68)
    if ok:
        print("  结论：环境可用。直接运行 → python run.py")
        print("  提示：若本机设置了 HTTP 代理，访问 127.0.0.1 会返回 502。")
        print(
            "        用 curl 时加 --noproxy '*'，或先 set NO_PROXY=127.0.0.1,localhost"
        )
    else:
        print("  结论：环境存在问题，请按上面的 ✗ 提示处理。")
        print("        最常见修法：换一个完好的解释器重建虚拟环境")
        print('        "<其它Python>\\python.exe" -m venv .venv')
    print("=" * 68)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
