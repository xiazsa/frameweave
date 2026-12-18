"""Authenticated adapter for the original studio's routes in an isolated backend."""
import asyncio
import re
import json
import httpx
from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

ROUTES=re.compile(r'/api/(?:uploads(?:/video|/audio)?|presets|estimates|flux-reviews|jobs(?:/[a-f0-9]{32}/(?:cancel|confirm-expansion|discard-expansion))?|media/[a-f0-9]{32}|workers|subscription|storage|canvas-status|canvas-library|canvas-assets(?:/[A-Za-z0-9-]+(?:/reference)?)?|canvas-jobs/[a-f0-9]{32}|canvases(?:/[A-Za-z0-9_-]+(?:/restore)?)?|voice/(?:setup|settings|jobs(?:/[a-f0-9]{32})?)|admin/(?:overview|artworks(?:/media/[a-f0-9]{32})?|jobs|queue/move|tasks/[a-f0-9]{32}(?:/inputs/[0-9]+|/stop)?|api-retry(?:/[A-Za-z0-9_-]+)*))')
FORWARDED={'content-type','content-length','range','if-range','accept'}
RETURNED={'content-type','content-length','content-range','accept-ranges','content-disposition'}

async def dispatch(backend,request:Request,path):
    if not ROUTES.fullmatch(path):
        raise HTTPException(404,'此接口未接入无痕工作区')
    if request.method=='POST' and path=='/api/jobs':
        try:
            data=await request.json()
            preset=data['preset']
            if not isinstance(preset,str):raise ValueError()
        except (ValueError,KeyError,TypeError):
            raise HTTPException(422,'无效的任务参数') from None
        if data.get('target_worker_id') not in (None,'','private-local'):
            raise HTTPException(409,'无痕任务只能分配到指定的 本地 GPU')
        resolution=data.get('resolution') or 0
        if isinstance(resolution,int) and (((preset.startswith("wan") or (preset.startswith("h3-") and not preset.startswith("h3-image-"))) and resolution>=1440) or (preset=='h3-reference-video-v1' and resolution>=1080)):
            raise HTTPException(422,'此规格需要 80 GB 显存，超出无痕节点容量，请降低分辨率')
        if data.get('auto_expand_prompt') or data.get('expansion_only'):
            await asyncio.to_thread(backend.ensure_executor,'flux3-text-v1')
        await asyncio.to_thread(backend.ensure_executor,preset)
    # Forward only protocol fields. Never pass production cookies or bearer tokens.
    client=httpx.AsyncClient(base_url=str(backend.client.base_url),trust_env=False,timeout=650,
                             cookies={'comfylan_session':backend.token})
    try:
        query=request.scope.get('query_string',b'').decode('ascii')
        req=client.build_request(request.method,path+('?' + query if query else ''),
                                 content=request.stream() if request.method in ('POST','PUT','PATCH') else None,
                                 headers={k:v for k,v in request.headers.items() if k in FORWARDED})
        upstream=await client.send(req,stream=True)
    except BaseException:
        await client.aclose()
        raise
    async def body():
        try:
            async for chunk in upstream.aiter_raw():yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()
    headers={k:v for k,v in upstream.headers.items() if k in RETURNED}
    headers['Cache-Control']='private, no-store'
    return StreamingResponse(body(),status_code=upstream.status_code,headers=headers)
