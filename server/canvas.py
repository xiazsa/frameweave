"""Account-scoped canvas persistence and storage administration.

Registered with the platform's existing authentication dependencies. SQLite
transactions serialize quota checks and revision changes across requests.
"""
import json
import time
import uuid
import io
import os
import asyncio
import shutil
import hashlib
from . import canvas_usage, image26_guard
from fastapi import Request
from pathlib import Path
import sys
from . import local_io
from PIL import Image
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from typing import Literal

GIB = 1024 ** 3


class CanvasWrite(BaseModel):
    revision: int = Field(ge=0)
    project: dict


class QuotaWrite(BaseModel):
    quota_gib: Literal[5, 10, 20]


class CanvasAccessWrite(BaseModel):
    enabled: bool = Field(strict=True)


class LibraryWrite(BaseModel):
    revision: int = Field(ge=0)
    assets: list[dict] = Field(max_length=10000)


def register(app, db, user, admin, data, *, admin_only=False, web_root=None, storage_root=None):
    media_root = Path(storage_root or os.environ.get('CANVAS_STORAGE_ROOT', str(data / 'canvas-files')))
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS canvas_access(
          user_id TEXT PRIMARY KEY REFERENCES users(id),enabled INTEGER NOT NULL DEFAULT 0,
          updated REAL NOT NULL,actor_id TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS canvas_access_audit(
          id TEXT PRIMARY KEY,actor_id TEXT NOT NULL,user_id TEXT NOT NULL,enabled INTEGER NOT NULL,created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS canvas_projects(
          id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
          title TEXT NOT NULL, document TEXT NOT NULL, revision INTEGER NOT NULL,
          bytes INTEGER NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
          deleted REAL);
        CREATE INDEX IF NOT EXISTS canvas_owner ON canvas_projects(user_id);
        CREATE TABLE IF NOT EXISTS storage_quotas(
          user_id TEXT PRIMARY KEY REFERENCES users(id), quota_bytes INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS storage_audit(
          id TEXT PRIMARY KEY, actor_id TEXT NOT NULL, user_id TEXT NOT NULL,
          old_bytes INTEGER NOT NULL, new_bytes INTEGER NOT NULL, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS storage_reservations(
          id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
          bytes INTEGER NOT NULL CHECK(bytes>=0), created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS canvas_library(
          user_id TEXT PRIMARY KEY REFERENCES users(id), document TEXT NOT NULL,
          revision INTEGER NOT NULL, bytes INTEGER NOT NULL, updated REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS canvas_reference_copies(
          source_id TEXT NOT NULL, user_id TEXT NOT NULL, reference_id TEXT NOT NULL,
          PRIMARY KEY(source_id,user_id));
        ''')
    canvas_usage.install(app,db,admin)
    def allowed(u):
        if u['role']=='admin': return True
        with db() as c: row=c.execute('SELECT enabled FROM canvas_access WHERE user_id=?',(u['id'],)).fetchone()
        return bool(row and row['enabled'])

    def canvas_user(u=Depends(user)):
        if not allowed(u): raise HTTPException(403,'管理员尚未为你开放无限画布，或已收回使用权限')
        return u

    @app.put('/api/admin/users/{uid}/canvas-access')
    def set_canvas_access(uid:str,body:CanvasAccessWrite,u=Depends(admin)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            target=c.execute('SELECT role FROM users WHERE id=?',(uid,)).fetchone()
            if not target: raise HTTPException(404,'账号不存在')
            if target['role']=='admin': raise HTTPException(400,'管理员始终拥有画布权限')
            c.execute('INSERT INTO canvas_access VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,updated=excluded.updated,actor_id=excluded.actor_id',(uid,int(body.enabled),time.time(),u['id']))
            c.execute('INSERT INTO canvas_access_audit VALUES(?,?,?,?,?)',(uuid.uuid4().hex,u['id'],uid,int(body.enabled),time.time()))
        return {'id':uid,'canvas_enabled':body.enabled}

    router = APIRouter(prefix='/api', dependencies=[Depends(canvas_user)])

    @router.get('/canvas-text/status')
    @router.get('/canvas-agent/status')
    def optional_extensions():
        # This distribution does not install an external text or agent service.
        return {'available': False}

    @app.get('/api/canvas-status')
    def canvas_status(u=Depends(user)):
        return {'available': allowed(u) and web_root is not None and (Path(web_root) / 'index.html').is_file(),
                'admin_only': False, 'enabled':allowed(u), 'url': '/api/lan/canvas-app/canvas'}

    if web_root is not None:
        root = Path(web_root).resolve()

        @router.get('/canvas-app/{resource:path}')
        def canvas_app(resource:str,request:Request,u=Depends(canvas_user)):
            if resource.strip('/').split('/')[0] in ('image','video','config'):
                raise HTTPException(404,'该功能暂未开放')
            target=(root/resource).resolve()
            if not target.is_relative_to(root): raise HTTPException(404,'页面不存在')
            if not target.is_file():
                if Path(resource).suffix: raise HTTPException(404,'文件不存在')
                target=root/'index.html'
            if not target.is_file(): raise HTTPException(503,'画布正在准备中')
            if target.name=="index.html" and request.headers.get("sec-fetch-dest")=="document":
                with db() as c: canvas_usage.record(c,u["id"],time.time(),opened=True)
            return FileResponse(target, headers={'Cache-Control':'no-store'} if target.name in ('index.html','config.js') else None)

    def usage(c, uid):
        quota = c.execute('SELECT quota_bytes FROM storage_quotas WHERE user_id=?', (uid,)).fetchone()
        media = c.execute('SELECT COALESCE(SUM(size),0) FROM media WHERE user_id=?', (uid,)).fetchone()[0]
        documents = c.execute('SELECT COALESCE(SUM(bytes),0) FROM canvas_projects WHERE user_id=?', (uid,)).fetchone()[0]
        documents += c.execute('SELECT COALESCE(SUM(bytes),0) FROM canvas_library WHERE user_id=?', (uid,)).fetchone()[0]
        reserved = c.execute('SELECT COALESCE(SUM(bytes),0) FROM storage_reservations WHERE user_id=?', (uid,)).fetchone()[0]
        return dict(quota_bytes=quota[0] if quota else 5*GIB, used_bytes=media+documents,
                    media_bytes=media, canvas_bytes=documents, reserved_bytes=reserved)

    def owned(c, pid, uid, include_deleted=False):
        row = c.execute('SELECT * FROM canvas_projects WHERE id=? AND user_id=?', (pid,uid)).fetchone()
        if not row or (row['deleted'] is not None and not include_deleted):
            raise HTTPException(404, '画布不存在或无权访问')
        return row

    def summary(row):
        return {k: row[k] for k in ('id','title','revision','bytes','created','updated','deleted')}

    @router.get('/canvas-library')
    def get_library(u=Depends(user)):
        with db() as c:
            row=c.execute('SELECT document,revision FROM canvas_library WHERE user_id=?',(u['id'],)).fetchone()
            return {'assets':json.loads(row['document']) if row else [],'revision':row['revision'] if row else 0}

    @router.put('/canvas-library')
    def save_library(body:LibraryWrite,u=Depends(user)):
        ids=set()
        for asset in body.assets:
            aid=asset.get('id')
            if not isinstance(aid,str) or not aid or aid in ids or asset.get('kind') not in ('text','image','video','audio') or not isinstance(asset.get('data'),dict):
                raise HTTPException(422,'素材格式或 ID 无效')
            ids.add(aid)
        document=json.dumps(body.assets,ensure_ascii=False,separators=(',',':')); size=len(document.encode('utf-8'))
        if size>20*1024**2: raise HTTPException(413,'素材索引过大，请将媒体作为文件上传')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT revision,bytes FROM canvas_library WHERE user_id=?',(u['id'],)).fetchone()
            revision=row['revision'] if row else 0
            if body.revision!=revision: raise HTTPException(409,'素材库已在其他窗口修改，请导出当前素材后重新加载')
            state=usage(c,u['id']); delta=size-(row['bytes'] if row else 0)
            if delta>0 and state['used_bytes']+state['reserved_bytes']+delta>state['quota_bytes']:
                raise HTTPException(413,'空间不足，请清理素材或联系管理员扩容')
            c.execute('''INSERT INTO canvas_library VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET
                document=excluded.document,revision=excluded.revision,bytes=excluded.bytes,updated=excluded.updated''',
                (u['id'],document,revision+1,size,time.time()))
            return {'revision':revision+1}

    @router.get('/storage')
    def my_storage(u=Depends(user)):
        with db() as c: return usage(c,u['id'])

    @router.get('/canvas-assets')
    def list_assets(u=Depends(user)):
        with db() as c:
            order="COALESCE((SELECT created FROM jobs WHERE jobs.id=media.job_id),0) DESC,id" if getattr(c,'dialect',None)=='postgresql' else 'rowid DESC'
            rows=c.execute('SELECT id,mime,size,job_id FROM media WHERE user_id=? ORDER BY '+order,(u['id'],)).fetchall()
            return [dict(row)|{'url':'/api/media/'+row['id']} for row in rows]

    @router.get('/canvas-jobs/{jid}')
    def get_job(jid:str,u=Depends(user)):
        with db() as c:
            row=c.execute('SELECT id,status,error FROM jobs WHERE id=? AND user_id=?',(jid,u['id'])).fetchone()
            if not row: raise HTTPException(404,'任务不存在或无权访问')
            outputs=c.execute('SELECT id,mime,size FROM media WHERE job_id=? AND user_id=?',(jid,u['id'])).fetchall()
            return dict(row)|{'outputs':[dict(output)|{'url':'/api/media/'+output['id']} for output in outputs]}

    @router.get('/canvas-assets/{mid}')
    def asset_metadata(mid:str,u=Depends(user)):
        with db() as c: row=c.execute('SELECT * FROM media WHERE id=? AND user_id=?',(mid,u['id'])).fetchone()
        if not row: raise HTTPException(404,'素材不存在或无权访问')
        result={key:row[key] for key in ('id','mime','size')}
        if row['mime'].startswith('image/'):
            with Image.open(local_io.require(row)) as image: result.update(width=image.width,height=image.height)
        return result|{'url':'/api/media/'+mid}

    @router.post('/canvas-assets/{mid}/reference')
    def reusable_image(mid:str,u=Depends(user)):
        local_io.admission(150*1024**2)
        temporary=None; target=None
        try:
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                source=c.execute("SELECT * FROM media WHERE id=? AND user_id=? AND mime LIKE 'image/%'",(mid,u['id'])).fetchone()
                if not source: raise HTTPException(404,'参考图片不存在或无权访问')
                if source['job_id'] is None:
                    local_io.require(source)
                    return {'id':mid}
                old=c.execute('SELECT m.id,m.path,m.size FROM canvas_reference_copies r JOIN media m ON m.id=r.reference_id WHERE r.source_id=? AND r.user_id=? AND m.user_id=?',(mid,u['id'],u['id'])).fetchone()
                if old:
                    local_io.require(old)
                    return {'id':old['id']}
                state=usage(c,u['id']); size=Path(local_io.require(source)).stat().st_size
                if state['used_bytes']+state['reserved_bytes']+size>state['quota_bytes']:
                    raise HTTPException(413,'空间不足，无法保存参考副本，请清理素材或扩容')
                refid=uuid.uuid4().hex; directory=media_root/'users'/u['id']/'assets'/'references'
                directory.mkdir(parents=True,exist_ok=True)
                target=directory/(refid+Path(source['path']).suffix); temporary=directory/(refid+'.part')
                shutil.copyfile(local_io.require(source),temporary); temporary.replace(target)
                c.execute('INSERT INTO media VALUES(?,?,?,?,?,NULL)',(refid,u['id'],str(target),source['mime'],size))
                if not local_io.ENABLED:
                    with target.open('rb') as saved:
                        checksum=hashlib.file_digest(saved,'sha256').hexdigest()
                    image26_guard.record_digest(c,refid,size,checksum)
                c.execute('INSERT INTO canvas_reference_copies VALUES(?,?,?) ON CONFLICT(source_id,user_id) DO UPDATE SET reference_id=excluded.reference_id',(mid,u['id'],refid))
            return {'id':refid}
        except BaseException:
            if temporary is not None:temporary.unlink(missing_ok=True)
            if target is not None:local_io.discard_if_uncommitted(target,sys.exc_info()[1])
            raise

    @router.post('/canvas-assets/images')
    def upload_image(file:UploadFile=File(...),u=Depends(user)):
        try:
            local_io.admission(20*1024**2)
            content=file.file.read(20*1024**2+1)
            if len(content)>20*1024**2: raise HTTPException(413,'图片上限 20 MB')
            try:
                with Image.open(io.BytesIO(content)) as image:
                    if image.format not in ('PNG','JPEG','WEBP') or image.width*image.height>40_000_000:
                        raise HTTPException(422,'图片格式或像素大小不支持')
                    mime=Image.MIME[image.format]; width,height=image.size; image.verify()
            except HTTPException: raise
            except Exception: raise HTTPException(422,'请上传可读取的 PNG、JPEG 或 WebP 图片')
            mid=uuid.uuid4().hex
            directory=media_root/'users'/u['id']/'assets'/'images'
            extension={'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp'}[mime]
            target=directory/(mid+extension); temporary=directory/(mid+'.part')
            checksum = hashlib.sha256(content).hexdigest() if not local_io.ENABLED else None
            try:
                with db() as c:
                    c.execute('BEGIN IMMEDIATE')
                    state=usage(c,u['id'])
                    if state['used_bytes']+state['reserved_bytes']+len(content)>state['quota_bytes']:
                        raise HTTPException(413,'空间不足，请清理素材或联系管理员扩容')
                    directory.mkdir(parents=True,exist_ok=True)
                    temporary.write_bytes(content); temporary.replace(target)
                    c.execute('INSERT INTO media VALUES(?,?,?,?,?,NULL)',(mid,u['id'],str(target),mime,len(content)))
                    image26_guard.record_digest(c,mid,len(content),checksum)
                return {'id':mid,'url':'/api/media/'+mid,'mime':mime,'size':len(content),'width':width,'height':height}
            except BaseException:
                temporary.unlink(missing_ok=True); local_io.discard_if_uncommitted(target,sys.exc_info()[1])
                raise
        finally: file.file.close()

    @router.post('/canvas-assets/media')
    def upload_media(file:UploadFile=File(...),u=Depends(user)):
        mid=uuid.uuid4().hex; reserved=False; committed=False
        directory=media_root/'users'/u['id']/'assets'/'media'
        temporary=directory/(mid+'.part'); target=None
        local_io.admission(512*1024**2)
        size=file.size or 0
        try:
            if not 0<size<=512*1024**2: raise HTTPException(413,'音视频文件需大于 0 且不超过 512 MB')
            with db() as c:
                c.execute('BEGIN IMMEDIATE'); state=usage(c,u['id'])
                if state['used_bytes']+state['reserved_bytes']+size>state['quota_bytes']:
                    raise HTTPException(413,'空间不足，请清理素材或联系管理员扩容')
                c.execute('INSERT INTO storage_reservations VALUES(?,?,?,?)',(mid,u['id'],size,time.time()))
            reserved=True
            directory.mkdir(parents=True,exist_ok=True)
            total=0
            with temporary.open('wb') as out:
                while chunk:=file.file.read(1024*1024):
                    total+=len(chunk)
                    if total>size: raise HTTPException(413,'上传大小与声明不一致')
                    out.write(chunk)
            if total!=size: raise HTTPException(422,'上传文件不完整')
            def inspect():
                import av
                with temporary.open('rb') as source: header=source.read(16)
                # Only local media containers, never playlist/URL protocols.
                if not (header[4:8]==b'ftyp' or header[:4] in (b'RIFF',b'OggS',b'fLaC',b'\x1aE\xdf\xa3') or header[:3]==b'ID3' or (header[:1]==b'\xff' and len(header)>1 and header[1]&0xe0==0xe0)):
                    raise ValueError('不支持的媒体容器')
                with av.open(str(temporary),options={'protocol_whitelist':'file'}) as media:
                    video=next(iter(media.streams.video),None)
                    audio=next(iter(media.streams.audio),None)
                    stream=video or audio
                    if stream is None: raise ValueError('没有音视频轨道')
                    if video and (video.width<=0 or video.height<=0 or video.width*video.height>3840*2160):
                        raise ValueError('视频分辨率不能超过 4K')
                    next(media.decode(stream))
                    duration=float(stream.duration*stream.time_base) if stream.duration is not None else float(media.duration or 0)/1_000_000
                    fmt=media.format.name
                    if 'mov' in fmt: extension,mime=('.mp4','video/mp4') if video else ('.m4a','audio/mp4')
                    elif 'matroska' in fmt or 'webm' in fmt: extension,mime=('.webm','video/webm') if video else ('.webm','audio/webm')
                    elif 'wav' in fmt: extension,mime='.wav','audio/wav'
                    elif 'mp3' in fmt: extension,mime='.mp3','audio/mpeg'
                    elif 'flac' in fmt: extension,mime='.flac','audio/flac'
                    elif 'ogg' in fmt: extension,mime='.ogg','video/ogg' if video else 'audio/ogg'
                    else: raise ValueError('不支持的音视频格式')
                    return extension,mime,{'width':video.width if video else None,'height':video.height if video else None,'durationMs':round(duration*1000) if duration>0 else None}
            try: extension,mime,metadata=inspect()
            except Exception: raise HTTPException(422,'请上传可解码的 MP4、WebM、WAV、MP3、M4A、FLAC 或 OGG 文件（视频最高 4K）')
            target=directory/(mid+extension)
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                temporary.replace(target)
                c.execute('INSERT INTO media VALUES(?,?,?,?,?,NULL)',(mid,u['id'],str(target),mime,total))
                c.execute('DELETE FROM storage_reservations WHERE id=?',(mid,))
            committed=True
            return {'id':mid,'url':'/api/media/'+mid,'mime':mime,'size':total,**metadata}
        finally:
            file.file.close()
            if not committed:
                temporary.unlink(missing_ok=True)
                if target is not None: local_io.discard_if_uncommitted(target,sys.exc_info()[1])
                if reserved:
                    with db() as c: c.execute('DELETE FROM storage_reservations WHERE id=?',(mid,))

    @router.get('/admin/storage')
    def all_storage(u=Depends(admin)):
        with db() as c:
            rows=c.execute('SELECT u.id,u.name,u.role,p.real_name FROM users u LEFT JOIN user_profiles p ON p.user_id=u.id').fetchall()
            return [dict(row)|usage(c,row['id']) for row in rows]

    @router.put('/admin/storage/{uid}')
    def set_quota(uid:str,body:QuotaWrite,u=Depends(admin)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            if not c.execute('SELECT 1 FROM users WHERE id=?',(uid,)).fetchone():
                raise HTTPException(404,'账号不存在')
            old=usage(c,uid)['quota_bytes']; new=body.quota_gib*GIB
            c.execute('INSERT INTO storage_quotas VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET quota_bytes=excluded.quota_bytes',(uid,new))
            c.execute('INSERT INTO storage_audit VALUES(?,?,?,?,?,?)',(uuid.uuid4().hex,u['id'],uid,old,new,time.time()))
            return usage(c,uid)

    @router.get('/canvases')
    def list_canvases(trash:bool=False,u=Depends(user)):
        with db() as c:
            rows=c.execute('SELECT * FROM canvas_projects WHERE user_id=? AND '+('deleted IS NOT NULL' if trash else 'deleted IS NULL')+' ORDER BY updated DESC',(u['id'],)).fetchall()
            return [summary(row) for row in rows]

    @router.get('/canvases/{pid}')
    def get_canvas(pid:str,u=Depends(user)):
        with db() as c:
            row=owned(c,pid,u['id'])
            return summary(row)|{'project':json.loads(row['document'])}

    @router.put('/canvases/{pid}')
    def save_canvas(pid:str,body:CanvasWrite,u=Depends(user)):
        project=body.project
        if project.get('id')!=pid or not isinstance(project.get('title'),str) or not project['title'].strip():
            raise HTTPException(422,'画布 ID 和名称无效')
        if not isinstance(project.get('nodes'),list) or not isinstance(project.get('connections'),list):
            raise HTTPException(422,'画布节点和连线格式无效')
        document=json.dumps(project,ensure_ascii=False,separators=(',',':')); size=len(document.encode('utf-8'))
        now=time.time()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT * FROM canvas_projects WHERE id=?',(pid,)).fetchone()
            if row and (row['user_id']!=u['id'] or row['deleted'] is not None):
                raise HTTPException(404,'画布不存在或无权访问')
            revision=row['revision'] if row else 0
            if body.revision!=revision: raise HTTPException(409,'画布已在其他窗口修改，请保留当前内容后重新加载')
            state=usage(c,u['id']); delta=size-(row['bytes'] if row else 0)
            if delta>0 and state['used_bytes']+state['reserved_bytes']+delta>state['quota_bytes']:
                raise HTTPException(413,'空间不足，请清理素材或联系管理员扩容')
            c.execute('''INSERT INTO canvas_projects VALUES(?,?,?,?,?,?,?,?,NULL)
              ON CONFLICT(id) DO UPDATE SET title=excluded.title,document=excluded.document,
              revision=excluded.revision,bytes=excluded.bytes,updated=excluded.updated''',
              (pid,u['id'],project['title'],document,revision+1,size,row['created'] if row else now,now))
            canvas_usage.record(c,u['id'],now)
            return {'id':pid,'revision':revision+1,'bytes':size,'updated':now}

    @router.delete('/canvases/{pid}')
    def delete_canvas(pid:str,revision:int,u=Depends(user)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE'); row=owned(c,pid,u['id'])
            if revision!=row['revision']: raise HTTPException(409,'画布已修改，请刷新后重试')
            c.execute('UPDATE canvas_projects SET deleted=?,revision=revision+1 WHERE id=?',(time.time(),pid))
        return {'ok':True}

    @router.post('/canvases/{pid}/restore')
    def restore_canvas(pid:str,u=Depends(user)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE'); owned(c,pid,u['id'],True)
            c.execute('UPDATE canvas_projects SET deleted=NULL,revision=revision+1,updated=? WHERE id=?',(time.time(),pid))
        return {'ok':True}

    app.include_router(router)
