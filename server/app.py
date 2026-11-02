import hashlib, hmac, io, json, os, re, secrets, sqlite3, time, uuid, shutil, asyncio, subprocess, sys
from typing import Literal
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import FastAPI, HTTPException, Request, Response, UploadFile, File, Form, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from PIL import Image, ImageOps
from .workflows import PRESETS, build, resolve_settings, validate_references, WAN_BASELINE, SAMPLING_REVISION, reference_worker_eligible
from . import subscription
from . import estimates
PRESETS=[*PRESETS,*subscription.presets()]

ROOT=Path(__file__).resolve().parents[1]
baseline_file=ROOT/'server/baseline-prompts.json'
if baseline_file.exists():
    for preset in PRESETS:preset['prompt_template']=json.loads(baseline_file.read_text(encoding='utf-8')).get(preset['id'])
DATA=Path(os.environ.get('COMFYLAN_DATA', ROOT/'data'))
DATA.mkdir(parents=True,exist_ok=True)
(DATA/'media').mkdir(exist_ok=True)
DB=DATA/'platform.db'
ACTIVE=('assigned','running','collecting','uncertain')

from .database import connect as database_connect, columns as database_columns

def db():
    return database_connect(DB)

def init():
    with db() as c:
        if not os.environ.get('COMFYLAN_DATABASE_URL'):c.execute('PRAGMA journal_mode=WAL')
        c.executescript('''
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,name TEXT UNIQUE,password TEXT,role TEXT,created REAL);
        CREATE TABLE IF NOT EXISTS password_state(user_id TEXT PRIMARY KEY REFERENCES users(id),must_change INTEGER NOT NULL DEFAULT 0,changed_at REAL,initial_hash TEXT);
        CREATE TABLE IF NOT EXISTS password_audit(id INTEGER PRIMARY KEY,actor_id TEXT,user_id TEXT,action TEXT,at REAL);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),expires REAL);
        CREATE TABLE IF NOT EXISTS user_profiles(user_id TEXT PRIMARY KEY REFERENCES users(id),real_name TEXT NOT NULL DEFAULT '',confirmed INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS workers(id TEXT PRIMARY KEY,name TEXT,token TEXT UNIQUE,enabled INTEGER DEFAULT 1,last_seen REAL DEFAULT 0,info TEXT DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS pairs(code TEXT PRIMARY KEY,expires REAL);
        CREATE TABLE IF NOT EXISTS media(id TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),path TEXT,mime TEXT,size INTEGER,job_id TEXT);
        CREATE TABLE IF NOT EXISTS media_metadata(id TEXT PRIMARY KEY REFERENCES media(id),metadata TEXT);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),request_key TEXT,preset TEXT,params TEXT,image_id TEXT,status TEXT,worker_id TEXT,prompt_id TEXT,error TEXT,created REAL,updated REAL,started REAL,UNIQUE(user_id,request_key));
        CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status,created);
        CREATE INDEX IF NOT EXISTS jobs_worker_started ON jobs(worker_id,started);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,job_id TEXT,at REAL,status TEXT,message TEXT);
        CREATE INDEX IF NOT EXISTS events_job_status ON events(job_id,status,at);
        CREATE TABLE IF NOT EXISTS login_limits(key TEXT PRIMARY KEY,count INTEGER,until REAL);
        ''')
        columns=database_columns(c,'jobs')
        for name,kind in [('queue_order','REAL'),('cancel_requested','INTEGER DEFAULT 0')]:
            if name not in columns:c.execute(f'ALTER TABLE jobs ADD COLUMN {name} {kind}')
init()
app=FastAPI(title='FrameWeave',docs_url=None,redoc_url=None)

from .database import CONNECTION_ERRORS
from fastapi.responses import JSONResponse

async def database_unavailable(request, exc):
    return JSONResponse(status_code=503,content={'detail':'数据库正在恢复连接，请稍后刷新；已提交的任务请先核对状态。'},headers={'Retry-After':'5'})

for connection_error in CONNECTION_ERRORS:
    app.add_exception_handler(connection_error,database_unavailable)

def fail(code,msg): raise HTTPException(code,msg)
def digest(v): return hashlib.sha256(v.encode()).hexdigest()
def password(v,salt=None):
    salt=salt or secrets.token_hex(16)
    return salt+':'+hashlib.scrypt(v.encode(),salt=salt.encode(),n=16384,r=8,p=1).hex()

@app.middleware('http')
async def protect(request, call_next):
    if request.method not in ('GET','HEAD','OPTIONS'):
        origin=request.headers.get('origin')
        if origin and urlsplit(origin).netloc not in (request.headers.get('host'),request.headers.get('x-forwarded-host')):
            return Response('Origin rejected',status_code=403)
    response=await call_next(request)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Cache-Control']='no-store'
    return response

def user(request:Request):
    with db() as c:
        row=c.execute('SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE token=? AND expires>?',
                      (digest(request.cookies.get('comfylan_session','')),time.time())).fetchone()
    if not row: fail(401,'请先登录')
    result=public_user(dict(row))
    if result['requires_password_change'] and request.url.path not in ('/api/me','/api/password','/api/logout'):
        fail(403,'请先修改初始或临时密码后继续使用')
    if result['requires_name'] and request.url.path not in ('/api/me','/api/profile/name','/api/password','/api/logout'):
        fail(403,'请刷新页面并填写自己的姓名后继续使用，登录账号和历史作品保持不变。')
    return {**dict(row),**result}

def public_user(u):
    with db() as c:profile=c.execute('SELECT real_name,confirmed FROM user_profiles WHERE user_id=?',(u['id'],)).fetchone()
    with db() as c:security=c.execute('SELECT must_change,changed_at FROM password_state WHERE user_id=?',(u['id'],)).fetchone()
    with db() as c:canvas=c.execute('SELECT enabled FROM canvas_access WHERE user_id=?',(u['id'],)).fetchone()
    real_name=profile['real_name'] if profile else ''
    return {k:u[k] for k in ('id','name','role')}|{'canvas_enabled':u['role']=='admin' or bool(canvas and canvas['enabled']),'created':u.get('created'),'name_confirmed':bool(profile and profile['confirmed'] and real_name),'password_changed_at':security['changed_at'] if security else None,'requires_password_change':bool(security and security['must_change']),'real_name':real_name,'display_name':real_name or u['name'],'requires_name':u['role']!='admin' and not (profile and profile['confirmed'] and real_name)}

def admin(u=Depends(user)):
    if u['role']!='admin': fail(403,'需要管理员权限')
    return u

def worker(request:Request):
    with db() as c:
        w=c.execute('SELECT * FROM workers WHERE token=?',(digest(request.headers.get('authorization','').removeprefix('Bearer ')),)).fetchone()
    if not w: fail(401,'Worker token invalid')
    return dict(w)

