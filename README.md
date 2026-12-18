# 映序 FrameWeave

**给图像和短片创作者用的自托管工作台。** 在创作台试构图、试动作，在无限画布上把角色图、分镜和声音连起来。执行节点负责生成。关掉页面再回来，你仍能在自己的账号里查进度、找作品。

[看 1 分 50 秒短片](https://xiazsa.github.io/xiazsa-lab/frameweave.html#film) · [拆解第 6 镜](https://xiazsa.github.io/xiazsa-lab/workflow.html?node=n124) · [下载正式版](https://github.com/xiazsa/frameweave/releases/latest) · [版本记录](CHANGELOG.md) · [生成 API](server/developer_assets/guide.md)

![映序公开版创作台。左侧选择参考素材、填写描述，右侧设置模型、尺寸与时长。](docs/images/studio-real.png)

*公开版在空白数据库上的实际界面。截图时没有连接执行节点，右侧显示「等待兼容节点就绪」。*

## 《寄居蟹》第 6 镜用了哪些素材？

租客发现住处到了公海。镜头沉入水下，观众才看清一只寄居蟹正背着整栋楼。房东对此的解释是「正常的地段浮动」。

在[只读画布](https://xiazsa.github.io/xiazsa-lab/workflow.html?node=n124)里打开这段视频，详情里列出了六份素材。两张分镜图、一张角色图、两张环境图，还有[一句旁白](https://xiazsa.github.io/xiazsa-lab/workflow.html?node=n164)。

点开[首帧](https://xiazsa.github.io/xiazsa-lab/workflow.html?node=n57)和[尾帧](https://xiazsa.github.io/xiazsa-lab/workflow.html?node=n58)，比较楼在画面里的大小。再从尾帧往下看，[下一镜「背楼横行」](https://xiazsa.github.io/xiazsa-lab/workflow.html?node=n125)沿用了这张图。换掉它之前，就能知道哪些镜头值得一起复查。

作品集保留了这部短片的 **241 个节点和 652 条连线**。浏览和播放无需账号，也不会提交生成任务。短片媒体单独托管，源码安装后从空白项目开始。

## 能用它做什么

| 创作时的问题 | 在映序里怎么做 |
| --- | --- |
| 有一张角色图和一张场景图，怎样分配用途？ | 在图生图里选择相应的参考模式。做视频时可改选首尾帧，界面会提示素材顺序和数量要求。 |
| 想把上一次的结果接着用 | 在「我的作品」里筛选、预览和下载结果，或从画布素材库继续引用。 |
| 担心按两次提交会多跑一条 | 同一请求超时后，携带原参数和原来的 `request_key` 重试。Image 2.6 还会检查同账号正在排队或执行的相同请求。 |
| 提交后断线，是否该再跑一次？ | 先看任务状态。执行结果不明确时会保留待核实状态，便于查找已有结果，降低重复计费的风险。 |
| 想把批处理脚本接进来 | 在开发者中心创建有期限和模型范围的个人密钥，提交任务、查询进度、取回媒体并查看用量。 |

## 在本机运行

先安装 Python 3.12 和带 npm 的 Node.js 24。以下步骤在 Windows、Python 3.12、Node.js 24 和 npm 11 下验证。请先下载并解压[正式版源码](https://github.com/xiazsa/frameweave/releases/latest)，或克隆本仓库。在包含 `run.py` 的目录打开 PowerShell。首次安装需要下载 Python 和 npm 依赖。

只想试用界面时，无需 GPU、模型权重或付费密钥。完成下面三步即可登录、上传素材、编辑画布并查看 SVG 样例。实际生成图片或视频还需要[连接执行端](#连接执行端)。

默认服务只监听本机。下列步骤使用两个终端，分别运行 API 和工作台。公开源码不含账号库、服务密钥、模型权重或预配置的 GPU 环境。

### 1. 启动 API

在第一个终端执行。`server.bootstrap` 会交互式创建首位管理员，密码至少 12 个字符。已有账号时跳过这一行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m server.bootstrap
.\.venv\Scripts\python.exe run.py
```

保持第一个终端运行。打开 [API 健康检查](http://127.0.0.1:8091/api/health)，确认 `ok` 为 `true`。默认使用 SQLite，数据库和上传文件写入 `data/`。

### 2. 构建无限画布

在仓库根目录打开第二个终端。画布构建后由 API 服务提供，无需另开前端端口。

```powershell
Push-Location canvas/web
npm.cmd ci --ignore-scripts
$env:VITE_BASE = '/api/lan/canvas-app/'
$env:VITE_PLATFORM_API = '/api/lan'
npm.cmd run build
Pop-Location
```

### 3. 打开工作台

继续在第二个终端执行。`COMFYLAN_BACKEND_URL` 在构建时和运行时应指向同一个 API 服务。

```powershell
Set-Location web
npm.cmd ci --ignore-scripts
$env:COMFYLAN_BACKEND_URL = 'http://127.0.0.1:8091'
$env:NEXT_PUBLIC_USER_MANAGEMENT = 'false'
npm.cmd run build -- --webpack
npm.cmd run start -- --hostname 127.0.0.1 --port 3000
```

访问 [http://127.0.0.1:3000/studio](http://127.0.0.1:3000/studio)，用第 1 步的账号登录。可以先建一张空白画布，再从实验室查看「山与月」和「日出」两组样例。

## 连接执行端

本地生成需要独立运行的 ComfyUI。先核对[工作流](server/workflows.py)所需的自定义节点、模型和文件名，再由管理员打开「管理后台 → 计算节点 → 设备列表 → 添加设备」。一次性配对码在 30 分钟内有效。

**同一台 Windows 电脑上首次配对**时，保持 API 在默认端口运行，在仓库根目录打开新的 PowerShell 终端。下列命令读取[配置模板](worker/config.example.json)，将配对码换成执行端令牌，写入 Git 已忽略的 `worker/config.json`。该文件含明文令牌，请限制读取权限。已有配置的设备跳过这一步。

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $file = Join-Path (Get-Location) 'worker/config.json'
    if (Test-Path -LiteralPath $file) { throw '已有设备配置，请勿重复配对。' }
    $cfg = Get-Content -LiteralPath 'worker/config.example.json' -Raw | ConvertFrom-Json
    $pair = Read-Host '一次性配对码' -AsSecureString
    $payload = @{
        name = 'local-worker'
        code = [PSCredential]::new('pair', $pair).GetNetworkCredential().Password
    } | ConvertTo-Json
    $device = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8091/api/worker/register' -ContentType 'application/json' -Body $payload
    if (-not $device.token) { throw '设备注册未返回令牌。' }
    $cfg.token = $device.token
    [IO.File]::WriteAllText($file, ($cfg | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
}
```

确认配置中的 `comfy` 指向本机 ComfyUI（默认 `http://127.0.0.1:8188`），然后在同一终端启动执行端。

```powershell
.\.venv\Scripts\python.exe -m worker.agent --config worker/config.json
```

在设备列表确认执行端上线，再选择兼容预设。跨机器部署时，默认的回环地址只在本机有效。请先配置可达且受保护的服务入口，向 `POST /api/worker/register` 发送 `code` 和 `name`。直连 API 时配置前缀为 `/api`，经工作台代理时为 `/api/lan`，注册路径也要相应调整。

配对码、执行端令牌和开发者个人密钥各有用途。订阅执行端、付费服务、云 GPU、缓存和多节点部署见[可选配置](docs/configuration.md)。[.env.example](.env.example) 仅列出变量，根目录的 `.env` 不会被自动读取。不要把真实凭据写进示例、前端公开变量或 Git 历史。

## 再次启动与升级

下次使用时，在仓库根目录重新运行第 1 步的最后一行。在另一个终端进入 `web`，重新设置第 3 步的两个环境变量并运行最后一行。若已配置执行端，单独启动它。修改前端配置或更新源码后要重新构建。

升级前备份数据库、媒体、配置和单独保管的解密材料，在副本上验证迁移。旧图片不会自动补齐内容摘要，详见[升级说明](CHANGELOG.md)。

## 遇到问题

| 现象 | 先检查 |
| --- | --- |
| 工作台能打开，登录请求失败 | 检查 `8091/api/health`，再访问[工作台代理的健康检查](http://127.0.0.1:3000/api/lan/health)。修改后端地址后重新构建并启动工作台。 |
| 无限画布入口不可用 | 确认 `canvas/web/dist/index.html` 已生成。普通账号还需管理员开启画布权限。 |
| 任务一直排队 | 查看执行端心跳、预设兼容性和已配置的通道。启动网页本身不会启动推理服务。 |

## 代码与验证

| 从哪里读起 | 负责的部分 |
| --- | --- |
| [工作区](web/public/workspace.html) · [创作台](web/app/studio) · [画布](canvas/web/src) | 页面导航、素材输入、节点编排 |
| [任务 API](server/app.py) · [重复检查](server/image26_guard.py) · [执行端](worker/agent.py) | 任务登记、领取、回传与异常处理 |
| [画布存储](server/canvas.py) · [开发者 API](server/generation_api.py) | 账号权限、版本冲突、配额和密钥授权 |

完成安装后，在仓库根目录另开一个 PowerShell 终端运行离线测试。

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests
node --experimental-strip-types --test canvas/web/scripts/test-image-count.mjs
```

测试使用临时数据库和随机凭据，不调用推理服务。覆盖范围包括跨账号访问、重复上传、并发提交、画布版本冲突和密钥撤销。

本次重新安装后，9 项后端测试和 2 项画布测试通过。两套前端都能构建。测试环境还验证了浏览器登录、各工作区切换、执行端注册和配对码不可复用。当前依赖会给出弃用、动态依赖和前端分块大小警告。实际 GPU 推理、外部计费接口、云租用与数据库故障切换需要在目标环境单独验收。

## 来源与许可

由 [xiazsa](https://github.com/xiazsa) 在 [ViewComfy](https://github.com/ViewComfy/ViewComfy) 和 [Infinite Canvas](canvas/LICENSE) 基础上扩展。工作台沿用 [AGPL-3.0](LICENSE)，画布保留 [MIT 许可](canvas/LICENSE)。详见 [NOTICE](NOTICE.md) 和 [第三方声明](docs/third-party-notices.md)。作品集中的短片、画面与音频需另行取得使用许可。
