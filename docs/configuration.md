# 配置与运行边界

默认部署仅在本机运行。API 使用 SQLite，浏览器经 Next.js 访问同源接口。安装和首次登录步骤见 [README](../README.md)。保留已有版本的 `COMFYLAN_*` 环境变量、会话 Cookie 和接口路径，方便现有部署升级。

## 每个进程的配置

| 使用位置 | 变量或文件 | 作用 |
| --- | --- | --- |
| API 与订阅执行端 | `COMFYLAN_DATA` | 账号库、队列、上传和运行状态。默认是仓库下被忽略的 `data/`，建议使用绝对路径。 |
| 工作台 | `COMFYLAN_BACKEND_URL` | 构建和启动时都应指定同一个后端地址。默认连接本机的 8091 端口。 |
| 工作台 | `NEXT_PUBLIC_USER_MANAGEMENT=false` | 使用平台内置账号登录。所有 `NEXT_PUBLIC_*` 和 `VITE_*` 变量都会对浏览器公开，不能放密钥。 |
| 画布 | `VITE_BASE`、`VITE_PLATFORM_API` | 按 README 设置构建路径和 API 前缀。未部署的独立文字与助手扩展会返回不可用。 |
| 执行端 | `worker/config.json` | 从 `worker/config.example.json` 复制，填入本次配对取得的令牌。请勿把用户 API 密钥作为执行端令牌。 |
| API | `FRAMEWEAVE_PREFERRED_IMAGE_WORKER` | 指定可选的本地图像执行端 ID。未设置时依据容量和历史耗时排序。 |
| API | `FRAMEWEAVE_CACHE_DIR` | 可选的本地缓存父目录。启用后在专用的 `frameweave-outputs/` 子目录管理缓存，默认上限为 100 GB。缓存不能代替原始文件备份。 |
| API 与执行端 | `FRAMEWEAVE_RUNTIME_DIR` | 本机并发锁及会话临时目录。只应指向专用、受限的本地目录。 |

## 凭据和付费任务

- **个人生成 API** 在工作台的开发者中心按用途创建个人密钥，设置模型范围和有效期。明文只在创建时返回。客户端通过 `FRAMEWEAVE_API_KEY` 读取密钥。详见[生成指南](../server/developer_assets/guide.md)。
- **外部图像 API** 由管理员通过平台配置供应商凭据。需要同时指定 `FRAMEWEAVE_IMAGE_MODEL` 和 `FRAMEWEAVE_RESPONSE_MODEL`，分别对应可用的图像工具和响应模型。缺少配置时禁用图像重试。管理员触发的重试可能产生额外费用。
- **代理** 图像 API、语音、订阅执行端分别读取 `FRAMEWEAVE_API_PROXY`、`FRAMEWEAVE_VOICE_PROXY`、`FRAMEWEAVE_SUBSCRIPTION_PROXY`。代理包含密码时应按凭据管理。
- **订阅执行端** 需额外准备有使用权限的独立客户端、已登录的专用目录和数据目录内的 `subscription-config.json`。执行前设置 `codex_executable`、`codex_home`、`owner_id`、`shared`、`enabled`、`concurrency`。建议先关闭共享，仅验证所属账号。未启动执行端时任务不会自动完成。请勿将客户端登录目录放入源码树。
- **凭据存储** Windows 可使用 DPAPI。配置 `COMFYLAN_CLUSTER_KEY_FILE` 时，请让服务账号从仓库外的受限路径读取部署者生成的 Fernet 密钥。迁移前将解密所需材料与数据备份分开保管。

## 实验室与隔离运行

未配置模型时可查看两组离线样例。实时 SVG 重绘要求配置 `FRAMEWEAVE_LAB_HOST`、`FRAMEWEAVE_LAB_MODEL` 和可选的 `FRAMEWEAVE_LAB_PYTHON`。绘制节点需要相应 GPU 环境及 Torch、Transformers、safetensors、vtracer 等依赖。转换器使用模型目录内的代码，请只使用审核过的本地模型。

独立无痕工作区默认关闭。Windows 主机需明确设置 `FRAMEWEAVE_PRIVATE_HOST` 和 `FRAMEWEAVE_PRIVATE_GPU`，本地执行还需要 `FRAMEWEAVE_WORKER_ROOT` 与 `FRAMEWEAVE_COMFY_PYTHON`。如果要在该工作区使用订阅，另行配置专用的 `FRAMEWEAVE_PRIVATE_AUTH_FILE`。会话在专用运行目录产生临时数据，需要验证目录权限、清理、崩溃恢复及外部服务的数据保留策略。

## 高级部署

设置 `COMFYLAN_DATABASE_URL` 后使用 PostgreSQL。多控制端部署还需要外部数据库仲裁、写入隔离、存储同步、对象索引和文件归档服务。仅设置主机名不能构成高可用集群。仓库不分发具体部署的网络、数据库集群、同步脚本和运行数据。

`FRAMEWEAVE_NODE_A` 和 `FRAMEWEAVE_NODE_B` 标识两个控制端，`FRAMEWEAVE_STORE_ROOT` 指向本地存储根目录。需要在管理页显示控制端选择时，构建工作台前将 `NEXT_PUBLIC_FRAMEWEAVE_NODE_A/B` 与 `NEXT_PUBLIC_FRAMEWEAVE_WORKER_A/B` 分别映射到相应节点及执行端。请仅使用可以公开给浏览器的标识。