class Credentials(BaseModel):
    name:str=Field(min_length=2,max_length=32,pattern=r'^[a-zA-Z0-9_-]+$')
    password:str=Field(min_length=10,max_length=128)
    setup_code:str=''

@app.get('/api/health')
def health(): return {'ok':True,'version':'0.1.0'}

@app.get('/api/setup')
def setup():
    with db() as c: return {'required':c.execute('SELECT COUNT(*) FROM users').fetchone()[0]==0}

@app.post('/api/setup')
def setup_admin(body:Credentials,request:Request,response:Response):
    # Bootstrap is only allowed from this computer. Proxy supplies original address.
    bootstrap=os.environ.get('COMFYLAN_SETUP_CODE','')
    if not bootstrap or not hmac.compare_digest(body.setup_code,bootstrap): fail(403,'请使用主机安装工具创建管理员')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if c.execute('SELECT COUNT(*) FROM users').fetchone()[0]: fail(409,'管理员已创建')
        uid=uuid.uuid4().hex
        c.execute('INSERT INTO users VALUES(?,?,?,?,?)',(uid,body.name,password(body.password),'admin',time.time()))
    return login(body,request,response)

@app.post('/api/login')
def login(body:Credentials,request:Request,response:Response):
    key=request.headers.get('x-comfylan-client',request.client.host)+':'+body.name
    with db() as c:
        limit=c.execute('SELECT * FROM login_limits WHERE key=?',(key,)).fetchone()
        if limit and limit['until']>time.time() and limit['count']>=10: fail(429,'尝试过多，请 10 分钟后再试')
        u=c.execute('SELECT * FROM users WHERE name=?',(body.name,)).fetchone()
        if not u or not hmac.compare_digest(u['password'],password(body.password,u['password'].split(':')[0])):
            count=limit['count']+1 if limit and limit['until']>time.time() else 1
            c.execute('INSERT INTO login_limits VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET count=excluded.count,until=excluded.until',(key,count,time.time()+600)); c.commit()
            fail(401,'账号或密码不正确')
        token=secrets.token_urlsafe(32)
        c.execute('DELETE FROM login_limits WHERE key=?',(key,))
        c.execute('INSERT INTO sessions VALUES(?,?,?)',(digest(token),u['id'],time.time()+86400))
    response.set_cookie('comfylan_session',token,httponly=True,samesite='strict',max_age=86400)
    return public_user(dict(u))

@app.post('/api/logout')
def logout(request:Request,response:Response):
    with db() as c: c.execute('DELETE FROM sessions WHERE token=?',(digest(request.cookies.get('comfylan_session','')),))
    response.delete_cookie('comfylan_session'); return {'ok':True}

@app.get('/api/me')
def me(u=Depends(user)): return public_user(u)

class RealName(BaseModel):
    real_name:str=Field(min_length=2,max_length=40)

@app.post('/api/profile/name')
def set_real_name(body:RealName,u=Depends(user)):
    name=body.real_name.strip()
    if len(name)<2 or not all(ch.isalpha() or ch in " ·'-" for ch in name) or name.lower().startswith(('test','admin')):
        fail(400,'请填写自己的姓名，不要使用测试账号、数字或昵称占位符')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        existing=c.execute('SELECT real_name,confirmed FROM user_profiles WHERE user_id=?',(u['id'],)).fetchone()
        if existing and existing['confirmed'] and existing['real_name']:
            if existing['real_name']!=name:fail(409,'姓名首次确认后不可修改')
        else:
            c.execute('INSERT INTO user_profiles(user_id,real_name,confirmed) VALUES(?,?,1) ON CONFLICT(user_id) DO UPDATE SET real_name=excluded.real_name,confirmed=1',(u['id'],name))
    return public_user(u)

@app.post('/api/users')
def add_user(body:Credentials,u=Depends(admin)):
    with db() as c:
        if c.execute('SELECT 1 FROM users WHERE name=?',(body.name,)).fetchone(): fail(409,'用户名已存在')
        uid=uuid.uuid4().hex;hashed=password(body.password)
        c.execute('INSERT INTO users VALUES(?,?,?,?,?)',(uid,body.name,hashed,'user',time.time()))
        c.execute('INSERT INTO password_state(user_id,must_change,initial_hash) VALUES(?,1,?)',(uid,hashed))
    return {'ok':True}

@app.get('/api/users')
def users(u=Depends(admin)):
    with db() as c: rows=[dict(r) for r in c.execute('SELECT id,name,role,created FROM users')]
    return [{**r,**public_user(r)} for r in rows]

@app.get('/api/presets')
def presets(u=Depends(user)):
    result=[]
    for p in PRESETS:
        if p['engine']=='codex' and not subscription.permitted(u):continue
        visible=dict(p)
        if u['role']!='admin':
            visible['size_options']=[o for o in p['size_options'] if not o.get('admin_only')]
            visible['resolutions']=[r for r in p.get('resolutions',[]) if any(o['resolution']==r for o in visible['size_options'])]
        result.append(visible)
    return result

@app.get('/api/subscription')
def subscription_state(u=Depends(user)):
    if not subscription.permitted(u):fail(403,'此订阅通道仅供所属账号使用')
    return {**subscription.status(),'can_manage':subscription.can_manage(u)}

class SubscriptionSettings(BaseModel):
    concurrency:int=Field(ge=1,le=4)

@app.post('/api/subscription/settings')
def subscription_settings(body:SubscriptionSettings,u=Depends(user)):
    if not subscription.can_manage(u):fail(403,'仅管理员或订阅所属账号可修改并发设置')
    cfg=subscription.config();cfg['concurrency']=body.concurrency
    path=ROOT/'data/subscription-config.json';tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(cfg),encoding='utf-8');tmp.replace(path)
    return {'concurrency':body.concurrency}

@app.post('/api/uploads')
async def upload(file:UploadFile=File(...),u=Depends(user)):
    if shutil.disk_usage(DATA).free<1024**3:fail(507,'主机存储空间不足，请联系管理员')
    content=await file.read(20*1024*1024+1)
    if len(content)>20*1024*1024: fail(413,'图片上限 20 MB')
    try:
        with Image.open(io.BytesIO(content)) as im:
            if im.width*im.height>40_000_000: fail(400,'图片像素过大')
            out=ImageOps.exif_transpose(im).convert('RGB'); out.thumbnail((4096,4096))
            mid=uuid.uuid4().hex; path=DATA/'media'/f'{mid}.png'; out.save(path)
    except HTTPException: raise
    except Exception: fail(400,'请上传可读取的 PNG、JPEG 或 WebP 图片')
    with db() as c: c.execute('INSERT INTO media VALUES(?,?,?,?,?,NULL)',(mid,u['id'],str(path),'image/png',path.stat().st_size))
    return {'id':mid,'url':'/api/media/'+mid}

