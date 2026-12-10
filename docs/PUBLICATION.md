# 许可证与发布范围

## 项目授权

项目所有者已于 2026-12-10 确认项目具备公开发布及 MIT 授权的权利。项目采用 [MIT License](../LICENSE)，版权年份为 2026，版权署名为 GitHub 用户 mucy15026007141-code。

项目名称保持 AI Panel Studio，独立仓库为 [ai-panel-studio-public](https://github.com/mucy15026007141-code/ai-panel-studio-public)。发布内容包括应用代码、测试、工程文档、空凭据环境示例和明确标注的 Mock 截图。

## 第三方组件

第三方代码、图标、数据及服务分别受其自身条款约束，项目 MIT 许可证不替代这些声明。具体清单见 [THIRD_PARTY](THIRD_PARTY.md) 与 [依赖许可清单](DEPENDENCY_LICENSES.json)。打包分发额外产物时应按实际内容核对适用通知。

## 运行边界

源代码公开不等于开放运行中的模型服务：当前未实现账户、鉴权、限流和公网运维体系，保持本机单 worker 模式。真实模型调用需自行配置后端环境凭据，不将密钥放入浏览器或版本管理。

模型输出和语义核验可能误判，Mock 截图不代表真实供应商质量。当前测试与限制见 [PROGRESS](PROGRESS.md)。
