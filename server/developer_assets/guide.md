# FrameWeave 生成 API 操作指南

登录主站后，从侧栏进入「开发者中心 → API 密钥」。生成脚本使用个人密钥，密钥的创建、编辑和撤销需要账号本人网页登录。

## 创建密钥和设置有效期

1. 点击「创建密钥」，填写能辨认用途的名称，例如“宣传片生成脚本”。
2. 选择有效期。新建界面默认 30 天，也可选择 7 天、90 天、长期有效，或填写自定义到期时间。自定义时间按浏览器本地时间输入，须晚于当前时间。
3. 在「模型权限」中勾选图片或视频整组，或展开分组后逐个勾选模型。折叠行显示已选数和总数，至少保留一个模型。整组勾选授权的是创建时选中的模型，后续新增模型可在「编辑」中补选。
4. 创建后立即复制密钥，保存为脚本运行环境的 `FRAMEWEAVE_API_KEY`。密钥明文仅在创建时显示一次，每个账号最多保留 20 把密钥。

打开「编辑」可以调整已有密钥的名称、到期时间和模型范围，保存后从下一次请求生效。上线此功能前签发的密钥沿用原来的长期有效和全部模型权限。轮换时，先创建新密钥，用新密钥查询模型并验证所需权限，再撤销旧密钥。

## 验证密钥和模型权限

在终端设置好 `FRAMEWEAVE_API_KEY` 后，运行以下命令。将基础地址替换为你实际打开的主站地址，保留 `/api/lan/v1` 路径。成功会返回模型数组，此步骤只查询目录。

```bash
BASE="http://127.0.0.1:3000/api/lan/v1"
curl -f -H "Authorization: Bearer $FRAMEWEAVE_API_KEY" "$BASE/models"
```

模型广场展示账号可用的模型，`GET /models` 只返回**当前密钥**可调用的模型。若广场里有模型而脚本查不到，请编辑该脚本实际使用的密钥，展开对应分组并勾选模型。若移除了某个模型权限，该密钥也无法继续查询或下载该模型先前生成的作品；可使用同账号下仍有该模型权限的密钥续查原任务。

服务运行在办公内网。在可信内网使用 HTTP，跨网络接入应使用受信任的 HTTPS 入口或加密隧道。将密钥放在 Authorization 请求头中，避免写入 URL、源码、提示词或共享日志。

## 从提交到下载

以下 Python 示例需要 requests。先列出当前账号可用模型，选择 kinds 包含 txt2img 的模型。根据任务设置 FRAMEWEAVE_PRESET 和 FRAMEWEAVE_PROMPT，并给每一次新的创作设置唯一的 FRAMEWEAVE_REQUEST_KEY（例如 UUID）。同一提交遇到超时，请使用原来的请求键和相同参数重试。示例用 FRAMEWEAVE_JOB_ID 恢复已有任务的查询。

```python
import os, time
from pathlib import Path
import requests

base = "http://127.0.0.1:3000/api/lan/v1"
s = requests.Session()
s.trust_env = False
s.headers["Authorization"] = "Bearer " + os.environ["FRAMEWEAVE_API_KEY"]

def call(method, path, **kwargs):
    r = s.request(method, base + path, timeout=(5, 90), allow_redirects=False, **kwargs)
    if not r.ok or r.is_redirect:
        raise RuntimeError(f"请求失败 {r.status_code}: {r.text[:300]}")
    return r

models = call("GET", "/models").json()
for model in models:
    print(model["id"], model["kinds"], model["name"])

jid = os.getenv("FRAMEWEAVE_JOB_ID")
if not jid:
    body = {"request_key": os.environ["FRAMEWEAVE_REQUEST_KEY"],
            "preset": os.environ["FRAMEWEAVE_PRESET"], "prompt": os.environ["FRAMEWEAVE_PROMPT"]}
    jid = call("POST", "/jobs", json=body).json()["id"]
    print("保留任务 ID，用于续查", jid, flush=True)

for _ in range(240):
    job = call("GET", "/jobs/" + jid).json()
    if job["status"] in ("failed", "cancelled", "uncertain"):
        raise RuntimeError((jid, job["status"], job["error"]))
    if job["status"] == "succeeded":
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "video/mp4": ".mp4"}
        for item in job["outputs"]:
            dest = Path(item["id"] + ext.get(item["mime"], ".bin"))
            with call("GET", "/media/" + item["id"], stream=True) as response:
                with dest.open("wb") as f:
                    for chunk in response.iter_content(1024 * 1024):
                        f.write(chunk)
            print(dest)
        break
    time.sleep(5)
else:
    print("仍在处理。保留任务 ID，稍后设置 FRAMEWEAVE_JOB_ID 继续查询。")
```

