import asyncio
import json
import subprocess
from pathlib import Path

import httpx
from fastapi import HTTPException, Response

async def generate_video(request, prompt, images, headers):
    import os, sys
    if not os.environ.get('FRAMEWEAVE_WORKER_ROOT'):
        raise HTTPException(503,'未配置本地视频节点')
    root = Path(os.environ['FRAMEWEAVE_WORKER_ROOT'])
    try:
        async with httpx.AsyncClient(trust_env=False,timeout=3) as client:
            queue = (await client.get('http://127.0.0.1:8188/queue')).raise_for_status().json()
            if queue['queue_running'] or queue['queue_pending']:
                raise HTTPException(409,'本机正在处理其他任务，请稍后重试')
            await client.post('http://127.0.0.1:8188/free',json={'unload_models':True,'free_memory':True})
    except httpx.HTTPError:
        raise HTTPException(503,'本机视频节点暂不可用') from None
    args = [os.environ.get('FRAMEWEAVE_COMFY_PYTHON',sys.executable),'-B',Path(__file__).with_name('private_video_worker.py'),'--lowvram']
    process = subprocess.Popen(args,cwd=root/'ComfyUI',stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    task = asyncio.create_task(asyncio.to_thread(process.communicate,json.dumps({'prompt':prompt,'images':images}).encode()))
    try:
        for _ in range(540):
            done,_ = await asyncio.wait({task},timeout=1)
            if done:
                video,_ = task.result()
                if process.returncode or video[4:8]!=b'ftyp':
                    raise HTTPException(503,'本机视频生成失败，请检查显存后重试')
                return Response(video,media_type='video/mp4',headers=headers)
            if await request.is_disconnected():
                raise HTTPException(499)
        raise HTTPException(504,'视频生成超时')
    finally:
        if process.poll() is None:
            # Windows venv launchers spawn the interpreter as a child process.
            await asyncio.to_thread(subprocess.run,['taskkill','/PID',str(process.pid),'/T','/F'],
                                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        await asyncio.shield(task)
