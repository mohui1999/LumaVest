"""LumaVest — 本地优先的可视化多 Agent 投研助手。

设计原则
--------
1. **Local-first**：所有个人数据存在本机数据库，永不上传。
2. **CLI-native**：命令行是一等公民，可直接被脚本 / 定时任务 / MCP 调用。
3. **Visual-first**：结论以结构化组件输出，而非大段文字。
4. **Privacy-safe**：密钥与配置分离存储且权限收紧，仓库只含代码与公开文档。

⚠️ 免责声明
------------
本项目是**个人投研辅助工具**，输出的任何内容均为信息整理与逻辑推演，
**不构成任何投资建议**。使用者需自行承担投资决策的全部后果。
"""

__version__ = "0.1.0"
__author__ = "LumaVest Contributors"
__license__ = "MIT"

from lumavest import paths  # noqa: E402 - 触发目录初始化副作用

# Windows 下尽早切 UTF-8，避免中文路径/内容炸掉
import sys  # noqa: E402

if sys.platform.startswith("win"):
    import locale  # noqa: E402

    for _enc_name in ("cp_utf8", "utf_8"):
        try:
            locale.setlocale(locale.LC_ALL, ".UTF-8")
            break
        except locale.Error:
            continue

__all__ = ["__author__", "__license__", "__version__", "paths"]