@app.get('/api/media/{mid}')
def media(mid:str,u=Depends(user)):
    with db() as c: m=c.execute('SELECT * FROM media WHERE id=? AND user_id=?',(mid,u['id'])).fetchone()
    if not m: fail(404,'文件不存在')
    return FileResponse(m['path'],media_type=m['mime'],filename=Path(m['path']).name,content_disposition_type='inline')

video_slots=asyncio.Semaphore(2)

@app.post('/api/uploads/video')
async def upload_video(file:UploadFile=File(...),start:float=Form(default=0),seconds:float=Form(default=5.17),u=Depends(user)):
    if Path(file.filename or '').suffix.lower() not in ('.mp4','.mov','.webm','.mkv'):fail(400,'请上传MP4、MOV、WebM或MKV视频')
    if shutil.disk_usage(DATA).free<2*1024**3:fail(507,'主机存储空间不足')
    mid=uuid.uuid4().hex;source_id=uuid.uuid4().hex
    source=DATA/'media'/(source_id+Path(file.filename).suffix.lower());target=DATA/'media'/(mid+'.mp4')
    try:
        total=0
        with source.open('wb') as out:
            while chunk:=await file.read(1024*1024):
                total+=len(chunk)
                if total>200*1024**2:fail(413,'参考视频上限200MB')
                out.write(chunk)
        async with video_slots:
            result=await asyncio.to_thread(subprocess.run,[sys.executable,'-X','utf8','-m','server.reference_video',str(source),str(target),str(start),str(seconds)],cwd=ROOT,capture_output=True,timeout=100,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        if result.returncode:fail(400,result.stderr.decode('utf-8',errors='replace')[-500:] or '参考视频处理失败')
        metadata=json.loads(result.stdout);metadata.update(source_id=source_id,name=Path(file.filename).name)
        with db() as c:
            c.execute('INSERT INTO media VALUES(?,?,?,?,?,NULL)',(source_id,u['id'],str(source),'video/'+('quicktime' if source.suffix=='.mov' else 'webm' if source.suffix=='.webm' else 'mp4'),total))
            c.execute('INSERT INTO media VALUES(?,?,?,?,?,NULL)',(mid,u['id'],str(target),'video/mp4',target.stat().st_size))
            c.execute('INSERT INTO media_metadata VALUES(?,?)',(mid,json.dumps(metadata)))
        return {'id':mid,'url':'/api/media/'+mid,'metadata':metadata}
    except BaseException:
        source.unlink(missing_ok=True);target.unlink(missing_ok=True)
        raise
    finally:await file.close()

@app.post('/api/uploads/audio')
async def upload_audio(file:UploadFile=File(...),start:float=Form(default=0),seconds:float=Form(default=5),u=Depends(user)):
    if Path(file.filename or '').suffix.lower() not in ('.wav','.mp3','.m4a','.flac','.ogg'):fail(400,'请上传WAV、MP3、M4A、FLAC或OGG音频')
    if shutil.disk_usage(DATA).free<2*1024**3:fail(507,'主机存储空间不足')
    mid=uuid.uuid4().hex;source_id=uuid.uuid4().hex
    source=DATA/'media'/(source_id+Path(file.filename).suffix.lower());target=DATA/'media'/(mid+'.wav')
    try:
        total=0
        with source.open('wb') as out:
            while chunk:=await file.read(1024*1024):
                total+=len(chunk)
                if total>50*1024**2:fail(413,'参考音频上限50MB')
                out.write(chunk)
        async with video_slots:
            result=await asyncio.to_thread(subprocess.run,[sys.executable,'-X','utf8','-m','server.reference_audio',str(source),str(target),str(start),str(seconds)],cwd=ROOT,capture_output=True,timeout=100,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        if result.returncode:fail(400,result.stderr.decode('utf-8',errors='replace')[-500:] or '参考音频处理失败')
        metadata=json.loads(result.stdout);metadata.update(source_id=source_id,name=Path(file.filename).name)
        with db() as c:
            c.execute('INSERT INTO media VALUES(?,?,?,?,?,NULL)',(source_id,u['id'],str(source),'application/octet-stream',total))
            c.execute('INSERT INTO media VALUES(?,?,?,?,?,NULL)',(mid,u['id'],str(target),'audio/wav',target.stat().st_size))
            c.execute('INSERT INTO media_metadata VALUES(?,?)',(mid,json.dumps(metadata)))
        return {'id':mid,'url':'/api/media/'+mid,'metadata':metadata}
    except BaseException:
        source.unlink(missing_ok=True);target.unlink(missing_ok=True)
        raise
    finally:await file.close()

class JobIn(BaseModel):
    steps:int|None=Field(default=None,strict=True,ge=1,le=100)
    video_ids:list[str]=Field(default_factory=list,max_length=3)
    audio_ids:list[str]=Field(default_factory=list,max_length=3)
    video_id:str|None=None
    video_audio:Literal['generated','reference','silent']='generated'
    target_worker_id:str|None=None
    request_key:str=Field(min_length=8,max_length=80)
    preset:str
    prompt:str=Field(min_length=1,max_length=4000)
    image_id:str|None=None
    image_ids:list[str]=Field(default_factory=list,max_length=9)
    input_mode:str|None=None
    shape:str=Field(default='square',pattern='^(square|landscape|portrait)$')
    strength:float=Field(default=.65,ge=.1,le=1)
    direction:str=Field(default='square',pattern='^(square|landscape|portrait)$')
    ratio:str='1:1'
    resolution:int|None=None
    seconds:int=Field(default=3,ge=3,le=15)
    seed:int=Field(default=-1,ge=-1,le=2**53-1)

@app.post('/api/estimates')
def generation_estimates(body:JobIn,u=Depends(user)):
    p=next((p for p in PRESETS if p['id']==body.preset),None)
    if not p:fail(400,'未知预设')
    if 'video' in p['kind'] and (body.resolution or 0)>=1440 and u['role']!='admin':fail(403,'2K 视频仅向管理员开放')
    if p['engine']=='codex':return {'nodes':[],'message':'订阅通道暂不提供节点耗时预估'}
    params=body.model_dump()
    for key,value in p['defaults'].items():
        if key not in body.model_fields_set:params[key]=value
    try:params.update(resolve_settings(p['id'],params))
    except ValueError as e:fail(400,str(e))
    params['image_ids']=body.image_ids or ([body.image_id] if body.image_id else [])
    params['video_ids']=body.video_ids or ([body.video_id] if body.video_id else [])
    if p['engine'] in ('wan5','wan14'):params['workflow_revision']=WAN_BASELINE
    if params['steps']!=p['sampling']['default']:params['sampling_revision']=SAMPLING_REVISION
    if p.get('reference_video'):params['reference_revision']='h3-omni-20261026'
    with db() as c:
        for mid in [*params['image_ids'],*params['video_ids'],*body.audio_ids]:
            if not c.execute('SELECT 1 FROM media WHERE id=? AND user_id=? AND job_id IS NULL',(mid,u['id'])).fetchone():fail(400,'参考素材不存在或无权使用')
        for kind,ids in [('videos',params['video_ids']),('audios',body.audio_ids)]:
            params['reference_'+kind]=[json.loads(r[0]) for mid in ids for r in c.execute('SELECT metadata FROM media_metadata WHERE id=?',(mid,))]
        if p['engine']=='qwen' and params['image_ids']:
            index=1 if params['input_mode']=='role' and len(params['image_ids'])>1 else 0
            path=c.execute('SELECT path FROM media WHERE id=?',(params['image_ids'][index],)).fetchone()[0]
            with Image.open(path) as source:params['source_canvas_size']=list(source.size)
        return {'nodes':routing_candidates(c,p,params),'message':'生成含素材准备及模型加载，不含排队与结果回传；按近90天最近20个有效样本估算'}

@app.post('/api/jobs')
def submit(body:JobIn,u=Depends(user)):
    p=next((p for p in PRESETS if p['id']==body.preset),None)
    if not p: fail(400,'未知预设')
    if 'video' in p['kind'] and (body.resolution or 0)>=1440 and u['role']!='admin':fail(403,'2K 视频仅向管理员开放')
    video_ids=body.video_ids or ([body.video_id] if body.video_id else [])
    if p.get('reference_video') and not (video_ids or body.audio_ids or body.image_ids or body.image_id):fail(400,'请至少上传一份图片、视频或音频参考')
    if not p.get('reference_video') and (video_ids or body.audio_ids):fail(400,'此模型不接受视频或音频参考')
    if body.target_worker_id and u['role']!='admin':fail(403,'仅管理员可以指定计算节点')
    cloud=p['engine']=='codex'
    if cloud and body.steps is not None:fail(400,'此订阅通道不支持设置采样步数')
    if cloud and not subscription.permitted(u):fail(403,'此订阅通道仅供所属账号使用')
    effective=body.model_dump(exclude={'request_key','preset','image_id'})
    for key,value in p['defaults'].items():
        if key not in body.model_fields_set:effective[key]=value
    try: settings=subscription.settings(effective) if cloud else resolve_settings(body.preset,effective)
    except ValueError as e: fail(400,str(e))
    image_ids=body.image_ids or ([body.image_id] if body.image_id else [])
    try:
        if cloud:
            input_mode=effective.get('input_mode','reference')
            mode=next((m for m in p['input_modes'] if m['id']==input_mode),None)
            if p['kind']=='txt2img' and image_ids:raise ValueError('文生图不接受参考图')
            if p['kind']=='img2img' and (not mode or not mode['min']<=len(image_ids)<=mode['max']):raise ValueError('参考图片数量不符合所选模式')
        else:input_mode=validate_references(body.preset,effective,image_ids)
    except ValueError as e: fail(400,str(e))
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        old=c.execute('SELECT id FROM jobs WHERE user_id=? AND request_key=?',(u['id'],body.request_key)).fetchone()
        if old: return {'id':old['id']}
        if c.execute("SELECT COUNT(*) FROM jobs WHERE user_id=? AND status='queued'",(u['id'],)).fetchone()[0]>=10:
            fail(429,'每个账号最多 10 个排队任务，请等待任务开始执行或取消排队任务后再提交')
        for mid in image_ids:
            if not c.execute("SELECT 1 FROM media WHERE id=? AND user_id=? AND job_id IS NULL AND mime LIKE 'image/%'",(mid,u['id'])).fetchone(): fail(400,'图片不存在或无权使用')
        jid=uuid.uuid4().hex; now=time.time()
        params=effective
        if p.get('reference_video'):
            params.update(video_ids=video_ids,audio_ids=body.audio_ids)
            for kind,ids,mime in [('videos',video_ids,'video/mp4'),('audios',body.audio_ids,'audio/wav')]:
                params['reference_'+kind]=[]
                for mid in ids:
                    media=c.execute('SELECT mm.metadata FROM media m JOIN media_metadata mm ON mm.id=m.id WHERE m.id=? AND m.user_id=? AND m.job_id IS NULL AND m.mime=?',(mid,u['id'],mime)).fetchone()
                    if not media:fail(400,'参考素材不存在或无权使用，请重新上传')
                    params['reference_'+kind].append(json.loads(media['metadata']))
            if video_ids:params['reference_video']=params['reference_videos'][0]
            if body.video_audio=='reference' and not any(v['has_audio'] for v in params['reference_videos']):fail(400,'参考视频没有音轨，请选择生成声音或静音')
            params.update(sampler='res_multistep',scheduler='simple',model_file='minimax_h3_ref2va_pruned_int8_convrot.safetensors',reference_revision='h3-omni-20261026')
        if body.target_worker_id:
            if not c.execute('SELECT 1 FROM workers WHERE id=? AND enabled=1',(body.target_worker_id,)).fetchone():fail(400,'指定节点不存在或已禁用')
        if p['engine'] in ('wan5','wan14'):params['workflow_revision']=WAN_BASELINE
        params.update(settings)
        if not cloud and settings['steps']!=p['sampling']['default']:params['sampling_revision']=SAMPLING_REVISION
        params.update(image_ids=image_ids,input_mode=input_mode)
        if p['engine']=='qwen':params['strength']=1.0
        if p['engine']=='qwen' and image_ids:
            canvas_id=image_ids[1] if input_mode=='role' else image_ids[0]
            canvas=c.execute('SELECT path FROM media WHERE id=?',(canvas_id,)).fetchone()
            with Image.open(canvas['path']) as source:params['source_canvas_size']=list(source.size)
        if params['seed'] is not None and params['seed']<0: params['seed']=secrets.randbelow(2**32)
        c.execute('INSERT INTO jobs(id,user_id,request_key,preset,params,image_id,status,created,updated) VALUES(?,?,?,?,?,?,?,?,?)',
                  (jid,u['id'],body.request_key,body.preset,json.dumps(params),image_ids[0] if image_ids else None,'queued',now,now))
    return {'id':jid}

@app.get('/api/jobs')
def jobs(u=Depends(user)):
    with db() as c:
        rows=[dict(r) for r in c.execute("SELECT * FROM jobs WHERE user_id=? AND (status IN ('queued','assigned','running','collecting','uncertain') OR id IN (SELECT id FROM jobs WHERE user_id=? ORDER BY created DESC LIMIT 100)) ORDER BY created DESC",(u['id'],u['id']))]
        for row in rows:
            row['params']=json.loads(row['params'])
            row['outputs']=[{'id':m['id'],'mime':m['mime'],'url':'/api/media/'+m['id']} for m in c.execute('SELECT id,mime FROM media WHERE job_id=?',(row['id'],))]
            row['position']=c.execute("SELECT COUNT(*) FROM jobs WHERE status='queued' AND (COALESCE(queue_order,created),created,id)<=(?,?,?)",(row.get('queue_order') if row.get('queue_order') is not None else row['created'],row['created'],row['id'])).fetchone()[0] if row['status']=='queued' else None
    return rows

def request_cancel(jid,u,owner_only=False):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        j=c.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone()
        if not j or (owner_only and j['user_id']!=u['id']):fail(404,'任务不存在')
        if j['status'] not in (*ACTIVE,'queued'):return {'ok':True,'status':j['status']}
        if j['cancel_requested']:return {'ok':True,'status':'stopping'}
        immediate=j['status']=='queued'
        c.execute('UPDATE jobs SET status=?,cancel_requested=1,updated=? WHERE id=?',
                  ('cancelled' if immediate else j['status'],time.time(),jid))
        c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',
                  (jid,time.time(),'cancelled' if immediate else 'stop_requested',u['name']+' 请求取消任务'))
    return {'ok':True,'status':'cancelled' if immediate else 'stopping'}


@app.post('/api/jobs/{jid}/cancel')
def cancel(jid:str,u=Depends(user)):
    return request_cancel(jid,u,owner_only=True)

@app.get('/api/workers')
def workers(u=Depends(user)):
    with db() as c: rows=[dict(r) for r in c.execute('SELECT id,name,enabled,last_seen,info FROM workers')]
    for w in rows:
        w['info']=json.loads(w['info']);w['online']=time.time()-w['last_seen']<45
    return cloud_service.market.visible_workers(rows)

@app.post('/api/pairing')
def pair(u=Depends(admin)):
    code=secrets.token_urlsafe(12)
    with db() as c: c.execute('INSERT INTO pairs VALUES(?,?)',(digest(code),time.time()+1800))
    return {'code':code,'expires_in':1800}

class Register(BaseModel):
    code:str
    name:str=Field(min_length=1,max_length=64)

@app.post('/api/worker/register')
def register(body:Register):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if not c.execute('SELECT 1 FROM pairs WHERE code=? AND expires>?',(digest(body.code),time.time())).fetchone(): fail(403,'配对码无效或已过期')
        c.execute('DELETE FROM pairs WHERE code=?',(digest(body.code),))
        wid=uuid.uuid4().hex; token=secrets.token_urlsafe(40)
        c.execute('INSERT INTO workers(id,name,token) VALUES(?,?,?)',(wid,body.name,digest(token)))
    return {'id':wid,'token':token}

class Heartbeat(BaseModel):
    video_2k_revision:str=''
    sampling_revision:str=''
    workflow_revision:str=''
    reference_revision:str=''
    reference_duration_control:bool=False
    reference_limits_revision:str=''
    task_control:bool=False
    gpu_utilization:float|None=Field(default=None,ge=0,le=100)
    vram_used:float|None=Field(default=None,ge=0)
    metrics_at:float|None=None
    queue_running:int=Field(default=0,ge=0)
    queue_pending:int=Field(default=0,ge=0)
    gpu:str='unknown'
    vram:float=0
    ready:bool=False
    presets:list[str]=[]
    missing:dict={}
    busy:bool=False
    error:str=''

@app.post('/api/worker/heartbeat')
def heartbeat(body:Heartbeat,w=Depends(worker)):
    with db() as c: c.execute('UPDATE workers SET last_seen=?,info=? WHERE id=?',(time.time(),body.model_dump_json(),w['id']))
    return {'ok':True}

def worker_score(c,w,preset):
    info=json.loads(w['info'])
    recent=c.execute("SELECT AVG(updated-started) FROM (SELECT updated,started FROM jobs WHERE worker_id=? AND preset=? AND status='succeeded' AND started IS NOT NULL ORDER BY updated DESC LIMIT 10)",(w['id'],preset)).fetchone()[0]
    return recent or (1000/max(info.get('vram',1),1))

def local_worker_priority(c,w,preset):
    """Capacity first, then the known local GPU tiers; history breaks ties.

    Round reported usable VRAM so driver reservations do not rank a 5060 Ti
    ahead of a 5070 Ti. Compatibility is checked before this preference.
    """
    info=json.loads(w['info'])
    gpu=info.get('gpu','').upper()
    tier=next((score for name,score in (('RTX 5070 TI',3),('RTX 5060 TI',2),('RTX 5060',1)) if name in gpu),0)
    return (-round(info.get('vram',0)),-tier,worker_score(c,w,preset),w['id'])


def routing_allowed(preset,worker_id,cloud_ids):
    """Temporary routing policy, re-read on each dispatch so it can be lifted live."""
    path=DATA/'routing-policy.json'
    if not path.exists():return True
    policy=json.loads(path.read_text(encoding='utf-8'))
    if not policy.get('cloud_video_local_image'):return True
    if 'video' in preset.get('kind',''):
        return worker_id in cloud_ids or worker_id in policy.get('local_video_worker_ids',[])
    return worker_id not in cloud_ids


def routing_candidates(c,preset,params):
    cloud_ids=cloud_service.market.cloud_ids() | {cloud_service.config().get('worker_id')}
    rows=estimates.candidates(c,preset,params)
    for row in rows:
        if not routing_allowed(preset,row['worker_id'],cloud_ids):
            row['available']=False
            row['unavailable_reason']='临时策略：视频仅云 GPU 或获准的本地节点，图片仅本地 GPU 或 GPT'
    return sorted(rows,key=lambda row:not row['available'])


@app.post('/api/worker/claim')
def claim(w=Depends(worker)):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        old=c.execute("SELECT * FROM jobs WHERE worker_id=? AND status IN ('assigned','running','collecting','uncertain') ORDER BY created LIMIT 1",(w['id'],)).fetchone()
        if old:
            result=dict(old);result['params']=json.loads(result['params']);return result
        available=[]
        for r in c.execute('SELECT * FROM workers WHERE enabled=1 AND last_seen>?',(time.time()-45,)):
            i=json.loads(r['info'])
            if not i.get('retired') and i.get('ready') and not i.get('busy') and not c.execute("SELECT 1 FROM jobs WHERE worker_id=? AND status IN ('assigned','running','collecting','uncertain')",(r['id'],)).fetchone():available.append(r)
        cloud_ids=cloud_service.market.cloud_ids() | {cloud_service.config().get('worker_id')}
        # FIFO among eligible jobs; prefer the strongest idle local card when no
        # compatible cloud card is available. Never override pauses or size gates.
        for j in c.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY COALESCE(queue_order,created),created,id").fetchall():
            p=next(p for p in PRESETS if p['id']==j['preset'])
            if p['engine']=='codex':continue
            choices=[r for r in available if routing_allowed(p,r['id'],cloud_ids) and p['id'] in json.loads(r['info']).get('presets',[]) and json.loads(r['info']).get('vram',0)>=p['min_vram']]
            from .cloud_batch import allows
            batch=json.loads(c.execute('SELECT value FROM cloud_state WHERE id=1').fetchone()[0])
            choices=[r for r in choices if allows(batch,r['id'],j['id'])]
            params=json.loads(j['params'])
            if params.get('target_worker_id'):choices=[r for r in choices if r['id']==params['target_worker_id']]
            if params.get('sampling_revision'):choices=[r for r in choices if json.loads(r['info']).get('sampling_revision')==params['sampling_revision']]
            if params.get('workflow_revision'):choices=[r for r in choices if json.loads(r['info']).get('workflow_revision')==params['workflow_revision']]
            if params.get('reference_revision')=='h3-omni-20261026':choices=[r for r in choices if json.loads(r['info']).get('reference_revision')==params['reference_revision']]
            if p.get('reference_video') or params.get('resolution',0)>=1440:choices=[r for r in choices if reference_worker_eligible(p,params,json.loads(r['info']))]
            if not choices: continue
            if not any(r['id'] in cloud_ids for r in choices):
                chosen=min(choices,key=lambda r:local_worker_priority(c,r,p['id']))
            else:
                chosen=min(choices,key=lambda r:(worker_score(c,r,p['id']),r['id']))
            if chosen['id']!=w['id']: continue
            c.execute("UPDATE jobs SET status='assigned',worker_id=?,updated=?,started=? WHERE id=? AND status='queued'",(w['id'],time.time(),time.time(),j['id']))
            result=dict(c.execute('SELECT * FROM jobs WHERE id=?',(j['id'],)).fetchone());result['params']=json.loads(result['params']);return result
    return None

def assigned(c,jid,w):
    j=c.execute('SELECT * FROM jobs WHERE id=? AND worker_id=?',(jid,w['id'])).fetchone()
    if not j: fail(404,'Job not assigned')
    return j

@app.get('/api/worker/jobs/{jid}/input')
def worker_input(jid:str,index:int=0,kind:str='image',w=Depends(worker)):
    with db() as c:
        j=assigned(c,jid,w)
        ids=json.loads(j['params']).get('image_ids') or ([j['image_id']] if j['image_id'] else [])
        params=json.loads(j['params'])
        if kind=='video':ids=params.get('video_ids') or ([params['video_id']] if params.get('video_id') else [])
        elif kind=='audio':ids=params.get('audio_ids',[])
        elif kind!='image':fail(400,'Unknown input kind')
        if index<0 or index>=len(ids):fail(404,'No input')
        m=c.execute('SELECT * FROM media WHERE id=? AND user_id=?',(ids[index],j['user_id'])).fetchone()
    if not m: fail(404,'No input')
    return FileResponse(m['path'],media_type=m['mime'])

class Event(BaseModel):
    status:str=Field(pattern='^(running|collecting|uncertain|failed|succeeded|cancelled)$')
    prompt_id:str|None=None
    message:str=Field(default='',max_length=4000)

@app.post('/api/worker/jobs/{jid}/event')
def event(jid:str,body:Event,w=Depends(worker)):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        j=assigned(c,jid,w)
        if j['cancel_requested'] and body.status in ('succeeded','failed','uncertain'):
            body.status='cancelled';body.message='任务已取消，后续结果不再保存'
        if j['status'] not in ACTIVE: return {'ok':True}
        if body.status=='running' and (j['status']=='collecting' or c.execute("SELECT 1 FROM events WHERE job_id=? AND status='collecting' LIMIT 1",(jid,)).fetchone()):return {'ok':True}
        if body.status=='cancelled' and not j['cancel_requested']:fail(409,'No stop requested')
        if body.status=='succeeded' and not c.execute('SELECT 1 FROM media WHERE job_id=?',(jid,)).fetchone(): fail(409,'No collected output')
        c.execute('UPDATE jobs SET status=?,prompt_id=COALESCE(?,prompt_id),error=?,updated=? WHERE id=?',(body.status,body.prompt_id,body.message,time.time(),jid))
        c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(jid,time.time(),body.status,body.message))
    return {'ok':True}

