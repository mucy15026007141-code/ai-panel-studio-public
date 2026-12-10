# AI Panel Studio API 契约

本契约描述当前本地应用的 HTTP 与 SSE 接口。业务边界见 [PRD](PRD.md)，持久化见 [ER](ER.md)。

## 1. 约定

- 基路径为 `/api`，同源访问。请求和普通响应使用 UTF-8 JSON，流使用 `text/event-stream`。
- ID 为 UUID 字符串，时间为 UTC ISO 8601 字符串，JSON 字段用 `snake_case`。未产生的可空字段返回 `null`，空集合返回 `[]`。
- 错误结构统一为 `{"error":{"code":"…","message":"…"}}`，不透传第三方响应。浏览器使用错误码判断逻辑，界面使用中文提示。服务仅面向本机，进入演播厅读取快照和事件无需单独注册观察者。

## 2. 端点

| 方法与路径 | 请求 | 成功响应 | 主要错误 |
|---|---|---|---|
| `GET /api/discussions` | 无参数。 | `200 {"items": DiscussionListItem[]}`。只包含 `running`、`summarizing`，按 `started_at`、`id` 降序。 | `500` |
| `POST /api/discussions` | `{"topic":"…","expert_count":4}`。议题去首尾空白后为 1–200 个 Unicode 码点。人数可省略，默认 4，显式传入时须为 2–6 的整数。 | `201 DiscussionSnapshot`，状态 `draft`。大模型生成并校验完整阵容后，同事务写入讨论与嘉宾。 | `422`、`502`、`503`、`504`、`500` |
| `GET /api/discussions/{id}` | 路径 ID。 | `200 DiscussionSnapshot`。支持读取草稿、活跃及终态。 | `404`、`422`、`500` |
| `POST /api/discussions/{id}/start` | 路径 ID，无请求体。 | 首次从 `draft` 转为 `running` 返回 `202 DiscussionListItem`，条目对应确认提交时的状态。已在 `running` 或 `summarizing` 返回 `200 DiscussionListItem`，不重复启动。 | `404`、`409`（已终止）、`422`、`503`（草稿启动缺少模型配置）、`500` |
| `GET /api/discussions/{id}/events?after={cursor}` | 路径 ID，游标默认为 0，浏览器重连可带 `Last-Event-ID`。 | `200 text/event-stream`。若房间已终止且游标已读完则 `204`，无响应体。 | `404`、`409`（草稿未开始）、`422`、`500` |

生成草稿示例请求

```json
{
  "topic": "学校是否应该允许学生在写作作业中使用 AI？",
  "expert_count": 4
}
```

### 公开响应类型

| 类型 | 字段 |
|---|---|
| `DiscussionListItem` | `id: UUID`、`topic: string`、`expert_count: integer`、`status: DiscussionStatus`、`started_at: timestamp\|null`。 |
| `DiscussionSnapshot` | 平铺包含 `DiscussionListItem` 全部字段和 `created_at: timestamp`、`ended_at: timestamp\|null`、`end_reason: EndReason\|null`、`error: PublicError\|null`、`guests: Guest[]`、`messages: Message[]`、`insights: Insights`、`summary: Summary\|null`、`last_event_id: integer`。嘉宾按 `position`、发言按 `seq` 升序。 |
| `Guest` | `id: UUID`、`role: host\|expert`、`position: integer`、`name: string`、`title: string`、`stance: string`、`color: string`（`#RRGGBB`）、`status: idle\|preparing\|speaking`、`public_focus: string\|null`。 |
| `Message` | `seq: integer`、`guest_id: UUID`、`kind: opening\|expert\|follow_up`、`text: string`、`created_at: timestamp`。用同场 `Guest` 解析名称、职业与颜色。专家发言通过 PRD R5 校验后才进入公开消息。 |
| `Insights` | `consensus: InsightItem[]`、`disagreements: InsightItem[]`。 |
| `InsightItem` | `text: string`、`source_seqs: integer[]`。至少两个不重复的序号，均指向本场已提交的专家发言，且至少涉及两位不同专家。 |
| `Summary` | `text: string`、`source: model\|fallback`。 |
| `PublicError` | `code: string`、`message: string`。 |
| `DiscussionStatus` | `draft\|running\|summarizing\|completed\|failed`。 |
| `EndReason` | `turn_limit\|time_limit\|no_candidate`。 |

