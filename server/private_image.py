"""Admin-only stateless image generation. Payloads never enter the job pipeline."""
import asyncio
import os
import base64
import io
import json
import logging
from pathlib import Path

import httpx
from PIL import Image
from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from .api_retry import MODEL, ORCHESTRATOR
from .cloud_gpu import protect_secret
from .image_background import request_image

HEADERS = {'Cache-Control': 'private, no-store', 'Referrer-Policy': 'no-referrer',
           'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY'}
PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>平台无痕创作</title>
<style>body{max-width:620px;margin:8vh auto;padding:20px;font:16px/1.6 system-ui;color:#242720}textarea,button,input{display:block;margin:12px 0;font:inherit}textarea{width:96%;height:120px;padding:10px}button,a{cursor:pointer}button{padding:7px 18px}img{max-width:100%;max-height:40vh}</style>
<a href="/studio" id="exit">退出无痕模式</a><h1>平台无痕创作</h1><p>图片使用 image2.6 API。视频由本机 Wan 2.2 生成，640×384、约 2 秒，可选一张起始图。提示词、参考图和结果只在内存中处理，不进入平台任务历史和备份。上游可能留存。</p>
<form autocomplete="off"><label>生成类型 <select id="kind"><option value="image">图片</option><option value="video">视频</option></select></label><label>画面描述<textarea required maxlength="8000" id="promptText"></textarea></label><label>参考图（可选，PNG、JPEG 或 WebP，共最多 12 MB）<input type="file" multiple accept="image/png,image/jpeg,image/webp" id="refs"></label><button id="submit">开始生成</button></form>
<p role="status" id="statusText"></p><img id="preview" hidden alt="本次生成结果"><video hidden controls id="movie" style="max-width:100%"></video><a hidden id="download" download="private-image.png">下载结果</a>
<script>
const el=id=>document.getElementById(id);let url,timer;
function clearData(){document.forms[0].reset();el('movie').pause();el('movie').removeAttribute('src');el('movie').load();el('movie').hidden=true;el('preview').hidden=true;el('preview').removeAttribute('src');el('download').hidden=true;el('download').removeAttribute('href');if(url)URL.revokeObjectURL(url);url=null;clearTimeout(timer)}
addEventListener('pagehide',clearData);
el('download').onclick=()=>setTimeout(()=>{clearData();el('statusText').textContent='本页结果已清除'},1000);
document.forms[0].onsubmit=async e=>{e.preventDefault();if(url) return;el('submit').disabled=true;
try{const video=el('kind').value==='video';const files=[...el('refs').files];if(video&&files.length>1)throw Error('视频最多使用一张起始图');if(files.length>5||files.reduce((a,f)=>a+f.size,0)>12000000)throw Error('最多 5 张参考图，总大小最多 12 MB');
const images=await Promise.all(files.map(f=>new Promise((ok,no)=>{const r=new FileReader;r.onload=()=>ok(r.result);r.onerror=no;r.readAsDataURL(f)})));
el('statusText').textContent='正在生成，请保持本页打开';const r=await fetch(location.pathname,{method:'POST',headers:{'Content-Type':'application/json'},cache:'no-store',body:JSON.stringify({kind:video?'video':'image',prompt:el('promptText').value,images})});
if(!r.ok)throw Error((await r.json().catch(()=>({}))).detail||'生成失败');url=URL.createObjectURL(await r.blob());document.forms[0].reset();const viewer=el(video?'movie':'preview');viewer.src=url;viewer.hidden=false;el('download').download=video?'private-video.mp4':'private-image.png';el('download').href=url;el('download').hidden=false;el('statusText').textContent='结果仅在当前浏览器保留 10 分钟，请下载';timer=setTimeout(()=>{clearData();el('statusText').textContent='结果已过期'},600000)
}catch(err){el('statusText').textContent=err.message}finally{el('submit').disabled=false}};
</script></html>"""

def register(app, db, admin):
    logging.getLogger('uvicorn.access').addFilter(lambda record: not (isinstance(record.args,tuple) and len(record.args)>2 and str(record.args[2]).split('?')[0]=='/api/private-image'))
    slots = asyncio.Semaphore(2)
    video_slot = asyncio.Lock()

    @app.get('/api/private-image', include_in_schema=False)
    def page(user=Depends(admin)):
        return HTMLResponse(PAGE, headers=HEADERS)

    @app.post('/api/private-image', include_in_schema=False)
    async def generate(request: Request, user=Depends(admin)):
        if request.headers.get('content-type') != 'application/json':
            raise HTTPException(415)
        if slots.locked():
            raise HTTPException(429)
        async with slots:
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > 16_100_000:
                    raise HTTPException(413)
                raw.extend(chunk)
            try:
                data = json.loads(raw)
                prompt, images = data['prompt'], data['images']
                if not isinstance(prompt,str) or not 0 < len(prompt.strip()) <= 8000 or not isinstance(images,list) or len(images)>5:
                    raise ValueError()
                for image in images:
                    prefix, encoded = image.split(',',1)
                    if prefix not in ('data:image/png;base64','data:image/jpeg;base64','data:image/webp;base64'):
                        raise ValueError()
                    with Image.open(io.BytesIO(base64.b64decode(encoded,validate=True))) as ref:
                        ref.verify()
            except Exception:
                raise HTTPException(400,'请核对提示词和参考图') from None
            from .shared_capacity import acquire
            import os
            channel='gpu' if data.get('kind')=='video' else 'api'
            limit=1
            if channel=='api':
                control_path=Path(os.environ.get('COMFYLAN_QUEUE_DATA') or os.environ['COMFYLAN_DATA'])/'api-retry-control.json'
                control=json.loads(control_path.read_text(encoding='utf-8')) if control_path.exists() else {}
                if control.get('paused'):raise HTTPException(429,'API 通道已暂停')
                limit=max(1,min(5,int(control.get('concurrency',3))))
            slot=acquire(channel,limit)
            if slot is None:raise HTTPException(429,'当前通道已满，请稍后重试')
            with slot:
                if data.get('kind') == 'video':
                    from .private_video import generate_video
                    if len(images)>1:
                        raise HTTPException(400,'视频最多使用一张起始图')
                    if video_slot.locked():
                        raise HTTPException(429,'无痕视频正在生成，请稍后重试')
                    async with video_slot:
                        return await generate_video(request,prompt,images,HEADERS)
                if not MODEL or not ORCHESTRATOR:
                    raise HTTPException(503,'请先配置图像模型和响应模型')
                with db() as c:
                    row=c.execute('SELECT secret FROM voice_settings WHERE id=1').fetchone()
                if not row:
                    raise HTTPException(503,'API 未配置')
                proxy=os.environ.get('FRAMEWEAVE_API_PROXY') or None
                payload=dict(model=MODEL,prompt=prompt,size='auto',quality='high',n=1,output_format='png')
                if images:
                    payload['images']=[{'image_url':image} for image in images]
                endpoint='edits' if images else 'generations'
                try:
                    async with httpx.AsyncClient(proxy=proxy,trust_env=False,timeout=540) as client:
                        response=await request_image(client,payload=payload,headers={'Authorization':'Bearer '+protect_secret(row['secret'],True)},existing_id=None,persist_id=lambda response_id:True,is_active=lambda:True)
                    response.raise_for_status()
                    png=base64.b64decode(response.json()['data'][0]['b64_json'],validate=True)
                    with Image.open(io.BytesIO(png)) as result:
                        if result.format!='PNG':raise ValueError()
                        result.verify()
                except Exception:
                    raise HTTPException(502,'上游未返回可用图片') from None
                return Response(png,media_type='image/png',headers=HEADERS)
