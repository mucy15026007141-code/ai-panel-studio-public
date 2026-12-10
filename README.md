# AI Panel Studio

**基于多 AI Agent 协作的智能圆桌讨论平台。**

输入一个议题，邀请具有不同职业与立场的虚拟专家，在主持人引导下展开中文讨论。你可以实时观察发言、共识、分歧及其引用来源，最后获得讨论总结。

项目面向个人 AI 应用开发与技术学习，关注生成式 AI 的协作编排、内容发布约束、实时数据一致性和可测试性。这里的 Agent 是由同一 DeepSeek 模型适配器驱动的角色，不是多个独立模型或真实专家。

[快速启动](#快速启动) · [核心实现](#核心技术实现) · [测试](#测试说明) · [工程文档](#工程文档)

## 核心功能

| 功能 | 当前能力 |
| --- | --- |
| 动态阵容 | 根据议题生成 1 位主持人、2–6 位专家；默认 4 位专家，确认后开始 |
| 多角色讨论 | 主持人开场、追问和串联；专家按参与意向与后端仲裁发言 |
| 实时演播厅 | 嘉宾状态、公开关注点、现场 Transcript 与讨论要点同步更新 |
| 可追溯提炼 | 每条共识或分歧至少引用本场两位不同专家的已提交发言，点击引用定位原文 |
| 结束与回退 | 按发言条数、时限或无候选结束；总结失败时展示明确标注的“自动整理” |
| 独立房间 | 讨论上下文、持久化、事件与前端状态按讨论 ID 隔离 |
| 连接恢复 | 快照游标、SSE 重放、事件去重与缺口恢复 |
| 响应式界面 | 桌面三栏独立滚动，窄屏切换嘉宾、发言和要点区域 |

## 项目截图

**以下均为 Mock 模式的脚本演示截图，不代表真实模型响应或输出质量。** 演示文本和人物均为示例。

### 圆桌大厅

![Mock 模式圆桌大厅](docs/images/lobby.jpg)

### 阵容确认

![Mock 模式阵容确认](docs/images/lineup.jpg)

### 讨论演播厅

![Mock 模式演播厅](docs/images/room.jpg)

## 技术栈

| 层次 | 技术与用途 |
| --- | --- |
| 前端 | React、TypeScript、Vite、React Router、Tailwind CSS、Lucide、本地 SVG |
| 后端 | Python、FastAPI、Pydantic、httpx、Uvicorn |
| 数据与通信 | SQLite（WAL、外键、短事务）、HTTP、Server-Sent Events |
| 业务模型 | DeepSeek Flash（代码中的模型 ID 为 `deepseek-flash`） |
| 测试 | Pytest、Vitest、Playwright、TypeScript 类型检查 |

依赖解析版本以 `frontend/package-lock.json` 和后端 requirements 为准。当前验证环境为 Windows、Python 3.13、Node.js 24、npm 11；其他系统可使用相应 venv 命令，但不把未实测系统列为已通过。

## 系统架构

```mermaid
flowchart LR
    Browser[React 页面与房间状态] -->|同源 /api| Proxy[Vite 开发代理]
    Proxy --> API[FastAPI HTTP 与 SSE]
    API --> Engine[房间任务与混合调度]
    API --> DB[(SQLite 快照与事件)]
    Engine --> DB
    Engine --> Model[DeepSeek 模型适配器]
    Model --> Provider[DeepSeek API]
```

模型调用在事务外执行，业务变化和公开事件在同一短事务提交。客户端先读取快照，再从 `last_event_id` 续接事件。后端为本机单 worker 设计，不包含分布式任务队列或公网运维能力。

## 核心技术实现

1. **模型意向 + 确定性仲裁。** 一次征询整批专家的 `raise_hand/jump_in/add/rebut/pass` 意向，后端按相关度、近期发言、累计发言数和座位顺序选人，避免固定轮流发言。
2. **发布前校验。** 阵容、角色、动作、目标发言和文本格式受结构约束；模型语义核验实际发言是否符合所选意向。失败候选不落库、不计数、不发布，重试次数与时间预算有限。
3. **有证据的要点。** 校验引用均来自本场至少两位不同专家的已提交发言，再核验观点关系及支撑性；证据不足时允许共识、分歧为空。语义核验仍可能误判，不能保证消除幻觉。
4. **事务事件与断线恢复。** SQLite 同步保存公开视图和事件，EventSource 使用游标重放；前端去重、检测房间及序号缺口并恢复快照。
5. **有边界的生命周期。** 讨论最多 180 秒或 2×专家人数条已提交专家发言，总结另有 20 秒预算；错误保留已提交内容，失败总结回退为已核验要点的自动整理。

实现位置、取舍和限制见 [核心工程说明](docs/ENGINEERING.md)。

## 快速启动

先克隆独立公开仓库：

```powershell
git clone https://github.com/mucy15026007141-code/ai-panel-studio-public.git
cd ai-panel-studio-public
```

以下命令从仓库根目录开始，在 **Windows PowerShell** 中执行。首次安装依赖、浏览器和调用真实模型需要网络。

### 先体验：无密钥 Mock 模式

```powershell
cd frontend
npm.cmd ci
$env:VITE_DATA_SOURCE = 'mock'
npm.cmd run dev -- --port 5173 --strictPort
```

打开 [本地圆桌大厅](http://127.0.0.1:5173/)。Mock 使用浏览器 localStorage 与脚本时间线，无需后端；不同议题可能复用预设脚本，不能作为实时模型分析结果。

### 真实模型模式

终端 A：安装并启动后端。

```powershell
cd backend
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m panel_studio.init_db
$env:DEEPSEEK_API_KEY = [pscredential]::new('DeepSeek', (Read-Host 'DeepSeek API Key' -AsSecureString)).GetNetworkCredential().Password
& .\.venv\Scripts\python.exe -m uvicorn panel_studio.main:app --host 127.0.0.1 --port 8000
```

终端 B：连接后端的前端。

```powershell
cd frontend
npm.cmd ci
$env:VITE_DATA_SOURCE = 'http'
$env:API_PROXY_TARGET = 'http://127.0.0.1:8000'
npm.cmd run dev -- --port 5173 --strictPort
```

打开 [大厅](http://127.0.0.1:5173/)，发起议题、确认阵容后进入演播厅。初始化包含 5 组 `draft` 预设，每组 1 位主持人及 4 位专家；草稿不进入大厅，预览地址见 [预设使用说明](docs/PRESETS.md)。缺少密钥时，读取预设和快照仍可用，创建或启动真实讨论返回 `503 MODEL_NOT_CONFIGURED`。

Ctrl+C 停止各服务；停止后执行 `Remove-Item Env:DEEPSEEK_API_KEY`，或关闭输入过凭据的终端。不要在命令历史、前端配置或文档中写真实密钥。

### 环境变量

| 变量 | 使用位置 | 默认值与说明 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` | 后端进程 | 无默认凭据；仅用于服务端供应商请求 |
| `AI_PANEL_DB_PATH` | 后端进程 | `backend/data/panel-studio.sqlite3`（相对仓库根的默认位置）；自定义相对路径按进程工作目录解析 |
| `VITE_DATA_SOURCE` | 前端构建/开发 | `http` 使用后端，其余值使用 Mock |
| `API_PROXY_TARGET` | Vite 开发服务 | `http://127.0.0.1:8000`，仅用于 `/api` 代理 |
| `PLAYWRIGHT_BROWSERS_PATH` | 测试工具 | README 使用 `0`，将测试浏览器安装到项目依赖目录 |

[后端示例](backend/.env.example)仅供参考，后端**不自动加载 `.env`**，按上面的 PowerShell 命令设置进程环境；[前端示例](frontend/.env.example)可复制为 `frontend/.env.local`，由 Vite 加载，修改后重启服务。所有前端配置均应视为公开信息。

真实模型模式会将议题、虚拟角色及本场公开讨论上下文发送到 DeepSeek；不要输入不适合传给供应商的数据。模型密钥只保留在后端。当前无鉴权与限流，请保持服务只监听本机。

## 测试说明

后端：

```powershell
cd backend
& .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
& .\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --basetemp .pytest-tmp --tb=short
```

前端与 E2E（确保已安装后端开发依赖）：

```powershell
cd frontend
npm.cmd test
npm.cmd run build
$env:PLAYWRIGHT_BROWSERS_PATH = '0'
& .\node_modules\.bin\playwright.cmd install chromium
npm.cmd run test:e2e
```

`build` 执行 TypeScript 检查和 Vite 生产构建。静态产物本身不包含 API 服务器。当前 Vite 的 `preview` 会[继承 `server.proxy`](https://vite.dev/config/preview-options.html#preview-proxy)，可在后端单独运行、代理目标正确时作本机预览；静态托管时仍需另外配置 API/SSE 路由，不能把本地预览当作完整生产部署。

Playwright 自动启动 18190/15190 端口的真实 FastAPI 与 Vite，使用临时 SQLite、真实 SSE 和确定性模型替身。覆盖正常流程、人数边界、两场隔离、断线续接、发布边界、模型失败、总结回退和响应式布局；真实模型连通及质量验证另行记录。当前结果见 [验证记录](docs/PROGRESS.md)。

2026-12-10 在新目录安装依赖后的验证结果：

| 后端 | 前端 | E2E | TypeScript / 生产构建 |
| --- | --- | --- | --- |
| 128 项通过 | 13 项通过 | 14 项通过，无重试 | 通过 |

测试数量与基线一致，未删除或改写有效测试。本轮未调用真实 DeepSeek；依赖漏洞查询当日未报告候选环境的已知漏洞，不能据此保证未来持续安全。

## 工程文档

| 文档 | 内容 |
| --- | --- |
| [PRD](docs/PRD.md) | 功能边界、F01–F10 与 R1–R5 规则 |
| [架构](docs/architecture.md) / [ER](docs/ER.md) | 模块职责、调度、持久化与关系 |
| [API](docs/API.md) / [前端](docs/FRONTEND.md) | HTTP/SSE 契约、页面和状态流 |
| [核心实现](docs/ENGINEERING.md) | 技术取舍、失败处理与可测试性 |
| [项目与贡献说明](docs/PROJECT_PROFILE.md) | 技术亮点、AI 辅助边界与技术交流问题 |
| [第三方声明](docs/THIRD_PARTY.md) / [公开准备](docs/PUBLICATION.md) | 依赖许可与项目授权状态 |

## 当前边界与后续方向

当前没有账号、公网托管、多进程调度、录制回放或历史检索界面。下一步可考虑去重长引文输入、扩充真实模型验证样本和改善运行诊断；这些属于后续方向，不是已完成功能。

项目采用 Codex 辅助开发，代码生成、方案确认、人工审核与自动测试的责任分别说明，不宣称全部人工手写。本项目采用 [MIT License](LICENSE)，版权署名见许可证；第三方组件保留各自许可声明。
