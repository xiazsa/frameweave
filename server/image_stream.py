"""Read image generation SSE and return only a complete final image."""
import json
import httpx

async def request_image(client,url,headers,payload):
    payload={**payload,'stream':True,'partial_images':2}
    async with client.stream('POST',url,headers=headers,json=payload) as response:
        if response.status_code!=200:
            content=await response.aread()
            return httpx.Response(response.status_code,content=content,request=response.request)
        event=[]
        async for line in response.aiter_lines():
            if line.startswith('data:'):
                event.append(line[5:].lstrip())
            elif not line and event:
                raw='\n'.join(event);event=[]
                if raw=='[DONE]':break
                message=json.loads(raw)
                kind=message.get('type','')
                if kind in ('image_generation.completed','image_edit.completed'):
                    image=message.get('b64_json')
                    if not isinstance(image,str) or len(image)>80*1024*1024:
                        raise ValueError('Invalid final image payload')
                    return httpx.Response(200,json={'data':[{'b64_json':image}]},request=response.request)
                if kind=='error' or message.get('error'):
                    raise RuntimeError('Image stream returned an error')
        raise RuntimeError('Image stream ended before a final image')
