# AI Panel Studio 数据模型

使用 SQLite 保存每场讨论及其公开事件。实体、字段与约束对应 [PRD](PRD.md) 的房间生命周期及 [API](API.md) 的公开视图。

```mermaid
erDiagram
    DISCUSSIONS ||--|{ GUESTS : includes
    DISCUSSIONS ||--o{ MESSAGES : contains
    GUESTS ||--o{ MESSAGES : speaks
    DISCUSSIONS ||--o| DISCUSSION_INSIGHTS : projects
    DISCUSSIONS ||--o{ DISCUSSION_EVENTS : records

    DISCUSSIONS {
        text id PK
        text topic
        integer expert_count
        text status
        integer last_event_id
        text end_reason
        text error_code
        text summary_text
        text summary_source
        text created_at
        text started_at
        text ended_at
    }
    GUESTS {
        text id PK
        text discussion_id FK
        text role
        integer position
        text name
        text title
        text stance
        text color
        text status
        text public_focus
    }
    MESSAGES {
        text discussion_id PK, FK
        integer seq PK
        text guest_id FK
        text kind
        text text
        text created_at
    }
    DISCUSSION_INSIGHTS {
        text discussion_id PK, FK
        text consensus_json
        text disagreements_json
    }
    DISCUSSION_EVENTS {
        text discussion_id PK, FK
        integer event_id PK
        text type
        text payload_json
        text created_at
    }
```

## 1. 表与字段

时间统一用 UTC ISO 8601 字符串，公开 JSON 保持同样格式。讨论与嘉宾的 ID 为服务端生成的 UUID 字符串。

| 表 | 数据与约束 |
|---|---|
| `discussions` | `topic` 去首尾空白后 1–200 个 Unicode 码点，`expert_count` 为 2–6，默认 4。状态为 `draft`、`running`、`summarizing`、`completed`、`failed`。初始 `last_event_id=0`，保存本房间已提交的最新公开事件序号。 |
| `guests` | `role` 为 `host` 或 `expert`。`position` 从 0 开始，0 是主持人，1 至 N 为专家顺序。姓名、职业、立场和颜色非空。状态为 `idle`、`preparing`、`speaking`，初始为 `idle`。专家的 `public_focus` 初始取其立场，随后保存最近一次有效的公开关注点。主持人固定为 `idle`，其 `public_focus` 为空。 |
| `messages` | 主键 `(discussion_id, seq)`，从 1 连续编号。每条消息必须对应本场嘉宾。`kind` 为 `opening`、`expert` 或 `follow_up`。服务层校验开场、追问和串联属于主持人，专家发言属于专家。专家发言通过 PRD R5 的意向一致性校验后才提交。自然语言总结存放在讨论记录中。 |
| `discussion_insights` | 每场最多一行，两个 JSON 数组是最新完整提炼视图。每个条目包含 `text` 和至少两个不重复的 `source_seqs`，解析为本场至少两位不同专家的已提交发言，并满足 PRD R4。证据不足的类别为空数组，无提炼记录时也返回两个空数组。 |
| `discussion_events` | 主键 `(discussion_id, event_id)`，事件从 1 连续编号。仅记录 API 定义的公开事件类型与公开载荷，供房间重放。载荷保留创建时的内容。 |

`created_at` 在创建时写入，`started_at` 只在确认开始时写入，`ended_at` 只在进入 `completed` 或 `failed` 时写入。进入 `summarizing` 时写入 `end_reason`（`turn_limit`、`time_limit`、`no_candidate`）。`completed` 保留结束原因及非空 `summary_text`、`summary_source`（`model` 或 `fallback`）。`failed` 只使用 `error_code` 表达终止原因，`end_reason` 和总结字段为空。

## 2. 完整性与查询

- `guests` 在数据库上按讨论关联，设 `UNIQUE (discussion_id, id)`、`UNIQUE (discussion_id, position)`、`UNIQUE (discussion_id, color)`。使用按 `role='host'` 过滤的部分唯一索引确保每场至多一位主持人。创建草稿的同一事务校验恰好 1 位主持人、N 位专家以及正确的顺序。
- `messages(discussion_id, guest_id)` 使用组合外键关联 `guests(discussion_id, id)`，阻止发言引用另一场嘉宾。所有子表的 `discussion_id` 均指向讨论主键。提炼的引用位于 JSON 中，服务层按 `(discussion_id, seq)` 解析每条引用。引用必须是 `kind=expert` 且对应 `role=expert` 的已提交发言，按不同 `guest_id` 计数。共识的相同或相近语义与分歧的明确冲突由服务层在写入前核验。
- 专家的选中意向及其目标发言序号由当轮调度持有。校验失败的候选发言不分配消息序号、不写入 `messages` 或公开事件。
- 给首页查询建立 `discussions(status, started_at, id)` 索引。快照按讨论、嘉宾顺序和发言序号读取。事件流用事件表复合主键按讨论及游标做区间读取。消息序号与事件序号各自独立。
- 每个公开业务更新与其事件在同一短事务提交，连续分配事件号并更新 `last_event_id`。完成总结事务先写 `summary.ready`，再写终态 `discussion.status`。失败或进入总结前若仍有非待机专家，在相应状态事件前先写专家复位。
- 快照用单个短读事务读取公开视图和游标。SQLite 每连接启用外键，数据库使用 WAL，适配层配置有限忙等待。事件和已提交数据在 MVP 中随本地数据库保存。
- 初始化包含 5 组通用预设议题及阵容，以 `draft` 种子保存；重复初始化保留已有房间，通过正常确认流程启动。

API 响应以公开模型序列化。数据库不保存隐藏推理、原始模型响应、内部候选记录或密钥。
