# 预设议题使用

`panel_studio.init_db` 幂等地创建 5 组草稿，每组 1 位主持人、4 位专家。HTTP 模式启动前后端后，可以打开以下预览地址并确认开始；开始后需要可用的模型凭据。大厅只展示进行中和总结中的讨论。

| 议题 | 本机预览 |
| --- | --- |
| 中学写作中的生成式 AI | [预览](http://127.0.0.1:5173/discussions/e52e4e58-27d1-5dee-af56-ce0ad2337267/confirm) |
| 知识型团队四天工作制 | [预览](http://127.0.0.1:5173/discussions/c5f516e2-a77d-5fe8-96fc-b594233bec97/confirm) |
| 城市自动驾驶道路试点 | [预览](http://127.0.0.1:5173/discussions/9e28227b-eae2-5cd6-97ec-3693d94029e9/confirm) |
| 老旧社区降温方案 | [预览](http://127.0.0.1:5173/discussions/147c7b9c-837d-548c-83a7-37897604dd12/confirm) |
| 图书馆晚间和周末开放 | [预览](http://127.0.0.1:5173/discussions/2e8ad45e-fcaf-567d-8e86-a219843aaf4e/confirm) |

自定义端口时相应更改地址。草稿数据见 [presets.json](../backend/panel_studio/presets.json)，Mock 示例与 HTTP 数据库独立。
