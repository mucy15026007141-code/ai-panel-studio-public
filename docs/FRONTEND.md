# 前端设计与验证

当前前端包含大厅、议题设置、阵容确认和演播厅。产品规则以 [PRD](PRD.md) 为依据，数据类型和事件以 [API](API.md) 为依据。

## 运行

从项目目录进入 `frontend`，使用 Node.js 24 和 npm 执行。

```powershell
cd frontend
npm ci
npm run dev
```

默认以 Mock 模式启动在 [本地演播厅](http://127.0.0.1:5173/)。`npm test` 运行 Vitest，`npm run build` 执行 TypeScript 检查与 Vite 生产构建。

接入后端时，在 `frontend/.env.local` 设置以下配置并重新启动 Vite。浏览器始终通过同源 `/api` 访问，不需要模型凭证。

```dotenv
VITE_DATA_SOURCE=http
API_PROXY_TARGET=http://127.0.0.1:8000
```

## 视觉与页面布局

界面采用深蓝灰底色、现代无衬线字体、细边框与浅蓝主操作。首页和议题页共用本地 SVG 圆桌插画，演播厅以 Transcript 为阅读核心。

嘉宾头像由本地 SVG 根据嘉宾 ID 稳定生成，并在阵容确认、嘉宾栏和 Transcript 中共用。角色颜色仍来自接口。发言时高亮嘉宾卡和本条 Transcript，准备发言用黄色提示，待机弱化。共识区域用青绿色，分歧区域用琥珀色。状态过渡遵循系统减少动画设置。

| 页面 | 路由 | 布局与交互 |
|---|---|---|
| 圆桌大厅 | `/` | 紧凑的宣传区域，左侧主文案与发起入口，右侧圆桌人物插画，下方为进行中讨论列表。阵容列显示列表接口提供的专家人数。 |
| 发起讨论 | `/discussions/new` | 议题输入与专家人数选择。议题按去除首尾空白后的 Unicode 码点计数，人数 2–6，默认 4。窄屏把主空间留给表单。 |
| 阵容确认 | `/discussions/:id/confirm` | 主持人与议题置顶，专家卡片展示姓名、职业、颜色和立场。返回调整保留输入，确认才开始。窄屏为两列专家卡片。 |
| 演播厅 | `/discussions/:id` | 桌面与超宽屏为嘉宾阵容、现场 Transcript 和讨论要点三栏。每栏内部滚动。920px 及以下显示分区切换，选择一栏阅读。引用按钮切到发言栏、滚动并聚焦对应发言。 |

## 组件与数据职责

| 模块 | 职责 |
|---|---|
| `main.tsx`、`ui/studio-ui.tsx` | 注册路由和全局导航，复用头像、回退入口、状态显示、面板标题及加载／失败反馈。 |
| `ui/portraits.tsx` | 本地 SVG 人物和圆桌插画。嘉宾头像仅依赖 ID，不发起图像请求。 |
| `pages/LobbyPage.tsx` | 每 3 秒刷新当前讨论列表，离开页面时取消请求与计时器。 |
| `pages/SetupPages.tsx` | 校验议题和人数、请求草稿、显示阵容、保留调整输入、发起开始请求。 |
| `pages/RoomPage.tsx`、`ui/room-panels.tsx` | 组织演播厅、分区切换和引用定位；嘉宾、Transcript、讨论要点各自渲染。 |
| `data/contract.ts`、`data/gateway.ts` | 维护公开 DTO 和 `DiscussionGateway`。集中切换 Mock 与 HTTP／SSE 适配器。 |
| `data/mock-gateway.ts`、`mock-timeline.ts`、`scenarios.ts` | 使用浏览器本地存储和可重放的时间线模拟草稿、阵容、发言、要点、总结与中断。三个样例房随大厅刷新补充。新讨论使用按议题类别选择的脚本，播放速度经缩短以便复核。 |
| `data/http-gateway.ts`、`use-discussion.ts`、`room.ts` | 用公开 REST 路径和 EventSource 读取真实接口。房间 Hook 管理连接，归并函数按 ID 和游标处理快照与事件。 |

## 状态流转

```mermaid
flowchart LR
    Form["议题表单"] -->|POST discussions| Draft["draft 阵容确认"]
    Draft -->|返回调整| Form
    Draft -->|POST start| Running["running 演播厅"]
    Lobby["大厅进行中列表"] -->|只读观察| Running
    Running --> Summarizing["summarizing 生成总结"]
    Summarizing --> Completed["completed 保留总结"]
    Running --> Failed["failed 保留已提交发言"]
    Summarizing --> Failed
```

进入演播厅先读取快照，再以 `last_event_id` 订阅本场事件。归并函数忽略其他房间和重复事件，发现缺口时重新读取快照。终态或离开页面后关闭订阅。HTTP 适配器保留原生 EventSource 的重连语义。Mock 适配器按同样的公开类型和游标补发事件，观察端离开不影响时间线推进。

Mock 要点只引用本场不同专家的已提交发言。脚本包含明确赞同、反驳和补充的样例，证据不足时保留空数组。R4、R5 的结构与模型语义校验由后端负责，前端展示已提交结果。

## 验证方式

Vitest 检查状态归并与订阅恢复；Playwright 通过真实 FastAPI、SQLite、SSE 验证创建、观看、总结、刷新、两场隔离及 390/1440/2560 布局。外部模型使用替身，不能代表真实供应商输出质量。

README 中的截图为明确标注的 Mock 演示。最新结果与手工目检范围见 [PROGRESS](PROGRESS.md)。
