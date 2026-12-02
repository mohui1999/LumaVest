# 安全与隐私政策

> **语言:** [English](SECURITY.md) | **简体中文**

## 威胁模型

LumaVest 是**开源**项目，同时又要处理高度敏感的**个人金融数据**。
这两件事天然冲突，所以本项目把所有防护都做进默认行为，而不是让用户自己配。

我们假设以下情况一定会发生，并提前防御：

| 风险场景 | 默认防护 |
|---|---|
| 误把本地数据 `git add .` 提交 | 数据目录在系统标准位置，永远不在仓库内；`.gitignore` 额外排除 `*.db` |
| API Key 写进代码后被 commit | 密钥只能来自环境变量或 `credentials.toml`；pre-commit 装了 `detect-secrets` |
| 诊断信息泄漏凭据 | `_safe_err()` 对所有错误信息做脱敏；`config.redacted()` 打码后才允许打印 |
| 配置文件被同机其他用户读取 | 创建后立刻 `chmod 0600`（Windows 用 icacls 移除继承） |
| 误参与遥测 | `telemetry` 默认 `false`，且本项目**没有任何**上报代码 |

---

## 数据存储位置

数据**永不使用**当前工作目录（cwd），避免任何时候 `git add .` 误伤。

| 平台 | 数据目录 | 配置目录 |
|---|---|---|
| macOS | `~/Library/Application Support/lumavest` | `~/Library/Application Preferences/lumavest` |
| Windows | `%LOCALAPPDATA%\lumavest\lumavest` | `%APPDATA%\lumavest` |
| Linux | `~/.local/share/lumavest` | `~/.config/lumavest` |

运行 `lumavest config path` 可查看你机器上的实际路径。

---

## 权限要求

```
数据目录                0700   仅属主可读可写可执行
数据库 / 缓存           0600   仅属主可读写
config.toml            0600   仅属主可读写（不含密钥）
credentials.toml       0600   ← 唯一存密钥的地方
导出文件                0600
```

Windows 下调用 `icacls <path> /inheritance:r /grant:r <user>:(OI)(CI)F`。
若 `icacls` 不可用则静默降级 —— Windows 用户目录本身已有 ACL 隔离。

随时用以下命令复查：

```bash
lumavest doctor
```

它会检查：Python 版本、目录权限、数据库状态、**仓库内敏感文件扫描**。

---

## 配置与密钥的分层

```
环境变量  LUMAVEST_LLM__API_KEY          优先级最高，适合 CI
    ↓
credentials.toml  (~/.config/lumavest/)  仅存密钥，0600
    ↓
config.toml       (~/.config/lumavest/)  仅存非敏感偏好，0600
    ↓
代码内默认值                             不含任何真实值
```

**规则：一切敏感值都不写进 `config.toml`，也不写进代码。**

---

## 本仓库不允许出现的内容

提交前请自查，出现以下任一项的 PR 会被直接关闭：

- ❌ 任何 API Key / Token / 密码
- ❌ 任何个人自托管域名、内网 IP、服务器地址
- ❌ 任何真实持仓、交易记录、账户余额
- ❌ 任何邮箱、手机号、真实姓名
- ❌ 含上述内容的 `.env`、`*.db`、截图、日志文件

---

## 报告安全问题

如果发现 LumaVest 本身存在可能泄漏用户数据的缺陷，请**不要**开公开 issue。

请通过 [GitHub Security Advisories](https://github.com/mohui1999/LumaVest/security/advisories)
私密报告。我们会在 72 小时内响应。

---

## 使用者的自我责任

1. 本项目**不会**替你做任何交易，只输出分析。
2. 所有分析基于你提供的数据与第三方公开行情，**准确性无法保证**。
3. LLM 会幻觉。**任何数字在使用前请用 `lumavest doctor` 与组件内的 `ⓘ 溯源` 复核。**
4. 投资决策与后果完全由你个人承担。
