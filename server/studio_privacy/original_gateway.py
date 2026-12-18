"""Original URL gateway; a stale private cookie can never fall through to persistent writes."""
import asyncio
import hashlib
import hmac
import secrets
from urllib.parse import urlsplit
from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Literal

class PrivacyExtension(BaseModel):
    seconds: Literal[600,1800,3600,7200]
from .workspace_proxy import dispatch, ROUTES

COOKIE='comfylan_private'
def register_gateway(app, store, authenticate, admin, db):
    signing_key=secrets.token_bytes(32)
    def receipt(key,mid):
        return hmac.new(signing_key,(key+'|'+mid).encode(),hashlib.sha256).hexdigest()

    def error(status,detail):
        return JSONResponse({'detail':detail},status_code=status,headers={'Cache-Control':'no-store'})

    def configure_private(owner,key):
        backend=store.backend_for(owner,key)
        with db() as connection:
            row=connection.execute('SELECT secret FROM voice_settings WHERE id=1').fetchone()
        if row:backend.enable_api(row['secret'])
        return backend

    @app.post('/api/privacy/enable')
    async def enable(request:Request,u=Depends(admin)):
        current=request.cookies.get(COOKIE)
        if current:
            try:
                await asyncio.to_thread(store.backend_for,u['id'],current)
                return {'enabled':True}
            except KeyError:pass
        key=store.open(u['id'])
        try:await asyncio.to_thread(configure_private,u['id'],key)
        except BaseException:
            store.close(u['id'],key)
            raise
        res=JSONResponse({'enabled':True},headers={'Cache-Control':'no-store'})
        res.set_cookie(COOKIE,key,httponly=True,samesite='strict',secure=request.url.scheme=='https',path='/')
        return res

    @app.post('/api/privacy/download-complete')
    async def download_complete(request:Request,u=Depends(admin)):
        key=request.cookies.get(COOKIE)
        supplied=request.headers.get('x-private-receipt','')
        mid=request.headers.get('x-private-media','')
        if not key or not hmac.compare_digest(receipt(key,mid),supplied):
            raise HTTPException(409,'下载回执与当前会话不匹配')
        backend=await asyncio.to_thread(store.backend_for,u['id'],key)
        if await asyncio.to_thread(backend.has_other_results,mid):
            await asyncio.to_thread(backend.discard_downloaded_result,mid)
            return {'enabled':True,'session_cleared':False}
        try:await asyncio.to_thread(store.close,u['id'],key)
        except PermissionError:raise HTTPException(503,'文件仍被占用，正在自动重试清理')
        except KeyError:pass
        # Remain in private mode after cleanup. Never resume normal writes
        # simply because a result was saved.
        fresh=store.open(u['id'])
        await asyncio.to_thread(configure_private,u['id'],fresh)
        res=JSONResponse({'enabled':True,'session_cleared':True},headers={'Cache-Control':'no-store'})
        res.set_cookie(COOKIE,fresh,httponly=True,samesite='strict',secure=request.url.scheme=='https',path='/')
        return res

    @app.get('/api/privacy/status')
    def status(request:Request,u=Depends(admin)):
        key=request.cookies.get(COOKIE)
        if not key:return {'enabled':False}
        try:return {'enabled':True,'remaining_seconds':store.remaining(u['id'],key),'expired':False}
        except KeyError:return {'enabled':True,'remaining_seconds':0,'expired':True}

    @app.post('/api/privacy/extend')
    def extend(body:PrivacyExtension,request:Request,u=Depends(admin)):
        key=request.cookies.get(COOKIE)
        if not key:raise HTTPException(409,'请先开启无痕模式')
        try:return {'enabled':True,'remaining_seconds':store.extend(u['id'],key,body.seconds),'expired':False}
        except KeyError:raise HTTPException(410,'无痕会话已清理，请重新开启') from None

    @app.post('/api/privacy/discard')
    async def discard(request:Request,u=Depends(admin)):
        key=request.cookies.get(COOKIE)
        if key:
            try:await asyncio.to_thread(store.close,u['id'],key)
            except KeyError:pass
        res=JSONResponse({'enabled':False},headers={'Cache-Control':'no-store'})
        res.delete_cookie(COOKIE,path='/')
        return res

    @app.middleware('http')
    async def route_private(request,call_next):
        key=request.cookies.get(COOKIE)
        path=request.url.path
        # Login establishes authentication and must not require an existing session.
        if path=='/api/login':
            return await call_next(request)
        if key and path=='/api/logout':
            try:
                u=await asyncio.to_thread(authenticate,request)
                await asyncio.to_thread(store.close,u['id'],key)
            except (KeyError,HTTPException):pass
            res=await call_next(request)
            res.delete_cookie(COOKIE,path='/')
            return res
        if not key or path.startswith(('/api/privacy/','/api/account/notices/','/api/canvas-app/')) or path in ('/api/me','/api/health','/api/logout'):
            return await call_next(request)
        if request.method not in ('GET','HEAD','OPTIONS'):
            origin=request.headers.get('origin')
            if origin and urlsplit(origin).netloc not in (request.headers.get('host'),request.headers.get('x-forwarded-host')):
                return error(403,'Origin rejected')
        try:
            u=await asyncio.to_thread(authenticate,request)
            if u['role']!='admin':return error(403,'需要管理员权限')
            if path=='/api/canvas-status':
                return JSONResponse({'available':True,'enabled':True,'admin_only':True,'url':'/api/lan/canvas-app/canvas'},headers={'Cache-Control':'no-store'})
            if not ROUTES.fullmatch(path):
                return error(403,'当前操作不属于无痕创作会话')
            backend=await asyncio.to_thread(store.backend_for,u['id'],key)
            res=await dispatch(backend,request,path)
            if request.headers.get('x-private-download')=='1' and request.method=='GET' and res.status_code==200 and (path.startswith('/api/media/') or path.startswith('/api/admin/artworks/media/')):
                mid=path.rsplit('/',1)[-1]
                res.headers['X-Private-Receipt']=receipt(key,mid)
                res.headers['X-Private-Media']=mid
            return res
        except KeyError:return error(410,'无痕会话已清除，请重新开启')
        except HTTPException as exc:return error(exc.status_code,exc.detail)