## 图片、视频和参考素材

GET /models 返回当前密钥可用的模型。kinds 列出支持的 txt2img、img2img、txt2video、img2video 或 video2video；具体可用项以响应为准。按所需 kind 阅读 capabilities 中的 defaults、input_modes、size_options 后再选择 input_mode、direction、ratio、resolution、seconds。未指定的模型参数沿用网页默认配置。不要把 display name 当作 preset。

例如，若当前密钥获准使用 `minimax-h3`，同一个模型 ID 可用于文生视频、图生视频或多素材参考视频：只传提示词、附 image_ids、附 video_ids 或 audio_ids 时，平台会根据输入选择可用工作流。

参考素材先以 multipart/form-data 提交。图片用 POST /uploads/image，视频用 /uploads/video，音频用 /uploads/audio。表单文件字段统一为 file；视频和音频还接受 start、seconds，单位为秒。以返回的 id 填入同一账号的 image_ids、video_ids 或 audio_ids。示例在提交任务前执行：

```python
with open("reference.png", "rb") as f:
    ref = call("POST", "/uploads/image",
               files={"file": ("reference.png", f, "image/png")}).json()["id"]
body = {"request_key": os.environ["FRAMEWEAVE_REQUEST_KEY"],
        "preset": os.environ["FRAMEWEAVE_PRESET"], "prompt": "保持主体，改为水彩画面",
        "image_ids": [ref]}
# 提交 body 并按上例轮询。图生视频同样使用 image_ids，选择 kinds 包含 img2video 的模型。
```

POST /jobs 返回 id。每个新任务使用新的 request_key（8–80 字符），prompt 为 1–4000 字符。GET /jobs/{id} 返回状态、错误和 outputs；queued、assigned、running、collecting 表示尚在处理。以 succeeded 和实际 outputs 为交付依据。GET /media/{id} 返回当前账号的文件字节。

## 常见错误与恢复

| 结果 | 下一步 |
|---|---|
| 401 | 检查 Bearer 请求头和脚本使用的环境变量。在「API 密钥」查看是否到期或已撤销。到期可编辑有效期；已撤销则创建新密钥并更新脚本。 |
| 403 | 确认账号已完成初始密码及姓名设置，再用同一把密钥查询模型目录。提交、查询和下载都需要相应模型权限；换成旧工作流 ID 也受此限制。 |
| 404 | 检查任务或成品 ID 及所属账号。下载成品应使用任务响应中 outputs 的媒体 ID。 |
| 400、410、413、422 | 对照模型能力检查输入模式、文件大小、参数范围和模型是否仍可用。 |
| 429、503 或网络超时 | 延迟后重试。已有任务 ID 就直接续查；提交结果不明时沿用相同请求键和参数。 |
| 任务状态 uncertain | 保存任务 ID，联系管理员核实执行状态。 |

## 给 AI 使用

从开发者中心下载 frameweave-generate.zip 并解压，将完整的 frameweave-generate 文件夹放入使用者的 ~/.codex/skills/ 目录（Windows 为当前用户的 .codex\skills\）。保留 references 子目录。在能读取 FRAMEWEAVE_API_KEY 的环境中新开会话，指定使用 $frameweave-generate，并说明期望的图片或视频、参考文件和输出目录。若 AI 在另一台电脑运行，该电脑也须能从可信网络访问平台。

例如：“使用 $frameweave-generate，把 reference.png 制作为 5 秒的横向短片。先确认模型支持这个时长，完成后把视频下载到本项目。” 如果只想查看模型，请明确说“只列出可用模型”，这不提交生成任务。
## API 参考