@app.post('/api/worker/jobs/{jid}/output/{key}')
async def output(jid:str,key:str,file:UploadFile=File(...),w=Depends(worker)):
    if not re.fullmatch(r'[a-f0-9]{32}',key): fail(400,'Invalid key')
    with db() as c:
        j=assigned(c,jid,w)
        mid=digest(jid+key)[:32]
        if j['cancel_requested'] or j['status']=='cancelled':return {'id':mid,'discarded':True}
        if c.execute('SELECT 1 FROM media WHERE id=?',(mid,)).fetchone():return {'id':mid}
    ext=Path(file.filename or '').suffix.lower()
    types={'.png':'image/png','.jpg':'image/jpeg','.webp':'image/webp','.webm':'video/webm','.mp4':'video/mp4'}
    if ext not in types: fail(400,'Unsupported output')
    path=DATA/'media'/(mid+ext)
    # Each request owns its staging file, including retries on another API node.
    tmp=path.with_name(path.name+'.'+secrets.token_hex(16)+'.part');total=0
    try:
        with tmp.open('xb') as f:
            while chunk:=await file.read(1024*1024):
                total+=len(chunk)
                if total>1024**3: fail(413,'Output > 1GB')
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            current=assigned(c,jid,w)
            if current['cancel_requested'] or current['status']=='cancelled':
                return {'id':mid,'discarded':True}
            if c.execute('SELECT 1 FROM media WHERE id=?',(mid,)).fetchone():
                return {'id':mid}
            tmp.replace(path)
            c.execute('INSERT INTO media VALUES(?,?,?,?,?,?)',(mid,j['user_id'],str(path),types[ext],total,jid))
    finally:
        tmp.unlink(missing_ok=True)
    return {'id':mid}

