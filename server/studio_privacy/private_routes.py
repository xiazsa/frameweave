"""Private workspace media endpoints. Downloads are acknowledged separately from previews."""
import asyncio
from contextlib import suppress
from fastapi import Depends, Header, HTTPException, Request, Response
from .private_store import PrivateStore
from .private_logging import PrivateRequestScope

def register(app,admin,runtime_root=None):
    store=PrivateStore()
    headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'}
    async def clean_expired():
        while True:
            await asyncio.sleep(5)
            try:
                await asyncio.to_thread(store.sweep)
            except PermissionError:
                pass
            await asyncio.to_thread(store.folders.reap)

    @app.on_event('startup')
    async def start():
        from .runtime_folders import RuntimeFolders, DEFAULT_ROOT
        store.folders = RuntimeFolders(runtime_root or DEFAULT_ROOT)
        app.state.private_workspace_sweeper=asyncio.create_task(clean_expired())

    @app.on_event('shutdown')
    async def stop():
        task=app.state.private_workspace_sweeper
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        for key,session in tuple(store.sessions.items()):
            store.close(session.owner,key)
        store.folders.close()

    @app.post('/api/private/session')
    def begin(response:Response,u=Depends(admin)):
        response.headers.update(headers)
        try:return {'token':store.open(u['id'])}
        except BufferError:raise HTTPException(429) from None

    def scope(u=Depends(admin),x_private_session:str=Header()):
        owner=u['id']
        with store.lock:
            try:store._session(owner,x_private_session)
            except KeyError:raise HTTPException(404) from None
        return owner,x_private_session

    @app.post('/api/private/media')
    async def upload(request:Request,response:Response,session=Depends(scope)):
        mime=request.headers.get('content-type','')
        if mime not in {'image/png','image/jpeg','image/webp','video/mp4','audio/wav','audio/mpeg'}:
            raise HTTPException(415)
        content=bytearray()
        async for chunk in request.stream():
            if len(content)+len(chunk)>64*1024*1024:raise HTTPException(413)
            content.extend(chunk)
        response.headers.update(headers)
        try:return {'id':store.put(*session,content,mime)}
        except BufferError:raise HTTPException(507) from None
        except KeyError:raise HTTPException(410) from None

    @app.get('/api/private/media/{item}')
    def read(item:str,session=Depends(scope)):
        try:data,mime=store.read(*session,item)
        except KeyError:raise HTTPException(404) from None
        return Response(data,media_type=mime,headers=headers)

    @app.delete('/api/private/session')
    def discard(session=Depends(scope)):
        try:store.close(*session)
        except KeyError:pass
        return Response(status_code=204,headers=headers)

    @app.api_route('/api/private/workspace/{path:path}',methods=['GET','POST','PUT','DELETE'])
    async def workspace(path:str,request:Request,session=Depends(scope)):
        from .workspace_proxy import dispatch
        try:
            backend = await asyncio.to_thread(store.backend_for,*session)
        except KeyError:
            raise HTTPException(410) from None
        return await dispatch(backend,request,'/api/'+path)

    app.add_middleware(PrivateRequestScope)
    return store