基础地址为主站的 /api/lan/v1。生成接口使用个人 Bearer 密钥，开发者后台使用网页登录会话。密钥只代表所属账号。请先从侧栏打开开发者中心，再创建密钥并保存在应用环境变量中。

### GET /models · 模型目录

不需要请求体。响应为模型数组。把 id 原样填入 preset，kinds 为该模型支持的生成类型，capabilities 按输入类型列出参数约束。纯文本、图片、音视频参考自动分流；角色迁移或首尾帧等特殊用途可显式传 input_mode。按账号权限、密钥授权范围和当前模型配置动态返回，已下架的模型不再列出。

```bash
curl -f -H "Authorization: Bearer $FRAMEWEAVE_API_KEY" "$BASE/models"
```

### POST /uploads/{kind} · 上传参考素材

图片参考可用于授权的图生图或图生视频模型。上传视频或音频参考时，受限密钥须包含支持 video2video 的模型。kind 取 image、video、audio，以 multipart/form-data 提交必填字段 file。视频、音频可传 start（截取起点，秒）和 seconds（片段长度，默认 5 秒）。图片最大 20 MB。响应至少包含 id；视频与音频还附带 metadata。保存素材 ID 供当前账号提交任务使用。

```bash
curl -f -H "Authorization: Bearer $FRAMEWEAVE_API_KEY" -F "file=@reference.png" "$BASE/uploads/image"
```

### POST /jobs · 生成图片或视频

Content-Type 为 application/json。必填 preset、prompt、request_key。图片编辑或图生视频传 image_ids；参考视频模型按 input_mode 接受 video_ids、audio_ids 或 image_ids。direction、ratio、resolution、steps、seconds 以所选模型返回的配置为准。完整字段、类型、必填项和数值限制见页面的请求参数表与 OpenAPI 文件。

```json
{"preset":"qwen-image-2.1","prompt":"白色背景上一片绿色的叶子","request_key":"example-leaf-0001"}
```

典型响应为 {"id":"任务ID"}。该响应表示任务已入队。重试同一操作须使用同一账号、同一请求键和相同参数；每次实际 HTTP 请求均会计入调用次数。

### GET /jobs/{jid} · 任务进度与结果

jid 为提交返回的任务 ID。响应字段包括 id、preset、status、error、created、started、updated 和 outputs。时间为 Unix 秒；started 在开始前可以为空。outputs 中每项包含媒体 id、mime 和 size（字节）。同账号且密钥具有该模型权限时可查询。任务不存在或不属于本账号时返回 404，当前密钥缺少模型权限时返回 403。

```json
{"id":"任务ID","preset":"qwen-image-2.1","status":"succeeded","error":"","created":1800000000,"started":1800000010,"updated":1800000040,"outputs":[{"id":"媒体ID","mime":"image/png","size":123456}]}
```

### GET /media/{mid} · 下载成品

mid 为 outputs 中的 id。携带同一账号的密钥下载，响应体为文件字节，类型由 Content-Type 指明。大文件建议流式写入，再对照 size 核对字节数。

```bash
curl -f -H "Authorization: Bearer $FRAMEWEAVE_API_KEY" "$BASE/media/$MEDIA_ID" -o result.bin
```

## 用量统计口径

开发者中心 → 用量统计。先选日期，再按密钥、模型、接口或 HTTP 结果筛选。支持今天、近 7 天、近 30 天和自定义日期（最多 366 天，北京时间，含首尾两日）。导出 CSV 使用相同筛选条件，包含全部匹配明细，每次最多十万行。

每个通过个人密钥鉴权且完成记录的接口请求计一次，包含轮询、下载、失败请求和同键重试。成功率 = HTTP 2xx 次数 / 调用次数。平均耗时为服务端处理已记录请求的平均毫秒数，含文件响应。生成任务是否成功请查询任务状态；后台生成耗时可根据 started 和 updated 计算。

模型查询、上传等没有关联模型的请求归在“无关联模型”。密钥撤销后已记录的用量仍按原密钥可查。统计从页面标注的启用时间开始；网页操作和不能识别密钥的请求不计入个人用量。平台未采集 Token、费用或客户端 IP。

普通账号通过网页和个人密钥提交的任务共用 10 个排队名额；多把密钥也按同一账号合计。已开始执行的任务不占排队名额。
