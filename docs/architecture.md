# AI Panel Studio 技术架构

状态为已确认。产品规则见 [PRD](PRD.md)，存储和接口分别以 [ER](ER.md) 和 [API](API.md) 为准。

## 1. 技术选型

| 层 | 技术 | 来源 |
|---|---|---|
| 前端 | React、TypeScript、Vite | 已确认 |
| UI | Tailwind CSS、Lucide 图标和本地 SVG。演播厅采用响应式面板。 | 已确认 |
| 后端 | Python、FastAPI | 已确认 |
| 持久化与传输 | SQLite、SSE | 已实现 |
| 模型与调度 | DeepSeek Flash，专家语义意向和后端规则混合调度 | 已确认 |
| 测试 | Pytest、Vitest、Playwright | 已确认 |

SQLite 单次写事务较短，模型调用在事务外执行。各房间独立运行，部署为本机单 FastAPI worker。前端开发服务通过 Vite `/api` 代理同源访问 API 与 SSE，两个服务默认监听回环地址。

```mermaid
flowchart LR
    UI["React 页面与房间状态"] -->|同源 API 和 SSE| VITE["Vite API 代理"]
    VITE --> API["FastAPI HTTP 路由和 SSE"]
    API --> ROOM["讨论服务与房间任务"]
    API --> STORE["SQLite 存储访问层"]
    ROOM --> STORE
    ROOM --> MODEL["DeepSeek Flash 适配器"]
```

## 2. 模块边界

| 模块 | 责任 |
|---|---|
| 前端页面与组件 | 讨论列表、发起和阵容预览、演播厅。演播厅由专家小窗、Transcript、共识与分歧、总结组成。组件、布局、交互、Mock 与状态流见 [前端设计与验证](FRONTEND.md)。 |
| 前端房间状态 | 单次快照初始化后折叠 SSE 事件。用事件序号去重，按房间 ID 隔离，切换房间或卸载时关闭旧订阅。首页每 3 秒拉取进行中列表，离开首页时停止刷新。 |
| HTTP 与 SSE | 校验请求，返回公开数据与稳定错误码。每个连接只查询对应房间已提交的事件。 |
| 讨论服务 | 生成草稿、确认开始、执行房间生命周期与时限、保证重复开始只创建一个任务。 |
| 调度与模型适配 | 将房间内上下文构造成模型输入，验证意向、发言、要点和总结，用后端规则选择下一位发言人。 |
| 存储访问 | 管理 SQLite 连接与短事务，原子保存视图变化和同批公开事件。 |

## 3. 混合调度（已确认）

采用一次批量征询，每位专家返回一条角色化意向，后端做确定性仲裁。发言校验与提炼证据分别按 PRD R5、R4 执行。

1. 确认开始后，先由主持人生成开场。每次征询输入包含该房间议题、固定阵容、已提交 Transcript 和当前要点。MVP 的发言总量有上限，可传入本场完整公开 Transcript，并为输入和输出设置上限。主持人开场、追问和串联也控制为 1–2 句。
2. 一次征询对每位专家返回一个意向，动作限定为 `raise_hand`、`jump_in`、`add`、`rebut`、`pass`。所有专家均提供面向观众的一句话关注点，非 `pass` 另给相关度 1–3。`add` 和 `rebut` 必须给出一个目标发言序号，解析为本场 Transcript 中已提交且包含具体观点的发言。校验专家身份、完整性、范围和关注点。初始关注点取自阵容立场，征询后对有变化的专家持久化 `public_focus` 并发布 `guest.status`。候选动作、目标序号和相关度只用于本轮计算。
3. 过滤 `pass` 和无有效目标的 `add`、`rebut` 后按相关度降序。相关度相同时优先选择上一条专家发言人以外的候选，再按已提交专家发言数升序，最后按阵容顺序打破平局。该顺序也适用于只有上一位发言人申请的情况。无候选分支和主持人中途串联按 PRD R2 执行。
4. 公开选中专家的 `preparing`，用选中意向、目标发言（如适用）和本场 Transcript 生成该专家的 1–2 句发言。后端校验格式和目标归属，模型适配层按实际文本与目标观点核对 R5 的语义要求。通过后才在同一事务提交 `speaking` 和消息，依次产生 `guest.status` 与 `message.created`。未通过的内容不落库、不发布、不计入发言条数、不用于提炼，沿用第 6 步的重试与失败处理。主持人的开场、追问或串联按主持身份提交。
5. 发言提交后先检查时间与条数上限。未到运行截止且本场至少有两位不同专家提交过发言时，才调用模型提炼共识与分歧。后端按本场序号解析 `source_seqs`，校验序号不重复、至少涉及两位不同专家，且所有引用均为本场已提交的真实专家发言。模型适配层对照引用原文核对共识的相同或相近语义、分歧的明确冲突，以及归纳是否有证据支撑。弃用未通过校验的条目，合法的空数组参与快照替换。提炼结束时将选中专家恢复为 `idle` 并保留最近的公开关注点，提炼快照变化才发出 `insights.updated`。然后根据 PRD R2 执行中段串联、下轮征询或总结。总结在归纳共识或分歧时使用已校验要点。
6. 讨论执行中的单次模型请求最多 10 秒，并受当下剩余预算约束。校验失败、模型暂时不可用或单次调用超时最多重试一次，重试计入总时限。后端使用单调时钟，根据 PRD R2 在时间检查点决定是否立即总结，或在截止前锁定 `turn_limit` 并尝试末轮提炼。未满足结束条件时，仍无法恢复的开场、调度、发言或提炼错误进入 `failed`。总结失败时按 PRD R2 生成回退总结。总结以 `summary.ready` 单独发布。

