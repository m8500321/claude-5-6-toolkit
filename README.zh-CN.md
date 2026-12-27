<div align="center">

# Claude 5.6 Toolkit（Opus 5.6 / Sonnet 5.6 迁移、状态栏与安全护栏工具箱）

**面向 Claude Opus 5.6 & Sonnet 5.6（2026 年 12 月发布）与 Claude Code `2.1.358+` 的零依赖开源工具箱：破坏性参数一键迁移、512-token 95% 缓存状态栏、确定性 `PreToolUse` 安全网与精确整数 micro-USD 精算器。**

[![CI](https://github.com/m8500321/claude-5-6-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/m8500321/claude-5-6-toolkit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![在线交互工作台](https://img.shields.io/badge/在线工作台-GitHub_Pages-38bdf8.svg)](https://m8500321.github.io/claude-5-6-toolkit/)

[English](README.md) · **简体中文** · [在线交互工作台](https://m8500321.github.io/claude-5-6-toolkit/) · [可安装 Skill](.claude/skills/claude-56-migrate/SKILL.md)

![Claude 5.6 Toolkit 终端预览](docs/preview-statusline.svg)

</div>

---

## 为什么需要这个工具箱？

2026 年 12 月 21 日 Anthropic 发布的 **Claude Opus 5.6（`claude-opus-5-6`）** 与 **Claude Sonnet 5.6（`claude-sonnet-5-6`）** 带来了 **1M 上下文**、**512 token 极低缓存门槛** 以及 **95% 缓存读折扣**（Opus 5.6 仅 `$0.20/MTok`、Sonnet 5.6 仅 `$0.10/MTok`），但也引入了 **7 项极易踩坑的破坏性变更**：

| 5.6 破坏性变更 / 暗坑 | 旧版 5.5 / 4.x 写法 | 切到 5.6 后的真实报错 | 本工具自动处理 |
| --- | --- | --- | --- |
| **强制自适应思考** | `thinking: {"type": "enabled", "budget_tokens": 12000}` | **直接 HTTP 400** | 自动改写为 `thinking: {"type": "adaptive"}` + `output_config.effort` |
| **移除 `thinking.disabled`** | `thinking: {"type": "disabled"}` | **直接 HTTP 400** | 自动移除 `thinking` 并设置 `output_config: {"effort": "low"}` |
| **移除 `between_tools`** | `between_tools: false` | **直接 HTTP 400** | 自动剔除废弃字段 |
| **禁用采样控制参数** | `temperature` / `top_p` / `top_k` | **直接 HTTP 400** | 自动剥离采样参数 |
| **严格 Schema `nullable`** | `{"type": "string", "nullable": true}` | **直接 HTTP 400** | 自动转为标准联合类型 `{"type": ["string", "null"]}` |
| **中途切换 `effort` 破缓存** | 同一会话动态修改 `output_config.effort` | **整段 Prompt Cache 失效重算** | 静态扫描预警 + 精算器量化每轮多付金额 |
| **Claude Code 版本硬门控** | Claude Code `< 2.1.354` | **上游返回 HTTP 403** | `doctor` 自动体检本机 CLI 版本（推荐 `2.1.358+`） |

> 全程零第三方运行时依赖，支持 **Python 3.10+** 与 **Node 18+** 双运行时离线执行，并提供免安装纯前端 [在线交互工作台](https://m8500321.github.io/claude-5-6-toolkit/)。

---

## 快速上手

### 1. 一行命令安装 Claude Code 5.6 状态栏 + 安全护栏 Hook

**macOS / Linux：**

```bash
curl -fsSL https://raw.githubusercontent.com/m8500321/claude-5-6-toolkit/main/install.sh | bash
```

**Windows (PowerShell)：**

```powershell
irm https://raw.githubusercontent.com/m8500321/claude-5-6-toolkit/main/install.ps1 | iex
```

若想先只读预览 `~/.claude/settings.json` 合并结果而不写入：

```bash
git clone https://github.com/m8500321/claude-5-6-toolkit.git
cd claude-5-6-toolkit
python3 src/cli.py setup --theme aurora
```

### 2. 扫描项目代码 / 一键修复 5.5 报错请求体

```bash
# 扫描整个项目目录中的 5.6 破坏性参数与动态 effort 破缓存风险
python3 src/cli.py scan ./your-project

# 自动将旧版 5.5 JSON 请求体迁移为合法的 Claude 5.6 请求体
python3 src/cli.py migrate examples/legacy-55-payload.json

# 或使用零依赖 Node.js 版本
node bin/claude-56-toolkit.mjs migrate examples/legacy-55-payload.json
```

### 3. 审计本机 `~/.claude/projects/**/*.jsonl` 真实账单与缓存命中率

```bash
# 一键审计本机最近 7 天所有 Claude Code 会话（100% 离线，绝不上传日志，自动预警中转吃缓存）
python3 src/cli.py audit-sessions --days 7

# 或直接试跑内置示例日志
python3 src/cli.py audit-sessions examples/sample-claude-session.jsonl
```

### 4. 精确整数 micro-USD 模拟 512-Token 缓存与切换 Effort 罚金

```bash
python3 src/cli.py roi \
  --model claude-opus-5-6 \
  --turns 20 \
  --prefix-tokens 24000 \
  --effort medium \
  --effort-switches 2
```

### 4. 预览 3 套 Claude Code 5.6 状态栏主题

```bash
python3 src/cli.py statusline --demo --theme aurora
python3 src/cli.py statusline --demo --theme powerline --show-payg
python3 src/cli.py statusline --demo --theme minimal
```

---

## 核心功能模块

1. **Claude 5.6 破坏性变更扫描与自动迁移器（`src/migrator.py` / `bin/claude-56-toolkit.mjs`）**
   - 支持递归扫描 `.py`/`.ts`/`.js`/`.json`/`.yaml`/`.sh`/`.ps1` 与单条 JSON Payload 自动修复；
   - 按 `budget_tokens` 智能映射 5.6 `effort` 档位（`<=2048` → `low`，`<=8192` → `medium`，`<=24576` → `high`，`>24576` → `max`）。
2. **Claude Code 5.6 实时状态栏（`src/statusline.py`）**
   - 单行直观展示：`Opus 5.6 / Sonnet 5.6` + `[effort]`、1M/200K 上下文进度条、`❄ 缓存命中率` 与 **5 分钟 TTL 倒计时**、精确 micro-USD 会话开销（支持 `--show-payg` 并列显示官方 5 折参考价）、Git 分支与代码增删行数。
3. **确定性 `PreToolUse` 安全护栏 Hook（`hooks/safety_net.py`）**
   - 在工具调用边界确定性拦截（返回退出码 `2`）：`rm -rf /`、`rm -rf ~`、`Remove-Item -Recurse -Force`、`git reset --hard`、`git push --force main/master`、`git clean -fdx`，以及读取或外传 `.env`、`.ssh/id_rsa`、`.aws/credentials`、`secrets.json`；
   - 加 `--strict-ci` 可额外防止 Agent 未经确认静默篡改 `.github/workflows/`。
4. **可安装 Claude Code Skill（`.claude/skills/claude-56-migrate/SKILL.md`）**
   - 直接复制到你的项目 `.claude/skills/` 下，即可在 Claude Code 里用自然语言一键完成 5.6 兼容体检与配置部署。

---

## Claude 5.6 费率与缓存速查（2026 年 12 月）

| 模型 | 输入 / 1M | 输出 / 1M | 缓存读 / 1M | 5 分钟缓存写 / 1M | 最低缓存门槛 | 上下文 / 最大输出 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| **`claude-opus-5-6`** | `$4.00` | `$20.00` | **`$0.20`（省 95%）** | `$5.00` | **512 token** | 1M / 128K |
| **`claude-sonnet-5-6`** | `$2.00` | `$10.00` | **`$0.10`（省 95%）** | `$2.50` | **512 token** | 1M / 128K |
| `claude-opus-5-5` *(旧版)* | `$4.00` | `$20.00` | `$0.40`（省 90%） | `$5.00` | 1,024 token | 200K / 64K |
| `claude-sonnet-5-5` *(旧版)* | `$2.00` | `$10.00` | `$0.20`（省 90%） | `$2.50` | 1,024 token | 200K / 64K |

---

## 延伸实测指南与同系列 MIT 开源项目

- **Opus 5.6 & Sonnet 5.6 全景实测与避坑**：[Claude Opus 5.6 / Sonnet 5.6 深度评测与迁移指南](https://cchello.com/docs/claude-opus-5-6-sonnet-5-6?utm_source=github&utm_medium=oss&utm_campaign=claude_56_toolkit&utm_content=readme_zh_56_guide)
- **5.6 安全分类器粘性误拒恢复**：[Claude 5.6 对话粘性拒绝与静默降级排查手册](https://cchello.com/docs/claude-5-6-refusal-sticky-fix?utm_source=github&utm_medium=oss&utm_campaign=claude_56_toolkit&utm_content=readme_zh_refusal_fix)
- **2026 真实账单对比与官方原版 5 折按量方案**：[Claude API 2026 定价与中转站吃缓存实测审计](https://cchello.com/docs/claude-api-pricing-2026?utm_source=github&utm_medium=oss&utm_campaign=claude_56_toolkit&utm_content=readme_zh_pricing)（适合不想交 `$100–$200/月` 订阅费、希望在官方验签原版 `Claude Desktop 20.3155.1` + `Code 2.1.358` 上用原生 512-token 缓存与 5 折按量计费的开发者参考）

### 同系列 MIT 开源矩阵

- [`claude-cost-benchmark-2026`](https://github.com/m8500321/claude-cost-benchmark-2026) — 整数 micro-USD 20 轮缓存 ROI 基准测试 CLI
- [`claude-desktop-mcp-templates`](https://github.com/m8500321/claude-desktop-mcp-templates) — 最小权限 MCP JSON 模板、防泄密钩子与零依赖校验器
- [`claude-desktop-cn-toolkit`](https://github.com/m8500321/claude-desktop-cn-toolkit) — Claude 桌面版中文环境只读体检与排错工具台
- [`claude-cowork-cn-workflows`](https://github.com/m8500321/claude-cowork-cn-workflows) — 8 套 Cowork 中文工作流蓝图与可安装 `SKILL.md`

## 开源协议

[MIT](LICENSE)
