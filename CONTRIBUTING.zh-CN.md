# 贡献指南

> **语言:** [English](CONTRIBUTING.md) | **简体中文**

感谢你想让 LumaVest 变得更好 🐾

## 提交前必读：隐私红线

LumaVest 同时是开源项目和处理敏感金融数据的工具。**以下任何一项出现在 PR 中都会被直接关闭：**

- ❌ API Key / Token / 密码
- ❌ 个人自托管域名、内网 IP、服务器地址
- ❌ 真实持仓、交易记录、账户余额
- ❌ 邮箱、手机号、真实姓名
- ❌ 含上述内容的照片、截图、日志、`.db` 文件

自查方式：

```bash
lumavest doctor          # 会扫描仓库内是否漏进了敏感文件
detect-secrets scan --all
```

---

## 开发环境

```bash
git clone https://github.com/mohui1999/LumaVest.git
cd LumaVest

# macOS / Linux
python3 -m venv .venv && source .venv/bin/activate

# Windows (PowerShell)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

pip install -e ".[dev]"
pre-commit install
```

要求 Python ≥ 3.10。请在 macOS / Windows / Linux 中至少两个平台上验证过再提跨平台相关的 PR。

---

## 代码风格

```bash
ruff check .      # 自动修复：ruff check --fix .
ruff format .     # 可选
mypy lumavest      # 类型检查
pytest --cov      # 测试覆盖率
```

约定：

| 项 | 规范 |
|---|---|
| 行宽 | 100（ruff E501 已忽略，但建议别超太多） |
| 类型注解 | 公开函数必须标注 |
| Docstring | Google 风格，中文即可 |
| 注释 | 只写「为什么」，不写「做了什么」 |
| 错误信息 | 必须脱敏，禁止把 api_key / token 拼进字符串 |

---

## 必须跨平台

因为要同时支持 macOS 和 Windows，请注意：

| 禁忌 | 替代方案 |
|---|---|
| `os.chmod` 无条件调用 | 用 `lumavest.paths.lockdown()` |
| 硬编码 `/Users/...`、`C:\...` | 用 `platformdirs` 或 `lumavest.paths` |
| `fcntl` / `termios` / `SIGKILL` | 避免，或加 `sys.platform` 分支 |
| 假设 UTF-8 locale | 用 `paths.write_text()` / 显式 `encoding=` |
| `os.fork` | 用 `subprocess`（Windows 无 fork） |
| bash-only 脚本 | Python 脚本或同时提供 `.ps1` |

---

## 提交 PR 流程

1. fork 并新建分支：`git checkout -b feat/your-idea`
2. 写代码 + 加测试
3. `lumavest doctor` 确认隐私自检通过
4. `pre-commit run --all-files`
5. commit 信息参考 [Conventional Commits](https://www.conventionalcommits.org/)

```
feat(render): add LadderGrid component
fix(db): tighten WAL file permissions on Windows
docs(readme): add Windows PowerShell install instructions
chore(deps): upgrade httpx to 0.28
```

6. 提 PR，描述里说明：**改了什么 / 为什么 / 在哪些平台验证过**

---

## 新组件怎么加

1. 在 `lumavest/render.py` 加渲染函数 `def xxx_card(...) -> Panel`
2. 在 `render_widget()` 的 `match` 里注册 type
3. 在 `lumavest/db/schema.sql` 无需改——`widget_type` 是字符串字段
4. 补个 `tests/test_render_xxx.py`
5. 更新 README 的组件清单

---

## 行为准则

保持友善、直接、务实。技术问题可以直接争论，人身攻击不行。