草稿的 `messages`、`insights` 的两个数组为空，`summary`、`error`、`started_at`、`ended_at`、`end_reason` 均为 `null`，`last_event_id` 为 0。专家的 `public_focus` 初始取立场，更新后保留最新值。该字段为 `null` 时对应主持人。失败只用 `error` 表达失败原因，`end_reason` 和 `summary` 为 `null`。完成态包含 `summary` 和 `end_reason`，`error` 为 `null`。

`insights.consensus` 的引文须支持相同或相近的观点，`insights.disagreements` 的引文须支持对同一判断的明确冲突。服务端按 PRD R4 只返回引用合格、内容有支撑的条目。任一类别证据不足时可返回 `[]`。

## 3. SSE

先请求快照，用其 `last_event_id` 为 `after` 打开一条对应房间的 EventSource。服务端优先使用非空 `Last-Event-ID`，否则使用 `after`。游标必须为 0 至当前房间 `last_event_id` 之间的整数。按序发送游标之后的已提交事件，同一序号只应用一次。服务端可用无 ID 的 SSE 注释保持空闲连接。

事件定义如下。每个 `data` 是 JSON，带有 `discussion_id`、`event_id`、`created_at` 和 `payload`，外部 SSE `id` 等于 `event_id` 的十进制字符串。示例

```text
id: 5
event: message.created
data: {"discussion_id":"2d650525-54cc-48c0-8f50-269831071081","event_id":5,"created_at":"2026-11-27T08:01:03Z","payload":{"seq":2,"guest_id":"926810d9-e4fc-4698-911e-98fa5f708488","kind":"expert","text":"应允许学生使用 AI，但须标明它参与的环节。","created_at":"2026-11-27T08:01:03Z"}}

```

| 事件名 | `payload` | 客户端行为 |
|---|---|---|
| `discussion.status` | `status`、`started_at`、`ended_at`、`end_reason`、`error`，类型同快照。 | 更新房间状态。收到 `completed` 或 `failed` 后关闭订阅。 |
| `guest.status` | `guest_id: UUID`、`status`、`public_focus`，后两项类型同嘉宾。 | 更新对应专家小窗。状态或关注点变化时均可触发。 |
| `message.created` | 已提交的 `Message`。 | 依照序号追加公开发言。 |
| `insights.updated` | 通过证据校验的完整 `Insights` 快照。 | 替换共识和分歧两个面板。收到空数组则清空对应面板。 |
| `summary.ready` | `Summary`。 | 显示自然语言总结，`fallback` 标为自动整理。 |

成功结束时先交付 `summary.ready`，再交付终态 `discussion.status`。终态游标仍有未读事件时先补齐再结束响应。终态快照本身已含完整结果，前端直接展示。正常网络中断由浏览器重连。若 EventSource 进入关闭状态或应用发现游标不连续，丢弃旧订阅，重新取完整快照。切换讨论和卸载组件都关闭旧订阅。内部意向及其目标发言序号、举手、模型原始响应、隐藏推理和密钥不进入公开载荷。[EventSource 规范](https://html.spec.whatwg.org/multipage/server-sent-events.html)

## 4. 异常

| HTTP 状态 | 错误码 | 说明 |
|---|---|---|
| `404` | `DISCUSSION_NOT_FOUND` | 指定讨论不存在。 |
| `409` | `INVALID_DISCUSSION_STATE` | 终态不能再次开始，草稿不能订阅。 |
| `422` | `INVALID_INPUT`、`INVALID_CURSOR` | 议题、人数、ID 格式无效，或所选游标不合法。 |
| `502` | `MODEL_ERROR` | 生成嘉宾时模型请求或输出校验失败且无法恢复。 |
| `503` | `MODEL_NOT_CONFIGURED` | 缺少服务端模型配置。 |
| `504` | `MODEL_TIMEOUT` | 阵容生成到达调用时限。 |
| `500` | `INTERNAL_ERROR` | 其他服务错误。 |

讨论启动后，运行失败通过 `discussion.status` 的 `failed` 与 `error` 上报。公开运行期错误码为 `MODEL_ERROR`、`MODEL_TIMEOUT`、`DISCUSSION_INTERRUPTED` 或 `INTERNAL_ERROR`。`DISCUSSION_INTERRUPTED` 表示服务重启前遗留的活跃讨论。连接本身断开不更改讨论状态。HTTP 示例

```json
{
  "error": {
    "code": "INVALID_INPUT",
    "message": "专家人数必须为 2 至 6 的整数。"
  }
}
```
