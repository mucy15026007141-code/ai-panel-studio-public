# 第三方组件与素材说明

本项目不包含 node_modules、Python 虚拟环境、浏览器二进制或供应商模型权重。依赖由使用者依据清单安装，第三方组件保留各自的版权与许可证。

## 主要直接依赖

| 组件 | 用途 | 许可声明 |
| --- | --- | --- |
| React、React DOM、React Router | UI 和路由 | MIT |
| Vite、Tailwind CSS、Vitest | 构建、样式和单元测试 | MIT |
| TypeScript、Playwright | 类型检查及 E2E | Apache-2.0 |
| Lucide React | 页面图标 | ISC |
| FastAPI、Pydantic、Pytest | API、模型校验及测试 | MIT |
| httpx、Uvicorn、httpx2 | HTTP、ASGI 运行及测试支持 | BSD-3-Clause |

解析版本、全部前端传递依赖及新 Python 环境清单见 [依赖许可清单](DEPENDENCY_LICENSES.json)。该清单取自 package-lock 和已安装包元数据，不是对第三方权属或所有分发方式的法律保证。Python 清单包含安装工具 pip，后端清单仅锁定直接依赖，传递依赖可能随安装日期变化。

前端锁文件共 197 个第三方包条目：MIT 167、Apache-2.0 7、ISC 7、MPL-2.0 12、CC-BY-4.0 1、0BSD 1、BlueOak-1.0.0 1、BSD-3-Clause 1。部分平台可选包不会在本机实际安装。

## 特别核对的组件

- Lucide 主许可为 ISC，上游还明确列出部分图标源自 Feather 并适用 MIT；如分发对应图标或产物，应保留适用的版权和许可通知。[Lucide 官方许可说明](https://lucide.dev/license)
- `lightningcss` 及其平台二进制包标注 MPL-2.0，用于样式构建；不将项目自己的代码自动表述为 MPL 授权。若以后修改、复制或分发其代码或二进制，应重新核对相应声明和源代码义务。[上游许可证](https://github.com/parcel-bundler/lightningcss/blob/master/LICENSE)
- `caniuse-lite` 数据标注 CC-BY-4.0；当前没有把其数据单独打包进本仓库。后续若发布包含其数据的产物，应保留适用署名与许可信息。[上游说明](https://github.com/browserslist/caniuse-lite/blob/main/LICENSE)
- 发布打包产物时，应重新按产物实际包含的第三方代码检查并保留通知。源码清单不是构建产物许可证审计的替代品。

许可范围核对参考 [Mozilla MPL FAQ](https://www.mozilla.org/en-US/MPL/2.0/FAQ/) 与 [CC BY 4.0 官方摘要](https://creativecommons.org/licenses/by/4.0/)，具体事项仍应核对完整许可文本和实际分发内容。

## 图像、字体与模型

头像和圆桌图通过项目内 `frontend/src/ui/portraits.tsx` 的 SVG 代码绘制；未附带外部照片或字体文件，字体采用系统字体栈。SVG 的生成过程与来源仍需由项目所有者确认，不能仅凭文件存在认定独占权利。

README 截图来自本地 Mock 演示。虚拟角色与议题文本为示例，不代表真实人物观点。应用提示词位于模型适配代码中；供应商服务条款、输出使用条件与项目代码许可证是不同事项。DeepSeek API 调用会发送议题与本场公开上下文，不包含其模型权重。

项目自身采用 [MIT License](../LICENSE)，项目所有者已确认公开及授权权利。第三方许可不因项目许可证而改变，说明见 [发布范围](PUBLICATION.md)。