模型按角色返回受控数据，公开字段用允许列表构建。DeepSeek 请求由后端发出，使用 `deepseek-flash`，显式关闭 thinking。结构化调用请求 JSON 输出并对结果做字段及语义校验。模型原始响应、`reasoning_content`、竞逐数据、提示词和密钥均不进入公开数据或日志。后端通过 `DEEPSEEK_API_KEY` 读取运行凭证。联通、额度、耗时与输出稳定性验证见 [PROGRESS.md](PROGRESS.md)。[DeepSeek Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/)

## 4. 并行、恢复与 SSE

- 同一进程内每个已启动房间有一个任务。按房间串行推进，不同房间可并发等待模型 I/O。以房间 ID 隔离任务、模型输入、SQL 读取和 SSE 游标。关掉观察连接只清理订阅。
- 开始操作在事务内条件更新 `draft → running`。仅首次更新成功时创建任务。“状态已提交、任务未成功创建”的路径落为 `failed`。成功生成模型总结或回退总结后，同一事务保存结果并转为 `completed`。进程重启时，FastAPI lifespan 将遗留的 `running` 和 `summarizing` 标成 `failed`。房间状态变化均写入 `discussion.status`。重启后保留已提交内容。
- 以 SQLite 事件表为唯一重放来源。浏览器先取同一读事务内的快照和 `last_event_id`，再按 [API](API.md) 订阅游标之后的事件。SSE 迭代器在空闲时每 500 毫秒查一次该房间的新事件，发送无 ID 心跳，终态事件交付后结束。浏览器原生重连使用 `Last-Event-ID`。
- SQLite 启用 WAL、每连接开启外键和有限的忙等待。每次查询或写入结束立即释放事务，异步 API 通过线程卸载同步数据库调用。业务日志只记录讨论 ID、环节、分类原因、供应商状态码等诊断元数据，不记录原始提示词或响应。

通过 Context7 实际核对了 FastAPI 流式响应和 lifespan、React Effect 的订阅清理、SQLite WAL 与外键行为。SSE 端点先校验讨论和游标，再决定返回普通 HTTP 响应、`204` 或由 `StreamingResponse` 发送的 SSE 流。资料核验与实际测试分开记录，当前回归结果见 PROGRESS。[FastAPI StreamingResponse](https://fastapi.tiangolo.com/advanced/custom-response/#streamingresponse) · [FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/) · [React Effect](https://react.dev/reference/react/useEffect) · [SQLite WAL](https://www.sqlite.org/wal.html) · [SQLite 外键](https://www.sqlite.org/foreignkeys.html) · [EventSource 规范](https://html.spec.whatwg.org/multipage/server-sent-events.html) · [Vite 代理](https://vite.dev/config/server-options.html#server-proxy)

## 5. 验证策略

| 层 | 回归范围 |
|---|---|
| Pytest | 嘉宾数量与角色校验、意向仲裁、下表中的证据与发言校验、无候选分支、时间与条数边界、失败恢复、并发确认、SQLite 跨场引用与 SSE 补发。TDD 从核心逻辑的失败用例开始。 |
| Vitest | 事件归并、重复事件去重、空要点快照清空对应面板、终态处理、切换讨论清理订阅和页面状态。 |
| Playwright | 实际前端、实际 FastAPI、真实 SQLite 与 SSE，只在后端以测试适配器替换模型。覆盖从生成到总结、第二观察者加入、并行两场、断线恢复、讨论中由空证据转为有效要点、无效发言未出现在 Transcript、窄屏与宽屏滚动、无公开私密推理。真实模型 smoke test 单独记录。 |

### R4、R5 回归验收

| 用例 | 预期结果 |
|---|---|
| 两位不同专家在本场分别主张同一观点，措辞相同或相近 | 接受共识，`source_seqs` 能解析为两位专家各自的真实发言。 |
| 两位不同专家在本场对同一判断给出明确相反的立场 | 接受分歧。两人只是关注不同角度或未明确冲突时，分歧为空。 |
| 引用仅有一位专家、同一条发言重复、主持人的话、未提交文本、虚构序号或跨场发言 | 拒绝不合格条目。同一结果中的合法条目仍可保留，无合法条目的类别返回空数组。 |
| 证据不足，或总结试图把单人观点归纳为共识或分歧 | 该归纳不作为总结中的共识或分歧。 |
| 选中 `rebut` 或 `add`，发言针对目标分别作出反驳或提供实质补充 | 通过校验后才提交和发布。另验证 `raise_hand` 贴合当轮关注点、`jump_in` 回应当前观点或问题、`pass` 无发言。 |
| `rebut` 或 `add` 缺少有效目标，或生成内容跑题、仅复述、与选中行为不符 | 无有效目标的候选不进入仲裁。生成校验失败走已有重试规则，失败文本无消息、无 `message.created`、不计入条数或证据。 |

语义正反例用于核对语义判定、发布门槛和拒绝分支。测试适配器支撑确定性流程回归，真实模型对同类样例的表现单独验证。

多进程调度、跨设备共享、外部任务队列和录制回放属于后续范围。