@app.get('/api/admin/jobs')
def all_jobs(u=Depends(admin)):
    with db() as c: return [dict(r) for r in c.execute('SELECT id,preset,status,worker_id,error,created,updated FROM jobs ORDER BY created DESC LIMIT 100')]

@app.get('/api/admin/artworks')
def team_artworks(user_id:str='',kind:str='',worker_id:str='',preset:str='',status:str='',q:str='',history:bool=False,page_size:int=Query(default=24,ge=1,le=24),since:float=Query(default=0,ge=0),until:float=Query(default=0,ge=0),page:int=Query(default=1,ge=1),u=Depends(admin)):
    if kind not in ('','image','video','txt2img','img2img','txt2video','img2video','video2video'):fail(400,'无效作品类型')
    if status not in ('','queued','assigned','running','collecting','uncertain','succeeded','failed','cancelled'):fail(400,'无效任务状态')
    conditions=["j.status IN ('succeeded','failed','cancelled')"] if history else ["EXISTS (SELECT 1 FROM media m WHERE m.job_id=j.id)"]
    args=[]
    if preset:conditions.append('j.preset=?');args.append(preset)
    if status:conditions.append('j.status=?');args.append(status)
    if q:
        conditions.append("(strpos(lower(j.params::jsonb->>'prompt'),lower(?))>0 OR strpos(j.id,?)>0)" if os.environ.get('COMFYLAN_DATABASE_URL') else "(instr(lower(json_extract(j.params,'$.prompt')),lower(?))>0 OR instr(j.id,?)>0)")
        args.extend([q,q])
    if since:conditions.append('j.created>=?');args.append(since)
    if until:conditions.append('j.created<?');args.append(until)
    if user_id:conditions.append('j.user_id=?');args.append(user_id)
    if worker_id=='online':
        ids=[p['id'] for p in PRESETS if p['engine']=='codex']
        conditions.append('j.preset IN ('+','.join('?' for _ in ids)+')');args.extend(ids)
    elif worker_id:conditions.append('j.worker_id=?');args.append(worker_id)
    if kind:
        kinds={'image':('txt2img','img2img'),'video':('txt2video','img2video','video2video')}.get(kind,(kind,))
        ids=[p['id'] for p in PRESETS if p['kind'] in kinds]
        conditions.append('j.preset IN ('+','.join('?' for _ in ids)+')');args.extend(ids)
    where=' AND '.join(conditions)
    preset_map={p['id']:p for p in PRESETS}
    with db() as c:
        total=c.execute('SELECT COUNT(*) FROM jobs j WHERE '+where,args).fetchone()[0]
        rows=[dict(r) for r in c.execute('SELECT j.id,j.preset,j.params,j.status,j.created,j.user_id,j.worker_id,COALESCE((SELECT CASE WHEN length(real_name)>0 THEN real_name END FROM user_profiles WHERE user_id=u.id),u.name) AS user_name,w.name AS worker_name FROM jobs j LEFT JOIN users u ON u.id=j.user_id LEFT JOIN workers w ON w.id=j.worker_id WHERE '+where+' ORDER BY j.created DESC,j.id DESC LIMIT ? OFFSET ?',[*args,page_size,(page-1)*page_size])]
        for row in rows:
            row['params']=json.loads(row['params'])
            preset=preset_map.get(row['preset'],{})
            row['model']=preset.get('model',row['preset']);row['kind']=preset.get('kind','')
            if preset.get('engine')=='codex':row['worker_name']='在线订阅通道'
            row['outputs']=[{'id':m['id'],'mime':m['mime'],'url':'/api/lan/admin/artworks/media/'+m['id']} for m in c.execute('SELECT id,mime FROM media WHERE job_id=? ORDER BY id',(row['id'],))]
        people=[dict(r) for r in c.execute('SELECT id,name FROM users ORDER BY name')]
        machines=[dict(r) for r in c.execute('SELECT id,name FROM workers ORDER BY name')]
    return {'items':rows,'total':total,'page':page,'page_size':page_size,'users':people,'workers':machines,'models':[{'id':p['id'],'name':p['model']} for p in PRESETS]}

