# LumaVest 部署指南

> **语言:** [English](DEPLOY.md) | **简体中文**

本文档只讲「怎么装、怎么配、怎么打包」。项目理念与架构见 [README.md](README.zh-CN.md)，安全与隐私模型见 [SECURITY.md](SECURITY.zh-CN.md)。

> LumaVest 是**本地优先**的 CLI 工具。默认所有数据写在操作系统标准用户目录，**不落在仓库目录内**，因此不需要服务器，也不需要数据库运维。

---

## 1. 环境要求

| 依赖 | 版本 | 说明 |
|---|---|---|
| Python | 3.10+ | 后端与 CLI |
| Node.js | 18+ | 仅构建 Web 前端 / 打包桌面版时需要 |
| npm | 随 Node | 同上 |

浏览器/桌面模式需要 `web` 或 `desktop` 扩展；纯 CLI 模式不需要 Node。

---

## 2. 源码安装（开发 / CLI 用）

```bash
git clone https://github.com/mohui1999/LumaVest.git
cd LumaVest

# macOS / Linux
python3 -m venv .venv && source .venv/bin/activate

# Windows (PowerShell)
# python -m venv .venv
# .\.venv\Scripts\Activate.ps1

# 纯 CLI
pip install -e .

# CLI + Web 看板（推荐）
pip install -e ".[web]"

# 含 Agent 编排能力（体积较大，按需）
pip install -e ".[agents,web]"
```

若浏览器模式报缺少 WebSocket 依赖，安装 `pip install -e ".[web]"` 后重启 `lumavest web`。

### 初始化

```bash
lumavest init          # 建目录 + 收紧权限 + 建表
lumavest doctor        # 环境 + 隐私自检
```

`lumavest init` 会在标准用户数据目录创建文件，**永远不会写在工作目录下**（避免误入 git）：

| 平台 | 数据目录 |
|---|---|
| macOS | `~/Library/Application Support/lumavest` |
| Windows | `%LOCALAPPDATA%\lumavest\lumavest` |
| Linux | `~/.local/share/lumavest` |

### 配置

```bash
# 1. 配 LLM（密钥写入 0600 凭据文件，不进仓库）
lumavest config set-key "sk-xxxx" \
  --base-url "https://api.deepseek.com/v1" \
  --deep deepseek-v4-pro --fast deepseek-flash

# 2. 配你自己的组合数据源（可选；不配也能用 CSV / mock）
lumavest config set-source "https://<your-host>/api/backend" --token "<TOKEN>"

# 3. 验证
lumavest doctor
```

任何 OpenAI 兼容接口均可接入（DeepSeek / 通义 / GLM / Grok / Ollama / vLLM）。完整环境变量键名见 [.env.example](.env.example)（**只有键名，不含真实值**）。

---

## 3. 运行

```bash
lumavest web                     # 浏览器模式，默认 http://127.0.0.1:8080
lumavest web --port 8787        # 自定义端口
lumavest sync                     # 同步持仓/交易/股息到本地库
lumavest positions                # 查看持仓（涨红跌绿）
lumavest positions --json         # JSON 输出，方便管道给 jq
lumavest quote AAPL MSFT 0700.HK  # 实时行情（多源故障转移 + 60s 缓存）
lumavest alert add NVDA 142 --type above
lumavest alert check
lumavest export trades -f csv     # 导出（带 BOM，Excel 直接打开不乱码）
lumavest stats                    # 本地库统计
lumavest shell                    # 直接进 sqlite3 查库
```

其他入口：

```bash
lumavest-app          # pywebview 桌面窗口
lumavest-worker       # 远程 durable worker
lumavest-app-server   # 跨进程 LASP 事件服务
```

**网络安全**：默认服务只监听本机回环地址。`--host 0.0.0.0` 会让局域网设备可访问，但当前单人本地版没有登录鉴权，**不建议在不可信网络中使用**。若确需远程访问，请置于反向代理 + OIDC/JWT 之后（可选依赖见 `pyproject.toml` 的 `app-server-oidc`）。

---

## 4. 打包桌面 / 便携版

仓库提供三个跨平台打包脚本，产物统一输出到 `dist_pkg/`：

### macOS（生成 .dmg）

```bash
./scripts/build_macos.sh
# 产物：dist_pkg/LumaVest.dmg
```

### Linux（生成 tar.gz 便携目录）

```bash
./scripts/build_linux.sh
# 产物：dist_pkg/LumaVest-linux-<arch>.tar.gz
# 桌面运行: dist/LumaVest/LumaVest
# 浏览器运行: dist/LumaVest/run-web.sh
```

### Windows（生成 exe / 安装包）

```powershell
.\scripts\build_windows.ps1
# 产物：dist_pkg\LumaVest.exe
# 安装 Inno Setup 后会额外生成安装包（packaging\LumaVest.iss）
```

三个脚本都会先建 `.build-venv`、安装 `.[desktop,build]`、执行 `npm ci && npm run build`，再用 PyInstaller（`packaging/lumavest.spec`）打包。打包产物全部被 `.gitignore` 排除，不会进仓库。

---

## 5. 开发 / 贡献

```bash
pip install -e ".[dev,web]"
pre-commit install

ruff check .
mypy lumavest
pytest
```

CI 配置在 `.github/workflows/`。提交前请确保 `lumavest doctor` 通过，且无任何真实持仓、域名、API Key 入库。

---

## 6. 从旧仓库迁移数据

LumaVest 的数据全部在用户目录的本地库里，与代码仓库解耦。升级或换机器时，只需备份对应用户数据目录（见第 2 节表格），无需迁移仓库内文件。
