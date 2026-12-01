"""跨平台路径与本地存储权限管理。

设计原则
--------
1. **数据不出本机**：所有用户数据落在各自操作系统的标准用户目录，
   绝不在仓库目录（cwd）内写任何数据 —— 否则极易被误提交到 git。
2. **目录即保险箱**：数据目录创建后立即收紧权限。
   - macOS / Linux : chmod 0700，文件 0600
   - Windows       : 依赖 %LOCALAPPDATA% 用户独占 ACL，并显式 icacls 加固（尽力而为）
3. **Windows UTF-8**：Windows 默认 GBK 会导致中文 portfolio 名炸掉，
   全模块强制 UTF-8 读写。
"""

from __future__ import annotations

import os
import stat
import sys
import warnings
from pathlib import Path

from platformdirs import user_cache_dir, user_config_dir, user_data_dir

APP_NAME = "lumavest"
APP_AUTHOR = "lumavest"

IS_WINDOWS = sys.platform.startswith("win")
IS_MACOS = sys.platform == "darwin"


# ---------------------------------------------------------------------------
# 标准目录
# ---------------------------------------------------------------------------
def data_dir(create: bool = True) -> Path:
    """本地数据库、缓存、快照的根目录。

    macOS   : ~/Library/Application Support/lumavest
    Windows : C:\\Users\\<user>\\AppData\\Local\\lumavest\\lumavest
    Linux   : ~/.local/share/lumavest
    """
    p = Path(user_data_dir(APP_NAME, APP_AUTHOR))
    if create:
        _ensure_private_dir(p)
    return p


def config_dir(create: bool = True) -> Path:
    """配置文件目录（config.toml、credentials）。

    macOS   : ~/Library/Application Preferences/lumavest
    Windows : C:\\Users\\<user>\\AppData\\Roaming\\lumavest
    Linux   : ~/.config/lumavest
    """
    p = Path(user_config_dir(APP_NAME, APP_AUTHOR))
    if create:
        _ensure_private_dir(p)
    return p


def cache_dir(create: bool = True) -> Path:
    """行情缓存目录，可随时删除，不涉及隐私。

    macOS   : ~/Library/Caches/lumavest
    Windows : %LOCALAPPDATA%\\lumavest\\Cache
    Linux   : ~/.cache/lumavest
    """
    p = Path(user_cache_dir(APP_NAME, APP_AUTHOR))
    if create:
        p.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------------------
# 具体文件路径
# ---------------------------------------------------------------------------
def db_path() -> Path:
    """主 SQLite 数据库。"""
    override = os.environ.get("LUMAVEST_DB_PATH", "").strip()
    return Path(override).expanduser() if override else data_dir() / "lumavest.db"


def config_path() -> Path:
    """主配置文件。"""
    return config_dir() / "config.toml"


def credentials_path() -> Path:
    """凭据文件。权限会比普通文件更严格。"""
    return config_dir() / "credentials.toml"


def export_dir() -> Path:
    """导出结果（CSV / XLSX / HTML 报告）。"""
    p = data_dir() / "exports"
    p.mkdir(parents=True, exist_ok=True)
    return p


def report_dir() -> Path:
    """Agent 运行产物。"""
    p = data_dir() / "runs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def attachment_dir() -> Path:
    """Agent 用户附件目录；只保存本地引用，不把图片写入 SQLite。"""
    return _ensure_private_dir(data_dir() / "attachments")


def backups_dir() -> Path:
    """滚动备份目录（最近 N 份），权限 0700。"""
    return _ensure_private_dir(data_dir() / "backups")


# ---------------------------------------------------------------------------
# 扩展（MCP / Skill）
# ---------------------------------------------------------------------------
def extensions_dir() -> Path:
    """已安装扩展的根目录（manifest 快照 + 只读副本）。"""
    return _ensure_private_dir(data_dir() / "extensions")


def mcp_dir(server_id: str | None = None) -> Path:
    """MCP server 的安装目录；不带参数返回根目录。"""
    root = _ensure_private_dir(extensions_dir() / "mcp")
    if not server_id:
        return root
    return _ensure_private_dir(root / _safe_name(server_id))


def skills_dir(skill_id: str | None = None) -> Path:
    """已安装 Skill 的目录；不带参数返回根目录。"""
    root = _ensure_private_dir(extensions_dir() / "skills")
    if not skill_id:
        return root
    return _ensure_private_dir(root / _safe_name(skill_id))


def extension_cache_dir() -> Path:
    """下载缓存（可随时清理，不涉及隐私数据）。"""
    p = data_dir() / "extension-cache"
    p.mkdir(parents=True, exist_ok=True)
    return p


def extension_logs_dir() -> Path:
    """扩展运行日志（脱敏，按大小滚动）。"""
    return _ensure_private_dir(data_dir() / "extension-logs")


def _safe_name(name: str) -> str:
    """把扩展 id 归一成安全的目录名，防止 ``../`` 穿越。"""
    keep = "".join(c if (c.isalnum() or c in "-_.") else "_" for c in str(name))
    return keep.strip("._") or "unnamed"


# ---------------------------------------------------------------------------
# 权限加固
# ---------------------------------------------------------------------------
def _ensure_private_dir(path: Path) -> Path:
    """创建目录并收紧权限到仅当前用户可访问。"""
    path.mkdir(parents=True, exist_ok=True)
    lockdown(path, directory=True)
    return path


def lockdown(path: Path, directory: bool = False) -> None:
    """把文件/目录权限收紧到「仅属主可读可写」。

    POSIX : chmod 0700 (dir) / 0600 (file)
    Win   : 尽力调用 icacls 移除继承并只保留当前用户；失败静默降级
            （Windows 用户目录本身已是用户独占，风险可控）
    """
    path = Path(path)
    if not path.exists():
        return

    if IS_WINDOWS:
        _windows_lockdown(path)
        return

    try:
        mode = 0o700 if directory else 0o600
        os.chmod(path, mode)
    except (PermissionError, OSError) as e:  # pragma: no cover - 取决于宿主环境
        warnings.warn(f"无法收紧 {path} 的权限：{e}", stacklevel=2)


def _windows_lockdown(path: Path) -> None:
    """Windows 下移除权限继承，仅保留当前用户完全控制。"""
    import subprocess

    user = os.environ.get("USERNAME") or os.environ.get("USER")
    if not user:
        return
    try:
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)F"],
            check=False,
            capture_output=True,
            timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        # icacls 不可用或超时 —— 用户目录本身安全，降级处理
        pass


def assert_private(path: Path) -> bool:
    """检查文件是否「看起来安全」——用于 `lumavest doctor` 自检。"""
    if IS_WINDOWS:
        # Windows ACL 检查成本高，这里只校验是否在用户目录内
        return path.is_relative_to(Path.home())
    mode = path.stat().st_mode
    return bool(mode & stat.S_IRWXG == 0 and mode & stat.S_IRWXO == 0)


# ---------------------------------------------------------------------------
# 跨平台编码
# ---------------------------------------------------------------------------
def write_text(path: Path, text: str) -> None:
    """统一 UTF-8 写入（Windows 默认 locale 编码会把中文搞坏）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    lockdown(path)


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


__all__ = [
    "IS_MACOS",
    "IS_WINDOWS",
    "assert_private",
    "backups_dir",
    "cache_dir",
    "config_dir",
    "config_path",
    "credentials_path",
    "data_dir",
    "db_path",
    "export_dir",
    "extension_cache_dir",
    "extension_logs_dir",
    "extensions_dir",
    "lockdown",
    "mcp_dir",
    "read_text",
    "report_dir",
    "skills_dir",
    "write_text",
]