@app.get('/api/admin/artworks/media/{mid}')
def team_artwork_media(mid:str,u=Depends(admin)):
    with db() as c:m=c.execute('SELECT m.* FROM media m JOIN jobs j ON j.id=m.job_id WHERE m.id=?',(mid,)).fetchone()
    if not m:fail(404,'作品不存在')
    return FileResponse(m['path'],media_type=m['mime'],filename=Path(m['path']).name,content_disposition_type='inline')

class QueueMove(BaseModel):
    job_id:str
    before_id:str|None=None

@app.post('/api/admin/queue/move')
def move_queue(body:QueueMove,u=Depends(admin)):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        ids=[r['id'] for r in c.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY COALESCE(queue_order,created),created,id")]
        if body.job_id not in ids or (body.before_id is not None and body.before_id not in ids):fail(409,'队列已变化，请刷新后重试；只能调整排队任务')
        if body.job_id==body.before_id:return {'ok':True}
        ids.remove(body.job_id)
        ids.insert(ids.index(body.before_id) if body.before_id else len(ids),body.job_id)
        c.executemany('UPDATE jobs SET queue_order=? WHERE id=?',enumerate(ids))
        c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(body.job_id,time.time(),'reordered','管理员 '+u['name']+' 调整队列'))
    return {'ok':True}

