#!/usr/bin/env python3
"""跨平台引导脚本 —— macOS / Windows / Linux 通用。

为什么用 Python 而不是 shell：
    Windows 没有 bash，macOS 默认 zsh，Linux 各异。
    用 Python 写引导脚本是唯一能一套代码三平台跑的方案。

用法
----
    python scripts/bootstrap.py            # 完整引导
    python scripts/bootstrap.py --check    # 只做环境检查
    python scripts/bootstrap.py --no-venv  # 装到当前解释器
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN_PY = (3, 10)

C = {
    "ok": "\033[32m", "warn": "\033[33m", "err": "\033[31m",
    "dim": "\033[2m", "b": "\033[1m", "end": "\033[0m",
}
if sys.platform.startswith("win"):
    os.system("")  # 启用 Windows Terminal ANSI 支持
    # Windows 传统控制台不支持 ANSI， colours 会被忽略，不影响使用


def say(msg: str, kind: str = "") -> None:
    prefix = {"ok": "✔", "warn": "⚠", "err": "✖"}.get(kind, "•")
    color = C.get(kind, C["dim"])
    print(f"{color}{prefix}{C['end']} {msg}" if kind else f"  {msg}")


def title(msg: str) -> None:
    print(f"\n{C['b']}{msg}{C['end']}")


def check_python() -> bool:
    v = sys.version_info
    ok = v >= MIN_PY
    say(f"Python {v.major}.{v.minor}.{v.micro} ({sys.platform})", "ok" if ok else "err")
    if not ok:
        say(f"需要 Python >= {MIN_PY[0]}.{MIN_PY[1]}", "err")
        if sys.platform == "darwin":
            say("推荐：brew install python@3.12", "dim")
        elif sys.platform.startswith("win"):
            say("推荐：winget install Python.Python.3.12", "dim")
    return ok


def check_venv() -> bool:
    return sys.prefix != sys.base_prefix


def create_venv() -> Path:
    venv = ROOT / ".venv"
    if venv.exists():
        say(f"虚拟环境已存在 {venv}", "warn")
        return venv
    say("创建虚拟环境 .venv ...")
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    say(f"已创建 {venv}", "ok")
    return venv


def pip_of(venv: Path) -> Path:
    if sys.platform.startswith("win"):
        return venv / "Scripts" / "python.exe"
    return venv / "bin" / "python"


def install(py: Path, extras: str = "dev") -> None:
    say(f"安装 lumavest[{extras}] ...")
    subprocess.run([str(py), "-m", "pip", "install", "--upgrade", "pip", "-q"], check=False)
    subprocess.run([str(py), "-m", "pip", "install", "-e", f".[{extras}]"], cwd=ROOT, check=True)
    say("依赖安装完成", "ok")


def run_doctor(py: Path) -> None:
    say("运行环境与隐私自检 ...")
    subprocess.run([str(py), "-m", "lumavest.cli", "doctor"], cwd=ROOT, check=False)


def init_data(py: Path) -> None:
    subprocess.run([str(py), "-m", "lumavest.cli", "init"], cwd=ROOT, check=False)


def activate_hint(venv: Path) -> None:
    title("激活虚拟环境")
    if sys.platform.startswith("win"):
        say("PowerShell:  .\\.venv\\Scripts\\Activate.ps1")
        say("若被阻止:     Set-ExecutionPolicy -Scope CurrentUser RemoteSigned")
    else:
        say("macOS/Linux:  source .venv/bin/activate")


def main() -> int:
    ap = argparse.ArgumentParser(description="LumaVest 跨平台引导")
    ap.add_argument("--check", action="store_true", help="只检查环境")
    ap.add_argument("--no-venv", action="store_true", help="装到当前解释器")
    ap.add_argument("--extras", default="dev", help="附加依赖组，默认 dev")
    args = ap.parse_args()

    print(f"{C['b']}🐾 LumaVest bootstrap{C['end']}  (macOS / Windows / Linux)")

    title("环境检查")
    if not check_python():
        return 1

    if args.check:
        say(f"虚拟环境: {'是' if check_venv() else '否'}", "ok" if check_venv() else "warn")
        say(f"平台: {sys.platform}", "ok")
        return 0

    title("安装")
    if args.no_venv:
        py = Path(sys.executable)
        say("跳过虚拟环境（--no-venv）", "warn")
    else:
        if check_venv():
            py = Path(sys.executable)
            say("已在虚拟环境中，直接安装", "ok")
        else:
            venv = create_venv()
            py = pip_of(venv)

    try:
        install(py, args.extras)
    except subprocess.CalledProcessError as e:
        say(f"安装失败：{e}", "err")
        return 1

    title("初始化")
    try:
        init_data(py)
        run_doctor(py)
    except Exception as e:  # noqa: BLE001
        say(f"初始化失败：{e}", "err")
        return 1

    title("完成")
    say("下一步：")
    say("  lumavest config set-key <KEY> --base-url https://...", "dim")
    say("  lumavest config set-source <URL> --token <TOKEN>", "dim")
    say("  lumavest sync && lumavest positions", "dim")
    if not args.no_venv and not check_venv():
        activate_hint(ROOT / ".venv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
