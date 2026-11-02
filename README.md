# 映序 FrameWeave

![映序：把生成组织成创作](docs/images/cover.svg)

将图像与视频生成、任务调度、素材管理和无限画布连接起来的 AIGC 创作平台。由 **xiazsa** 整理和扩展，工作台基于 ViewComfy，画布基于 Infinite Canvas；上游许可及归属见 [NOTICE](NOTICE.md)。

> 这是移除生产配置与私人数据后的源码版本。仓库不包含真实作品、账号数据库、服务密钥、模型权重或预配置 GPU 环境。结构说明图与实际运行截图分别标注。

## 界面与创作案例

![真实创作台功能区](docs/images/studio-real.png)

实际运行环境的创作台截图，裁去账号与旧品牌栏。展示参考素材、创作描述及模型、比例、清晰度、时长和声音设置；截图反映运行环境，不代表这个源码快照已在所有部署中验证。

[查看图文案例](https://xiazsa.github.io/xiazsa-lab/frameweave.html) · [探索完整交互画布](https://xiazsa.github.io/xiazsa-lab/workflow.html)

作品集中的《寄居蟹》只读工作流经作者指定公开，保留 241 个节点、652 条连线及原始布局，支持缩放、拖动、节点搜索和素材播放。作品媒体保存在独立的作品集仓库，不随本平台源码分发。

## 从想法到结果

| 环节 | 能力 | 对应代码 |
|---|---|---|
| 创作 | 预设选择、图片与视频任务提交 | `web/app/studio` |
| 编排 | 画布节点、项目与素材组织 | `canvas/web/src` |
| 执行 | 队列、Worker 心跳、结果回收与状态核实 | `server/app.py`、`worker/agent.py` |
| 管理 | 账号权限、作品访问、画布配额 | `server/canvas.py` |
| 扩展 | 语音、云 GPU 与独立执行端接入代码 | `server/voice.py`、`server/cloud_*.py` |

![系统架构](docs/images/architecture.svg)

浏览器通过 Next.js 访问 FastAPI，Worker 主动连接平台并对接 ComfyUI。API 保存任务状态与媒体索引；画布前端由 API 提供静态资源，经工作台的同源路径访问。

## 本机启动

建议使用 Python 3.12、Node.js 22 和 npm。以下为 PowerShell 示例，命令从仓库根目录执行。首次安装需要联网下载依赖；不下载模型，不调用付费生成。

### 1. API 与管理员

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m server.bootstrap
python run.py
```

初始化会交互式要求管理员密码，无共享默认密码；已有账号时拒绝再次初始化。API 默认仅监听 `127.0.0.1:8091`，数据默认写入 `data/`。`.env.example` 是变量清单，程序不会自动读取根目录 `.env`，请在进程环境中设置变量。

### 2. 构建画布

另开终端：

```powershell
cd canvas/web
npm ci
$env:VITE_BASE='/api/lan/canvas-app/'
$env:VITE_PLATFORM_API='/api/lan'
npm run build
```

产物位于 `canvas/web/dist`，API 会从此目录提供画布。没有构建产物时，画布入口不可用。此公开版本的画布构建与完整生成链路仍需在新环境验收。

### 3. 工作台

另开终端，从仓库根目录执行：

```powershell
cd web
npm ci
$env:COMFYLAN_BACKEND_URL='http://127.0.0.1:8091'
$env:NEXT_PUBLIC_USER_MANAGEMENT='false'
npm run build -- --webpack
npm run start -- --hostname 127.0.0.1 --port 3000
```

打开 `http://127.0.0.1:3000/studio`，使用刚创建的管理员登录。工作台的 `/api/lan/*` 代理到 API 的 `/api/*`。需要更改 API 地址时，在工作台构建与运行环境中都设置后端变量。

## 接入生成能力

源码启动不会自动得到模型或计算资源。你需要自己的 ComfyUI 执行环境，安装 `server/workflows.py` 所需节点与模型，并确保工作流与实际环境匹配。

管理员在平台获取配对码，执行端向 `/api/worker/register` 提交配对码与名称，取得一次性返回的 Worker token。将 `worker/config.example.json` 复制为被 Git 忽略的 `worker/config.json`，填写真实 token 与执行端地址，再运行：

```powershell
python -m worker.agent --config worker/config.json
```

不要把真实 token 写进示例或提交到仓库。配对码和 Worker token 的用途不同，不能相互替代。

## 部署与边界

- 本仓库优先提供独立源码与配置入口，**不是完整预装的一键云 GPU 镜像**。
- 云 GPU 自动部署还依赖独立运行包、模型清单和引导脚本；私人环境的 `data/cloud-deploy` 未随仓库发布。缺少这些输入时预检应阻止租用，不能宣称已具备开箱即用的云部署能力。
- 画布助手、订阅执行端及供应商接入需要额外配置；未配置的能力不可用。仓库未包含任何个人登录会话。
- Windows 默认通过 DPAPI 保存服务凭据。Linux 部署需设置 `COMFYLAN_CLUSTER_KEY_FILE` 指向部署者自己的 Fernet 密钥文件；密钥必须放在源码目录之外。
- SQLite 为默认存储。PostgreSQL / HA 属于高级部署路径，需独立完成数据库、仲裁与故障切换配置和验收。
- 对公网部署前应配置 HTTPS、访问控制、备份及适用的域名手续。静态作品集与此生成平台是两个独立项目。

## 验证记录

工作台已完成 TypeScript 检查与 Webpack 生产构建；ESLint 0 errors、6 条现有 warnings。API 模块曾在隔离数据目录导入验证。公开版本尚未完成全新依赖安装、画布生产构建、GPU 生成和云租用的端到端验收，不将静态检查等同于生成能力验证。

## 许可

保留 ViewComfy 的 [AGPL-3.0](LICENSE) 及 Infinite Canvas 的 [MIT](canvas/LICENSE)。第三方依赖各自遵循原有许可。项目更名不改变上游归属；具体见 [NOTICE](NOTICE.md)。