@app.post('/api/admin/tasks/{jid}/stop')
def stop_task(jid:str,u=Depends(admin)):
    return request_cancel(jid,u)

@app.get('/api/worker/jobs/{jid}/control')
def task_control(jid:str,w=Depends(worker)):
    with db() as c:j=assigned(c,jid,w)
    return {'cancel_requested':bool(j['cancel_requested']),'status':j['status']}

@app.get('/api/admin/tasks/{jid}')
def admin_task(jid:str,u=Depends(user)):
    now=time.time()
    with db() as c:
        found=c.execute('''SELECT j.*,COALESCE((SELECT CASE WHEN length(real_name)>0 THEN real_name END FROM user_profiles WHERE user_id=u.id),u.name) AS user_name,w.name AS worker_name FROM jobs j
            LEFT JOIN users u ON u.id=j.user_id LEFT JOIN workers w ON w.id=j.worker_id WHERE j.id=?''',(jid,)).fetchone()
        if not found:fail(404,'任务不存在')
        if u['role']!='admin' and found['user_id']!=u['id']:fail(404,'任务不存在')
        row=dict(found)
        row.pop('request_key',None)
        row['params']=json.loads(row['params'] or '{}')
        row['generated_at']=c.execute("SELECT MIN(at) FROM events WHERE job_id=? AND status='collecting'",(jid,)).fetchone()[0]
        ids=row['params'].get('image_ids') or ([row['image_id']] if row['image_id'] else [])
        ids=[*ids,*(row['params'].get('video_ids') or ([row['params']['video_id']] if row['params'].get('video_id') else [])),*row['params'].get('audio_ids',[])]
        row['inputs']=[]
        for index,mid in enumerate(ids):
            m=c.execute('SELECT id,mime,size FROM media WHERE id=? AND user_id=? AND job_id IS NULL',(mid,row['user_id'])).fetchone()
            row['inputs'].append({'index':index+1,'id':mid,'mime':m['mime'] if m else 'image/png','size':m['size'] if m else None,'url':f'/api/lan/admin/tasks/{jid}/inputs/{index}' if m else None})
        row['outputs']=[{'id':m['id'],'mime':m['mime'],'size':m['size'],'url':('/api/lan/admin/artworks/media/' if u['role']=='admin' else '/api/lan/media/')+m['id']} for m in c.execute('SELECT id,mime,size FROM media WHERE job_id=?',(jid,))]
        row['position']=c.execute("SELECT COUNT(*) FROM jobs WHERE status='queued' AND (COALESCE(queue_order,created),created,id)<=(?,?,?)",(row.get('queue_order') if row.get('queue_order') is not None else row['created'],row['created'],row['id'])).fetchone()[0] if row['status']=='queued' else None
    preset=next((p for p in PRESETS if p['id']==row['preset']),{})
    with db() as c:
        row['estimate']=estimates.estimate(c,preset,row['params'],row['worker_id'],jid) if row['worker_id'] and preset else None
        row['estimated_worker_name']=row.get('worker_name')
        if row['status']=='queued' and preset.get('engine')!='codex':
            options=routing_candidates(c,preset,row['params'])
            choice=next((v for v in options if v['available'] and v['estimate'] and (not row['params'].get('target_worker_id') or row['params']['target_worker_id']==v['worker_id'])),None)
            if choice:row.update(estimate=choice['estimate'],estimated_worker_name=choice['worker_name'])
    row.update(model=preset.get('model',row['preset']),kind=preset.get('kind',''),engine=preset.get('engine',''))
    terminal=row['status'] in ('succeeded','failed','cancelled')
    end=row['updated'] if terminal else now
    row.update(at=now,finished=row['updated'] if terminal else None,
        wait_seconds=max(0,int((row['started'] or end)-row['created'])),
        execution_seconds=max(0,int((row['generated_at'] or end)-row['started'])) if row['started'] else None)
    return row

