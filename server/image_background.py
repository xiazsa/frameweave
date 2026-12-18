"""Recoverable Responses API image task, with one create request per job."""
import asyncio
import os
import json
import time
import httpx
from .database import CONNECTION_ERRORS

API='https://api.openai.com/v1/responses'
ORCHESTRATOR=os.environ.get('FRAMEWEAVE_RESPONSE_MODEL','').strip()

class PreflightError(RuntimeError):
    pass

async def database_call(operation,*args):
    # Keep the known upstream response ID in memory while the database recovers.
    while True:
        try:return await asyncio.to_thread(operation,*args)
        except CONNECTION_ERRORS+(OSError,):await asyncio.sleep(3)

async def request_image(client,headers,payload,existing_id,persist_id,is_active):
    if not ORCHESTRATOR or not payload.get('model'):
        raise PreflightError('请先配置图像模型和响应模型')
    image_refs=payload.get('images') or []
    content=[{'type':'input_text','text':payload['prompt']}]
    content.extend({'type':'input_image','image_url':image['image_url']} for image in image_refs)
    body={'model':ORCHESTRATOR,'background':True,'store':False,
          'input':[{'role':'user','content':content}],
          'tools':[{'type':'image_generation','model':payload['model'],'action':'edit' if image_refs else 'generate',
                    'quality':payload.get('quality','high'),'output_format':'png','size':'auto'}],
          'tool_choice':{'type':'image_generation'}}
    response_id=existing_id if existing_id and existing_id.startswith('resp_') else None
    if response_id is None:
        # A read-only preflight checks the actual API route before any billable
        # POST. The same HTTP client can reuse a healthy connection.
        healthy=False
        for attempt in range(6):
            if not await database_call(is_active):return None
            try:
                check=await client.get('https://api.openai.com/v1/models',headers=headers,timeout=15)
                if check.status_code==200:
                    healthy=True
                    break
                if check.status_code not in (429,500,502,503,504):return check
            except httpx.TransportError:
                pass
            if attempt<5:await asyncio.sleep(min(2**attempt,8))
        if not healthy:raise PreflightError('API preflight unavailable; image request not sent')
        # Receive and durably save the response ID before waiting for generation.
        # After receiving an ID, any transport failure is recovered by GET only.
        body['stream']=True
        for attempt in range(5):
            if not await database_call(is_active):return None
            try:
                async with client.stream('POST',API,headers=headers,json=body,timeout=httpx.Timeout(600,connect=25)) as response:
                    if response.status_code!=200:
                        await response.aread()
                        return response
                    async for line in response.aiter_lines():
                        if not line.startswith('data:'):continue
                        value=line[5:].strip()
                        if value=='[DONE]':break
                        event=json.loads(value)
                        candidate=(event.get('response') or {}).get('id')
                        if candidate and response_id is None:
                            if not isinstance(candidate,str) or not candidate.startswith('resp_'):
                                raise ValueError('Invalid background response id')
                            response_id=candidate
                            if not await database_call(persist_id,response_id):
                                try:await client.post(API+'/'+response_id+'/cancel',headers=headers)
                                except httpx.HTTPError:pass
                                return None
                        if event.get('type') in ('response.completed','response.failed','response.incomplete'):
                            break
                if response_id is None:raise RuntimeError('Submission ended before response ID; do not resubmit')
                break
            except httpx.TransportError as exc:
                if response_id is not None:break
                if not isinstance(exc,(httpx.ConnectError,httpx.ConnectTimeout,httpx.ProxyError)) or attempt==4:
                    raise
                await asyncio.sleep(min(2**attempt,8))
    deadline=time.monotonic()+900
    while time.monotonic()<deadline:
        if not await database_call(is_active):
            try:await client.post(API+'/'+response_id+'/cancel',headers=headers)
            except httpx.HTTPError:pass
            return None
        try:
            response=await client.get(API+'/'+response_id,headers=headers,timeout=30)
            if response.status_code==429 or response.status_code>=500:
                await asyncio.sleep(5);continue
            if response.status_code!=200:raise RuntimeError('Could not retrieve background result')
            obj=response.json();status=obj.get('status')
            if status=='completed':
                # The response can finish normally while its image tool fails.
                # Preserve that explicit failure instead of reporting an unknown submission.
                calls=[item for item in obj.get('output',[]) if item.get('type')=='image_generation_call']
                failures=[item for item in calls if item.get('status') in ('failed','cancelled') or item.get('error')]
                if failures and not any(item.get('result') for item in calls):
                    err=failures[0].get('error') or {}
                    return httpx.Response(400,json={'error':{'code':str(err.get('code') or 'image_generation_failed')}},request=response.request)
                images=[item.get('result') for item in obj.get('output',[]) if item.get('type')=='image_generation_call' and item.get('result')]
                if len(images)!=1 or not isinstance(images[0],str) or len(images[0])>80*1024*1024:
                    raise ValueError('Background task returned no final image')
                return httpx.Response(200,json={'data':[{'b64_json':images[0]}]},request=response.request)
            if status in ('failed','cancelled','incomplete'):
                err=obj.get('error') or {}
                code=str(err.get('code') or '')
                for item in obj.get('output',[]):
                    if item.get('error') and not code:code=str(item['error'].get('code') or '')
                return httpx.Response(400,json={'error':{'code':code or status}},request=response.request)
        except (httpx.TransportError,httpx.TimeoutException):
            pass
        await asyncio.sleep(4)
    raise TimeoutError('Background image is still pending; response id retained')