@app.get('/api/admin/tasks/{jid}/inputs/{index}')
def admin_task_input(jid:str,index:int,u=Depends(user)):
    with db() as c:
        row=c.execute('SELECT user_id,params,image_id FROM jobs WHERE id=?',(jid,)).fetchone()
        if not row:fail(404,'任务不存在')
        if u['role']!='admin' and row['user_id']!=u['id']:fail(404,'任务不存在')
        ids=json.loads(row['params'] or '{}').get('image_ids') or ([row['image_id']] if row['image_id'] else [])
        params=json.loads(row['params'] or '{}')
        ids=[*ids,*(params.get('video_ids') or ([params['video_id']] if params.get('video_id') else [])),*params.get('audio_ids',[])]
        if index<0 or index>=len(ids):fail(404,'参考图不存在')
        m=c.execute('SELECT * FROM media WHERE id=? AND user_id=? AND job_id IS NULL',(ids[index],row['user_id'])).fetchone()
        if not m:fail(404,'参考图不存在')
    return FileResponse(m['path'],media_type=m['mime'],filename=Path(m['path']).name,content_disposition_type='inline')

@app.get('/api/admin/overview')
def compute_overview(u=Depends(admin)):
    now=time.time()
    with db() as c:
        devices=[dict(r) for r in c.execute('SELECT id,name,enabled,last_seen,info FROM workers ORDER BY name')]
        rows=[dict(r) for r in c.execute("""SELECT j.id,j.preset,j.status,j.cancel_requested,j.queue_order,j.worker_id,j.created,j.started,j.updated,j.error,j.params,COALESCE((SELECT CASE WHEN length(real_name)>0 THEN real_name END FROM user_profiles WHERE user_id=u.id),u.name) AS user_name,w.name AS worker_name
            FROM jobs j LEFT JOIN users u ON u.id=j.user_id LEFT JOIN workers w ON w.id=j.worker_id
            WHERE j.status IN ('queued','assigned','running','collecting','uncertain') ORDER BY CASE WHEN j.status='queued' THEN 1 ELSE 0 END,COALESCE(j.queue_order,j.created),j.created,j.id""")]
    presets={p['id']:p for p in PRESETS}
    for row in rows:
        params=json.loads(row.pop('params') or '{}')
        preset=presets.get(row['preset'],{})
        row['title']=params.get('prompt','')[:240] or preset.get('name',row['preset'])
        row['model']=preset.get('model',row['preset'])
        row['engine']=preset.get('engine','')
        row['elapsed_seconds']=max(0,int(now-(row['started'] or row['created'])))
    for device in devices:
        device['info']=json.loads(device['info'])
        device['online']=now-device['last_seen']<45
    return {'at':now,'workers':cloud_service.market.visible_workers(devices),'jobs':rows}

@app.post('/api/admin/workers/{wid}/toggle')
def toggle(wid:str,u=Depends(admin)):
    if wid in cloud_service.market.cloud_ids():
        fail(409,'请在云 GPU 页面管理云节点接单与启停')
    with db() as c: c.execute('UPDATE workers SET enabled=1-enabled WHERE id=?',(wid,))
    return {'ok':True}

from .cloud_gpu import install as install_cloud_gpu
cloud_service=install_cloud_gpu(app,DATA,db,admin)

class PasswordChange(BaseModel):
    current:str
    new:str=Field(min_length=10,max_length=128)

@app.post('/api/password')
def change_password(body:PasswordChange,u=Depends(user)):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        current=c.execute('SELECT password FROM users WHERE id=?',(u['id'],)).fetchone()['password']
        if not hmac.compare_digest(current,password(body.current,current.split(':')[0])):fail(403,'当前密码不正确')
        if hmac.compare_digest(current,password(body.new,current.split(':')[0])):fail(400,'新密码不能与当前密码相同')
        c.execute('UPDATE users SET password=? WHERE id=?',(password(body.new),u['id']))
        c.execute('INSERT INTO password_state(user_id,must_change,changed_at) VALUES(?,0,?) ON CONFLICT(user_id) DO UPDATE SET must_change=0,changed_at=excluded.changed_at',(u['id'],time.time()))
        c.execute('DELETE FROM sessions WHERE user_id=?',(u['id'],))
        c.execute('INSERT INTO password_audit(actor_id,user_id,action,at) VALUES(?,?,?,?)',(u['id'],u['id'],'changed',time.time()))
    return {'ok':True}

@app.post('/api/admin/users/{uid}/reset-password')
def reset_password(uid:str,u=Depends(admin)):
    if uid==u['id']:fail(400,'请通过修改密码功能修改自己的密码')
    temporary=secrets.token_urlsafe(15)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if not c.execute('SELECT 1 FROM users WHERE id=?',(uid,)).fetchone():fail(404,'账号不存在')
        hashed=password(temporary)
        c.execute('UPDATE users SET password=? WHERE id=?',(hashed,uid))
        c.execute('INSERT INTO password_state(user_id,must_change,initial_hash) VALUES(?,1,?) ON CONFLICT(user_id) DO UPDATE SET must_change=1,initial_hash=excluded.initial_hash',(uid,hashed))
        c.execute('DELETE FROM sessions WHERE user_id=?',(uid,))
        c.execute('DELETE FROM login_limits WHERE key LIKE ?',('%:'+c.execute('SELECT name FROM users WHERE id=?',(uid,)).fetchone()['name'],))
        c.execute('INSERT INTO password_audit(actor_id,user_id,action,at) VALUES(?,?,?,?)',(u['id'],uid,'reset',time.time()))
    return {'temporary_password':temporary}



# Internal canvas preview: both pages and API routes require platform admin.
from .canvas import register as register_canvas
register_canvas(
    app, db, user, admin, DATA, admin_only=True,
    web_root=ROOT / 'canvas' / 'web' / 'dist',
    storage_root=Path(os.environ.get('CANVAS_STORAGE_ROOT',str(DATA/'canvas-files'))),
)

from .voice import register as register_voice
register_voice(app, db, admin, DATA)
